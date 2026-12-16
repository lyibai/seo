#!/usr/bin/env bash
# Update Lyb Analytics code from GitHub, keeping env + database untouched.
# Usage: sudo bash update.sh [--repo https://github.com/lyibai/seo] [--branch main]
set -Eeuo pipefail

REPO="https://github.com/lyibai/seo"
BRANCH="main"
APP_DIR="/opt/seo-analytics"
DATA_DIR="/var/lib/seo-analytics"
PORT="8787"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) REPO="${2:-}"; shift 2 ;;
    --branch) BRANCH="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,4p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done
[[ "$(id -u)" == "0" ]] || { echo "Please run as root" >&2; exit 1; }

log() { printf '\033[1;34m[seo]\033[0m %s\n' "$*"; }

# ---- backup
if [[ -f "$DATA_DIR/analytics.db" ]]; then
  mkdir -p /var/backups/seo-analytics
  STAMP="$(date +%Y%m%d-%H%M%S)"
  python3 - "$DATA_DIR/analytics.db" "/var/backups/seo-analytics/analytics-$STAMP.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close(); src.close()
PY
  log "Backed up database to /var/backups/seo-analytics/analytics-$STAMP.db"
  find /var/backups/seo-analytics -name 'analytics-*.db' -type f | sort | head -n -14 | xargs -r rm -f
fi

# ---- download & replace code
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
URL="${REPO%.git}/archive/refs/heads/${BRANCH}.tar.gz"
log "Downloading $URL"
curl -fsSL --retry 3 --connect-timeout 15 "$URL" -o "$TMP/release.tar.gz"
tar -xzf "$TMP/release.tar.gz" -C "$TMP"
SRC="$(find "$TMP" -maxdepth 1 -mindepth 1 -type d | head -n1)"
[[ -d "$SRC/backend" ]] || { echo "Archive missing backend/" >&2; exit 1; }

find "$APP_DIR" -mindepth 1 -maxdepth 1 ! -name data -exec rm -rf {} +
cp -a "$SRC/backend" "$APP_DIR/backend"
[[ -d "$SRC/deploy" ]] && cp -a "$SRC/deploy" "$APP_DIR/deploy"
[[ -d "$SRC/scripts" ]] && cp -a "$SRC/scripts" "$APP_DIR/scripts"
[[ -d "$SRC/docs" ]] && cp -a "$SRC/docs" "$APP_DIR/docs"
cp "$SRC/README.md" "$APP_DIR/README.md" 2>/dev/null || true
chown -R root:root "$APP_DIR"
chmod -R a+rX "$APP_DIR"

python3 -m py_compile "$APP_DIR/backend/app.py"
systemctl restart seo-analytics
for i in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    log "Update complete, service is healthy."
    exit 0
  fi
  sleep 0.5
done
journalctl -u seo-analytics -n 40 --no-pager || true
echo "Health check failed after update; restore DB from /var/backups/seo-analytics if needed." >&2
exit 1
