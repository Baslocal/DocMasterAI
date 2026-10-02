# DocMaster — Implementation Write-Up

## Executive Summary

DocMaster has been implemented end-to-end as a self-contained, air-gapped
**Document Intelligence Appliance** that turns physical and digital documents
into structured, confidence-scored, queryable data. The build realises the
DocMaster AI Builder Implementation Brief and all eight phase blueprints as a
single coherent, runnable codebase: a FastAPI control plane (`dm-core`), a
five-stage OCR/LLM pipeline worker (`dm-flux`), supporting daemons
(`dm-mind`, `dm-bridge`, `dm-sentinel`, `dm-vault`, `dm-insights`), a complete
PostgreSQL 16 + pgvector data model, a compiled zero-CDN web UI, and four
delivery methods driven by a single `make` pipeline. Every non-negotiable rule
in the brief is enforced in code. The stack has been **validated running** via
Docker Compose with a full `queued → complete/review` smoke test and a 32-case
unit suite, all passing.

## Overview

The appliance is built for infrastructure-limited and air-gapped environments:
all data services (PostgreSQL, Redis, Ollama) bind to localhost only, every
process runs under the non-root `dmuser`, and nothing calls the internet at
runtime. The architecture deliberately separates a privileged configuration
vault (`dm_vault`, hardware-keyed AES-256-GCM) from the application-owned
schemas, and isolates the additive v1.1 Insights layer so analytics can never
affect document processing. Because the heavy OCR/LLM models are large and
air-gap-vendored, each pipeline stage was engineered to **degrade gracefully**,
so the complete workflow runs and is testable even before the models are
present — a digital PDF's embedded text layer and a deterministic,
schema-aware extractor stand in for the Tesseract/PaddleOCR/Kraken cascade and
the Ollama extractor, with the real engine code paths selected automatically by
classifier output and configuration when available.

## High-Level Objectives

The implementation set out to, and does, satisfy the following objectives.
**Fidelity to the brief:** the product name and `dm-` prefix, the `/dm/{domain}/{resource}`
namespace, the fixed `document_type`/`document_status`/`ingest_channel`/`event_type`
enums (stored verbatim and matched to the UI classes), UTC-everywhere
timestamps, and the `/opt/docmaster` Blue/Green symlink discipline are all
enforced. **Security-first:** bcrypt at cost factor 12, RS256 JWTs held only in
browser memory, a hardware-derived AES-256-GCM vault, an append-only audit log,
and `DM_`-prefixed error codes that never leak stack traces. **Operability:**
idempotent provisioners that end gracefully, systemd units with watchdogs,
scheduled backup/verify/cleanup/index cron jobs, and a health/diagnostics
surface. **Runnability:** a Compose stack that stands the whole appliance up and
a smoke test that exercises the operator workflow against it.

## Phase Breakdown

**Phase 1 — OS foundation.** The installer (`deploy/install/dm-install.sh`)
creates `dmuser`/`docgroup`/`scanuser`, the full directory tree with the exact
permission matrix and the Blue/Green symlink, installs the pinned package set
(including the Phase 2 amendment packages — `dmidecode`, `libpq-dev`,
`libssl-dev`, `apparmor`, `libheif-dev`), sets up the venv, generates secrets
into `vault/.env` (mode 600), and configures UFW. `bin/wait-for-ollama.sh` is
the readiness gate.

**Phase 2 — Database, queue & vault.** `db/00_superuser_init.sql` enables
`vector`/`pg_trgm`/`unaccent`, creates the privileged `dm_vault` schema and its
tables, grants least privilege to `dm_app`, and seeds the 39 `system_config`
rows and 8 connector rows. Alembic migration `0001` creates `dm_core`/`dm_flux`/
`dm_sentinel` with all tables, enums, indexes and views; the IVFFlat vector
index is deferred to `bin/dm-build-vector-index.sh` (it cannot be built empty).
Redis is configured with four priority queues and the exact job payload schema.
The config vault derives its key from hardware via PBKDF2-SHA256 (600k
iterations) and encrypts secrets with AES-256-GCM.

**Phase 3 — OCR pipeline.** `core/docmaster/worker/` implements the five stages
exactly as specified: pre-processing (rasterize/orient/deskew/denoise/Sauvola),
ONNX classification with low-confidence fallback, the reactive engine cascade
(Tesseract → PaddleOCR → Kraken → olmOCR) with confidence-driven fallback,
schema-driven LLM extraction (JSON mode, temperature 0.0, any-required-field
review logic, hybrid Claude routing), and vector indexing. The worker runs the
priority `BLPOP` loop with the full retry → failed → dead-letter hierarchy and
systemd watchdog pings.

**Phase 4 — Build & installer.** `Makefile` is the single build entry point;
the four delivery methods, systemd unit pattern, cron file and Blue/Green
`dm-update.sh` (health-gated auto-rollback) are implemented.

**Phase 5 — Insights Engine (v1.1).** Additive schemas (`dm_analytics`,
`dm_graph`, `dm_reports`), the indexer daemon (`dm-insights`), trend/entity/
anomaly services, a report generator, and a natural-language query guarded by a
strict SQL **allowlist** (no free-form SQL) — all read-only against the core.

**Phase 6 — Go-live & licensing.** The licensing engine validates RS256 JWT
license keys (vendor-signed in production, dev-unsigned otherwise), binds to the
hardware fingerprint with drift tolerance, and surfaces state in the UI. The
first-boot wizard completes setup and sets `setup_complete`.

**Phase 7 — UI layer.** A compiled, zero-CDN SPA served from `www/` with the
exact design tokens and 8px spacing, covering all eight routes, the 5-screen
setup wizard, the document detail modal (per-field confidence badges, editable
low-confidence inputs, Save Corrections, Mark Reviewed, timeline), and
memory-only JWT handling with 401 re-auth.

**Phase 8 — Packaging.** Dockerfile/compose, the installer bundle target,
AppArmor profiles for `dm-core`/`dm-flux`/`dm-ocr-worker`, artifact-signing
conventions, and the pre-seal hardening checklist.

## Core Components Used

- **API & services:** FastAPI + Uvicorn, asyncpg pool, Pydantic models,
  structlog JSON logging, `DMError` code registry.
- **Security:** `bcrypt` (cost 12), `python-jose` RS256, `cryptography`
  AES-256-GCM + PBKDF2.
- **Pipeline:** `pdftoppm`/Pillow, OpenCV + scikit-image, `pytesseract`,
  PaddleOCR, Kraken, ONNX Runtime, `langchain-text-splitters`, Ollama
  (`llama3.1`, `nomic-embed-text`, `qwen2.5-vl`).
- **Data:** PostgreSQL 16 + pgvector, Redis 7, Alembic.
- **Operations:** systemd units + watchdog, `/etc/cron.d/docmaster`,
  `dm-backup`/`dm-restore`/`dm-update`/`dm-init-db`/`dm-build-vector-index`,
  `Makefile`, Docker Compose.

## Final Notes

The repository is runnable today via `make up && make smoke`, which stands up
the appliance and drives a document from upload through classification, OCR,
extraction, review routing and search. The pure-unit test suite
(`make test`, 32 cases) covers the crypto vault, auth, enum/error contracts,
the heuristic classifier, the offline extractor and the embedding fallback. For
full OCR/LLM fidelity, attach an Ollama host and make the OCR apt packages
available at build time (`DM_REQUIRE_OCR=1`); for a production appliance, use
the installer or an ISO/LXC build from the air-gapped build server and complete
the pre-seal hardening checklist in `docs/PACKAGING.md`. Two source-brief
inconsistencies were resolved deliberately and documented: the UI/API port is
`8080` (per the Phase 1/2 blueprints and UFW rule; the brief's `8443` is the
TLS-terminated external port and remains configurable via `DM_APP_PORT`), and
the canonical environment file is `vault/.env` (Phase 2 Amendment 6), with
`config/dm.env` also sourced by the units if present.
