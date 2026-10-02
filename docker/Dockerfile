# DocMaster — unified application image for dm-core (API) and dm-flux (worker).
# Debian-based Python 3.12 with the OCR runtime deps that make the pipeline
# work out of the box (Tesseract 5 + poppler). Heavy air-gapped engines
# (PaddleOCR/Kraken/ONNX) are layered on the appliance image; this image runs
# the full pipeline with graceful degradation for dev/pilot (Method D).

FROM python:3.12-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DM_BASE_DIR=/opt/docmaster \
    DM_ENV_FILE=/opt/docmaster/vault/.env

# System OCR/PDF dependencies (Phase 1 subset needed at runtime). Best-effort:
# where the build host cannot reach the apt mirrors (restricted/air-gapped
# build networks), the image still builds and the worker degrades gracefully to
# the embedded-text path — the appliance/installer image installs the full OCR
# stack from the Phase 1 package set. Set DM_REQUIRE_OCR=1 to make it mandatory.
ARG DM_REQUIRE_OCR=0
RUN set -eux; \
    if apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng poppler-utils \
        libgl1 libglib2.0-0 curl ca-certificates; then \
        rm -rf /var/lib/apt/lists/*; \
    else \
        echo "WARNING: apt packages unavailable at build time; OCR will degrade to embedded-text path"; \
        if [ "$DM_REQUIRE_OCR" = "1" ]; then echo "DM_REQUIRE_OCR=1 set — failing"; exit 100; fi; \
    fi

# Non-root service user mirroring the appliance's docmaster:docgroup.
RUN groupadd -r docgroup && useradd -r -g docgroup -s /usr/sbin/nologin dmuser

WORKDIR /opt/docmaster/core

COPY core/requirements-runtime.txt ./requirements-runtime.txt
# --trusted-host accommodates TLS-intercepting dev/build proxies. The sealed
# appliance image installs from a vendored offline wheel bundle (no internet).
ARG PIP_TRUSTED="--trusted-host pypi.org --trusted-host files.pythonhosted.org --trusted-host pypi.python.org"
RUN pip install $PIP_TRUSTED --upgrade pip \
    && pip install $PIP_TRUSTED -r requirements-runtime.txt

# Application code, schemas, migrations, and compiled UI.
COPY core/ /opt/docmaster/core/
COPY www/ /opt/docmaster/www/
COPY docker/entrypoint-core.sh /usr/local/bin/entrypoint-core.sh
COPY docker/entrypoint-worker.sh /usr/local/bin/entrypoint-worker.sh

RUN chmod +x /usr/local/bin/entrypoint-core.sh /usr/local/bin/entrypoint-worker.sh \
    && mkdir -p /opt/docmaster/vault /opt/docmaster/logs /opt/docmaster/data \
        /opt/docmaster/tmp /opt/docmaster/ingest /opt/docmaster/models \
        /opt/docmaster/backups /opt/docmaster/reports/on-demand \
        /opt/docmaster/reports/scheduled \
    && chown -R dmuser:docgroup /opt/docmaster

ENV DM_SCHEMAS_DIR=/opt/docmaster/core/schemas \
    DM_WWW_DIR=/opt/docmaster/www \
    PYTHONPATH=/opt/docmaster/core

USER dmuser

EXPOSE 8080

# Default to the API; the worker service overrides the entrypoint in compose.
ENTRYPOINT ["/usr/local/bin/entrypoint-core.sh"]
