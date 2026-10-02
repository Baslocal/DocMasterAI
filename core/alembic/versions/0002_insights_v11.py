"""Insights Engine schemas (v1.1) — dm_analytics, dm_graph, dm_reports.

Additive upgrade (Phase 5). These schemas are READ-ONLY against dm_core and
dm_flux: there are deliberately NO foreign keys crossing back into the core
schemas, so an Insights failure can never cascade into document processing.
``document_id`` columns here are plain UUIDs, not references.

Revision ID: 0002
Revises: 0001
Create Date: 2026-01-02
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS dm_analytics AUTHORIZATION dm_app")
    op.execute("CREATE SCHEMA IF NOT EXISTS dm_graph AUTHORIZATION dm_app")
    op.execute("CREATE SCHEMA IF NOT EXISTS dm_reports AUTHORIZATION dm_app")

    op.execute(
        """
        CREATE TABLE dm_analytics.index_state (
            document_id UUID PRIMARY KEY,
            indexed_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            entity_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        """
        CREATE TABLE dm_analytics.volume_metrics (
            id          BIGSERIAL PRIMARY KEY,
            bucket      TIMESTAMPTZ NOT NULL,
            bucket_size TEXT NOT NULL,
            doc_count   INTEGER NOT NULL DEFAULT 0,
            avg_confidence NUMERIC(5,2),
            UNIQUE (bucket, bucket_size)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE dm_analytics.anomalies (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            anomaly_type   TEXT NOT NULL,
            severity       TEXT NOT NULL CHECK (severity IN ('low','medium','high','critical')),
            description    TEXT NOT NULL,
            document_id    UUID,
            detected_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            acknowledged   BOOLEAN NOT NULL DEFAULT FALSE,
            acknowledged_at TIMESTAMPTZ,
            acknowledged_by UUID
        )
        """
    )
    op.execute(
        """
        CREATE TABLE dm_analytics.insight_cache (
            key         TEXT PRIMARY KEY,
            value_json  JSONB NOT NULL,
            computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE dm_graph.entities (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            entity_value   TEXT NOT NULL,
            entity_type    TEXT NOT NULL,
            document_count INTEGER NOT NULL DEFAULT 0,
            first_seen     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_seen      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (entity_value, entity_type)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE dm_graph.entity_documents (
            entity_id   UUID NOT NULL REFERENCES dm_graph.entities(id) ON DELETE CASCADE,
            document_id UUID NOT NULL,
            linked_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (entity_id, document_id)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE dm_reports.reports (
            id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            report_type  TEXT NOT NULL,
            format       TEXT NOT NULL,
            file_path    TEXT,
            params_json  JSONB NOT NULL DEFAULT '{}',
            generated_by UUID,
            generated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute("CREATE INDEX idx_entities_doccount ON dm_graph.entities (document_count DESC)")
    op.execute("CREATE INDEX idx_anomalies_detected ON dm_analytics.anomalies (detected_at DESC)")
    op.execute("CREATE INDEX idx_reports_generated ON dm_reports.reports (generated_at DESC)")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS dm_reports CASCADE")
    op.execute("DROP SCHEMA IF EXISTS dm_graph CASCADE")
    op.execute("DROP SCHEMA IF EXISTS dm_analytics CASCADE")
