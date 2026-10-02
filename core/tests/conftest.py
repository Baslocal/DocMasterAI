"""Shared pytest fixtures/config.

A deterministic vault key is set before any docmaster module imports so the
crypto and security units run without hardware DMI. These are pure-unit tests —
no PostgreSQL or Redis required.
"""

import base64
import os
import sys
from pathlib import Path

# 32-byte base64 key so vault_crypto uses the env override deterministically.
os.environ.setdefault("DM_VAULT_KEY", base64.b64encode(b"docmaster-test-key-0123456789-32").decode())
os.environ.setdefault("DM_ENV_FILE", "/nonexistent/dm.env")
os.environ.setdefault("DM_JWT_PRIVATE_KEY_PATH", "/tmp/dm_test_jwt_priv.pem")
os.environ.setdefault("DM_JWT_PUBLIC_KEY_PATH", "/tmp/dm_test_jwt_pub.pem")

# Make the docmaster package importable (core/ on sys.path).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
