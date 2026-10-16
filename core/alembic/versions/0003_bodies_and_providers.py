"""v1.1 document intelligence — Markdown body store + provider/markdown config.

Additive, transaction-safe migration (no ``ALTER TYPE ... ADD VALUE`` — Markdown
is an output rendering, not a document_type, and body/markdown activity is
recorded in ``dm_flux.audit_log`` rather than a new ``event_type`` value, so
this migration runs entirely inside Alembic's wrapping transaction).

It does two things:

1. Creates ``dm_core.document_bodies`` — the first faithful full-text store.
   Until now the complete OCR text was only ever chunked/truncated into
   ``dm_core.embeddings.chunk_text``; this table holds the rendered Markdown
   body (and any human-edited override) that the PDF→Markdown, in-browser
   editor and Word/PDF export features read and rewrite.

2. Back-fills the new ``system_config`` keys for EXISTING installs via
   ``INSERT ... ON CONFLICT DO NOTHING`` (fresh installs get them from
   ``db/00_superuser_init.sql``). ``dm_app`` holds INSERT on
   ``dm_vault.system_config`` even though that schema is superuser-owned.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-16
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- Faithful full-text / Markdown body store -------------------------
    op.execute(
        """
        CREATE TABLE dm_core.document_bodies (
            document_id     UUID PRIMARY KEY
                                 REFERENCES dm_core.documents(id) ON DELETE CASCADE,
            markdown        TEXT,
            edited_markdown TEXT,
            plain_text      TEXT,
            source_engine   TEXT,
            char_count      INTEGER NOT NULL DEFAULT 0,
            is_edited       BOOLEAN NOT NULL DEFAULT FALSE,
            edited_by       UUID,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_document_bodies_updated_at "
        "ON dm_core.document_bodies (updated_at DESC)"
    )

    # --- Back-fill provider / markdown config for existing installs -------
    # is_encrypted=TRUE only for the OAuth bearer token (a secret). All others
    # are operational flags. ON CONFLICT keeps re-runs idempotent and never
    # clobbers an operator's existing value.
    op.execute(
        """
        INSERT INTO dm_vault.system_config (key, value, is_encrypted, description) VALUES
            ('llm_provider',            'ollama',                    FALSE, 'Active chat provider: ollama | claude_oauth | claude_api'),
            ('llm_embedding_model',     'nomic-embed-text',          FALSE, 'Local embedding model (MUST be 768-dim to match the vector column)'),
            ('llm_vision_model',        'qwen2.5-vl:7b',             FALSE, 'Local vision model for the olmOCR last-resort engine'),
            ('claude_allow_egress',     'false',                     FALSE, 'Master air-gap gate: cloud providers only call out when TRUE'),
            ('claude_oauth_token',      '',                          TRUE,  'Claude CLI OAuth bearer token (claude setup-token); encrypted'),
            ('claude_oauth_beta_header','oauth-2025-04-20',          FALSE, 'anthropic-beta header value required for OAuth bearer auth'),
            ('claude_oauth_base_url',   'https://api.anthropic.com', FALSE, 'Anthropic API base URL for cloud providers'),
            ('claude_cloud_model',      'claude-opus-5-5',           FALSE, 'Model id used by the claude_oauth / claude_api providers'),
            ('claude_max_tokens',       '4096',                      FALSE, 'max_tokens for cloud provider responses'),
            ('markdown_auto_generate',  'true',                      FALSE, 'Render a Markdown body for every document at ingest'),
            ('markdown_llm_cleanup',    'false',                     FALSE, 'Run an optional LLM clean-up pass over rendered Markdown')
        ON CONFLICT (key) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS dm_core.document_bodies")
    # The seeded config keys are intentionally left in place: dm_app holds no
    # DELETE privilege on dm_vault.system_config, and leaving additive flags
    # behind is harmless (the app simply stops reading them).
