"""bcrypt hashing (cost 12) and RS256 JWT issue/verify (STRICT RULE 13)."""

import time

import pytest

from docmaster import security
from docmaster.errors import DMError


def test_hash_and_verify():
    h = security.hash_password("DocMaster!2026")
    assert h.startswith("$2b$12$") or h.startswith("$2a$12$")  # bcrypt cost 12
    assert security.verify_password("DocMaster!2026", h)
    assert not security.verify_password("wrong", h)


def test_long_password_truncation_does_not_crash():
    # bcrypt's 72-byte limit must be handled, not raised.
    long = "x" * 200
    h = security.hash_password(long)
    assert security.verify_password(long, h)


def test_jwt_roundtrip():
    token, expires = security.create_access_token(
        operator_id="op-1", username="admin", role="admin", expires_minutes=60
    )
    claims = security.decode_access_token(token)
    assert claims["sub"] == "op-1"
    assert claims["role"] == "admin"
    assert claims["username"] == "admin"


def test_expired_token_rejected():
    token, _ = security.create_access_token(
        operator_id="op", username="u", role="readonly", expires_minutes=1
    )
    # Force expiry by decoding a token minted in the past.
    past, _ = security.create_access_token(
        operator_id="op", username="u", role="readonly", expires_minutes=1,
        extra={"exp": int(time.time()) - 10},
    )
    with pytest.raises(DMError) as ei:
        security.decode_access_token(past)
    assert ei.value.code in ("DM_4003", "DM_4004")


def test_garbage_token_rejected():
    with pytest.raises(DMError):
        security.decode_access_token("not-a-jwt")
