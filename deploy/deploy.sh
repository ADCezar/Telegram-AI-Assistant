#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"

cd "$APP_DIR"
git pull --ff-only

if [ -f "$APP_DIR/.env" ]; then
    chmod 600 "$APP_DIR/.env"
fi

mkdir -p "$APP_DIR/data"
chmod 700 "$APP_DIR/data"

for secret_file in "$APP_DIR/data/credentials.json" "$APP_DIR/data/token.json"; do
    if [ -f "$secret_file" ]; then
        chmod 600 "$secret_file"
    fi
done

if [ -x "$APP_DIR/.venv/bin/pip" ]; then
    PIP_BIN="$APP_DIR/.venv/bin/pip"
elif [ -x "$APP_DIR/venv/bin/pip" ]; then
    PIP_BIN="$APP_DIR/venv/bin/pip"
else
    echo "ERROR: No virtualenv found in $APP_DIR/.venv or $APP_DIR/venv" >&2
    exit 1
fi

"$PIP_BIN" install --upgrade -r "$APP_DIR/requirements.txt"

if [ -z "${SERVICE_NAME:-}" ] && [ -f "$APP_DIR/.env" ]; then
    RAW_SVC="$(grep -E '^ALLOWED_RESTART_SERVICES=' "$APP_DIR/.env" | head -n1 | cut -d'=' -f2- | cut -d',' -f1 | tr -d '"' | tr -d "'" | xargs || true)"
    SERVICE_NAME="${RAW_SVC:-}"
fi
SERVICE_NAME="${SERVICE_NAME:-telegram-assistant.service}"

sudo systemctl restart "$SERVICE_NAME"
sudo systemctl status "$SERVICE_NAME" --no-pager -n 15
