# DocMaster — Markdown Conversion, In-Browser Editing & Pluggable AI Providers

## Executive Summary

This release extends the DocMaster Document Intelligence Appliance with four
tightly integrated capabilities while preserving every non-negotiable rule of
the air-gapped design. Users can now **drag a PDF (or image/TXT) anywhere in the
app to convert it to clean Markdown instantly**, **edit any document's rendered
body in the browser** with a local-model **AI-assist** action, and **export to
Markdown, Microsoft Word (`.docx`) or PDF** — all generated **dependency-free**
so they work identically on the sealed appliance and the slim container. A new
**pluggable AI provider layer** adds a **Claude CLI OAuth bearer-token provider**
(and an API-key provider) alongside the default local **Ollama** runtime, behind
a hard **egress gate** that keeps the appliance air-gapped unless an operator
explicitly opts in. Finally, **one-click cross-platform provisioning** (a
Compose `llm` profile with automatic model pulls, plus `bootstrap.sh` /
`bootstrap.ps1`) makes the full local-model stack trivially reproducible on
Linux, macOS and Windows. The work was validated end-to-end against a running
stack (Alembic `0003` applied; smoke green; `/convert`, body save/edit and
md/docx/pdf exports verified; UI rendered with zero console errors) and a
**48-case** unit suite.

## Overview

The appliance's core contract is unchanged: all data services bind to localhost,
every process runs as the non-root `dmuser`, nothing calls the internet at
runtime, and the five-stage pipeline degrades gracefully when the heavy
OCR/LLM models are absent. These features were engineered to live **inside**
that contract rather than beside it. Markdown rendering is a new, deterministic
**Stage 3.5** that persists the first faithful full-text artifact DocMaster has
ever stored (the OCR text was previously only chunked and truncated into the
embedding table). Provider selection was lifted entirely into the `mind` layer
so the pipeline's extraction call never changes as providers are added, and so
that **embeddings can be hard-pinned to the local 768-dimension model** — the
one rule that protects the `vector(768)` database contract when a cloud chat
provider is active. Every cloud path is gated twice (a provider selector **and**
a master `claude_allow_egress` flag) so the air-gap default is preserved by
construction, and the provider itself re-checks the gate before any byte leaves
the box. Document generation (`.docx`, `.pdf`) is hand-rolled from the file
formats' own primitives, so no new wheels need vendoring into the ISO and the
exact same code runs in the minimal runtime.

## High-Level Objectives

The implementation set out to, and does, satisfy the following. **Frictionless
capture:** a global drag-and-drop surface converts a dropped document to
structured Markdown through a synchronous endpoint that reuses the existing
pre-process/classify/OCR primitives, stores nothing, and returns in
milliseconds for born-digital PDFs. **Author-grade editing:** each document
gains an editable Markdown body (stored in a new `dm_core.document_bodies`
table, human edits marked authoritative and never clobbered by reprocessing),
surfaced in a tabbed detail view with live preview and a local-model AI-assist
bar. **Portable deliverables:** Word and PDF exports are produced without
third-party libraries so they succeed on the air-gapped appliance. **Provider
flexibility without air-gap regression:** a provider registry adds the Claude
CLI OAuth bearer-token provider as a first-class, opt-in option while keeping
local Ollama the default and embeddings local. **Trivial provisioning:** a
single command stands up the full local-model stack on any platform, with model
pulls as an explicit, gated opt-in.

## Phase Breakdown

**Phase A — Deep analysis.** Six parallel read-only passes mapped every touch
point (provider layer, pipeline, documents/export/storage, UI, config/DB,
provisioning) against the live source, surfacing the invariants this work had to
respect — chiefly the pinned 768-dimension embedding contract, the
`set_values`-ignores-unknown-keys rule, and the absence of any faithful
full-text store.

**Phase B — Schema & config foundation.** Alembic migration `0003`
(transaction-safe; no new enum values) creates `dm_core.document_bodies` and
back-fills the new `system_config` keys for existing installs; the superuser
seed carries the same keys for fresh installs. New keys: `llm_provider`,
`claude_allow_egress`, `claude_oauth_token` (**encrypted**),
`claude_oauth_beta_header`, `claude_oauth_base_url`, `claude_cloud_model`,
`claude_max_tokens`, `llm_embedding_model`, `llm_vision_model`,
`markdown_auto_generate`, `markdown_llm_cleanup`.

**Phase C — Provider layer.** A new `mind/providers/` package defines an
`AIProvider` ABC, an `OllamaProvider` (wrapping the existing client verbatim),
and a `ClaudeRemoteProvider` with OAuth-bearer and API-key modes. The registry's
`resolve_chat_provider()` reads `llm_provider` (tolerating an unavailable config
vault by defaulting to local), and `resolve_embed_provider()` **always** returns
local Ollama. The single extraction seam in `extract.py` became one
`provider.is_available()` check; the pipeline call site was left untouched.

**Phase D — Markdown & conversion.** A deterministic `markdown_render` module
turns OCR text into clean Markdown (page-marker stripping, conservative heading
detection, key/value and list formatting, field-summary table), with an
optional, gated local-LLM clean-up pass. It runs as pipeline Stage 3.5 (persisted
to `document_bodies` and a `content.md` archive sibling) and powers the
synchronous `POST /dm/flux/convert` drag-and-drop path.

**Phase E — Editing & export.** `get_markdown`/`save_body` services and the
`GET …/markdown`, `PUT …/body`, `POST /dm/core/export-body` routes back the
editor; `export_document` gained `md`/`docx` formats; a dependency-free `docgen`
module emits valid OOXML `.docx` and multi-page, word-wrapped `.pdf`.

**Phase F — UI.** A global drag-and-drop overlay, a convert modal and a
Markdown tab in the document detail (edit/preview, AI-assist chips, Word/PDF/MD
export), a provider dropdown in Settings, a hand-rolled Markdown→HTML renderer
(escape-first), and graceful `403` handling — all vanilla JS, zero external
dependencies.

**Phase G — Provisioning.** An `ollama` service and an idempotent `ollama-pull`
sidecar (Compose `llm` profile), `bin/dm-pull-models.sh`, cross-platform
`bootstrap.sh`/`bootstrap.ps1`, `make bootstrap`/`up-llm`/`models`, and an
installer `provision_ollama` step — model pulls gated behind an explicit opt-in.

## Core Components Used

- **Providers & routing:** `docmaster.mind.providers` (`AIProvider`,
  `OllamaProvider`, `ClaudeRemoteProvider`), `docmaster.mind.registry`
  (`resolve_chat_provider`, `resolve_embed_provider`, `provider_status`).
- **Conversion & documents:** `worker.markdown_render`, `worker.convert`,
  `services.docgen` (hand-rolled OOXML + PDF), `services.documents`
  (`get_markdown`, `save_body`, `export_body`).
- **Data:** Alembic `0003`, `dm_core.document_bodies`, 11 new
  `dm_vault.system_config` keys (OAuth token encrypted via AES-256-GCM).
- **API:** `POST /dm/flux/convert`, `GET /dm/core/documents/{id}/markdown`,
  `PUT /dm/core/documents/{id}/body`, `POST /dm/core/export-body`,
  `POST /dm/mind/transform`, provider-aware `GET /dm/mind/status`.
- **UI:** `www/assets/app.js` (global dropzone, convert modal, Markdown editor,
  AI-assist, export menu), `api.js`, `styles.css`, `index.html`.
- **Provisioning:** Compose `ollama`/`ollama-pull`, `docker/entrypoint-ollama.sh`,
  `bin/dm-pull-models.sh`, `deploy/install/bootstrap.{sh,ps1}`, Makefile targets.

## Final Notes

Local models remain the default and the air-gap holds by construction: the
cloud providers are inert unless both `llm_provider` names one and
`claude_allow_egress` is `true`, and embeddings never leave the box. To use the
Claude CLI OAuth provider, run `claude setup-token`, paste the token into
**Settings → `claude_oauth_token`** (stored encrypted), set `llm_provider` to
`claude_oauth`, and flip `claude_allow_egress` to `true` — a deliberate,
auditable break of the air-gap. For the full local-model experience run
`make bootstrap` (light stack) then `make models`, or `make up-llm` to bring up
the Ollama runtime with automatic pulls; on Windows use
`deploy/install/bootstrap.ps1`. Word/PDF export needs no additional packages.
The build was validated by rebuilding the image, applying migration `0003` on a
fresh volume, passing the end-to-end smoke test, exercising every new endpoint
against the live stack (including `.docx`/`.pdf` byte-level validation), and a
48-case unit suite covering the providers, the Markdown renderer and the
document generators.
