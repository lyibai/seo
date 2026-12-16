"""Password hashing, session cookies and login rate limiting (stdlib only)."""
import base64
import hashlib
import hmac
import os
import secrets
import time

PBKDF2_ITERATIONS = 210_000
SESSION_COOKIE = "seo_session"
SESSION_TTL = 7 * 24 * 3600


def hash_password(password, iterations=PBKDF2_ITERATIONS):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"),
    )


def verify_password(password, stored):
    try:
        algo, iters, salt_b64, hash_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_session_token():
    return secrets.token_urlsafe(32)


def parse_cookies(header):
    out = {}
    if not header:
        return out
    for part in header.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def create_session(conn, user_id, ip="", user_agent=""):
    token = new_session_token()
    now = int(time.time())
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at, ip, user_agent) VALUES(?,?,?,?,?,?)",
        (token_hash(token), user_id, now, now + SESSION_TTL, ip[:64], user_agent[:200]),
    )
    conn.commit()
    return token


def get_session_user(conn, token):
    if not token:
        return None
    row = conn.execute(
        """SELECT s.user_id, s.expires_at, u.username
           FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash=?""",
        (token_hash(token),),
    ).fetchone()
    if not row:
        return None
    if row["expires_at"] < int(time.time()):
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
        conn.commit()
        return None
    return {"id": row["user_id"], "username": row["username"]}


def delete_session(conn, token):
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
        conn.commit()


def purge_expired_sessions(conn):
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (int(time.time()),))
    conn.commit()


def ensure_admin(conn, username=None, password=None, admin_file=None):
    """Create the initial admin account when the users table is empty."""
    exists = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    if exists:
        return None
    username = username or os.environ.get("SEO_ADMIN_USER") or "admin"
    password = password or os.environ.get("SEO_ADMIN_PASSWORD")
    generated = False
    if not password:
        password = secrets.token_urlsafe(12)
        generated = True
    now = int(time.time())
    conn.execute(
        "INSERT INTO users(username, password_hash, created_at, updated_at) VALUES(?,?,?,?)",
        (username, hash_password(password), now, now),
    )
    conn.commit()
    if generated and admin_file:
        try:
            os.makedirs(os.path.dirname(admin_file), exist_ok=True)
            with open(admin_file, "w", encoding="utf-8") as f:
                f.write(f"username={username}\npassword={password}\n")
            try:
                os.chmod(admin_file, 0o600)
            except Exception:
                pass
        except Exception:
            pass
    return {"username": username, "password": password, "generated": generated}


class LoginLimiter:
    """Simple in-memory failed-login limiter: 8 failures per IP per 15 minutes."""

    def __init__(self, max_failures=8, window=900):
        self.max_failures = max_failures
        self.window = window
        self.failures = {}

    def _prune(self, now):
        stale = [k for k, v in self.failures.items() if now - v[0] > self.window]
        for k in stale:
            self.failures.pop(k, None)

    def blocked(self, key):
        now = time.time()
        self._prune(now)
        rec = self.failures.get(key)
        if not rec:
            return False
        ts, count = rec
        return now - ts <= self.window and count >= self.max_failures

    def fail(self, key):
        now = time.time()
        ts, count = self.failures.get(key, (now, 0))
        if now - ts > self.window:
            ts, count = now, 0
        self.failures[key] = (ts, count + 1)

    def reset(self, key):
        self.failures.pop(key, None)


class RateLimiter:
    """Per-key token bucket for public ingest endpoints."""

    def __init__(self, rate=180, burst=60):
        self.rate = rate
        self.burst = burst
        self.buckets = {}

    def allow(self, key):
        now = time.time()
        tokens, last = self.buckets.get(key, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) * self.rate)
        if tokens < 1:
            self.buckets[key] = (tokens, now)
            return False
        self.buckets[key] = (tokens - 1, now)
        if len(self.buckets) > 20000:
            self.buckets.clear()
        return True
