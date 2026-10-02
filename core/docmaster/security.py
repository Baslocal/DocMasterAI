"""Authentication primitives — bcrypt password hashing and RS256 JWTs.

STRICT RULE 13: passwords hashed with bcrypt cost factor 12; JWTs use RS256.
No MD5/SHA-1 for authentication. Tokens are stateless and signed with an
RSA-2048 key pair stored under the vault directory. If the key pair is absent
at startup it is generated once (first boot) and persisted with 600 perms —
this keeps the appliance self-contained and air-gapped.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import bcrypt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import JWTError, jwt

from .config import get_config
from .errors import DMError
from .logging_setup import get_logger

_log = get_logger("docmaster.security")

# bcrypt with an explicit cost factor of 12 (STRICT RULE 13). We call the
# bcrypt library directly rather than through passlib's CryptContext: passlib
# 1.7.4 mis-detects bcrypt >= 4.1 and raises spurious "72 byte" errors during
# backend self-test. bcrypt's algorithmic input limit is 72 bytes, so the
# password is truncated to 72 bytes exactly as every bcrypt implementation does.
_BCRYPT_ROUNDS = 12
_ALGORITHM = "RS256"


def _pw_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:72]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_pw_bytes(password), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(_pw_bytes(password), password_hash.encode("ascii"))
    except (ValueError, TypeError):
        return False


def _ensure_keypair() -> tuple[str, str]:
    """Return (private_pem, public_pem), generating & persisting if missing."""
    cfg = get_config()
    priv_path = Path(cfg.jwt_private_key_path)
    pub_path = Path(cfg.jwt_public_key_path)

    if priv_path.is_file() and pub_path.is_file():
        return priv_path.read_text(), pub_path.read_text()

    _log.info("jwt_keypair_generate", path=str(priv_path))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    public_pem = (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )

    try:
        priv_path.parent.mkdir(parents=True, exist_ok=True)
        priv_path.write_text(private_pem)
        os.chmod(priv_path, 0o600)
        pub_path.write_text(public_pem)
        os.chmod(pub_path, 0o644)
    except OSError as exc:  # pragma: no cover - read-only fs, keep in-memory
        _log.warning("jwt_keypair_persist_failed", error=str(exc))

    return private_pem, public_pem


@lru_cache(maxsize=1)
def _keys() -> tuple[str, str]:
    return _ensure_keypair()


def create_access_token(
    *,
    operator_id: str,
    username: str,
    role: str,
    expires_minutes: int = 60,
    extra: dict[str, Any] | None = None,
) -> tuple[str, datetime]:
    """Issue an RS256 access token. Returns ``(token, expires_at_utc)``."""
    private_pem, _ = _keys()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=max(1, expires_minutes))
    cfg = get_config()
    claims: dict[str, Any] = {
        "sub": operator_id,
        "username": username,
        "role": role,
        "iss": cfg.jwt_issuer,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    if extra:
        claims.update(extra)
    token = jwt.encode(claims, private_pem, algorithm=_ALGORITHM)
    return token, expires_at


def decode_access_token(token: str) -> dict[str, Any]:
    """Validate and decode a token. Raises :class:`DMError` on any failure."""
    _, public_pem = _keys()
    cfg = get_config()
    try:
        return jwt.decode(
            token,
            public_pem,
            algorithms=[_ALGORITHM],
            issuer=cfg.jwt_issuer,
            options={"require_exp": True, "require_sub": True},
        )
    except jwt.ExpiredSignatureError:
        raise DMError("DM_4003")
    except JWTError as exc:
        raise DMError("DM_4004", detail=str(exc))


def public_key_pem() -> str:
    return _keys()[1]
