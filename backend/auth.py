"""Password hashing, sessions, TOTP MFA, lockout and login rate limiting (stdlib only).

Account authentication follows the reference implementation (lyibai/Ip-service,
``app/auth.py``): PBKDF2-SHA256 password hashes, a password strength policy,
RFC 6238 TOTP two-factor authentication with one-time recovery codes, and
per-account lockout after repeated failures.
"""
import base64
import hashlib
import hmac
import os
import secrets
import struct
import time

PBKDF2_ITERATIONS = 210_000
SESSION_COOKIE = "seo_session"
SESSION_TTL = 7 * 24 * 3600
# A password-only session waiting for the second factor lives only briefly.
PENDING_SESSION_TTL = 600
TOTP_ISSUER = "Lyb Analytics"
LOCK_FAILURES = 5
LOCK_SECONDS = 900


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


def password_ok(password):
    """Password policy: at least 8 chars and not all digits / all letters."""
    if not password or len(password) < 8:
        return False, "too_short"
    if password.isdigit() or password.isalpha():
        return False, "too_weak"
    return True, ""


def gen_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_at(secret, counter):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return "%06d" % code


def totp_now(secret, at=None):
    return _totp_at(secret, int((at or time.time()) // 30))


def totp_match(secret, code, window=1, at=None):
    """Return the matching 30-second counter for ``code``, or None."""
    if not secret or not code:
        return None
    code = str(code).strip().replace(" ", "").replace("-", "")
    if not code.isdigit() or len(code) != 6:
        return None
    base = int((at or time.time()) // 30)
    found = None
    for w in range(-window, window + 1):
        if hmac.compare_digest(_totp_at(secret, base + w), code):
            found = base + w
    return found


def verify_totp(secret, code, window=1, at=None):
    return totp_match(secret, code, window, at) is not None


def consume_totp(conn, user_row, code, at=None):
    """Verify a user's TOTP code and mark it used, so it cannot be replayed.

    A code is accepted only if its time step is newer than the last accepted
    one (RFC 6238 section 5.2).
    """
    if not user_row or not user_row["totp_enabled"]:
        return False
    counter = totp_match(user_row["totp_secret"], code, at=at)
    if counter is None:
        return False
    try:
        last = int(user_row["totp_last_counter"] or 0)
    except (IndexError, KeyError):
        last = 0
    if counter <= last:
        return False
    cur = conn.execute(
        "UPDATE users SET totp_last_counter=? WHERE id=? AND totp_last_counter<?",
        (counter, user_row["id"], counter),
    )
    conn.commit()
    return cur.rowcount == 1


def totp_uri(secret, account):
    from urllib.parse import quote
    label = quote(f"{TOTP_ISSUER}:{account}")
    return ("otpauth://totp/%s?secret=%s&issuer=%s&algorithm=SHA1&digits=6&period=30"
            % (label, secret, quote(TOTP_ISSUER)))


def _code_hash(code):
    return hashlib.sha256(("seo-recovery|" + str(code).strip().upper()).encode("utf-8")).hexdigest()


def gen_recovery_codes(conn, user_id, count=10):
    """Replace a user's recovery codes; returns the plaintext codes once."""
    conn.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
    codes = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()
        code = f"{raw[:4]}-{raw[4:]}"
        codes.append(code)
        conn.execute("INSERT INTO recovery_codes(user_id, code_hash) VALUES(?,?)", (user_id, _code_hash(code)))
    conn.commit()
    return codes


def use_recovery_code(conn, user_id, code):
    h = _code_hash(code)
    row = conn.execute(
        "SELECT id FROM recovery_codes WHERE user_id=? AND code_hash=? AND used=0", (user_id, h)
    ).fetchone()
    if not row:
        return False
    conn.execute("UPDATE recovery_codes SET used=1 WHERE id=?", (row["id"],))
    conn.commit()
    return True


_DUMMY_HASH = None


def _dummy_hash():
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def verify_credentials(conn, username, password):
    """Check username/password with DB-backed lockout (5 failures -> 15 min).

    Unknown usernames still run a full PBKDF2 check so response time does not
    reveal which accounts exist.
    """
    now = int(time.time())
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not row:
        verify_password(password, _dummy_hash())
        return None, "invalid_credentials"
    if row["locked_until"] and row["locked_until"] > now:
        return None, "locked"
    if not verify_password(password, row["password_hash"]):
        fails = int(row["failed_logins"] or 0) + 1
        locked = now + LOCK_SECONDS if fails >= LOCK_FAILURES else 0
        conn.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?", (fails, locked, row["id"]))
        conn.commit()
        return None, "invalid_credentials"
    conn.execute("UPDATE users SET failed_logins=0, locked_until=0, last_login=? WHERE id=?", (now, row["id"]))
    conn.commit()
    return row, None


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


def create_session(conn, user_id, ip="", user_agent="", mfa_ok=1):
    token = new_session_token()
    now = int(time.time())
    ttl = SESSION_TTL if mfa_ok else PENDING_SESSION_TTL
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at, ip, user_agent, mfa_ok) VALUES(?,?,?,?,?,?,?)",
        (token_hash(token), user_id, now, now + ttl, (ip or "")[:64], (user_agent or "")[:200], 1 if mfa_ok else 0),
    )
    conn.commit()
    return token


def get_session(conn, token):
    """Return {"user": {...}, "mfa_ok": bool} for a valid session, else None."""
    if not token:
        return None
    row = conn.execute(
        """SELECT s.user_id, s.expires_at, s.mfa_ok, u.username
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
    return {"user": {"id": row["user_id"], "username": row["username"]}, "mfa_ok": bool(row["mfa_ok"])}


def get_session_user(conn, token, require_mfa=True):
    sess = get_session(conn, token)
    if not sess:
        return None
    if require_mfa and not sess["mfa_ok"]:
        return None
    return sess["user"]


def upgrade_session(conn, token, user_id, ip="", user_agent=""):
    """Second factor passed: drop the pending session and issue a fresh token.

    Rotating the token prevents session fixation of the half-authenticated
    session.
    """
    delete_session(conn, token)
    return create_session(conn, user_id, ip, user_agent, mfa_ok=1)


def revoke_other_sessions(conn, user_id, keep_token=None):
    """Sign out every other device after a security-relevant change."""
    if keep_token:
        conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (user_id, token_hash(keep_token)))
    else:
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.commit()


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
