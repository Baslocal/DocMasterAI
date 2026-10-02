"""Encrypted configuration vault — AES-256-GCM with a hardware-derived key.

Design (Phase 2, Track 4):
  * The master key is derived on boot from stable hardware identifiers
    (CPU id, motherboard UUID, primary NIC MAC, root disk serial) via
    PBKDF2-HMAC-SHA256 with 600,000 iterations and a 32-byte output.
  * The key lives in memory only — never written to disk, never logged.
  * Encrypted values are stored as ``base64(nonce[12] || ciphertext || tag[16])``.
  * GCM provides authenticated encryption: tampering fails decryption with an
    ``InvalidTag`` rather than silently producing garbage plaintext.

If the drive is moved to different hardware the derivation yields a different
key and every encrypted value becomes permanently unreadable — by design.

Dev/compose override: ``DM_VAULT_KEY`` (base64, 32 bytes) supplies the key
directly so the appliance can run on commodity/containerized hardware where
``dmidecode`` is unavailable. This is an explicit opt-in, logged at startup.
"""

from __future__ import annotations

import base64
import hashlib
import os
import subprocess
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

from .config import get_config
from .errors import DMError
from .logging_setup import get_logger

_log = get_logger("docmaster.vault")

# Fixed internal application salt. In the shipped appliance this is compiled
# into the dm-vault binary rather than read from disk; here it is a module
# constant so key derivation is reproducible for the same hardware.
_APP_SALT = b"DocMaster/vault/v1/pbkdf2-sha256/do-not-change"
_PBKDF2_ITERATIONS = 600_000
_KEY_LEN = 32
_NONCE_LEN = 12


def _read_cmd(args: list[str]) -> str:
    try:
        out = subprocess.run(
            args, capture_output=True, text=True, timeout=5, check=False
        )
        return (out.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _collect_hardware_material() -> list[str]:
    """Collect stable hardware identifiers. Missing sources are skipped; the
    license engine requires a minimum of 2, but the vault derives from
    whatever is present so a VM with partial DMI still works deterministically.
    """
    sources: list[str] = []

    cpu_id = _read_cmd(["dmidecode", "-s", "processor-id"])
    if cpu_id:
        sources.append(f"cpu:{cpu_id}")

    board_uuid = _read_cmd(["dmidecode", "-s", "system-uuid"])
    if board_uuid:
        sources.append(f"board:{board_uuid}")

    # machine-id is stable across reboots and present on every systemd host.
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(path, encoding="ascii") as fh:
                mid = fh.read().strip()
                if mid:
                    sources.append(f"machine:{mid}")
                    break
        except OSError:
            continue

    # Primary NIC MAC.
    mac = _read_cmd(["cat", "/sys/class/net/eth0/address"])
    if not mac:
        link = _read_cmd(["ip", "-o", "link", "show"])
        for line in link.splitlines():
            if "link/ether" in line and "00:00:00:00:00:00" not in line:
                parts = line.split("link/ether")
                if len(parts) > 1:
                    mac = parts[1].split()[0]
                    break
    if mac:
        sources.append(f"mac:{mac}")

    # Root disk serial.
    serial = _read_cmd(["lsblk", "-ndo", "SERIAL"])
    if serial:
        sources.append(f"disk:{serial.splitlines()[0]}")

    return sources


def _derive_key(material: list[str]) -> bytes:
    joined = "||".join(sorted(material)).encode("utf-8")
    # The salt for PBKDF2 is itself a hash of the hardware material (Phase 2
    # Track 4.2 step 3) so it is not a static value.
    salt = hashlib.sha256(joined + _APP_SALT).digest()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=_KEY_LEN,
        salt=salt,
        iterations=_PBKDF2_ITERATIONS,
    )
    return kdf.derive(joined + _APP_SALT)


@lru_cache(maxsize=1)
def _master_key() -> bytes:
    cfg = get_config()
    if cfg.vault_key_b64:
        try:
            key = base64.b64decode(cfg.vault_key_b64)
        except (ValueError, TypeError) as exc:  # pragma: no cover - config error
            raise DMError("DM_5005", detail=f"DM_VAULT_KEY not valid base64: {exc}")
        if len(key) != _KEY_LEN:
            raise DMError(
                "DM_5005",
                detail=f"DM_VAULT_KEY must decode to {_KEY_LEN} bytes, got {len(key)}",
            )
        _log.info("vault_key_source", source="env_override")
        return key

    material = _collect_hardware_material()
    if len(material) < 2:
        # Not enough hardware entropy and no override. Derive a last-resort key
        # bound to machine-id so dev hosts still function deterministically,
        # but make the degraded state explicit in the log.
        _log.warning(
            "vault_key_degraded",
            reason="fewer than 2 hardware sources and no DM_VAULT_KEY",
            sources=len(material),
        )
        material = material or ["fallback:docmaster"]
    else:
        _log.info("vault_key_source", source="hardware", sources=len(material))
    return _derive_key(material)


def hardware_fingerprint() -> dict:
    """Return the hardware fingerprint summary for the licensing engine and the
    Settings → License page. Never includes the derived key."""
    material = _collect_hardware_material()
    digest = hashlib.sha256("||".join(sorted(material)).encode()).hexdigest()
    # DM-XXXX-XXXX-XXXX-XXXX display form from the digest.
    groups = [digest[i : i + 4].upper() for i in range(0, 16, 4)]
    return {
        "source_count": len(material),
        "sources": [m.split(":", 1)[0] for m in material],
        "fingerprint_hash": digest,
        "display": "DM-" + "-".join(groups),
    }


def encrypt_value(plaintext: str) -> str:
    """Encrypt a UTF-8 string, returning ``base64(nonce||ct||tag)``."""
    if plaintext is None:
        plaintext = ""
    aes = AESGCM(_master_key())
    nonce = os.urandom(_NONCE_LEN)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), None)  # ct includes tag
    return base64.b64encode(nonce + ct).decode("ascii")


def decrypt_value(token: str) -> str:
    """Decrypt a value produced by :func:`encrypt_value`.

    Raises :class:`DMError` ``DM_5005`` if the key cannot decrypt the value
    (wrong hardware, tampering, or corruption).
    """
    if not token:
        return ""
    try:
        raw = base64.b64decode(token)
        nonce, ct = raw[:_NONCE_LEN], raw[_NONCE_LEN:]
        aes = AESGCM(_master_key())
        return aes.decrypt(nonce, ct, None).decode("utf-8")
    except (InvalidTag, ValueError, TypeError) as exc:
        raise DMError(
            "DM_5005",
            detail=f"vault decryption failed: {type(exc).__name__}",
        )


def self_test() -> bool:
    """Round-trip check used by the diagnostics suite."""
    probe = "docmaster-vault-self-test"
    return decrypt_value(encrypt_value(probe)) == probe
