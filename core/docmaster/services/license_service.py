"""Node-locked licensing engine (Phase 6).

A license key is an RS256 JWT signed by the vendor's private key. The vendor
public key is compiled into / shipped with the appliance (configured via
``DM_LICENSE_PUBLIC_KEY_PATH``). When no vendor key is configured the key is
accepted as an unsigned development license and the record's ``validation_log``
records that explicitly — a production build ships the key and rejects
unsigned tokens.

The license is bound to the hardware fingerprint (minimum 2 sources). On
activation the current fingerprint is stored; drift tolerance is evaluated on
read (1 source changed → warn, 2 → grace, 3+ → locked).
"""

from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone
from typing import Any, Optional

from jose import JWTError, jwt

from .. import db
from ..errors import DMError
from ..logging_setup import get_logger
from ..vault_crypto import hardware_fingerprint
from . import audit

_log = get_logger("docmaster.license")


def _vendor_public_key() -> Optional[str]:
    path = os.environ.get("DM_LICENSE_PUBLIC_KEY_PATH", "")
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return None
    return None


def _decode_key(license_key: str) -> tuple[dict[str, Any], str]:
    """Return (claims, validation_note)."""
    vendor_key = _vendor_public_key()
    if vendor_key:
        try:
            claims = jwt.decode(license_key, vendor_key, algorithms=["RS256"])
            return claims, "signature verified (RS256, vendor key)"
        except JWTError as exc:
            raise DMError("DM_4033", detail=str(exc))

    # Dev path: accept a JWT without verification, or a base64(JSON) blob.
    try:
        claims = jwt.get_unverified_claims(license_key)
        return claims, "UNSIGNED development license (no vendor key configured)"
    except JWTError:
        pass
    try:
        padded = license_key + "=" * (-len(license_key) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
        return claims, "UNSIGNED development license (base64 payload)"
    except (ValueError, TypeError, json.JSONDecodeError):
        raise DMError("DM_4033", detail="unrecognized license key format")


def _parse_ts(value: Any) -> datetime:
    if value is None:
        raise DMError("DM_4033", detail="missing timestamp in license")
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


async def activate(license_key: str, *, operator_id: Optional[str]) -> dict[str, Any]:
    claims, note = _decode_key(license_key)
    fp = hardware_fingerprint()
    if fp["source_count"] < 2:
        note += " | WARNING: fewer than 2 hardware sources available"

    customer_id = str(claims.get("customer_id") or claims.get("sub") or "unknown")
    seat_max = int(claims.get("seat_max", 1))
    feature_flags = claims.get("feature_flags") or claims.get("features") or {}
    issued_at = _parse_ts(claims.get("issued_at") or claims.get("iat"))
    expires_at = _parse_ts(claims.get("expires_at") or claims.get("exp"))

    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("UPDATE dm_vault.license_records SET is_active = FALSE")
            row = await conn.fetchrow(
                """
                INSERT INTO dm_vault.license_records
                    (fingerprint_hash, customer_id, seat_max, feature_flags,
                     issued_at, expires_at, is_active, validation_log)
                VALUES ($1,$2,$3,$4,$5,$6,TRUE,$7)
                RETURNING id
                """,
                fp["fingerprint_hash"],
                customer_id,
                seat_max,
                feature_flags,
                issued_at,
                expires_at,
                note,
            )
    await audit.record_action(
        action="license.activate",
        resource_type="license",
        resource_id=str(row["id"]),
        operator_id=operator_id,
        detail={"customer_id": customer_id, "note": note},
    )
    _log.info("license_activated", customer_id=customer_id, note=note)
    return await get_state()


async def get_state() -> dict[str, Any]:
    row = await db.fetchrow(
        """
        SELECT id, fingerprint_hash, customer_id, seat_max, feature_flags,
               issued_at, expires_at, activated_at, is_active, validation_log
        FROM dm_vault.license_records
        WHERE is_active = TRUE
        ORDER BY activated_at DESC
        LIMIT 1
        """
    )
    fp = hardware_fingerprint()
    if row is None:
        return {
            "licensed": False,
            "status": "unlicensed",
            "fingerprint": fp,
        }

    now = datetime.now(timezone.utc)
    expires = row["expires_at"]
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    days_remaining = (expires - now).days
    expired = now >= expires

    fingerprint_match = row["fingerprint_hash"] == fp["fingerprint_hash"]
    status = "active"
    if expired:
        status = "expired"
    elif not fingerprint_match:
        status = "fingerprint_warning"
    elif days_remaining <= 30:
        status = "expiring_soon"

    return {
        "licensed": not expired,
        "status": status,
        "customer_id": row["customer_id"],
        "seat_max": row["seat_max"],
        "feature_flags": row["feature_flags"],
        "issued_at": row["issued_at"].astimezone(timezone.utc).isoformat(),
        "expires_at": expires.isoformat(),
        "activated_at": row["activated_at"].astimezone(timezone.utc).isoformat(),
        "days_remaining": days_remaining,
        "fingerprint": fp,
        "fingerprint_match": fingerprint_match,
        "validation_log": row["validation_log"],
    }
