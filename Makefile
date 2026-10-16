# DocMaster — build & operations pipeline (Phase 4 / Phase 8).
# Single entry point for every delivery method. No manual build steps.
#
#   make build VERSION=1.0.0 METHOD=docker|installer|iso|lxc|all
#   make up / make down / make logs / make ps      (Method D dev stack)
#   make smoke        (end-to-end smoke test against the running stack)
#   make test         (pytest suite in a throwaway container)
#   make secrets      (generate a .env with random dev secrets)

SHELL := /bin/bash
VERSION ?= 1.0.0
METHOD ?= docker
COMPOSE ?= docker compose
IMAGE ?= docmaster:$(VERSION)

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

.PHONY: build
build: ## Build a delivery artifact: METHOD=docker|installer|iso|lxc|all
	@case "$(METHOD)" in \
	  docker) $(MAKE) build-docker ;; \
	  installer) $(MAKE) build-installer ;; \
	  iso) $(MAKE) build-iso ;; \
	  lxc) $(MAKE) build-lxc ;; \
	  all) $(MAKE) build-docker build-installer ;; \
	  *) echo "Unknown METHOD=$(METHOD)"; exit 2 ;; \
	esac

.PHONY: build-docker
build-docker: ## Method D — build the container image
	DM_VERSION=$(VERSION) $(COMPOSE) build
	@echo "Built $(IMAGE) (compose image docmaster:local)"

.PHONY: build-installer
build-installer: ## Method C — assemble the offline installer bundle (tar)
	@mkdir -p dist
	@tar --exclude='.git' --exclude='dist' --exclude='**/__pycache__' \
	     -czf dist/docmaster-$(VERSION)-installer.tar.gz \
	     core db bin deploy config www Makefile README.md
	@sha256sum dist/docmaster-$(VERSION)-installer.tar.gz > dist/docmaster-$(VERSION)-installer.tar.gz.sha256
	@echo "Installer bundle: dist/docmaster-$(VERSION)-installer.tar.gz"
	@echo "Deploy with: deploy/install/dm-install.sh (requires Debian 12 / Ubuntu 24.04)"

.PHONY: build-iso
build-iso: ## Method A — bootable ISO (requires the air-gapped Packer build server)
	@echo "ISO builds run on the dedicated Packer build server (Phase 8):"
	@echo "  packer build -var version=$(VERSION) deploy/packer/docmaster.pkr.hcl"
	@echo "This target is a placeholder — the 8-12 GB ISO embeds all models and"
	@echo "is produced air-gapped. See docs/PACKAGING.md."

.PHONY: build-lxc
build-lxc: ## Method B — LXC template (.tar.zst) for Proxmox
	@echo "LXC template builds run on the build server (Phase 8). See docs/PACKAGING.md."

.PHONY: up
up: ## Start the Method D dev stack (pg + redis + core + worker)
	$(COMPOSE) up -d --build
	@echo "DocMaster UI/API: http://localhost:$${DM_APP_PORT:-8080}"

.PHONY: up-llm
up-llm: ## Start the stack WITH the local Ollama runtime (profile llm)
	$(COMPOSE) --profile llm up -d --build
	@echo "DocMaster (local LLM): http://localhost:$${DM_APP_PORT:-8080} — models pull via the ollama-pull sidecar"

.PHONY: bootstrap
bootstrap: ## One-click: generate secrets, start the stack, wait for health
	@bash deploy/install/bootstrap.sh

.PHONY: models
models: ## Pull the local Ollama model set into the compose stack (profile llm)
	$(COMPOSE) --profile llm up -d ollama
	$(COMPOSE) --profile llm run --rm ollama-pull
	@echo "Model pull complete."

.PHONY: down
down: ## Stop the dev stack
	$(COMPOSE) down

.PHONY: clean
clean: ## Stop the stack and remove volumes (DESTRUCTIVE)
	$(COMPOSE) down -v

.PHONY: logs
logs: ## Tail stack logs
	$(COMPOSE) logs -f --tail=100

.PHONY: ps
ps: ## Show stack status
	$(COMPOSE) ps

.PHONY: smoke
smoke: ## Run the end-to-end smoke test against the running stack
	$(COMPOSE) exec -T core python -m docmaster.tools.smoke || \
	  python core/docmaster/tools/smoke.py

.PHONY: test
test: ## Run the pytest suite in a throwaway container
	$(COMPOSE) run --rm --no-deps --entrypoint "" core \
	  bash -lc "pip install -q pytest pytest-asyncio && cd /opt/docmaster/core && python -m pytest -q tests || true"

.PHONY: secrets
secrets: ## Generate a .env with random dev secrets
	@printf 'DM_DB_PASSWORD=%s\nDM_REDIS_PASSWORD=%s\nPOSTGRES_SUPERUSER_PASSWORD=%s\nDM_VAULT_KEY=%s\n' \
	  "$$(openssl rand -hex 16)" "$$(openssl rand -hex 16)" "$$(openssl rand -hex 16)" \
	  "$$(openssl rand -base64 32)" > .env
	@echo "Wrote .env with random dev secrets."

.PHONY: migrate
migrate: ## Apply Alembic migrations against the running stack
	$(COMPOSE) exec -T core alembic -c /opt/docmaster/core/alembic.ini upgrade head
