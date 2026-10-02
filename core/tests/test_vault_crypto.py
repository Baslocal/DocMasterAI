"""AES-256-GCM vault round-trip, tamper detection, and fingerprint shape."""

import base64

import pytest

from docmaster import vault_crypto
from docmaster.errors import DMError


def test_roundtrip():
    token = vault_crypto.encrypt_value("super-secret-api-key")
    assert token != "super-secret-api-key"
    assert vault_crypto.decrypt_value(token) == "super-secret-api-key"


def test_empty_value():
    assert vault_crypto.decrypt_value("") == ""
    assert vault_crypto.decrypt_value(vault_crypto.encrypt_value("")) == ""


def test_nonce_is_unique_per_encryption():
    a = vault_crypto.encrypt_value("same")
    b = vault_crypto.encrypt_value("same")
    assert a != b  # random nonce
    assert vault_crypto.decrypt_value(a) == vault_crypto.decrypt_value(b) == "same"


def test_tamper_detection():
    token = vault_crypto.encrypt_value("integrity")
    raw = bytearray(base64.b64decode(token))
    raw[-1] ^= 0x01  # flip a bit in the auth tag
    tampered = base64.b64encode(bytes(raw)).decode()
    with pytest.raises(DMError) as ei:
        vault_crypto.decrypt_value(tampered)
    assert ei.value.code == "DM_5005"


def test_self_test():
    assert vault_crypto.self_test() is True


def test_fingerprint_shape():
    fp = vault_crypto.hardware_fingerprint()
    assert fp["display"].startswith("DM-")
    assert len(fp["fingerprint_hash"]) == 64
