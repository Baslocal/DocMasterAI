"""dm-insights.service (v1.1) — the Insights Indexer.

Polls dm_core for documents not yet in dm_analytics.index_state, derives
entities from their extracted fields, updates the entity graph, raises simple
anomalies (e.g. low-confidence completions), and marks each document indexed.
Read-only against dm_core/dm_flux; all writes stay in the insights schemas.
"""

from __future__ import annotations

from ..config import get_config
from ..logging_setup import get_logger
from .. import db
from .runner import run

_log = get_logger("docmaster.dm-insights")

# Fields whose values are treated as graph entities, with a type label.
_ENTITY_FIELDS = {
    "owner_name": "person",
    "grantor_name": "person",
    "full_name": "person",
    "vendor_name": "organization",
    "bill_to": "organization",
    "property_address": "address",
    "address": "address",
    "plot_number": "parcel",
    "invoice_number": "invoice_ref",
}

_BATCH = 25


async def _index_document(conn, document_id: str) -> int:
    rows = await conn.fetch(
        "SELECT field_name, field_value FROM dm_core.extractions WHERE document_id = $1",
        document_id,
    )
    entity_count = 0
    for r in rows:
        etype = _ENTITY_FIELDS.get(r["field_name"])
        value = (r["field_value"] or "").strip()
        if not etype or not value or len(value) < 2:
            continue
        ent = await conn.fetchrow(
            """
            INSERT INTO dm_graph.entities (entity_value, entity_type, document_count)
            VALUES ($1, $2, 1)
            ON CONFLICT (entity_value, entity_type)
            DO UPDATE SET last_seen = NOW()
            RETURNING id
            """,
            value[:200],
            etype,
        )
        linked = await conn.fetchval(
            """
            INSERT INTO dm_graph.entity_documents (entity_id, document_id)
            VALUES ($1, $2)
            ON CONFLICT DO NOTHING
            RETURNING entity_id
            """,
            ent["id"],
            document_id,
        )
        if linked is not None:
            await conn.execute(
                """
                UPDATE dm_graph.entities
                SET document_count = (
                    SELECT COUNT(*) FROM dm_graph.entity_documents WHERE entity_id = $1
                )
                WHERE id = $1
                """,
                ent["id"],
            )
            entity_count += 1
    return entity_count


async def _raise_anomalies(conn, document_id: str) -> None:
    doc = await conn.fetchrow(
        "SELECT confidence_score, status, doc_type FROM dm_core.documents WHERE id = $1",
        document_id,
    )
    if doc is None:
        return
    conf = doc["confidence_score"]
    if conf is not None and float(conf) < 60 and doc["status"] == "complete":
        await conn.execute(
            """
            INSERT INTO dm_analytics.anomalies (anomaly_type, severity, description, document_id)
            VALUES ('low_confidence_complete', 'medium', $1, $2)
            """,
            f"Document completed with low confidence ({conf}%)",
            document_id,
        )


async def _tick() -> None:
    async with db.get_pool().acquire() as conn:
        pending = await conn.fetch(
            """
            SELECT d.id
            FROM dm_core.documents d
            LEFT JOIN dm_analytics.index_state s ON s.document_id = d.id
            WHERE s.document_id IS NULL
              AND d.status IN ('complete', 'review')
            ORDER BY d.processed_at NULLS LAST
            LIMIT $1
            """,
            _BATCH,
        )
        for row in pending:
            document_id = str(row["id"])
            async with conn.transaction():
                count = await _index_document(conn, document_id)
                await _raise_anomalies(conn, document_id)
                await conn.execute(
                    """
                    INSERT INTO dm_analytics.index_state (document_id, entity_count)
                    VALUES ($1, $2)
                    ON CONFLICT (document_id) DO UPDATE
                        SET indexed_at = NOW(), entity_count = EXCLUDED.entity_count
                    """,
                    document_id,
                    count,
                )
        if pending:
            _log.info("insights_indexed", documents=len(pending))


def main() -> None:
    run("dm-insights", _tick, interval=30.0)


if __name__ == "__main__":
    main()
