# DocMaster — Document Intelligence Appliance

**DocMaster** is a closed-source, air-gapped, self-hosted document intelligence
appliance. It converts physical and digital documents into structured,
queryable data using a cascaded OCR engine stack and a local LLM extraction
layer, and is designed for deployment in developing nations and
infrastructure-limited environments where cloud connectivity cannot be assumed.

This repository is a complete, runnable implementation of the DocMaster v1.0
core (Phases 1–4, 6–8) plus the v1.1 Insights Engine (Phase 5), built strictly
to the DocMaster AI Builder Implementation Brief and the eight phase blueprints
in [`DocMaster/`](DocMaster/). It honours every non-negotiable rule in the
brief: the product name and `dm-` prefix, the `/dm/` API namespace, the fixed
enums, UTC-everywhere timestamps, bcrypt(12) + RS256 auth, AES-256-GCM
hardware-keyed config vault, localhost-only data services, and the Blue/Green
`/opt/docmaster` symlink discipline.

> **Air-gap note.** The production appliance vendors every dependency — Python
> wheels, OCR models, Ollama weights, the ONNX classifier — and makes **zero
> internet calls at runtime**. The pipeline is written against the real
> Tesseract 5 → PaddleOCR → Kraken → olmOCR cascade and Ollama (llama3.1 /
> nomic-embed-text / qwen2.5-vl), each selected by classifier output and
> config. Where those heavy engines are not present (for example the Docker
> dev/pilot stack, or early bring-up), every stage **degrades gracefully** — a
> digital PDF's embedded text layer and a deterministic schema-aware extractor
> keep the full `queued → complete/review` pipeline working end-to-end.

---

## Quickstart (Method D — Docker Compose)

The fastest way to see the whole appliance running — PostgreSQL 16 + pgvector,
Redis 7, the `dm-core` API with the compiled UI, and the `dm-flux` OCR worker:

```bash
# Optional: generate random dev secrets (otherwise safe *_CHANGE_ME defaults are used)
make secrets

# Build and start the stack
make up            # == docker compose up -d --build

# Open the UI / first-boot wizard
open http://localhost:8080
```

On first load the **5-screen setup wizard** runs (License → Hardware
Fingerprint → Admin Account → Settings → Finish). After that you can log in,
upload a document, and watch it flow through the pipeline on the Queue and
Documents pages.

Validate end-to-end from the command line:

```bash
make smoke         # setup → login → upload → pipeline → extraction → search
make test          # pytest unit suite
make logs          # tail all services
make down          # stop;  make clean  removes volumes
```

> The Compose defaults (`*_CHANGE_ME`, a dev `DM_VAULT_KEY`) are **dev-only**.
> Real deployments use the installer (which generates random 32-char secrets)
> or exported environment variables. See the pre-seal checklist in
> [`docs/PACKAGING.md`](docs/PACKAGING.md).

### One-click & local models (any platform)

```bash
make bootstrap        # generate secrets, start the stack, wait for health (Linux/macOS)
make up-llm           # start WITH the local Ollama runtime (Compose "llm" profile)
make models           # idempotently pull the local model set into the stack
```

On Windows: `powershell -File deploy/install/bootstrap.ps1` (set
`$env:DM_WITH_LLM = "1"` to include the local LLM). Model pulls are an explicit
opt-in — the base stack runs fully (with graceful degradation) without them.

### Markdown, editing & AI providers (v1.1)

- **Drag any PDF/image/TXT onto the app** to convert it to clean **Markdown**
  instantly (`POST /dm/flux/convert`), then **edit** it in the browser and
  **export to Word (`.docx`) / PDF / Markdown** — all generated dependency-free.
- Every ingested document gains an editable Markdown body with a live preview
  and a local-model **AI-assist** action (summarize, reformat, fix grammar).
- **Pluggable AI providers:** local **Ollama** is the default; a **Claude CLI
  OAuth bearer-token** provider (`claude setup-token`) and an API-key provider
  are opt-in. Cloud providers stay inert until you set `llm_provider` **and**
  flip `claude_allow_egress=true` in Settings. **Embeddings always stay local.**

---

## Architecture

Seven systemd services run as the non-root `dmuser`, communicating only over
localhost sockets and the internal Redis queue:

| Service | Role | Port |
|---------|------|------|
| `dm-core` | FastAPI REST + WebSocket API, serves the static UI | 8080 |
| `dm-flux` | Ingest queue daemon + OCR worker pool (the pipeline) | — |
| `dm-mind` | Ollama LLM runtime wrapper | 11434 |
| `dm-bridge` | Connector daemon + filesystem/SMB/fax/email drop watcher | — |
| `dm-sentinel` | Health monitor + watchdog + snapshots | — |
| `dm-vault` | License engine + hardware-keyed config vault | — |
| `dm-insights` | Insights analytics indexer (v1.1) | 8444 |

The **five-stage pipeline** (`dm-flux`): pre-process (rasterize → orient →
deskew → denoise → Sauvola binarize) → classify (MobileNetV3 ONNX, heuristic
fallback) → OCR (confidence-scored engine cascade) → LLM extraction
(schema-driven, JSON mode, temperature 0.0) → vector indexing (512-token chunks
→ 768-dim embeddings). A document is routed to **review** if *any required
field* is below the review threshold — not just the mean.

Data model: four PostgreSQL schemas (`dm_core`, `dm_flux`, `dm_sentinel`,
`dm_vault`) with the exact Phase 2 tables, enums, indexes and views, plus the
additive v1.1 schemas (`dm_analytics`, `dm_graph`, `dm_reports`). See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Repository layout

```
core/                     Python application (dm-core, dm-flux, daemons, tools)
  docmaster/              Package: config, db, crypto, security, routers, services, worker, …
  alembic/                Schema migrations (0001 core v1.0, 0002 insights v1.1)
  schemas/                Document-type extraction schemas (deed, invoice, form, …)
  tests/                  pytest unit suite
db/00_superuser_init.sql  Extensions + privileged dm_vault schema + 39 config seeds
bin/                      Service launchers + operational scripts (backup, update, init, …)
deploy/                   systemd units, cron, redis.conf, apparmor profiles, installer
docker/                   Dockerfile + entrypoints + postgres/redis init
www/                      Compiled static UI (SPA; zero CDN)
docker-compose.yml        Method D stack
Makefile                  Single-command build & ops pipeline
DocMaster/                The authoritative brief + 8 phase blueprints (source of truth)
docs/                     Architecture, API reference, packaging, implementation write-up
```

---

## Delivery methods

| Method | Artifact | Use case |
|--------|----------|----------|
| **A — ISO** | Bootable Packer image (~8–12 GB, models embedded) | Air-gapped USB-boot |
| **B — LXC** | `.tar.zst` container template | Proxmox / NGO/gov hypervisors |
| **C — Installer** | `deploy/install/dm-install.sh` + offline bundle | Existing Debian 12 / Ubuntu 24.04 |
| **D — Docker** | `docker-compose.yml` | Development & pilots |

All methods produce identical application code, schema and service structure.
`make build METHOD=docker|installer|iso|lxc|all` drives the pipeline;
ISO/LXC run on the dedicated air-gapped build server (see
[`docs/PACKAGING.md`](docs/PACKAGING.md)).

---

## Security model

- **No root processes** — every service runs as `dmuser` (no shell, no sudo).
- **Localhost-only data services** — PostgreSQL, Redis and Ollama never bind to
  the network; UFW denies all inbound except SSH and the UI port.
- **Auth** — bcrypt cost factor 12; RS256 JWTs held in browser memory only
  (never `localStorage`); role tiers `admin > operator > reviewer > readonly`.
- **Config vault** — AES-256-GCM with a key derived on boot from hardware
  (CPU id, board UUID, machine-id, NIC MAC, disk serial) via PBKDF2-SHA256
  (600k iterations); the key is memory-only. Move the drive to other hardware
  and the secrets are permanently unreadable.
- **Audit** — `dm_flux.audit_log` is append-only; raw errors are never returned
  to the client (stable `DM_` codes only).

See [`docs/API.md`](docs/API.md) for the complete `/dm/` route reference and
[`docs/IMPLEMENTATION_WRITEUP.md`](docs/IMPLEMENTATION_WRITEUP.md) for the
phase-by-phase implementation narrative.

---

## Next steps / validation checkpoints

1. `make up` then `make smoke` — confirms setup, auth, ingest, the full
   pipeline, review routing, stats and search.
2. `make test` — 32 unit tests (crypto, auth, enums/errors, classifier,
   extractor, embeddings).
3. For a fuller OCR/LLM experience, point the stack at an Ollama host
   (`OLLAMA_HOST=...`) with `llama3.1:8b-q4_K_M` and `nomic-embed-text` pulled,
   and build the image with the OCR apt packages reachable (`DM_REQUIRE_OCR=1`).
4. For a real appliance, run `deploy/install/dm-install.sh` on a clean Debian 12
   / Ubuntu 24.04 host, then open the first-boot wizard.
