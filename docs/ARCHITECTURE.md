# DocMaster — Architecture

## Service topology

All services run as the non-root system user `dmuser:docgroup`, isolated under
`/opt/docmaster` (a symlink to the active `-blue`/`-green` side), and
communicate only over localhost sockets and the internal Redis queue.

```
            ┌──────────────┐     HTTP 8080 (LAN)      ┌────────────────────┐
browser ───▶│   dm-core    │◀────────────────────────│  static UI (www/)  │
            │  FastAPI API │                          └────────────────────┘
            └──────┬───────┘
     asyncpg pool  │   redis (BLPOP / LLEN)      ┌─────────────┐
            ┌──────▼───────┐    dm:queue:*        │   dm-flux   │  OCR worker
            │ PostgreSQL16 │◀────────────────────▶│  pipeline   │──▶ Ollama (dm-mind)
            │  + pgvector  │                      └─────────────┘     127.0.0.1:11434
            └──────────────┘
  dm-sentinel (health)   dm-bridge (drop watcher + connectors)   dm-vault (license/keys)
  dm-insights (v1.1 analytics indexer)
```

## Data model (PostgreSQL)

Four schemas, created with least privilege:

- **`dm_core`** (owned by `dm_app`): `documents`, `extractions`,
  `document_events`, `embeddings` (+ enums `document_type`, `document_status`,
  `ingest_channel`, `event_type`; views `document_status_counts`,
  `daily_summary`, `recent_failures`).
- **`dm_flux`** (owned by `dm_app`): `jobs`, `audit_log` (append-only
  BIGSERIAL); enums `job_priority`, `job_status`.
- **`dm_sentinel`** (owned by `dm_app`): `health_snapshots`.
- **`dm_vault`** (owned by the superuser, NOT `dm_app`): `operators`,
  `system_config`, `license_records`, `connector_configs`. The app has only the
  DML it needs — it cannot alter the vault's structure.

Additive v1.1 schemas (migration `0002`): `dm_analytics`, `dm_graph`,
`dm_reports` — read-only against the core schemas, no FK crossing back, so an
Insights failure can never affect document processing.

The IVFFlat vector index is **not** created at init (it cannot be built on an
empty table). `bin/dm-build-vector-index.sh`, run by the maintenance cron,
builds it once ≥ 3,900 embeddings exist and recomputes `lists ≈ sqrt(n)`.

## Pipeline stages (dm-flux)

1. **Pre-process** — `pdftoppm`/Pillow → per-page PNG at 300 DPI; OSD
   orientation; Hough deskew (±10°); `fastNlMeansDenoising`; Sauvola
   binarization (skipped when the classifier sets `use_color_ocr`). Digital
   PDFs also yield their embedded text layer.
2. **Classify** — MobileNetV3-Small ONNX (`<100 ms` CPU) → `doc_type`,
   `is_handwritten`, `has_table`, `recommended_engine`. Confidence `< 0.60`
   → `unknown`/generic schema. Heuristic fallback when the model is absent.
3. **OCR** — reactive cascade: Tesseract 5 (primary printed) → PaddleOCR;
   low-confidence → Kraken; handwritten → Kraken → olmOCR (Qwen2.5-VL via
   Ollama); tables → PaddleOCR PP-Structure. Per-word confidence drives the
   fallback at `ocr_fallback_threshold`. Pages merged with `=== PAGE n OF m ===`.
4. **Extract** — schema-driven prompt to Ollama (`format:"json"`,
   `temperature:0.0`, `num_ctx:8192`); output validated against the schema;
   hybrid Claude-API routing for high-priority jobs when enabled and online;
   deterministic offline extractor otherwise. **Review** if any required field
   is below `review_threshold`.
5. **Vector index** — `RecursiveCharacterTextSplitter` (512/64 tokens) →
   `nomic-embed-text` 768-dim vectors → `dm_core.embeddings` (ON CONFLICT
   UPDATE). Deterministic hash embedding keeps the table populated offline.

Atomic DB write per job (document update + extractions insert + events). Failure
hierarchy: retry (`dm:queue:failed`) until `max_retries`, then `failed` +
dead-letter. Corrupt/unreadable input fails immediately without retry. The
worker pings the systemd watchdog every 20 s (`WatchdogSec=30`).

## Request/response contract

Every response carries `X-DM-Build`, `X-DM-Node`, `X-DM-Version`. Errors return
`{"error_code":"DM_####","message":...}` only — never a stack trace. All routes
require a Bearer JWT except `GET /dm/sentinel/health` and
`POST /dm/vault/auth/login` (and the first-boot `POST /dm/vault/setup` while
setup is incomplete).
