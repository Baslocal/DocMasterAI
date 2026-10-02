"""Initial DocMaster schema (v1.0) — dm_core, dm_flux, dm_sentinel.

Captures the entire Phase 2 schema for the application-owned schemas. The
privileged dm_vault schema is created by db/00_superuser_init.sql. The IVFFlat
vector index is deliberately NOT created here — it cannot be built on an empty
table (pitfall 8); the sentinel maintenance job builds it once >= 3,900
embeddings exist (see bin/dm-build-vector-index.sh).

Revision ID: 0001
Revises:
Create Date: 2026-01-01
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS dm_core AUTHORIZATION dm_app")
    op.execute("CREATE SCHEMA IF NOT EXISTS dm_flux AUTHORIZATION dm_app")
    op.execute("CREATE SCHEMA IF NOT EXISTS dm_sentinel AUTHORIZATION dm_app")

    # --- Enums -------------------------------------------------------------
    op.execute(
        "CREATE TYPE dm_core.document_type AS ENUM "
        "('deed','invoice','form','handwritten','table','mixed','unknown')"
    )
    op.execute(
        "CREATE TYPE dm_core.document_status AS ENUM "
        "('queued','processing','complete','review','failed')"
    )
    op.execute(
        "CREATE TYPE dm_core.ingest_channel AS ENUM "
        "('filesystem','smb','api','email','fax','google_drive','onedrive',"
        "'dropbox','sftp','webhook')"
    )
    op.execute(
        "CREATE TYPE dm_core.event_type AS ENUM "
        "('ingested','queued','processing_started','ocr_complete',"
        "'extraction_complete','flagged_for_review','correction_saved',"
        "'marked_complete','failed','retried','exported')"
    )
    op.execute("CREATE TYPE dm_flux.job_priority AS ENUM ('high','normal','low')")
    op.execute(
        "CREATE TYPE dm_flux.job_status AS ENUM "
        "('queued','processing','complete','failed','cancelled')"
    )

    # --- dm_core.documents -------------------------------------------------
    op.execute(
        """
        CREATE TABLE dm_core.documents (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            filename        TEXT NOT NULL,
            original_name   TEXT NOT NULL,
            hash_sha256     CHAR(64) NOT NULL UNIQUE,
            file_path       TEXT NOT NULL,
            file_size_bytes BIGINT NOT NULL,
            mime_type       TEXT NOT NULL,
            page_count      INTEGER NOT NULL DEFAULT 1,
            doc_type        dm_core.document_type NOT NULL DEFAULT 'unknown',
            status          dm_core.document_status NOT NULL DEFAULT 'queued',
            confidence_score NUMERIC(5,2),
            source_channel  dm_core.ingest_channel NOT NULL DEFAULT 'api',
            operator_id     UUID REFERENCES dm_vault.operators(id) ON DELETE SET NULL,
            ingested_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            queued_at       TIMESTAMPTZ,
            processing_started_at TIMESTAMPTZ,
            processed_at    TIMESTAMPTZ,
            reviewed_at     TIMESTAMPTZ,
            reviewed_by     UUID REFERENCES dm_vault.operators(id) ON DELETE SET NULL,
            retry_count     SMALLINT NOT NULL DEFAULT 0,
            error_message   TEXT,
            metadata_json   JSONB NOT NULL DEFAULT '{}'
        )
        """
    )

    # --- dm_core.extractions ----------------------------------------------
    op.execute(
        """
        CREATE TABLE dm_core.extractions (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id     UUID NOT NULL REFERENCES dm_core.documents(id) ON DELETE CASCADE,
            field_name      TEXT NOT NULL,
            field_value     TEXT,
            field_order     SMALLINT NOT NULL DEFAULT 0,
            confidence      NUMERIC(5,2) NOT NULL,
            is_corrected    BOOLEAN NOT NULL DEFAULT FALSE,
            original_value  TEXT,
            corrected_by    UUID REFERENCES dm_vault.operators(id) ON DELETE SET NULL,
            corrected_at    TIMESTAMPTZ,
            ocr_engine      TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    # --- dm_core.document_events ------------------------------------------
    op.execute(
        """
        CREATE TABLE dm_core.document_events (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id   UUID NOT NULL REFERENCES dm_core.documents(id) ON DELETE CASCADE,
            event_type    dm_core.event_type NOT NULL,
            event_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            duration_ms   INTEGER,
            detail        TEXT,
            operator_id   UUID REFERENCES dm_vault.operators(id) ON DELETE SET NULL,
            metadata_json JSONB NOT NULL DEFAULT '{}'
        )
        """
    )

    # --- dm_core.embeddings (pgvector) ------------------------------------
    op.execute(
        """
        CREATE TABLE dm_core.embeddings (
            id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id  UUID NOT NULL REFERENCES dm_core.documents(id) ON DELETE CASCADE,
            chunk_index  SMALLINT NOT NULL,
            chunk_text   TEXT NOT NULL,
            embedding    vector(768) NOT NULL,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (document_id, chunk_index)
        )
        """
    )

    # --- dm_flux.jobs ------------------------------------------------------
    op.execute(
        """
        CREATE TABLE dm_flux.jobs (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id     UUID REFERENCES dm_core.documents(id) ON DELETE SET NULL,
            document_hash   CHAR(64) NOT NULL,
            priority        dm_flux.job_priority NOT NULL DEFAULT 'normal',
            status          dm_flux.job_status NOT NULL DEFAULT 'queued',
            source_channel  dm_core.ingest_channel NOT NULL,
            instruction     TEXT,
            worker_id       TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            started_at      TIMESTAMPTZ,
            completed_at    TIMESTAMPTZ,
            retry_count     SMALLINT NOT NULL DEFAULT 0,
            max_retries     SMALLINT NOT NULL DEFAULT 3,
            error_message   TEXT,
            error_detail    TEXT,
            payload_json    JSONB NOT NULL DEFAULT '{}'
        )
        """
    )

    # --- dm_flux.audit_log (append-only, BIGSERIAL) -----------------------
    op.execute(
        """
        CREATE TABLE dm_flux.audit_log (
            id            BIGSERIAL PRIMARY KEY,
            action        TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id   TEXT,
            operator_id   UUID REFERENCES dm_vault.operators(id) ON DELETE SET NULL,
            ip_address    INET,
            user_agent    TEXT,
            detail_json   JSONB NOT NULL DEFAULT '{}',
            logged_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    # --- dm_sentinel.health_snapshots -------------------------------------
    op.execute(
        """
        CREATE TABLE dm_sentinel.health_snapshots (
            id             BIGSERIAL PRIMARY KEY,
            captured_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            overall_status TEXT NOT NULL CHECK (overall_status IN ('ok','degraded','critical')),
            components_json JSONB NOT NULL,
            triggered_by   TEXT NOT NULL DEFAULT 'cron'
        )
        """
    )

    # --- Indexes (all except the IVFFlat vector index) --------------------
    op.execute("CREATE INDEX idx_documents_status ON dm_core.documents (status)")
    # 'today' count filters processed_at by a DATE_TRUNC range; a plain btree
    # serves it. DATE(processed_at) on a TIMESTAMPTZ is not IMMUTABLE (depends
    # on the session time zone) so it cannot be an index expression.
    op.execute(
        "CREATE INDEX idx_documents_processed_at ON dm_core.documents (processed_at)"
    )
    op.execute(
        "CREATE INDEX idx_documents_ingested_at ON dm_core.documents (ingested_at DESC)"
    )
    op.execute("CREATE INDEX idx_documents_doc_type ON dm_core.documents (doc_type)")
    op.execute(
        "CREATE INDEX idx_extractions_document_id ON dm_core.extractions (document_id, field_order)"
    )
    op.execute(
        "CREATE INDEX idx_events_document_id ON dm_core.document_events (document_id, event_at)"
    )
    op.execute(
        "CREATE INDEX idx_jobs_status_started ON dm_flux.jobs (status, started_at) "
        "WHERE status = 'processing'"
    )
    op.execute("CREATE INDEX idx_jobs_document_hash ON dm_flux.jobs (document_hash)")
    op.execute("CREATE INDEX idx_audit_logged_at ON dm_flux.audit_log (logged_at DESC)")
    op.execute(
        "CREATE INDEX idx_health_captured_at ON dm_sentinel.health_snapshots (captured_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_documents_filename_trgm ON dm_core.documents "
        "USING gin (original_name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX idx_extractions_value_trgm ON dm_core.extractions "
        "USING gin (field_value gin_trgm_ops)"
    )

    # --- Views -------------------------------------------------------------
    op.execute(
        """
        CREATE VIEW dm_core.document_status_counts AS
        SELECT status, COUNT(*) AS doc_count
        FROM dm_core.documents GROUP BY status
        """
    )
    op.execute(
        """
        CREATE VIEW dm_core.daily_summary AS
        SELECT
            COUNT(*) FILTER (
                WHERE processed_at >= DATE_TRUNC('day', NOW() AT TIME ZONE 'UTC')
            ) AS processed_today,
            ROUND(AVG(confidence_score) FILTER (WHERE confidence_score IS NOT NULL), 1)
                AS avg_confidence
        FROM dm_core.documents
        """
    )
    op.execute(
        """
        CREATE VIEW dm_core.recent_failures AS
        SELECT id, original_name, doc_type, error_message, processed_at
        FROM dm_core.documents
        WHERE status = 'failed'
        ORDER BY processed_at DESC
        LIMIT 20
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS dm_core.recent_failures")
    op.execute("DROP VIEW IF EXISTS dm_core.daily_summary")
    op.execute("DROP VIEW IF EXISTS dm_core.document_status_counts")
    op.execute("DROP SCHEMA IF EXISTS dm_sentinel CASCADE")
    op.execute("DROP SCHEMA IF EXISTS dm_flux CASCADE")
    op.execute("DROP SCHEMA IF EXISTS dm_core CASCADE")
