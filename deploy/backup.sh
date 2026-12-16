#!/usr/bin/env bash
# Database backup helper: keeps the newest 14 daily backups.
set -Eeuo pipefail
DB="${1:-/var/lib/seo-analytics/analytics.db}"
DEST="${2:-/var/backups/seo-analytics}"
[[ -f "$DB" ]] || { echo "Database not found: $DB" >&2; exit 1; }
mkdir -p "$DEST"
STAMP="$(date +%Y%m%d-%H%M%S)"
python3 - "$DB" "$DEST/analytics-$STAMP.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close(); src.close()
PY
find "$DEST" -name 'analytics-*.db' -type f | sort | head -n -14 | xargs -r rm -f
echo "Backup written: $DEST/analytics-$STAMP.db"
