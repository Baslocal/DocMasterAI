"""Runtime configuration for all DocMaster services.

Configuration precedence (lowest to highest):
    1. Hardcoded safe defaults in this module
    2. ``/opt/docmaster/vault/.env`` (or ``$DM_ENV_FILE``) loaded via dotenv
    3. Process environment variables

No credential is ever hardcoded here (STRICT RULE 7). Database and Redis
passwords arrive exclusively through ``DM_DB_PASSWORD`` / ``DM_REDIS_PASSWORD``.
Mutable operational settings (confidence thresholds, feature flags, secrets)
live in ``dm_vault.system_config`` and are read through
:mod:`docmaster.services.config_store`, not here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

# Load the canonical env file once, if present. Real environment variables
# always win (override=False).
_ENV_FILE = os.environ.get("DM_ENV_FILE", "/opt/docmaster/vault/.env")
if Path(_ENV_FILE).is_file():
    load_dotenv(_ENV_FILE, override=False)


def _env(key: str, default: str) -> str:
    value = os.environ.get(key)
    return value if value is not None and value != "" else default


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, "") or default)
    except (TypeError, ValueError):
        return default


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    """Immutable per-process configuration snapshot."""

    # --- Identity ---
    version: str = field(default_factory=lambda: _env("DM_VERSION", "1.0.0"))
    build: str = field(default_factory=lambda: _env("DM_BUILD", "dev"))
    node: str = field(default_factory=lambda: _env("DM_NODE", "docmaster-node-01"))

    # --- Database (asyncpg) ---
    db_host: str = field(default_factory=lambda: _env("DM_DB_HOST", "127.0.0.1"))
    db_port: int = field(default_factory=lambda: _env_int("DM_DB_PORT", 5432))
    db_name: str = field(default_factory=lambda: _env("DM_DB_NAME", "dm_vault"))
    db_user: str = field(default_factory=lambda: _env("DM_DB_USER", "dm_app"))
    db_password: str = field(default_factory=lambda: _env("DM_DB_PASSWORD", ""))
    db_pool_min: int = field(default_factory=lambda: _env_int("DM_DB_POOL_MIN", 2))
    db_pool_max: int = field(default_factory=lambda: _env_int("DM_DB_POOL_MAX", 10))
    db_command_timeout: int = field(
        default_factory=lambda: _env_int("DM_DB_COMMAND_TIMEOUT", 30)
    )

    # --- Redis ---
    redis_host: str = field(default_factory=lambda: _env("DM_REDIS_HOST", "127.0.0.1"))
    redis_port: int = field(default_factory=lambda: _env_int("DM_REDIS_PORT", 6379))
    redis_password: str = field(
        default_factory=lambda: _env("DM_REDIS_PASSWORD", "")
    )

    # --- Ollama / LLM runtime ---
    ollama_host: str = field(
        default_factory=lambda: _env("OLLAMA_HOST", "127.0.0.1:11434")
    )
    ollama_models: str = field(
        default_factory=lambda: _env("OLLAMA_MODELS", "/opt/docmaster/models")
    )
    ollama_keep_alive: str = field(
        default_factory=lambda: _env("OLLAMA_KEEP_ALIVE", "5m")
    )
    ollama_num_parallel: int = field(
        default_factory=lambda: _env_int("OLLAMA_NUM_PARALLEL", 1)
    )
    # Space-separated model set the one-click provisioner / pull sidecar will
    # fetch. Auto-pull stays OFF by default so the air-gapped appliance never
    # reaches the internet unless the operator opts in (local weights are
    # vendored on the ISO/installer; pulling is a connected-host convenience).
    ollama_models_pull: str = field(
        default_factory=lambda: _env(
            "DM_OLLAMA_MODELS", "llama3.1:8b-q4_K_M nomic-embed-text qwen2.5-vl:7b"
        )
    )
    ollama_auto_pull: bool = field(
        default_factory=lambda: _env_bool("DM_OLLAMA_AUTO_PULL", False)
    )

    # --- Application / HTTP ---
    app_host: str = field(default_factory=lambda: _env("DM_APP_HOST", "0.0.0.0"))
    app_port: int = field(default_factory=lambda: _env_int("DM_APP_PORT", 8080))
    log_level: str = field(default_factory=lambda: _env("DM_LOG_LEVEL", "INFO"))

    # --- Filesystem layout (symlink path only — never -blue/-green, RULE 4) ---
    base_dir: str = field(default_factory=lambda: _env("DM_BASE_DIR", "/opt/docmaster"))
    log_dir: str = field(default_factory=lambda: _env("DM_LOG_DIR", "/opt/docmaster/logs"))
    data_dir: str = field(default_factory=lambda: _env("DM_DATA_DIR", "/opt/docmaster/data"))
    tmp_dir: str = field(default_factory=lambda: _env("DM_TMP_DIR", "/opt/docmaster/tmp"))
    backup_dir: str = field(
        default_factory=lambda: _env("DM_BACKUP_DIR", "/opt/docmaster/backups")
    )
    ingest_dir: str = field(
        default_factory=lambda: _env("DM_INGEST_DIR", "/opt/docmaster/ingest")
    )
    models_dir: str = field(
        default_factory=lambda: _env("DM_MODELS_DIR", "/opt/docmaster/models")
    )
    vault_dir: str = field(
        default_factory=lambda: _env("DM_VAULT_DIR", "/opt/docmaster/vault")
    )
    schemas_dir: str = field(
        default_factory=lambda: _env("DM_SCHEMAS_DIR", "/opt/docmaster/core/schemas")
    )
    www_dir: str = field(default_factory=lambda: _env("DM_WWW_DIR", "/opt/docmaster/www"))

    # --- Worker ---
    worker_count: int = field(default_factory=lambda: _env_int("DM_WORKER_COUNT", 1))
    worker_id: str = field(
        default_factory=lambda: _env("DM_WORKER_ID", "dm-ocr-worker-0")
    )

    # --- Security / crypto ---
    # Hardware-derived vault key is the production path. DM_VAULT_KEY (base64,
    # 32 bytes) is an explicit dev/compose override so the appliance can run
    # off dedicated hardware; absence falls back to a derived key.
    vault_key_b64: str = field(default_factory=lambda: _env("DM_VAULT_KEY", ""))
    jwt_private_key_path: str = field(
        default_factory=lambda: _env(
            "DM_JWT_PRIVATE_KEY_PATH", "/opt/docmaster/vault/jwt_rs256_private.pem"
        )
    )
    jwt_public_key_path: str = field(
        default_factory=lambda: _env(
            "DM_JWT_PUBLIC_KEY_PATH", "/opt/docmaster/vault/jwt_rs256_public.pem"
        )
    )
    jwt_issuer: str = field(default_factory=lambda: _env("DM_JWT_ISSUER", "docmaster"))

    # --- GPU ---
    cuda_visible_devices: str = field(
        default_factory=lambda: _env("CUDA_VISIBLE_DEVICES", "")
    )

    # ---- Derived helpers ----------------------------------------------------
    @property
    def db_dsn(self) -> str:
        """asyncpg DSN. Password is URL-safe-escaped by asyncpg via kwargs, so
        callers should prefer :meth:`db_connect_kwargs` for untrusted chars."""
        return (
            f"postgresql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def db_sync_dsn(self) -> str:
        """SQLAlchemy/psycopg2 DSN used by Alembic (synchronous)."""
        return (
            f"postgresql+psycopg2://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    def db_connect_kwargs(self) -> dict:
        return {
            "host": self.db_host,
            "port": self.db_port,
            "database": self.db_name,
            "user": self.db_user,
            "password": self.db_password,
        }

    @property
    def ollama_base_url(self) -> str:
        host = self.ollama_host
        if host.startswith("http://") or host.startswith("https://"):
            return host.rstrip("/")
        return f"http://{host}"


@lru_cache(maxsize=1)
def get_config() -> Config:
    """Return the process-wide configuration singleton."""
    return Config()
