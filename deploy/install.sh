#!/usr/bin/env bash
# Lyb Analytics — one-command installer for Ubuntu/Debian (systemd + nginx + certbot)
# Usage:
#   sudo bash install.sh --domain seo.example.com --email you@example.com
# Optional:
#   --repo https://github.com/lyibai/seo --branch main --port 8787
#   --no-certbot          skip Let's Encrypt
#   --dry-run             print actions without changing the system
set -Eeuo pipefail

DOMAIN=""
EMAIL=""
REPO="https://github.com/lyibai/seo"
BRANCH="main"
PORT="8787"
APP_DIR="/opt/seo-analytics"
DATA_DIR="/var/lib/seo-analytics"
ETC_DIR="/etc/seo-analytics"
SERVICE_USER="seoanalytics"
USE_CERTBOT=1
DRY_RUN=0

log()  { printf '\033[1;34m[seo]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }
run()  {
  if [[ "$DRY_RUN" == "1" ]]; then printf '[dry-run] %s\n' "$*"; else eval "$@"; fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="${2:-}"; shift 2 ;;
    --email) EMAIL="${2:-}"; shift 2 ;;
    --repo) REPO="${2:-}"; shift 2 ;;
    --branch) BRANCH="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    --no-certbot) USE_CERTBOT=0; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ -n "$DOMAIN" ]] || die "Missing --domain (e.g. --domain seo.lyb-world.com)"
[[ "$DRY_RUN" == "1" || "$(id -u)" == "0" ]] || die "Please run as root (sudo bash install.sh ...)"
command -v systemctl >/dev/null 2>&1 || die "systemd is required"

if [[ "$DRY_RUN" != "1" ]]; then
  log "Installing base packages (python3, nginx, curl, tar, certbot)…"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq python3 nginx curl tar ca-certificates >/dev/null
  if [[ "$USE_CERTBOT" == "1" && -n "$EMAIL" ]]; then
    apt-get install -y -qq certbot python3-certbot-nginx >/dev/null || warn "certbot install failed; HTTPS will be skipped"
  fi
fi

# ---- user & dirs
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  run "useradd --system --home-dir '$APP_DIR' --shell /usr/sbin/nologin '$SERVICE_USER'"
fi
run "mkdir -p '$APP_DIR' '$DATA_DIR' '$ETC_DIR'"
run "chown -R '$SERVICE_USER:$SERVICE_USER' '$DATA_DIR'"
run "chmod 750 '$ETC_DIR'"

# ---- fetch release
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TARBALL="$TMP/release.tar.gz"
if [[ -f "./backend/app.py" && -d "./backend/static" ]]; then
  log "Using local checkout as release source"
  run "cp -a ./backend '$TMP/backend' && cp -a ./deploy '$TMP/deploy' && cp -a ./scripts '$TMP/scripts' 2>/dev/null || true"
  SRC_DIR="$TMP"
else
  URL="${REPO%.git}/archive/refs/heads/${BRANCH}.tar.gz"
  log "Downloading $URL"
  run "curl -fsSL --retry 3 --connect-timeout 15 '$URL' -o '$TARBALL'"
  run "tar -xzf '$TARBALL' -C '$TMP'"
  SRC_DIR="$(find "$TMP" -maxdepth 1 -mindepth 1 -type d | head -n1)"
fi
[[ -d "$SRC_DIR/backend" ]] || die "Release archive does not contain backend/"
[[ -f "$SRC_DIR/backend/static/index.html" ]] || warn "backend/static/index.html missing; API works but UI is not built"

if [[ "$DRY_RUN" != "1" ]]; then
  # replace code but keep data directory untouched
  find "$APP_DIR" -mindepth 1 -maxdepth 1 ! -name data -exec rm -rf {} +
  cp -a "$SRC_DIR/backend" "$APP_DIR/backend"
  [[ -d "$SRC_DIR/deploy" ]] && cp -a "$SRC_DIR/deploy" "$APP_DIR/deploy"
  [[ -d "$SRC_DIR/scripts" ]] && cp -a "$SRC_DIR/scripts" "$APP_DIR/scripts"
  [[ -d "$SRC_DIR/docs" ]] && cp -a "$SRC_DIR/docs" "$APP_DIR/docs"
  cp "$SRC_DIR/README.md" "$APP_DIR/README.md" 2>/dev/null || true
  chown -R root:root "$APP_DIR"
  chmod -R a+rX "$APP_DIR"
fi

# ---- environment / secrets (keep existing on upgrade)
ENV_FILE="$ETC_DIR/env"
INITIAL_CRED="$ETC_DIR/initial-admin.txt"
if [[ ! -f "$ENV_FILE" ]]; then
  ADMIN_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')"
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  if [[ "$DRY_RUN" != "1" ]]; then
    cat > "$ENV_FILE" <<EOF
SEO_DB=$DATA_DIR/analytics.db
SEO_SECRET=$SECRET
SEO_ADMIN_USER=admin
SEO_ADMIN_PASSWORD=$ADMIN_PASSWORD
SEO_PUBLIC_URL=https://$DOMAIN
SEO_RETENTION_DAYS=365
SEO_MAX_ROWS_PER_SITE=300000
# IP geolocation: ip2region offline data lives here (auto-downloaded, refreshed every 14 days);
# SEO_GEO_API is only used for IPs the offline data does not know. Set it empty to disable.
SEO_GEO_DIR=$DATA_DIR/geo
SEO_GEO_API=https://ip.lyb-world.com/api/geo?ip={ip}
PYTHONUNBUFFERED=1
EOF
    chmod 600 "$ENV_FILE"
    cat > "$INITIAL_CRED" <<EOF
URL: https://$DOMAIN
username: admin
password: $ADMIN_PASSWORD
(Change the password after first login: Settings -> 修改密码)
EOF
    chmod 600 "$INITIAL_CRED"
  fi
else
  log "Keeping existing environment file: $ENV_FILE"
fi

# ---- systemd service
if [[ "$DRY_RUN" != "1" ]]; then
  cat > /etc/systemd/system/seo-analytics.service <<EOF
[Unit]
Description=Lyb Analytics (self-hosted multi-site web analytics)
After=network.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=/usr/bin/python3 $APP_DIR/backend/app.py --db $DATA_DIR/analytics.db serve --host 127.0.0.1 --port $PORT
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=true
ReadWritePaths=$DATA_DIR

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable seo-analytics >/dev/null
  # quick syntax sanity check before (re)start
  python3 -m py_compile "$APP_DIR/backend/app.py"
  # pre-fetch the IP geolocation data (non-fatal: the service retries in the background)
  install -d -o "$SERVICE_USER" -g "$SERVICE_USER" "$DATA_DIR/geo"
  sudo -u "$SERVICE_USER" env SEO_GEO_DIR="$DATA_DIR/geo" SEO_GEO_API= python3 "$APP_DIR/backend/app.py" \
    --db "$DATA_DIR/analytics.db" backfill-geo --download --offline-only --wait 0 || log "ip2region download failed; will retry in background"
fi

# ---- nginx site
NGINX_CONF="/etc/nginx/sites-available/seo-analytics.conf"
if [[ "$DRY_RUN" != "1" ]]; then
  cat > "$NGINX_CONF" <<EOF
# Lyb Analytics reverse proxy — managed by deploy/install.sh
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    client_max_body_size 64k;
    access_log /var/log/nginx/seo-analytics.access.log;
    error_log  /var/log/nginx/seo-analytics.error.log;

    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_connect_timeout 5s;
        proxy_read_timeout 30s;
    }
}
EOF
  ln -sf "$NGINX_CONF" /etc/nginx/sites-enabled/seo-analytics.conf
  nginx -t
  systemctl reload nginx || systemctl restart nginx
fi

# ---- start & verify
if [[ "$DRY_RUN" != "1" ]]; then
  systemctl restart seo-analytics
  ok=0
  for i in $(seq 1 20); do
    if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then ok=1; break; fi
    sleep 0.5
  done
  [[ "$ok" == "1" ]] || { journalctl -u seo-analytics -n 40 --no-pager || true; die "Service failed health check"; }
fi

# ---- TLS
if [[ "$USE_CERTBOT" == "1" && -n "$EMAIL" && "$DRY_RUN" != "1" ]]; then
  if command -v certbot >/dev/null 2>&1; then
    log "Requesting Let's Encrypt certificate for $DOMAIN…"
    if certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" --redirect --keep-until-expiring >/dev/null 2>&1; then
      systemctl reload nginx
      log "HTTPS enabled"
    else
      warn "certbot failed (DNS not pointing here or port 80 blocked). Site is still available over HTTP."
    fi
  fi
fi

# ---- firewall (best effort)
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  run "ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null"
fi

echo
log "Lyb Analytics installed."
echo "  URL      : https://$DOMAIN  (or http://$DOMAIN if TLS is not enabled yet)"
echo "  Admin    : admin"
if [[ -f "$INITIAL_CRED" ]]; then
  echo "  Password : see $INITIAL_CRED (or /etc/seo-analytics/env on later installs)"
fi
echo "  Data dir : $DATA_DIR/analytics.db"
echo "  Service  : systemctl status seo-analytics"
echo "  Update   : sudo bash $APP_DIR/deploy/update.sh --repo $REPO --branch $BRANCH"
