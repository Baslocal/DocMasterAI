#!/usr/bin/env bash
# DocMaster — Method C installer (Phase 1 + Phase 2 automation).
#
# Runs on a fresh Debian 12 (Bookworm) or Ubuntu 24.04 LTS minimal install.
# Idempotent and safe to re-run. Performs OS hardening groundwork, creates the
# service users, builds the directory tree + Blue/Green symlink, installs
# pinned dependencies, creates the Python venv, generates secrets, initializes
# the database, and installs the systemd units, cron jobs and AppArmor profiles.
#
# Per DocMaster convention this provisioner never hard-exits mid-run: each step
# reports status and the script ends gracefully with an overall summary
# (STRICT pitfall 2). Run as root (or via sudo).
#
#   sudo DM_SOURCE_DIR=/path/to/bundle ./dm-install.sh

set -uo pipefail

# --- Configuration ---------------------------------------------------------
BLUE="/opt/docmaster-blue"
LIVE="/opt/docmaster"
SERVICE_USER="dmuser"
SERVICE_GROUP="docgroup"
SCAN_USER="scanuser"
SRC="${DM_SOURCE_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
LOG="/var/log/dm-install.log"
STATUS=0

mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/dm-install.log"
log()  { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) [dm-install] $*" | tee -a "$LOG"; }
warn() { log "WARNING: $*"; }
fail() { log "ERROR: $*"; STATUS=1; }

require_root() {
    if [ "$(id -u)" -ne 0 ]; then
        fail "must be run as root (use sudo)"
        return 1
    fi
}

# --- Track 1: OS detection -------------------------------------------------
detect_os() {
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        case "${ID}:${VERSION_ID}" in
            debian:12*|ubuntu:24.04) log "supported OS: ${PRETTY_NAME}" ;;
            *) warn "unsupported/untested OS: ${PRETTY_NAME:-unknown} — continuing best-effort" ;;
        esac
    else
        warn "cannot detect OS (missing /etc/os-release)"
    fi
}

# --- Track 2: users & groups ----------------------------------------------
create_users() {
    getent group "$SERVICE_GROUP" >/dev/null || groupadd --system "$SERVICE_GROUP"
    if ! id "$SERVICE_USER" >/dev/null 2>&1; then
        useradd --system --gid "$SERVICE_GROUP" --no-create-home \
            --shell /usr/sbin/nologin "$SERVICE_USER"
        log "created service user $SERVICE_USER"
    fi
    if ! id "$SCAN_USER" >/dev/null 2>&1; then
        useradd --system --gid "$SERVICE_GROUP" --no-create-home \
            --shell /usr/sbin/nologin "$SCAN_USER"
        log "created scan user $SCAN_USER (member of $SERVICE_GROUP)"
    fi
}

# --- Track 3: directory tree & Blue/Green symlink --------------------------
create_tree() {
    local dirs=(bin core flux mind bridge sentinel vault models ingest tmp data
                queue logs backups backups/daily backups/wal www config
                reports reports/scheduled reports/on-demand db
                ingest/drop ingest/smb ingest/fax ingest/email
                data/documents data/pgdata data/vectors)
    mkdir -p "$BLUE"
    for d in "${dirs[@]}"; do mkdir -p "$BLUE/$d"; done
    # Symlink (STRICT RULE 4): everything references /opt/docmaster.
    if [ ! -L "$LIVE" ]; then
        ln -sfn "$BLUE" "$LIVE"
        log "created symlink $LIVE -> $BLUE"
    fi
}

copy_app() {
    log "staging application code from $SRC"
    for d in core db bin deploy config www; do
        [ -d "$SRC/$d" ] && cp -a "$SRC/$d/." "$BLUE/$d/" 2>/dev/null || true
    done
}

apply_perms() {
    chown -R "$SERVICE_USER:$SERVICE_GROUP" "$BLUE"
    chmod 750 "$BLUE"
    chmod 700 "$BLUE/vault" "$BLUE/tmp" "$BLUE/data" "$BLUE/queue" "$BLUE/backups"
    chmod 770 "$BLUE/ingest"
    for d in bin core flux mind bridge sentinel models logs www config reports db; do
        chmod 750 "$BLUE/$d" 2>/dev/null || true
    done
    chmod 750 "$BLUE"/bin/* 2>/dev/null || true
    log "applied directory permission matrix"
}

# --- Track 4: dependencies -------------------------------------------------
install_packages() {
    if ! command -v apt-get >/dev/null 2>&1; then
        warn "apt-get not available; skipping system package install"
        return
    fi
    export DEBIAN_FRONTEND=noninteractive
    log "installing system packages (this may take a while)"
    apt-get update -y >>"$LOG" 2>&1 || warn "apt-get update reported issues"
    apt-get install -y --no-install-recommends \
        curl wget git gnupg ca-certificates software-properties-common \
        build-essential jq rsync htop lsof unzip acl logrotate cron \
        python3 python3-venv python3-dev python3-pip \
        postgresql-16 postgresql-client-16 postgresql-16-pgvector libpq-dev \
        redis-server tesseract-ocr tesseract-ocr-eng tesseract-ocr-script-latn \
        poppler-utils imagemagick ghostscript ffmpeg \
        libsm6 libxext6 libgl1 libglib2.0-0 libheif-dev \
        libgomp1 libopenblas-dev libjpeg-dev libpng-dev libtiff-dev \
        libxml2-dev libxslt1-dev libffi-dev libssl-dev \
        postfix mailutils samba samba-common-bin \
        chrony ufw dmidecode apparmor apparmor-utils \
        >>"$LOG" 2>&1 || warn "some packages failed to install (see $LOG). PGDG/Redis repos may be needed for pinned versions."
}

build_venv() {
    local venv="$BLUE/core/.venv"
    if [ ! -d "$venv" ]; then
        sudo -u "$SERVICE_USER" python3 -m venv "$venv" || { fail "venv creation failed"; return; }
    fi
    log "installing Python dependencies into venv"
    sudo -u "$SERVICE_USER" "$venv/bin/pip" install --upgrade pip >>"$LOG" 2>&1 || true
    if [ -f "$BLUE/core/requirements.txt" ]; then
        sudo -u "$SERVICE_USER" "$venv/bin/pip" install -r "$BLUE/core/requirements.txt" >>"$LOG" 2>&1 \
            || warn "pip install reported issues (air-gapped: point pip at the local wheel bundle)"
    fi
}

# --- Local LLM runtime (Ollama) -------------------------------------------
provision_ollama() {
    local dest="$LIVE/bin/ollama"
    # 1) Place the ollama binary — prefer a vendored copy from the bundle so an
    #    air-gapped install needs no download. dm-mind.service expects it here.
    if [ -x "$dest" ]; then
        log "ollama binary already present at $dest"
    elif [ -x "$SRC/vendor/ollama" ]; then
        cp "$SRC/vendor/ollama" "$dest" 2>/dev/null && chmod 0755 "$dest" 2>/dev/null \
            && chown "$SERVICE_USER:$SERVICE_GROUP" "$dest" 2>/dev/null || true
        log "installed vendored ollama binary -> $dest"
    else
        warn "no ollama binary found ($dest or $SRC/vendor/ollama). dm-mind will not start until one is provided — air-gapped: vendor it on the ISO/installer; connected host: install from https://ollama.com/download then re-run."
    fi

    # 2) Optionally pull the model set. OFF by default so the air-gap holds and
    #    the installer never reaches the internet unless explicitly opted in.
    local auto="${DM_OLLAMA_AUTO_PULL:-0}"
    if [ "$auto" = "1" ] && [ -x "$dest" ]; then
        log "DM_OLLAMA_AUTO_PULL=1 — starting ollama briefly to pull models"
        sudo -u "$SERVICE_USER" env OLLAMA_MODELS="$LIVE/models" "$dest" serve >>"$LOG" 2>&1 &
        local serve_pid=$!
        sleep 3
        DM_OLLAMA_MODELS="${DM_OLLAMA_MODELS:-llama3.1:8b-q4_K_M nomic-embed-text qwen2.5-vl:7b}" \
            bash "$LIVE/bin/dm-pull-models.sh" >>"$LOG" 2>&1 || warn "model pull reported issues (see $LOG)"
        kill "$serve_pid" 2>/dev/null || true
    else
        log "model auto-pull disabled (DM_OLLAMA_AUTO_PULL=${auto}); pull later with bin/dm-pull-models.sh once dm-mind is running"
    fi
}

# --- Secrets & env file ----------------------------------------------------
gen_secrets() {
    local envfile="$BLUE/vault/.env"
    if [ -f "$envfile" ]; then
        log "env file already present; keeping existing secrets"
        return
    fi
    local db_pw redis_pw
    db_pw="$(openssl rand -hex 16)"
    redis_pw="$(openssl rand -hex 16)"
    cp "$BLUE/config/dm.env.example" "$envfile" 2>/dev/null || touch "$envfile"
    sed -i "s|^DM_DB_PASSWORD=.*|DM_DB_PASSWORD=${db_pw}|" "$envfile" 2>/dev/null || echo "DM_DB_PASSWORD=${db_pw}" >> "$envfile"
    sed -i "s|^DM_REDIS_PASSWORD=.*|DM_REDIS_PASSWORD=${redis_pw}|" "$envfile" 2>/dev/null || echo "DM_REDIS_PASSWORD=${redis_pw}" >> "$envfile"
    echo "$redis_pw" > "$BLUE/vault/.redis.secret"
    chown "$SERVICE_USER:$SERVICE_GROUP" "$envfile" "$BLUE/vault/.redis.secret"
    chmod 600 "$envfile" "$BLUE/vault/.redis.secret"
    log "generated DB/Redis secrets into vault/.env (mode 600)"
    # Configure Redis auth.
    if [ -f /etc/redis/redis.conf ]; then
        grep -q "^requirepass" /etc/redis/redis.conf || echo "requirepass ${redis_pw}" >> /etc/redis/redis.conf
        systemctl restart redis-server 2>/dev/null || true
    fi
}

init_db() {
    log "initializing database (dm-init-db.sh)"
    DM_BASE_DIR="$LIVE" DM_SQL_DIR="$LIVE/db" DM_CORE_DIR="$LIVE/core" \
        bash "$LIVE/bin/dm-init-db.sh" >>"$LOG" 2>&1 || warn "db init reported issues (see $LOG)"
}

# --- systemd / cron / apparmor --------------------------------------------
install_services() {
    if [ -d "$BLUE/deploy/systemd" ]; then
        cp "$BLUE/deploy/systemd/"*.service "$BLUE/deploy/systemd/"*.target /etc/systemd/system/ 2>/dev/null || true
        systemctl daemon-reload 2>/dev/null || true
        systemctl enable docmaster.target 2>/dev/null || true
        log "installed systemd units"
    fi
    if [ -f "$BLUE/deploy/cron/docmaster" ]; then
        cp "$BLUE/deploy/cron/docmaster" /etc/cron.d/docmaster 2>/dev/null || true
        chmod 644 /etc/cron.d/docmaster 2>/dev/null || true
        log "installed cron jobs"
    fi
    if [ -d "$BLUE/deploy/apparmor" ] && command -v apparmor_parser >/dev/null 2>&1; then
        for prof in "$BLUE/deploy/apparmor/"*; do
            cp "$prof" "/etc/apparmor.d/$(basename "$prof")" 2>/dev/null || true
            apparmor_parser -r -W "/etc/apparmor.d/$(basename "$prof")" 2>>"$LOG" || true
        done
        log "loaded AppArmor profiles"
    fi
}

harden_firewall() {
    if command -v ufw >/dev/null 2>&1; then
        ufw --force reset >>"$LOG" 2>&1 || true
        ufw default deny incoming >>"$LOG" 2>&1 || true
        ufw default allow outgoing >>"$LOG" 2>&1 || true
        ufw allow 22/tcp >>"$LOG" 2>&1 || true
        ufw allow 8080/tcp >>"$LOG" 2>&1 || true
        ufw --force enable >>"$LOG" 2>&1 || true
        log "configured UFW (deny inbound; allow SSH + 8080)"
    fi
}

# --- Main ------------------------------------------------------------------
log "DocMaster installer starting (source: $SRC)"
if require_root; then
    detect_os
    create_users
    create_tree
    copy_app
    apply_perms
    install_packages
    build_venv
    provision_ollama
    gen_secrets
    init_db
    install_services
    harden_firewall
fi

if [ "$STATUS" -eq 0 ]; then
    log "installation complete. Start with: systemctl start docmaster.target"
    log "Then open the first-boot wizard at http://<node-ip>:8080"
else
    log "installation finished with errors (status=$STATUS). Review $LOG."
fi
