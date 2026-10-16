-- DocMaster — PostgreSQL superuser initialization (Phase 2, Track 1).
--
-- Run connected to the dm_vault database AS A SUPERUSER (postgres). Creates
-- the pgvector/pg_trgm/unaccent extensions (superuser-only), the privileged
-- dm_vault schema and its tables, grants least-privilege access to dm_app, and
-- seeds the system_config rows (62 keys) and 8 connector rows.
--
-- Role and database creation (which require the DM_DB_PASSWORD secret) are
-- performed by the calling shell (docker/postgres-init.sh or bin/dm-init-db.sh)
-- so no credential is ever committed to source (STRICT RULE 7).
--
-- Idempotent: safe to re-run. Enum creation is guarded; tables use IF NOT
-- EXISTS; seeds use ON CONFLICT DO NOTHING.

-- ---------------------------------------------------------------------------
-- Extensions (superuser required)
-- ---------------------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- ---------------------------------------------------------------------------
-- dm_vault schema — owned by the superuser, NOT dm_app (Phase 2 Track 1.3).
-- The application may read/write config, operators and connectors but cannot
-- alter the vault's structure.
-- ---------------------------------------------------------------------------
CREATE SCHEMA IF NOT EXISTS dm_vault;

-- operator_role enum (guarded — CREATE TYPE has no IF NOT EXISTS)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_type t
        JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE t.typname = 'operator_role' AND n.nspname = 'dm_vault'
    ) THEN
        CREATE TYPE dm_vault.operator_role AS ENUM
            ('admin', 'operator', 'reviewer', 'readonly');
    END IF;
END$$;

CREATE TABLE IF NOT EXISTS dm_vault.operators (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username        TEXT NOT NULL UNIQUE,
    display_name    TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    role            dm_vault.operator_role NOT NULL DEFAULT 'reviewer',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    last_login_at   TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by      UUID REFERENCES dm_vault.operators(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS dm_vault.system_config (
    key          TEXT PRIMARY KEY,
    value        TEXT NOT NULL,
    is_encrypted BOOLEAN NOT NULL DEFAULT FALSE,
    description  TEXT NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by   UUID REFERENCES dm_vault.operators(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS dm_vault.license_records (
    id                BIGSERIAL PRIMARY KEY,
    fingerprint_hash  CHAR(64) NOT NULL,
    customer_id       TEXT NOT NULL,
    seat_max          SMALLINT NOT NULL DEFAULT 1,
    feature_flags     JSONB NOT NULL DEFAULT '{}',
    issued_at         TIMESTAMPTZ NOT NULL,
    expires_at        TIMESTAMPTZ NOT NULL,
    activated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    validation_log    TEXT
);

CREATE TABLE IF NOT EXISTS dm_vault.connector_configs (
    connector_name   TEXT PRIMARY KEY,
    is_enabled       BOOLEAN NOT NULL DEFAULT FALSE,
    config_json      TEXT NOT NULL DEFAULT '{}',
    last_sync_at     TIMESTAMPTZ,
    last_sync_status TEXT,
    last_error       TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------------
-- Grants (least privilege). The application reads/writes config, operators and
-- connectors; it has only the DML it needs. In a hardened production split the
-- license engine runs as a dedicated dm_license role — here dm-core also plays
-- the vault role so it is granted DML on license_records too (documented).
-- ---------------------------------------------------------------------------
GRANT USAGE ON SCHEMA dm_vault TO dm_app;
GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON dm_vault.operators TO dm_app;
GRANT SELECT, INSERT, UPDATE ON dm_vault.system_config TO dm_app;
GRANT SELECT, INSERT, UPDATE ON dm_vault.license_records TO dm_app;
GRANT SELECT, INSERT, UPDATE ON dm_vault.connector_configs TO dm_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA dm_vault TO dm_app;

-- ---------------------------------------------------------------------------
-- Seed: system_config (Phase 2 Track 4 base rows; plus Phase 3 pipeline keys,
-- operational keys, and the v1.1 provider / markdown keys). Encrypted rows seed
-- with an empty value. Keep this list and migration 0003 in lockstep.
-- ---------------------------------------------------------------------------
INSERT INTO dm_vault.system_config (key, value, is_encrypted, description) VALUES
    ('appliance_name',        'docmaster-node-01',  FALSE, 'Visible in logs and network discovery'),
    ('timezone_display',      'UTC',                FALSE, 'Display timezone for the UI'),
    ('display_language',      'en_US',              FALSE, 'UI language'),
    ('default_queue_priority','normal',             FALSE, 'Priority for manually uploaded documents'),
    ('auto_retry_failed',     'true',               FALSE, 'Automatically re-queue failed extractions'),
    ('max_retry_attempts',    '3',                  FALSE, 'Maximum retry attempts before marking failed'),
    ('confidence_threshold',  '85',                 FALSE, 'Documents below this percentage require review'),
    ('docs_per_page',         '25',                 FALSE, 'Documents shown per page in the UI table'),
    ('date_format',           'YYYY-MM-DD',         FALSE, 'Display date format in the UI'),
    ('enable_notifications',  'true',               FALSE, 'Real-time UI notifications enabled'),
    ('show_confidence_scores','true',               FALSE, 'Show confidence bar in document table'),
    ('dark_mode',             'false',              FALSE, 'Experimental dark mode'),
    ('admin_email',           '',                   FALSE, 'Email address for system alerts'),
    ('notify_on_failed_jobs', 'true',               FALSE, 'Email alert on job failure'),
    ('notify_daily_summary',  'true',               FALSE, 'Send daily processing summary email'),
    ('notify_low_disk',       'true',               FALSE, 'Alert when disk usage exceeds 80%'),
    ('notify_license_expiry', 'true',               FALSE, 'Alert when license expires within 30 days'),
    ('max_upload_size_mb',    '50',                 FALSE, 'Maximum file size for API uploads'),
    ('ocr_primary_engine',    'tesseract',          FALSE, 'Primary OCR engine selection'),
    ('ocr_fallback_engine',   'paddle',             FALSE, 'Fallback engine when primary confidence is low'),
    ('ocr_fallback_threshold','75',                 FALSE, 'Confidence below which fallback engine is used'),
    ('llm_primary_model',     'llama3.1:8b-q4_K_M', FALSE, 'Primary local LLM model'),
    ('llm_use_external_api',  'false',              FALSE, 'Allow use of Claude API for high-priority jobs'),
    ('claude_api_key',        '',                   TRUE,  'Encrypted Claude API key'),
    ('google_drive_enabled',  'false',              FALSE, 'Google Drive connector enabled'),
    ('google_drive_token',    '',                   TRUE,  'Encrypted OAuth2 token'),
    ('onedrive_enabled',      'false',              FALSE, 'OneDrive connector enabled'),
    ('onedrive_token',        '',                   TRUE,  'Encrypted OAuth2 token'),
    ('smtp_enabled',          'false',              FALSE, 'Outbound SMTP for email notifications'),
    ('smtp_host',             '',                   FALSE, 'SMTP server hostname'),
    ('smtp_port',             '587',                FALSE, 'SMTP server port'),
    ('smtp_username',         '',                   FALSE, 'SMTP username'),
    ('smtp_password',         '',                   TRUE,  'Encrypted SMTP password'),
    ('webhook_enabled',       'false',              FALSE, 'Outbound webhook enabled'),
    ('webhook_url',           '',                   FALSE, 'Outbound webhook URL'),
    ('webhook_token',         '',                   TRUE,  'Encrypted webhook auth token'),
    ('fax_enabled',           'false',              FALSE, 'Fax receiver enabled'),
    ('fax_modem_device',      '/dev/ttyUSB0',       FALSE, 'USB modem device path'),
    ('backup_retention_days', '7',                  FALSE, 'Days to retain daily backups'),
    ('setup_complete',        'false',              FALSE, 'Set to true after first-boot wizard completes'),
    -- Phase 3 pipeline keys
    ('llm_context_window',    '8192',               FALSE, 'Token context window for extraction'),
    ('llm_temperature',       '0.0',                FALSE, 'LLM temperature (keep at 0 — deterministic)'),
    ('max_page_count',        '50',                 FALSE, 'Maximum pages to process per document'),
    ('rasterization_dpi',     '300',                FALSE, 'PDF rasterization DPI'),
    ('deskew_max_angle',      '10',                 FALSE, 'Max deskew angle in degrees'),
    ('denoise_strength',      '10',                 FALSE, 'OpenCV denoising filter strength'),
    ('chunk_size_tokens',     '512',                FALSE, 'Embedding chunk size'),
    ('chunk_overlap_tokens',  '64',                 FALSE, 'Embedding chunk overlap'),
    ('review_threshold',      '75',                 FALSE, 'Field confidence below which review is triggered'),
    ('olmocr_fallback_enabled','true',              FALSE, 'Enable Qwen2.5-VL as last-resort engine'),
    -- Operational keys
    ('session_timeout_minutes','60',                FALSE, 'JWT access token lifetime in minutes'),
    -- v1.1 provider layer + document intelligence (added by migration 0003 on upgrades)
    ('llm_provider',            'ollama',                 FALSE, 'Active chat provider: ollama | claude_oauth | claude_api'),
    ('llm_embedding_model',     'nomic-embed-text',       FALSE, 'Local embedding model (MUST be 768-dim to match the vector column)'),
    ('llm_vision_model',        'qwen2.5-vl:7b',          FALSE, 'Local vision model for the olmOCR last-resort engine'),
    ('claude_allow_egress',     'false',                  FALSE, 'Master air-gap gate: cloud providers only call out when TRUE'),
    ('claude_oauth_token',      '',                       TRUE,  'Claude CLI OAuth bearer token (claude setup-token); encrypted'),
    ('claude_oauth_beta_header','oauth-2025-04-20',       FALSE, 'anthropic-beta header value required for OAuth bearer auth'),
    ('claude_oauth_base_url',   'https://api.anthropic.com', FALSE, 'Anthropic API base URL for cloud providers'),
    ('claude_cloud_model',      'claude-opus-5-5',        FALSE, 'Model id used by the claude_oauth / claude_api providers'),
    ('claude_max_tokens',       '4096',                   FALSE, 'max_tokens for cloud provider responses'),
    ('markdown_auto_generate',  'true',                   FALSE, 'Render a Markdown body for every document at ingest'),
    ('markdown_llm_cleanup',    'false',                  FALSE, 'Run an optional LLM clean-up pass over rendered Markdown')
ON CONFLICT (key) DO NOTHING;

-- ---------------------------------------------------------------------------
-- Seed: connector_configs (8 rows, all disabled)
-- ---------------------------------------------------------------------------
INSERT INTO dm_vault.connector_configs (connector_name) VALUES
    ('google_drive'), ('onedrive'), ('dropbox'), ('sftp'),
    ('email_ingest'), ('fax'), ('claude_api'), ('webhook_outbound')
ON CONFLICT (connector_name) DO NOTHING;
