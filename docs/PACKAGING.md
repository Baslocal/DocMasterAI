# DocMaster — Packaging & Delivery

DocMaster ships as four first-class delivery methods that all produce identical
application code, schema and service structure. Data migrates between them with
the standard `bin/dm-backup.sh` / `bin/dm-restore.sh` tooling.

## Build pipeline

```bash
make build METHOD=docker      # container image (compose)
make build METHOD=installer   # offline installer bundle -> dist/*.tar.gz (+ sha256)
make build METHOD=iso         # bootable ISO (Packer build server)
make build METHOD=lxc         # LXC template (build server)
make build METHOD=all         # docker + installer
```

## Method A — Bootable ISO

A Packer QEMU build (~8–12 GB) with all dependencies, model weights and
binaries embedded. Phases 1–7 are pre-applied; the customer burns to USB, boots,
and the first-boot wizard launches in the browser. Updates ship as signed
`.dmupdate` archives applied by `bin/dm-update.sh` (Blue/Green swap with 60-second
health-gated auto-rollback). Built on a dedicated **air-gapped build server**
(16+ cores, 64 GB RAM, Packer pinned) against a local vendor mirror.

## Method B — LXC Container Template

A `.tar.zst` for Proxmox. Identical content to the ISO. The hardware fingerprint
derives from stable VM identifiers (VM UUID, virtual disk serial, NIC MAC);
license binding is stable as long as the VM is not cloned to another host.

## Method C — Installer Script

`deploy/install/dm-install.sh` runs on a clean Debian 12 / Ubuntu 24.04 minimal
install. It is **idempotent** and ends gracefully (no hard mid-run exits): it
creates `dmuser`/`docgroup`/`scanuser`, builds the directory tree + `/opt/docmaster`
Blue/Green symlink with the permission matrix, installs the pinned package set,
builds the Python venv, generates random 32-char DB/Redis secrets into
`vault/.env` (mode 600), initializes the database (`bin/dm-init-db.sh`), and
installs the systemd units, cron jobs, AppArmor profiles and UFW rules. In an
air-gapped install, point `pip` at the vendored wheel bundle and `apt` at the
local mirror.

## Method D — Docker Compose

`docker-compose.yml` brings up PostgreSQL 16 + pgvector, Redis 7, `dm-core` and
`dm-flux`. The image installs the slim `requirements-runtime.txt`; the heavy OCR
engines are optional there and the pipeline degrades gracefully. Build the OCR
system packages in by making the apt mirror reachable and passing
`--build-arg DM_REQUIRE_OCR=1`.

**Local LLM runtime (Compose `llm` profile).** An `ollama` service and an
idempotent `ollama-pull` sidecar live behind the `llm` profile so the base stack
stays light and air-gapped by default. `make up-llm` (or
`docker compose --profile llm up -d`) starts the runtime and auto-pulls the
model set (`DM_OLLAMA_MODELS`, default `llama3.1:8b-q4_K_M nomic-embed-text
qwen2.5-vl:7b`) into a dedicated `ollama` named volume; `make models` re-pulls on
demand. Pulling weights is multi-GB and reaches the internet — an explicit
opt-in, never part of the default `make up`.

**One-click cross-platform bootstrap.** `deploy/install/bootstrap.sh`
(Linux/macOS) and `deploy/install/bootstrap.ps1` (Windows/Docker Desktop) are the
universal one-command path: they detect Docker + Compose v2, generate throwaway
dev secrets into `.env` (never a static `DM_VAULT_KEY` on real hardware), start
the stack, poll `/dm/sentinel/health`, and print the URL. Set
`DM_WITH_LLM=1` to also start the local LLM runtime. `make bootstrap` wraps the
shell script.

## Offline dependency bundle (ISO / installer)

- APT mirror of all Phase 1 packages at pinned versions
- pip wheel cache for `core/requirements.txt`
- npm bundle (UI build tooling)
- Ollama weights: `llama3.1:8b-q4_K_M`, `nomic-embed-text`, `qwen2.5-vl:7b`
- PaddleOCR model dirs (det/rec/cls/layout/table), Kraken models
  (`en_best`, `Fraktur_5000000`, `arabic_best`), ONNX `doc_classifier_v1.onnx`
- The vendored Ollama binary

## Artifact signing & verification

Ed25519 vendor key signs artifacts; `sha256sum` + `sha512sum` published for all.
`.dmupdate` bundles carry a detached signature verified before the symlink swap.

## Pre-seal hardening checklist (Phase 8)

- [ ] Scrub all development credentials and sample data; randomize default passwords
- [ ] Confirm every API key / token in `dm_vault.system_config` is empty
      (including `claude_oauth_token`), `llm_provider=ollama`, and
      `claude_allow_egress=false` (cloud providers off → air-gap intact)
- [ ] Verify no hardcoded IPs/hostnames outside config
- [ ] Replace the Compose `*_CHANGE_ME` secrets and dev `DM_VAULT_KEY`
- [ ] AppArmor profiles (`dm-core`, `dm-flux`, `dm-ocr-worker`) loaded & enforcing
- [ ] UFW: deny inbound except SSH (admin range) + UI port; PG/Redis/Ollama localhost-only
- [ ] `vault/manifest.lock` present, read-only, SHA-256 recorded
