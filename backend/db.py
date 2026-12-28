"""SQLite storage layer for Lyb Analytics (stdlib only)."""
import json
import os
import secrets
import sqlite3
import string
import time

SCHEMA_VERSION = 8

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=OFF;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    totp_secret   TEXT NOT NULL DEFAULT '',
    totp_enabled  INTEGER NOT NULL DEFAULT 0,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until  INTEGER NOT NULL DEFAULT 0,
    last_login    INTEGER,
    totp_last_counter INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    ip         TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    mfa_ok     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS recovery_codes (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id   INTEGER NOT NULL,
    code_hash TEXT NOT NULL,
    used      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ai_pending (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    actions    TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS passkeys (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    credential_id TEXT NOT NULL UNIQUE,
    public_key    TEXT NOT NULL,
    alg           INTEGER NOT NULL,
    sign_count    INTEGER NOT NULL DEFAULT 0,
    name          TEXT NOT NULL DEFAULT '',
    transports    TEXT NOT NULL DEFAULT '',
    created_at    INTEGER NOT NULL,
    last_used_at  INTEGER NOT NULL DEFAULT 0,
    aaguid        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sites (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    domain     TEXT NOT NULL,
    aliases    TEXT NOT NULL DEFAULT '',
    token      TEXT NOT NULL UNIQUE,
    timezone   TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    archived   INTEGER NOT NULL DEFAULT 0,
    settings   TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS pageviews (
    id          TEXT PRIMARY KEY,
    site_id     TEXT NOT NULL,
    ts          INTEGER NOT NULL,
    visitor_id  TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    path        TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    hostname    TEXT NOT NULL DEFAULT '',
    referrer    TEXT NOT NULL DEFAULT '',
    ref_host    TEXT NOT NULL DEFAULT '',
    channel     TEXT NOT NULL DEFAULT 'Direct',
    country     TEXT NOT NULL DEFAULT '',
    region      TEXT NOT NULL DEFAULT '',
    city        TEXT NOT NULL DEFAULT '',
    isp         TEXT NOT NULL DEFAULT '',
    device      TEXT NOT NULL DEFAULT 'desktop',
    browser     TEXT NOT NULL DEFAULT 'Other',
    os          TEXT NOT NULL DEFAULT 'Other',
    screen      TEXT NOT NULL DEFAULT '',
    lang        TEXT NOT NULL DEFAULT '',
    utm_source  TEXT NOT NULL DEFAULT '',
    utm_medium  TEXT NOT NULL DEFAULT '',
    utm_campaign TEXT NOT NULL DEFAULT '',
    utm_term    TEXT NOT NULL DEFAULT '',
    utm_content TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    engaged     INTEGER NOT NULL DEFAULT 0,
    ip          TEXT NOT NULL DEFAULT '',
    ua          TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'direct',
    is_bot      INTEGER NOT NULL DEFAULT 0,
    is_new      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id    TEXT NOT NULL,
    ts         INTEGER NOT NULL,
    visitor_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    name       TEXT NOT NULL,
    path       TEXT NOT NULL DEFAULT '',
    props      TEXT NOT NULL DEFAULT '',
    country    TEXT NOT NULL DEFAULT '',
    device     TEXT NOT NULL DEFAULT '',
    browser    TEXT NOT NULL DEFAULT '',
    ip         TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS geo_cache (
    ip      TEXT PRIMARY KEY,
    country TEXT NOT NULL DEFAULT '',
    region  TEXT NOT NULL DEFAULT '',
    city    TEXT NOT NULL DEFAULT '',
    isp     TEXT NOT NULL DEFAULT '',
    source  TEXT NOT NULL DEFAULT '',
    ts      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS goals (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id    TEXT NOT NULL,
    name       TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'page',
    match      TEXT NOT NULL DEFAULT 'exact',
    value      TEXT NOT NULL,
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS funnels (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id    TEXT NOT NULL,
    name       TEXT NOT NULL,
    steps      TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS perf (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id   TEXT NOT NULL,
    ts        INTEGER NOT NULL,
    pv_id     TEXT NOT NULL DEFAULT '',
    path      TEXT NOT NULL DEFAULT '',
    ttfb      INTEGER,
    fcp       INTEGER,
    lcp       INTEGER,
    inp       INTEGER,
    cls       INTEGER,
    load_ms   INTEGER,
    device    TEXT NOT NULL DEFAULT '',
    browser   TEXT NOT NULL DEFAULT '',
    country   TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS errors (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id   TEXT NOT NULL,
    ts        INTEGER NOT NULL,
    kind      TEXT NOT NULL DEFAULT 'js',
    path      TEXT NOT NULL DEFAULT '',
    message   TEXT NOT NULL DEFAULT '',
    source    TEXT NOT NULL DEFAULT '',
    line      INTEGER NOT NULL DEFAULT 0,
    col       INTEGER NOT NULL DEFAULT 0,
    fp        TEXT NOT NULL DEFAULT '',
    referrer  TEXT NOT NULL DEFAULT '',
    browser   TEXT NOT NULL DEFAULT '',
    os        TEXT NOT NULL DEFAULT '',
    device    TEXT NOT NULL DEFAULT '',
    visitor_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    site_id     TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL,
    threshold   REAL NOT NULL DEFAULT 50,
    window_h    INTEGER NOT NULL DEFAULT 1,
    min_base    INTEGER NOT NULL DEFAULT 20,
    cooldown_h  INTEGER NOT NULL DEFAULT 6,
    channels    TEXT NOT NULL DEFAULT '[]',
    enabled     INTEGER NOT NULL DEFAULT 1,
    last_fired  INTEGER NOT NULL DEFAULT 0,
    last_state  TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS alert_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id  INTEGER NOT NULL,
    ts        INTEGER NOT NULL,
    site_id   TEXT NOT NULL DEFAULT '',
    title     TEXT NOT NULL DEFAULT '',
    detail    TEXT NOT NULL DEFAULT '',
    delivery  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS reports (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        INTEGER NOT NULL,
    period    TEXT NOT NULL DEFAULT 'weekly',
    start     INTEGER NOT NULL,
    end       INTEGER NOT NULL,
    site_id   TEXT NOT NULL DEFAULT '',
    title     TEXT NOT NULL DEFAULT '',
    content   TEXT NOT NULL DEFAULT '',
    ai_summary TEXT NOT NULL DEFAULT '',
    delivery  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS audit_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     INTEGER NOT NULL,
    actor  TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
"""

INDEXES = """
CREATE INDEX IF NOT EXISTS idx_pv_site_ts ON pageviews(site_id, ts);
CREATE INDEX IF NOT EXISTS idx_pv_site_path ON pageviews(site_id, path, ts);
CREATE INDEX IF NOT EXISTS idx_pv_site_visitor ON pageviews(site_id, visitor_id, ts);
CREATE INDEX IF NOT EXISTS idx_pv_site_session ON pageviews(site_id, session_id, ts);
CREATE INDEX IF NOT EXISTS idx_pv_ts ON pageviews(ts);
CREATE INDEX IF NOT EXISTS idx_pv_ip ON pageviews(ip);
CREATE INDEX IF NOT EXISTS idx_pv_nogeo ON pageviews(country, ip);
CREATE INDEX IF NOT EXISTS idx_ev_site_ts ON events(site_id, ts);
CREATE INDEX IF NOT EXISTS idx_ev_site_name ON events(site_id, name, ts);
CREATE INDEX IF NOT EXISTS idx_goals_site ON goals(site_id);
CREATE INDEX IF NOT EXISTS idx_funnels_site ON funnels(site_id);
CREATE INDEX IF NOT EXISTS idx_perf_site_ts ON perf(site_id, ts);
CREATE INDEX IF NOT EXISTS idx_err_site_ts ON errors(site_id, ts);
CREATE INDEX IF NOT EXISTS idx_err_site_fp ON errors(site_id, fp, ts);
CREATE INDEX IF NOT EXISTS idx_alert_ev_ts ON alert_events(ts);
CREATE INDEX IF NOT EXISTS idx_reports_ts ON reports(ts);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_passkeys_user ON passkeys(user_id);
CREATE INDEX IF NOT EXISTS idx_ai_pending_user ON ai_pending(user_id);
"""

# Idempotent additive migrations: existing databases are upgraded in place.
MIGRATIONS = {
    "users": [
        ("totp_secret", "TEXT NOT NULL DEFAULT ''"),
        ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ("failed_logins", "INTEGER NOT NULL DEFAULT 0"),
        ("locked_until", "INTEGER NOT NULL DEFAULT 0"),
        ("last_login", "INTEGER"),
        ("totp_last_counter", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "passkeys": [
        ("aaguid", "TEXT NOT NULL DEFAULT ''"),
    ],
    "sessions": [
        ("mfa_ok", "INTEGER NOT NULL DEFAULT 1"),
    ],
    "pageviews": [
        ("ip", "TEXT NOT NULL DEFAULT ''"),
        ("ua", "TEXT NOT NULL DEFAULT ''"),
        ("source_type", "TEXT NOT NULL DEFAULT 'direct'"),
        ("is_bot", "INTEGER NOT NULL DEFAULT 0"),
        ("is_new", "INTEGER NOT NULL DEFAULT 0"),
        ("isp", "TEXT NOT NULL DEFAULT ''"),
    ],
    "events": [
        ("ip", "TEXT NOT NULL DEFAULT ''"),
    ],
}

SITE_ID_ALPHABET = string.ascii_lowercase + string.digits


def default_db_path():
    return os.environ.get("SEO_DB") or os.path.join(
        os.environ.get("SEO_DATA_DIR") or os.path.join(os.getcwd(), "data"),
        "analytics.db",
    )


def connect(path=None):
    path = path or default_db_path()
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(path=None):
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        migrate(conn)
        conn.executescript(INDEXES)
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        conn.commit()
    finally:
        conn.close()


def migrate(conn):
    """Add missing columns to pre-existing tables without touching stored rows."""
    for table, columns in MIGRATIONS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if not existing:
            continue
        for name, ddl in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def new_site_id(conn):
    for _ in range(20):
        sid = "".join(secrets.choice(SITE_ID_ALPHABET) for _ in range(8))
        row = conn.execute("SELECT 1 FROM sites WHERE id=?", (sid,)).fetchone()
        if not row:
            return sid
    raise RuntimeError("cannot allocate site id")


def new_site_token():
    return "wa_" + secrets.token_hex(12)


def row_to_site(row):
    if row is None:
        return None
    d = dict(row)
    d["aliases"] = [a.strip() for a in (d.get("aliases") or "").split(",") if a.strip()]
    try:
        d["settings"] = json.loads(d.get("settings") or "{}")
    except Exception:
        d["settings"] = {}
    d["archived"] = bool(d.get("archived"))
    return d


def get_site_by_id(conn, site_id):
    return row_to_site(conn.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone())


def get_site_by_token(conn, token):
    return row_to_site(conn.execute("SELECT * FROM sites WHERE token=?", (token,)).fetchone())


def site_domains(site):
    """All domains (primary + aliases) a tracker may legitimately be loaded on."""
    out = []
    for d in [site.get("domain")] + list(site.get("aliases") or []):
        if d:
            out.append(normalize_host(d))
    return [d for d in out if d]


def normalize_host(value):
    if not value:
        return ""
    v = value.strip().lower()
    if "://" in v:
        v = v.split("://", 1)[1]
    v = v.split("/", 1)[0]
    v = v.split("?", 1)[0]
    v = v.rsplit("@", 1)[-1]
    # strip port (keep bracketed ipv6 basic support)
    if v.startswith("["):
        v = v.split("]", 1)[0].lstrip("[")
    elif v.count(":") == 1:
        v = v.split(":", 1)[0]
    if v.startswith("www."):
        v = v[4:]
    return v.strip(".")


def audit(conn, action, actor="", detail=""):
    try:
        conn.execute(
            "INSERT INTO audit_log(ts, actor, action, detail) VALUES(?,?,?,?)",
            (int(time.time()), actor, action, detail[:1000]),
        )
    except Exception:
        pass
