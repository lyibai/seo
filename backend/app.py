#!/usr/bin/env python3
"""Lyb Analytics — self-hosted multi-site web analytics.

Zero-dependency Python 3.9+ backend: SQLite + ThreadingHTTPServer + a prebuilt Vue SPA.
Run:  python3 backend/app.py serve --host 127.0.0.1 --port 8787 --db data/analytics.db
"""
import argparse
import base64
import csv
import gzip
import io
import json
import mimetypes
import os
import re
import secrets
import signal
import threading
import sqlite3
import sys
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/x-icon", ".ico")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ai as ai_module  # noqa: E402
import auth  # noqa: E402
import webauthn  # noqa: E402
from auth import (  # noqa: E402
    LoginLimiter,
    RateLimiter,
    SESSION_COOKIE,
    SESSION_TTL,
    PENDING_SESSION_TTL,
    LOCK_FAILURES,
    create_session,
    delete_session,
    ensure_admin,
    gen_recovery_codes,
    gen_totp_secret,
    get_session,
    get_session_user,
    hash_password,
    password_ok,
    purge_expired_sessions,
    upgrade_session,
    revoke_other_sessions,
    consume_totp,
    totp_match,
    totp_uri,
    use_recovery_code,
    verify_credentials,
    verify_password,
)
from collector import (  # noqa: E402
    GeoResolver,
    MAX_BATCH_HITS,
    MAX_BATCH_PAYLOAD,
    MAX_PAYLOAD,
    build_event,
    build_pageview,
    clean_text,
    client_ip,
    excluded_by_settings,
    get_header,
    now_ts,
    same_origin_or_allowed,
)
from db import (  # noqa: E402
    audit,
    connect,
    default_db_path,
    get_site_by_id,
    get_site_by_token,
    init_db,
    new_site_id,
    new_site_token,
    normalize_host,
    row_to_site,
)
from stats import build_stats, prune_data, resolve_range, site_activity, visitor_journey, visits_page  # noqa: E402
from ua import is_bot  # noqa: E402
from geo import backfill as geo_backfill  # noqa: E402
import insights  # noqa: E402
import notify  # noqa: E402
from insights import clear_site_diagnostics  # noqa: E402
import ipaddress  # noqa: E402

VERSION = "1.0.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
TRACKER_FILE = os.path.join(BASE_DIR, "tracker.js")
MAX_EXPORT_ROWS = 100_000
# Request bodies are limited in one place (_handle); every path not listed gets MAX_PAYLOAD.
BODY_LIMITS = {"/api/ai/upload": 16 * 1024 * 1024, "/api/collect/batch": MAX_BATCH_PAYLOAD}

ALLOW_ANY_ORIGIN = os.environ.get("SEO_ALLOW_ANY_ORIGIN", "") in ("1", "true", "yes")

login_limiter = LoginLimiter()
collect_limiter = RateLimiter(rate=240, burst=80)
batch_limiter = RateLimiter(rate=6000, burst=2000)
# Per-username limit mirrors the DB lockout, so unknown usernames behave the same as real ones.
login_limiter_user = LoginLimiter(max_failures=LOCK_FAILURES, window=900)


class AttemptLimiter:
    """N failed step-up verifications per user within a window -> locked."""

    def __init__(self, max_failures=5, window=600):
        self.max_failures = max_failures
        self.window = window
        self._fails = {}
        self._lock = threading.Lock()

    def _recent(self, key):
        now = time.time()
        items = [t for t in self._fails.get(key, []) if now - t < self.window]
        self._fails[key] = items
        return items

    def allow(self, key):
        with self._lock:
            return len(self._recent(key)) < self.max_failures

    def fail(self, key):
        with self._lock:
            self._recent(key).append(time.time())

    def reset(self, key):
        with self._lock:
            self._fails.pop(key, None)


ai_confirm_limiter = AttemptLimiter()
# Second-factor attempts during login (per user): 5 failures in 15 minutes
# kill the pending session and force a fresh password login.
mfa_login_limiter = AttemptLimiter(5, 900)
# Re-verification inside a signed-in session (current password, TOTP/recovery
# code for disabling MFA or regenerating codes): 5 failures in 15 minutes.
sensitive_limiter = AttemptLimiter(5, 900)


def _session_token(ctx):
    return auth.parse_cookies(ctx["headers"].get("Cookie", "")).get(SESSION_COOKIE)


def _user_agent(ctx):
    return ctx["headers"].get("User-Agent", "") or ""

_geo = None


def geo_resolver(db_path=None):
    global _geo
    if _geo is None:
        _geo = GeoResolver(db_path=db_path)
    elif db_path and not _geo.service.db_path:
        _geo.service.bind_db(db_path)
    return _geo


def get_secret(conn):
    env_secret = os.environ.get("SEO_SECRET")
    if env_secret:
        return env_secret
    row = conn.execute("SELECT value FROM meta WHERE key='secret'").fetchone()
    if row:
        return row["value"]
    val = secrets.token_urlsafe(32)
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('secret', ?)", (val,))
    conn.commit()
    return val


class ApiError(Exception):
    def __init__(self, status, message, code="error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


# --------------------------------------------------------------------------- routes

ROUTES = []


def route(method, pattern, auth_required=True):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), auth_required, fn))
        return fn
    return deco


def query_param(qs, name, default=""):
    vals = qs.get(name)
    if not vals:
        return default
    return vals[0]


@route("GET", r"/api/health", False)
def api_health(ctx):
    return {
        "ok": True,
        "version": VERSION,
        "time": now_ts(),
        "name": "Lyb Analytics",
    }


@route("GET", r"/api/auth/me", False)
def api_me(ctx):
    if not ctx["user"]:
        return {"user": None, "mfa_required": bool(ctx.get("mfa_required"))}
    return {"user": ctx["user"]}


@route("POST", r"/api/auth/login", False)
def api_login(ctx):
    body = ctx["json"]()
    username = clean_text(body.get("username"), 64)
    password = str(body.get("password") or "")
    ip = ctx["ip"]
    if login_limiter.blocked(ip) or login_limiter_user.blocked(username):
        raise ApiError(429, "尝试过于频繁，请 15 分钟后再试", "rate_limited")
    conn = ctx["conn"]
    row, err = verify_credentials(conn, username, password)
    if row is None:
        login_limiter.fail(ip)
        login_limiter_user.fail(username)
        audit(conn, "login_locked" if err == "locked" else "login_failed", username, ip)
        conn.commit()
        if err == "locked":
            # Same answer as the generic limiter, so a locked account cannot be
            # told apart from a username that does not exist.
            raise ApiError(429, "尝试过于频繁，请 15 分钟后再试", "rate_limited")
        raise ApiError(401, "用户名或密码错误", "invalid_credentials")
    login_limiter.reset(ip)
    login_limiter_user.reset(username)
    purge_expired_sessions(conn)
    mfa = bool(row["totp_enabled"])
    old = _session_token(ctx)
    if old:
        delete_session(conn, old)
    token = create_session(conn, row["id"], ip, _user_agent(ctx), mfa_ok=0 if mfa else 1)
    audit(conn, "login_password_ok" if mfa else "login", username, ip)
    conn.commit()
    ctx["set_cookie"] = make_cookie(token, ctx["is_https"], PENDING_SESSION_TTL if mfa else SESSION_TTL)
    if mfa:
        return {"mfa_required": True}
    return {"user": {"id": row["id"], "username": row["username"]}}


@route("POST", r"/api/auth/mfa/verify", False)
def api_mfa_verify(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    token = _session_token(ctx)
    sess = get_session(conn, token)
    if not sess:
        raise ApiError(401, "登录已超时，请重新输入密码", "unauthorized")
    if sess["mfa_ok"]:
        return {"user": sess["user"]}
    uid = sess["user"]["id"]
    _mfa_guard(ctx, conn, token, uid)
    row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    code = str(body.get("code") or "").strip()
    if not consume_totp(conn, row, code):
        if code and use_recovery_code(conn, uid, code):
            audit(conn, "mfa_recovery_used", row["username"], ctx["ip"])
            conn.commit()
        else:
            _mfa_failed(ctx, conn, token, uid, row["username"], "totp")
            raise ApiError(401, "验证码不正确或已过期", "bad_code")
    mfa_login_limiter.reset(uid)
    new_token = upgrade_session(conn, token, uid, ctx["ip"], _user_agent(ctx))
    audit(conn, "mfa_verified", row["username"], ctx["ip"])
    conn.commit()
    ctx["set_cookie"] = make_cookie(new_token, ctx["is_https"], SESSION_TTL)
    return {"user": sess["user"]}


def _mfa_guard(ctx, conn, token, uid):
    if not mfa_login_limiter.allow(uid) or login_limiter.blocked(ctx["ip"]):
        delete_session(conn, token)
        ctx["set_cookie"] = make_cookie("", ctx["is_https"], 0)
        raise ApiError(429, "验证失败次数过多，请 15 分钟后重新登录", "too_many_attempts")


def _mfa_failed(ctx, conn, token, uid, username, method):
    mfa_login_limiter.fail(uid)
    login_limiter.fail(ctx["ip"])
    audit(conn, "mfa_failed", username, f"method={method} ip={ctx['ip']}")
    conn.commit()
    if not mfa_login_limiter.allow(uid):
        delete_session(conn, token)
        ctx["set_cookie"] = make_cookie("", ctx["is_https"], 0)
        raise ApiError(429, "验证失败次数过多，请 15 分钟后重新登录", "too_many_attempts")


@route("POST", r"/api/auth/logout", False)
def api_logout(ctx):
    conn = ctx["conn"]
    delete_session(conn, _session_token(ctx))
    ctx["set_cookie"] = make_cookie("", ctx["is_https"], 0)
    return {"ok": True}


@route("POST", r"/api/auth/password")
def api_change_password(ctx):
    body = ctx["json"]()
    current = str(body.get("current_password") or "")
    new = str(body.get("new_password") or "")
    ok, why = password_ok(new)
    if not ok:
        if why == "too_weak":
            raise ApiError(400, "新密码不能是纯数字或纯字母，请混合字母与数字", "weak_password")
        raise ApiError(400, "新密码至少 8 位", "weak_password")
    conn = ctx["conn"]
    _sensitive_guard(ctx)
    row = conn.execute("SELECT * FROM users WHERE id=?", (ctx["user"]["id"],)).fetchone()
    if not row or not verify_password(current, row["password_hash"]):
        _sensitive_failed(ctx, "change_password")
        raise ApiError(400, "当前密码不正确", "invalid_password")
    if new == current:
        raise ApiError(400, "新密码不能与当前密码相同", "same_password")
    conn.execute(
        "UPDATE users SET password_hash=?, updated_at=? WHERE id=?",
        (hash_password(new), now_ts(), row["id"]),
    )
    # invalidate other sessions
    conn.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
    conn.commit()
    audit(conn, "change_password", ctx["user"]["username"], ctx["ip"])
    conn.commit()
    sensitive_limiter.reset(ctx["user"]["id"])
    ctx["set_cookie"] = make_cookie("", ctx["is_https"], 0)
    return {"ok": True, "reauth": True}


def _sensitive_guard(ctx):
    if not sensitive_limiter.allow(ctx["user"]["id"]):
        raise ApiError(429, "验证失败次数过多，请 15 分钟后再试", "too_many_attempts")


def _sensitive_failed(ctx, action):
    sensitive_limiter.fail(ctx["user"]["id"])
    conn = ctx["conn"]
    audit(conn, "reverify_failed", ctx["user"]["username"], f"action={action} ip={ctx['ip']}")
    conn.commit()


@route("POST", r"/api/auth/mfa/setup")
def api_mfa_setup(ctx):
    conn = ctx["conn"]
    username = ctx["user"]["username"]
    secret = gen_totp_secret()
    return {"secret": secret, "uri": totp_uri(secret, username)}


@route("POST", r"/api/auth/mfa/enable")
def api_mfa_enable(ctx):
    body = ctx["json"]()
    secret = str(body.get("secret") or "").strip().upper()
    code = str(body.get("code") or "").strip()
    conn = ctx["conn"]
    cur = conn.execute("SELECT totp_enabled FROM users WHERE id=?", (ctx["user"]["id"],)).fetchone()
    if cur and cur["totp_enabled"]:
        # Replacing an active authenticator must go through "disable" first,
        # which asks for the current code.
        raise ApiError(400, "两步验证已开启；如需更换验证器，请先关闭再重新绑定", "mfa_already_enabled")
    if not secret or len(secret) < 16 or not re.fullmatch(r"[A-Z2-7]+", secret):
        raise ApiError(400, "密钥格式不正确，请重新开始绑定", "bad_secret")
    counter = totp_match(secret, code)
    if counter is None:
        raise ApiError(400, "验证码不正确", "bad_code")
    conn.execute("UPDATE users SET totp_secret=?, totp_enabled=1, totp_last_counter=?, updated_at=? WHERE id=?",
                 (secret, counter, now_ts(), ctx["user"]["id"]))
    conn.commit()
    codes = gen_recovery_codes(conn, ctx["user"]["id"])
    revoke_other_sessions(conn, ctx["user"]["id"], _session_token(ctx))
    audit(conn, "mfa_enabled", ctx["user"]["username"], ctx["ip"])
    conn.commit()
    return {"ok": True, "recovery_codes": codes}


@route("POST", r"/api/auth/mfa/disable")
def api_mfa_disable(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    row = conn.execute("SELECT * FROM users WHERE id=?", (ctx["user"]["id"],)).fetchone()
    code = str(body.get("code") or "").strip()
    _sensitive_guard(ctx)
    if row["totp_enabled"] and not (consume_totp(conn, row, code) or (code and use_recovery_code(conn, row["id"], code))):
        _sensitive_failed(ctx, "mfa_disable")
        raise ApiError(400, "验证码不正确", "bad_code")
    sensitive_limiter.reset(row["id"])
    conn.execute("UPDATE users SET totp_secret='', totp_enabled=0, updated_at=? WHERE id=?", (now_ts(), row["id"]))
    conn.execute("DELETE FROM recovery_codes WHERE user_id=?", (row["id"],))
    conn.commit()
    revoke_other_sessions(conn, row["id"], _session_token(ctx))
    audit(conn, "mfa_disabled", ctx["user"]["username"], ctx["ip"])
    conn.commit()
    return {"ok": True}


@route("POST", r"/api/auth/mfa/recovery")
def api_mfa_recovery(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    row = conn.execute("SELECT * FROM users WHERE id=?", (ctx["user"]["id"],)).fetchone()
    if not row["totp_enabled"]:
        raise ApiError(400, "尚未开启两步验证", "mfa_not_enabled")
    code = str(body.get("code") or "").strip()
    _sensitive_guard(ctx)
    if not consume_totp(conn, row, code):
        _sensitive_failed(ctx, "mfa_recovery")
        raise ApiError(400, "验证码不正确", "bad_code")
    sensitive_limiter.reset(row["id"])
    codes = gen_recovery_codes(conn, row["id"])
    audit(conn, "mfa_recovery_regenerated", ctx["user"]["username"], ctx["ip"])
    conn.commit()
    return {"ok": True, "recovery_codes": codes}


@route("GET", r"/api/auth/security")
def api_security_status(ctx):
    conn = ctx["conn"]
    row = conn.execute("SELECT totp_enabled FROM users WHERE id=?", (ctx["user"]["id"],)).fetchone()
    left = conn.execute(
        "SELECT COUNT(*) AS c FROM recovery_codes WHERE user_id=? AND used=0", (ctx["user"]["id"],)
    ).fetchone()["c"]
    pks = conn.execute(
        "SELECT COUNT(*) AS c FROM passkeys WHERE user_id=?", (ctx["user"]["id"],)
    ).fetchone()["c"]
    return {
        "totp_enabled": bool(row and row["totp_enabled"]),
        "recovery_codes_left": left,
        "passkeys": pks,
    }


# --------------------------------------------------------------------------- passkeys (WebAuthn)

def _rp_context(ctx):
    """Derive WebAuthn rpId and origin from the request host (or env override)."""
    host = (get_header(ctx["headers"], "Host", "") or "").strip().lower().split(",")[0].strip()
    hostname = host
    if hostname.startswith("["):
        hostname = hostname.split("]", 1)[0].lstrip("[")
    elif hostname.count(":") == 1:
        hostname = hostname.split(":", 1)[0]
    rp_id = os.environ.get("SEO_RP_ID") or hostname or "seo.lyb-world.com"
    origin = os.environ.get("SEO_ORIGIN") or (("https" if ctx["is_https"] else "http") + "://" + host)
    return origin, rp_id


@route("GET", r"/api/auth/passkeys")
def api_passkeys_list(ctx):
    rows = ctx["conn"].execute(
        "SELECT id, credential_id, name, alg, transports, aaguid, created_at, last_used_at "
        "FROM passkeys WHERE user_id=? ORDER BY id",
        (ctx["user"]["id"],),
    ).fetchall()
    _, rp_id = _rp_context(ctx)
    items = []
    for r in rows:
        d = dict(r)
        d["provider"] = webauthn.provider_name(d.get("aaguid"))
        items.append(d)
    # rp_id / user_handle / credential ids let the browser sync the device's
    # passkey list with the server (WebAuthn Signal API) and drop stale ones.
    return {"passkeys": items, "rp_id": rp_id, "user_handle": _user_handle(ctx["user"]["id"])}


def _user_handle(user_id):
    return base64.urlsafe_b64encode(str(user_id).encode("utf-8")).decode("ascii").rstrip("=")


@route("POST", r"/api/auth/passkeys/register/options")
def api_passkey_register_options(ctx):
    user = ctx["user"]
    conn = ctx["conn"]
    origin, rp_id = _rp_context(ctx)
    rows = conn.execute(
        "SELECT credential_id, transports FROM passkeys WHERE user_id=?", (user["id"],)
    ).fetchall()
    exclude = []
    for r in rows:
        item = {"type": "public-key", "id": r["credential_id"]}
        transports = [t for t in (r["transports"] or "").split(",") if t]
        if transports:
            item["transports"] = transports
        exclude.append(item)
    challenge = webauthn.challenges.issue("register", user_id=user["id"], origin=origin, rp_id=rp_id)
    return {
        "challenge": challenge,
        "rp": {"id": rp_id, "name": "Lyb Analytics"},
        "user": {
            "id": _user_handle(user["id"]),
            "name": user["username"],
            "displayName": user["username"],
        },
        "pubKeyCredParams": [{"type": "public-key", "alg": -7}, {"type": "public-key", "alg": -257}],
        "timeout": 60000,
        "attestation": "none",
        "authenticatorSelection": {
            "residentKey": "required",
            "requireResidentKey": True,
            "userVerification": "preferred",
        },
        "excludeCredentials": exclude,
    }


@route("POST", r"/api/auth/passkeys/register")
def api_passkey_register(ctx):
    body = ctx["json"]()
    credential = body.get("credential")
    try:
        client = webauthn.read_client_data(credential)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_passkey")
    challenge = str(client.get("challenge") or "")
    rec = webauthn.challenges.consume(challenge, "register")
    if not rec or rec.get("user_id") != ctx["user"]["id"]:
        raise ApiError(400, "通行密钥注册已超时，请重试", "passkey_expired")
    try:
        data = webauthn.verify_registration(credential, rec["origin"], rec["rp_id"], challenge)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_passkey")
    conn = ctx["conn"]
    exists = conn.execute(
        "SELECT id FROM passkeys WHERE credential_id=?", (data["credential_id"],)
    ).fetchone()
    if exists:
        raise ApiError(409, "这个通行密钥已经登记过了，可以直接使用", "passkey_exists")
    now = now_ts()
    provider = webauthn.provider_name(data["aaguid"])
    name = clean_text(body.get("name"), 60) or "通行密钥"
    if provider and not body.get("custom_name"):
        name = f"{provider} · {time.strftime('%Y-%m-%d', time.localtime(now))}"
    cur = conn.execute(
        """INSERT INTO passkeys(user_id, credential_id, public_key, alg, sign_count, name, transports, created_at, aaguid)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (ctx["user"]["id"], data["credential_id"], data["public_key"], data["alg"],
         data["sign_count"], name, data["transports"], now, data["aaguid"]),
    )
    conn.commit()
    audit(conn, "passkey_added", ctx["user"]["username"], name)
    conn.commit()
    return {
        "ok": True,
        "passkey": {"id": cur.lastrowid, "name": name, "alg": data["alg"], "provider": provider,
                    "credential_id": data["credential_id"], "created_at": now, "last_used_at": 0},
    }


@route("DELETE", r"/api/auth/passkeys/(\d+)")
def api_passkey_delete(ctx):
    pid = int(ctx["match"][0])
    conn = ctx["conn"]
    row = conn.execute(
        "SELECT id, name FROM passkeys WHERE id=? AND user_id=?", (pid, ctx["user"]["id"])
    ).fetchone()
    if not row:
        raise ApiError(404, "通行密钥不存在", "not_found")
    conn.execute("DELETE FROM passkeys WHERE id=?", (pid,))
    conn.commit()
    revoke_other_sessions(conn, ctx["user"]["id"], _session_token(ctx))
    audit(conn, "passkey_removed", ctx["user"]["username"], row["name"])
    conn.commit()
    return {"ok": True}


@route("POST", r"/api/auth/passkeys/login/options", False)
def api_passkey_login_options(ctx):
    origin, rp_id = _rp_context(ctx)
    challenge = webauthn.challenges.issue("login", origin=origin, rp_id=rp_id)
    return {
        "challenge": challenge,
        "rpId": rp_id,
        "timeout": 60000,
        # Passwordless login replaces both factors, so the authenticator must
        # verify the user (PIN / biometrics), not just detect presence.
        "userVerification": "required",
        "allowCredentials": [],
    }


@route("POST", r"/api/auth/passkeys/login", False)
def api_passkey_login(ctx):
    ip = ctx["ip"]
    if login_limiter.blocked(ip):
        raise ApiError(429, "尝试过于频繁，请 15 分钟后再试", "rate_limited")
    body = ctx["json"]()
    credential = body.get("credential")
    try:
        client = webauthn.read_client_data(credential)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_passkey")
    challenge = str(client.get("challenge") or "")
    rec = webauthn.challenges.consume(challenge, "login")
    if not rec:
        raise ApiError(400, "通行密钥验证已超时，请重试", "passkey_expired")
    conn = ctx["conn"]
    cred_id = str((credential or {}).get("id") or "")
    pk = conn.execute("SELECT * FROM passkeys WHERE credential_id=?", (cred_id,)).fetchone()
    if not pk:
        login_limiter.fail(ip)
        raise ApiError(401, "未找到对应的通行密钥，请先使用密码登录后在设置中添加", "unknown_passkey")
    try:
        res = webauthn.verify_assertion(credential, rec["origin"], rec["rp_id"], dict(pk), challenge,
                                        require_uv=True)
    except ValueError as e:
        login_limiter.fail(ip)
        audit(conn, "passkey_login_failed", cred_id[:32], str(e)[:120])
        conn.commit()
        raise ApiError(401, str(e), "invalid_passkey")
    user_handle = (credential.get("response") or {}).get("userHandle")
    if user_handle:
        try:
            decoded = webauthn.b64u_decode(user_handle).decode("utf-8")
        except Exception:
            decoded = ""
        if decoded != str(pk["user_id"]):
            login_limiter.fail(ip)
            raise ApiError(401, "通行密钥与账号不匹配", "invalid_passkey")
    user = conn.execute("SELECT id, username FROM users WHERE id=?", (pk["user_id"],)).fetchone()
    if not user:
        raise ApiError(401, "账号不存在", "invalid_passkey")
    now = now_ts()
    conn.execute(
        "UPDATE passkeys SET sign_count=?, last_used_at=? WHERE id=?", (res["sign_count"], now, pk["id"])
    )
    conn.execute(
        "UPDATE users SET failed_logins=0, locked_until=0, last_login=? WHERE id=?", (now, user["id"])
    )
    login_limiter.reset(ip)
    purge_expired_sessions(conn)
    old = _session_token(ctx)
    if old:
        delete_session(conn, old)
    token = create_session(conn, user["id"], ip, _user_agent(ctx), mfa_ok=1)
    audit(conn, "passkey_login", user["username"], ip)
    conn.commit()
    ctx["set_cookie"] = make_cookie(token, ctx["is_https"], SESSION_TTL)
    return {"user": {"id": user["id"], "username": user["username"]}}


@route("POST", r"/api/auth/passkeys/mfa/options", False)
def api_passkey_mfa_options(ctx):
    conn = ctx["conn"]
    token = _session_token(ctx)
    sess = get_session(conn, token)
    if not sess:
        raise ApiError(401, "登录已超时，请重新输入密码", "unauthorized")
    if sess["mfa_ok"]:
        return {"ok": True, "passkeys": []}
    _mfa_guard(ctx, conn, token, sess["user"]["id"])
    rows = conn.execute(
        "SELECT credential_id, transports FROM passkeys WHERE user_id=?", (sess["user"]["id"],)
    ).fetchall()
    if not rows:
        raise ApiError(400, "尚未添加通行密钥，请先使用验证码完成登录，再到设置中添加", "no_passkey")
    origin, rp_id = _rp_context(ctx)
    challenge = webauthn.challenges.issue("mfa", user_id=sess["user"]["id"], origin=origin, rp_id=rp_id)
    allow = []
    for r in rows:
        item = {"type": "public-key", "id": r["credential_id"]}
        transports = [t for t in (r["transports"] or "").split(",") if t]
        if transports:
            item["transports"] = transports
        allow.append(item)
    return {
        "challenge": challenge,
        "rpId": rp_id,
        "timeout": 60000,
        "userVerification": "preferred",
        "allowCredentials": allow,
    }


@route("POST", r"/api/auth/passkeys/mfa/verify", False)
def api_passkey_mfa_verify(ctx):
    conn = ctx["conn"]
    token = _session_token(ctx)
    sess = get_session(conn, token)
    if not sess:
        raise ApiError(401, "登录已超时，请重新输入密码", "unauthorized")
    if sess["mfa_ok"]:
        return {"user": sess["user"]}
    uid = sess["user"]["id"]
    _mfa_guard(ctx, conn, token, uid)
    body = ctx["json"]()
    credential = body.get("credential")
    try:
        client = webauthn.read_client_data(credential)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_passkey")
    challenge = str(client.get("challenge") or "")
    rec = webauthn.challenges.consume(challenge, "mfa")
    if not rec or rec.get("user_id") != sess["user"]["id"]:
        raise ApiError(400, "通行密钥验证已超时，请重试", "passkey_expired")
    cred_id = str((credential or {}).get("id") or "")
    pk = conn.execute(
        "SELECT * FROM passkeys WHERE credential_id=? AND user_id=?", (cred_id, sess["user"]["id"])
    ).fetchone()
    if not pk:
        _mfa_failed(ctx, conn, token, uid, sess["user"]["username"], "passkey")
        raise ApiError(401, "未找到对应的通行密钥", "unknown_passkey")
    try:
        res = webauthn.verify_assertion(credential, rec["origin"], rec["rp_id"], dict(pk), challenge)
    except ValueError as e:
        _mfa_failed(ctx, conn, token, uid, sess["user"]["username"], "passkey")
        raise ApiError(401, str(e), "invalid_passkey")
    conn.execute(
        "UPDATE passkeys SET sign_count=?, last_used_at=? WHERE id=?", (res["sign_count"], now_ts(), pk["id"])
    )
    mfa_login_limiter.reset(uid)
    new_token = upgrade_session(conn, token, uid, ctx["ip"], _user_agent(ctx))
    audit(conn, "mfa_passkey_verified", sess["user"]["username"], ctx["ip"])
    conn.commit()
    ctx["set_cookie"] = make_cookie(new_token, ctx["is_https"], SESSION_TTL)
    return {"user": sess["user"]}


# --------------------------------------------------------------------------- login-page cookie notice

COOKIE_NOTICE_DEFAULT = (
    "本站仅使用必要的 Cookie（seo_session）来保持你的登录状态和账号安全，"
    "不用于广告或跨站追踪，也不会与第三方共享。继续使用即表示你同意使用该 Cookie。"
)
COOKIE_NOTICE_MAX = 500


def _cookie_notice_settings(conn):
    rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'cookie_notice.%'").fetchall()
    vals = {r["key"].split(".", 1)[1]: r["value"] for r in rows}
    try:
        version = int(vals.get("version") or 1)
    except ValueError:
        version = 1
    return {
        "enabled": vals.get("enabled", "1") not in ("0", "false", "False", ""),
        "text": vals.get("text", ""),
        "version": version,
    }


def _save_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, str(value), now_ts()),
    )


@route("GET", r"/api/public/cookie-notice", False)
def api_cookie_notice_public(ctx):
    cfg = _cookie_notice_settings(ctx["conn"])
    if not cfg["enabled"]:
        return {"enabled": False}
    return {"enabled": True, "text": cfg["text"] or COOKIE_NOTICE_DEFAULT, "version": cfg["version"]}


@route("GET", r"/api/settings/cookie-notice")
def api_cookie_notice_get(ctx):
    cfg = _cookie_notice_settings(ctx["conn"])
    cfg["default_text"] = COOKIE_NOTICE_DEFAULT
    return cfg


@route("PUT", r"/api/settings/cookie-notice")
def api_cookie_notice_put(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    cur = _cookie_notice_settings(conn)
    enabled = bool(body.get("enabled", cur["enabled"]))
    text = str(body.get("text", cur["text"]) or "").strip()
    if len(text) > COOKIE_NOTICE_MAX:
        raise ApiError(400, f"声明文字最多 {COOKIE_NOTICE_MAX} 字", "too_long")
    version = cur["version"]
    # New wording or an explicit request: everyone is asked again.
    if text != cur["text"] or body.get("reprompt"):
        version += 1
    _save_setting(conn, "cookie_notice.enabled", "1" if enabled else "0")
    _save_setting(conn, "cookie_notice.text", text)
    _save_setting(conn, "cookie_notice.version", version)
    conn.commit()
    audit(conn, "cookie_notice_updated", ctx["user"]["username"],
          f"enabled={int(enabled)} version={version}")
    conn.commit()
    out = _cookie_notice_settings(conn)
    out["default_text"] = COOKIE_NOTICE_DEFAULT
    return out


# --------------------------------------------------------------------------- AI assistant

@route("GET", r"/api/ai/config")
def api_ai_config(ctx):
    return ai_module.public_config(ctx["conn"])


@route("PUT", r"/api/ai/config")
def api_ai_config_put(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    cur = ai_module.get_settings(conn)
    updates = {}
    if "enabled" in body:
        updates["enabled"] = "1" if body.get("enabled") else "0"
    if "agent_enabled" in body:
        updates["agent_enabled"] = "1" if body.get("agent_enabled") else "0"
    if "provider" in body:
        prov = str(body.get("provider") or "custom").strip()
        if prov not in ai_module.PROVIDERS:
            raise ApiError(400, "未知的模型服务商", "invalid_provider")
        updates["provider"] = prov
        preset = ai_module.PROVIDERS[prov]
        if body.get("base_url") is None or body.get("base_url") == "":
            if preset.get("base_url"):
                updates["base_url"] = preset["base_url"]
        if body.get("model") is None or body.get("model") == "":
            if preset.get("model"):
                updates["model"] = preset["model"]
    if "base_url" in body and str(body.get("base_url") or "").strip():
        url = str(body["base_url"]).strip()
        if not re.fullmatch(r"https?://[^\s]+", url):
            raise ApiError(400, "接口地址必须以 http:// 或 https:// 开头", "invalid_base_url")
        updates["base_url"] = url[:300]
    if "model" in body:
        updates["model"] = clean_text(body.get("model"), 100)
    if "api_key" in body and str(body.get("api_key") or "").strip():
        updates["api_key"] = str(body["api_key"]).strip()[:300]
    if "temperature" in body:
        try:
            updates["temperature"] = str(max(0.0, min(2.0, float(body.get("temperature")))))
        except Exception:
            raise ApiError(400, "temperature 必须是 0–2 的数字", "invalid_temperature")
    if "max_tokens" in body:
        try:
            mt = int(body.get("max_tokens") or 0)
            updates["max_tokens"] = str(mt) if mt > 0 else ""
        except Exception:
            updates["max_tokens"] = ""
    if "system_prompt" in body:
        updates["system_prompt"] = str(body.get("system_prompt") or "")[:4000]
    if "allow_upload" in body:
        updates["allow_upload"] = "1" if body.get("allow_upload") else "0"
    if "max_upload_mb" in body:
        try:
            mb = max(1, min(20, int(body.get("max_upload_mb") or 5)))
        except Exception:
            mb = 5
        updates["max_upload_mb"] = str(mb)
    if "clear_key" in body and body.get("clear_key"):
        updates["api_key"] = ""
    ai_module.save_settings(conn, updates)
    audit(conn, "ai_config_updated", ctx["user"]["username"], ",".join(sorted(updates.keys())))
    conn.commit()
    return ai_module.public_config(conn)


def _ai_cfg_with_overrides(conn, body):
    """Saved AI settings overlaid with unsaved form values (test before saving)."""
    cfg = dict(ai_module.get_settings(conn))
    body = body if isinstance(body, dict) else {}
    prov = str(body.get("provider") or "").strip()
    if prov:
        if prov not in ai_module.PROVIDERS:
            raise ApiError(400, "未知的模型服务商", "invalid_provider")
        cfg["provider"] = prov
    url = str(body.get("base_url") or "").strip()
    if url:
        if not re.fullmatch(r"https?://[^\s]+", url):
            raise ApiError(400, "接口地址必须以 http:// 或 https:// 开头", "invalid_base_url")
        cfg["base_url"] = url[:300]
    elif prov and ai_module.PROVIDERS[prov].get("base_url"):
        cfg["base_url"] = ai_module.PROVIDERS[prov]["base_url"]
    if str(body.get("model") or "").strip():
        cfg["model"] = clean_text(body.get("model"), 100)
    if str(body.get("api_key") or "").strip():
        cfg["api_key"] = str(body["api_key"]).strip()[:300]
    if body.get("max_tokens") not in (None, ""):
        try:
            cfg["max_tokens"] = str(max(0, int(body.get("max_tokens") or 0)) or "")
        except Exception:
            pass
    return cfg


@route("POST", r"/api/ai/test")
def api_ai_test(ctx):
    conn = ctx["conn"]
    cfg = _ai_cfg_with_overrides(conn, ctx["json"]())
    if not cfg.get("base_url") or not cfg.get("model"):
        raise ApiError(400, "请先填写接口地址与模型名称", "ai_not_configured")
    try:
        res = ai_module.test_connection(cfg)
    except RuntimeError as e:
        raise ApiError(502, str(e), "ai_upstream_error")
    audit(conn, "ai_test", ctx["user"]["username"], f"provider={cfg.get('provider')} model={cfg.get('model')}")
    conn.commit()
    return res


@route("POST", r"/api/ai/models")
def api_ai_models(ctx):
    conn = ctx["conn"]
    cfg = _ai_cfg_with_overrides(conn, ctx["json"]())
    if not cfg.get("base_url"):
        raise ApiError(400, "请先填写接口地址", "ai_not_configured")
    try:
        models = ai_module.list_models(cfg)
    except RuntimeError as e:
        raise ApiError(502, str(e), "ai_upstream_error")
    return {"models": models}


@route("POST", r"/api/ai/chat")
def api_ai_chat(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    cfg = ai_module.get_settings(conn)
    if cfg.get("enabled") not in ("1", "true", "True"):
        raise ApiError(403, "AI 助手未启用，请先在「设置 → AI 助手」中开启", "ai_disabled")
    if not cfg.get("base_url") or not cfg.get("model"):
        raise ApiError(503, "AI 助手尚未配置接口地址或模型", "ai_not_configured")
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ApiError(400, "请提供对话消息", "no_messages")
    mode = "chat" if body.get("mode") == "chat" else "agent"
    if mode == "agent" and cfg.get("agent_enabled") not in ("1", "true", "True"):
        mode = "chat"  # Agent switched off by the administrator: plain chat only
    req_id = str(body.get("request_id") or "")[:64]
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", req_id):
        req_id = secrets.token_hex(8)
    attach_names = [clean_text(n, 120) for n in (body.get("attachments") or []) if isinstance(n, str)][:5]
    site_hint = ""
    site_param = body.get("site")
    if site_param and site_param != "all":
        site = get_site_by_id(conn, str(site_param))
        if site:
            site_hint = f"站点「{site['name']}」（ID {site['id']}，域名 {site['domain']}）"
    ai_module._GEO_SERVICE[0] = geo_resolver().service
    cancel_key = f"{ctx['user']['id']}:{req_id}"
    cancel = ai_module.register_request(cancel_key)
    started = time.time()
    try:
        reply, usage, calls, pending = ai_module.run_chat(
            conn, cfg, messages, site_hint=site_hint, mode=mode, user_id=ctx["user"]["id"], cancel=cancel
        )
    except ai_module.Cancelled:
        audit(conn, "ai_chat_stopped", ctx["user"]["username"],
              f"provider={cfg.get('provider')} model={cfg.get('model')} mode={mode}")
        conn.commit()
        raise ApiError(409, "已停止生成", "ai_cancelled")
    except RuntimeError as e:
        audit(conn, "ai_chat_failed", ctx["user"]["username"],
              f"provider={cfg.get('provider')} model={cfg.get('model')} mode={mode}")
        conn.commit()
        raise ApiError(502, str(e), "ai_upstream_error")
    finally:
        ai_module.release_request(cancel_key)
    audit(conn, "ai_chat", ctx["user"]["username"],
          f"provider={cfg.get('provider')} model={cfg.get('model')} mode={mode} calls={len(calls)} "
          f"pending={bool(pending)} attachments={len(attach_names)}"
          + (f" files={','.join(attach_names)}" if attach_names else "")
          + f" ms={int((time.time() - started) * 1000)}")
    conn.commit()
    return {"reply": reply, "calls": calls, "usage": usage, "request_id": req_id,
            "model": cfg.get("model"), "mode": mode, "pending": pending}


@route("POST", r"/api/ai/stop")
def api_ai_stop(ctx):
    body = ctx["json"]()
    req_id = str(body.get("request_id") or "")[:64]
    stopped = ai_module.cancel_request(f"{ctx['user']['id']}:{req_id}") if req_id else False
    return {"ok": True, "stopped": stopped}


@route("POST", r"/api/ai/upload")
def api_ai_upload(ctx):
    conn = ctx["conn"]
    cfg = ai_module.get_settings(conn)
    if cfg.get("allow_upload") not in ("1", "true", "True"):
        raise ApiError(403, "文件上传已关闭，请在「设置 → AI 助手」中开启", "upload_disabled")
    body = ctx["json"]()
    name = clean_text(body.get("name"), 200) or "attachment.txt"
    raw_b64 = str(body.get("data") or "")
    if not raw_b64:
        raise ApiError(400, "文件内容为空", "empty_file")
    if "," in raw_b64 and raw_b64[:40].startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(raw_b64, validate=False)
    except Exception:
        raise ApiError(400, "文件编码无效", "invalid_file")
    max_mb = ai_module.public_config(conn)["max_upload_mb"]
    if len(raw) > max_mb * 1024 * 1024:
        raise ApiError(413, f"文件超过大小上限（{max_mb} MB）", "file_too_large")
    try:
        res = ai_module.extract_upload(name, raw)
    except ValueError as e:
        raise ApiError(400, str(e), "unsupported_file")
    audit(conn, "ai_upload", ctx["user"]["username"], f"{res['filename']} {len(raw)}B")
    conn.commit()
    return res


def _ai_find_site(conn, ref):
    ref = clean_text(ref, 200)
    if not ref:
        return None
    site = get_site_by_id(conn, ref)
    if site:
        return site
    row = conn.execute("SELECT * FROM sites WHERE domain=? OR name=?", (normalize_host(ref), ref)).fetchone()
    return row_to_site(row) if row else None


def _ai_apply_action(conn, ctx, act):
    tool = act.get("tool")
    args = act.get("args") if isinstance(act.get("args"), dict) else {}
    label = act.get("label") or tool
    base = {"tool": tool, "label": label, "summary": act.get("summary") or ""}
    user = ctx["user"]
    try:
        if tool == "create_site":
            body = {k: args.get(k) for k in ("name", "domain", "aliases", "timezone")
                    if args.get(k) not in (None, "")}
            settings = {}
            if args.get("track_bots") is not None:
                settings["track_bots"] = bool(args.get("track_bots"))
            if args.get("exclude_paths"):
                settings["exclude_paths"] = [x.strip() for x in str(args["exclude_paths"]).split(",") if x.strip()][:30]
            if settings:
                body["settings"] = settings
            data = _validate_site_payload(body)
            if conn.execute("SELECT 1 FROM sites WHERE domain=?", (data["domain"],)).fetchone():
                raise ApiError(409, "该主域名已存在站点", "duplicate_domain")
            now = now_ts()
            sid = new_site_id(conn)
            tok = new_site_token()
            conn.execute(
                """INSERT INTO sites(id, name, domain, aliases, token, timezone, created_at, updated_at, archived, settings)
                   VALUES(?,?,?,?,?,?,?,?,0,?)""",
                (sid, data["name"], data["domain"], data.get("aliases", ""), tok,
                 data.get("timezone", "Asia/Shanghai"), now, now, data.get("settings", "{}")),
            )
            audit(conn, "create_site", user["username"], f"{sid} {data['domain']} (ai)")
            public = os.environ.get("SEO_PUBLIC_URL") or "https://seo.lyb-world.com"
            return {**base, "ok": True, "result": {
                "site_id": sid, "name": data["name"], "domain": data["domain"], "token": tok,
                "snippet": f'<script defer src="{public}/t.js" data-site="{tok}"></script>',
            }}
        if tool == "update_site":
            site = _ai_find_site(conn, args.get("site"))
            if not site:
                raise ApiError(404, f"站点不存在：{args.get('site')}", "not_found")
            body = {}
            for k in ("name", "aliases", "timezone"):
                if args.get(k) not in (None, ""):
                    body[k] = args.get(k)
            settings = dict(site.get("settings") or {})
            changed_settings = False
            if args.get("enabled") is not None:
                settings["enabled"] = bool(args.get("enabled"))
                changed_settings = True
            if args.get("track_bots") is not None:
                settings["track_bots"] = bool(args.get("track_bots"))
                changed_settings = True
            if args.get("exclude_paths") not in (None, ""):
                settings["exclude_paths"] = [x.strip() for x in str(args["exclude_paths"]).split(",") if x.strip()][:30]
                changed_settings = True
            if args.get("retention_days") is not None:
                try:
                    settings["retention_days"] = max(1, min(1095, int(args.get("retention_days"))))
                except Exception:
                    raise ApiError(400, "retention_days 必须是 1-1095 的整数", "invalid_retention")
                changed_settings = True
            if changed_settings:
                body["settings"] = settings
            if not body:
                raise ApiError(400, "没有可更新的字段", "empty_update")
            data = _validate_site_payload(body, partial=True)
            if not data:
                raise ApiError(400, "没有可更新的字段", "empty_update")
            if "domain" in data:
                dup = conn.execute("SELECT 1 FROM sites WHERE domain=? AND id!=?",
                                   (data["domain"], site["id"])).fetchone()
                if dup:
                    raise ApiError(409, "该主域名已被其他站点使用", "duplicate_domain")
            data["updated_at"] = now_ts()
            cols = ", ".join(f"{k}=?" for k in data)
            conn.execute(f"UPDATE sites SET {cols} WHERE id=?", list(data.values()) + [site["id"]])
            audit(conn, "update_site", user["username"], f"{site['id']} (ai)")
            updated = get_site_by_id(conn, site["id"])
            return {**base, "ok": True, "result": {
                "site_id": updated["id"], "name": updated["name"], "domain": updated["domain"],
                "aliases": updated["aliases"], "timezone": updated["timezone"], "settings": updated["settings"],
            }}
        if tool == "clear_site_data":
            site = _ai_find_site(conn, args.get("site"))
            if not site:
                raise ApiError(404, f"站点不存在：{args.get('site')}", "not_found")
            pv = conn.execute("DELETE FROM pageviews WHERE site_id=?", (site["id"],)).rowcount
            ev = conn.execute("DELETE FROM events WHERE site_id=?", (site["id"],)).rowcount
            clear_site_diagnostics(conn, site["id"])
            audit(conn, "clear_site", user["username"], f"{site['id']} pv={pv} ev={ev} (ai)")
            return {**base, "ok": True, "result": {
                "site_id": site["id"], "name": site["name"],
                "deleted_pageviews": pv, "deleted_events": ev,
            }}
        if tool == "backfill_geo":
            svc = geo_resolver().service
            res = geo_backfill(conn, svc, limit=20000, online=True)
            audit(conn, "geo_backfill", user["username"], f"fixed_rows={res['fixed_rows']} (ai)")
            return {**base, "ok": True, "result": res}
        raise ApiError(400, "不支持的操作", "unsupported_action")
    except ApiError as e:
        return {**base, "ok": False, "error": e.message}
    except Exception as e:  # noqa: BLE001
        return {**base, "ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}


@route("POST", r"/api/ai/confirm/options")
def api_ai_confirm_options(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    uid = ctx["user"]["id"]
    token = str(body.get("token") or "")
    if not ai_module.peek_pending(conn, token, uid):
        raise ApiError(404, "操作已过期或不存在，请重新让 AI 生成", "action_expired")
    row = conn.execute("SELECT totp_enabled FROM users WHERE id=?", (uid,)).fetchone()
    pks = conn.execute(
        "SELECT credential_id, transports FROM passkeys WHERE user_id=? ORDER BY id", (uid,)
    ).fetchall()
    methods = {"totp": bool(row and row["totp_enabled"]), "passkey": bool(pks)}
    out = {"methods": methods}
    if pks and body.get("passkey"):
        origin, rp_id = _rp_context(ctx)
        challenge = webauthn.challenges.issue("confirm", user_id=uid, origin=origin, rp_id=rp_id)
        allow = []
        for r in pks:
            item = {"type": "public-key", "id": r["credential_id"]}
            transports = [t for t in (r["transports"] or "").split(",") if t]
            if transports:
                item["transports"] = transports
            allow.append(item)
        out["passkey"] = {
            "challenge": challenge, "rpId": rp_id, "timeout": 60000,
            "userVerification": "preferred", "allowCredentials": allow,
        }
    return out


@route("POST", r"/api/ai/confirm")
def api_ai_confirm(ctx):
    body = ctx["json"]()
    conn = ctx["conn"]
    uid = ctx["user"]["id"]
    token = str(body.get("token") or "")
    if not ai_module.peek_pending(conn, token, uid):
        raise ApiError(404, "操作已过期或不存在，请重新让 AI 生成", "action_expired")
    urow = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    has_totp = bool(urow and urow["totp_enabled"])
    has_pk = bool(conn.execute("SELECT 1 FROM passkeys WHERE user_id=?", (uid,)).fetchone())
    if not (has_totp or has_pk):
        raise ApiError(403, "通过 AI 执行修改前，请先在「设置 → 账号安全」开启两步验证或添加通行密钥",
                       "stepup_setup_required")
    if not ai_confirm_limiter.allow(uid):
        raise ApiError(429, "验证失败次数过多，请 10 分钟后再试", "too_many_attempts")
    proof = "none"
    code = str(body.get("code") or "").strip()
    if has_totp and code:
        if consume_totp(conn, urow, code):
            proof = "totp"
        elif use_recovery_code(conn, uid, code):
            proof = "recovery_code"
        else:
            ai_confirm_limiter.fail(uid)
            audit(conn, "ai_stepup_failed", ctx["user"]["username"], "method=totp")
            conn.commit()
            raise ApiError(400, "验证码不正确", "bad_code")
    elif has_pk and isinstance(body.get("credential"), dict):
        cred = body["credential"]
        try:
            client = webauthn.read_client_data(cred)
        except ValueError as e:
            raise ApiError(400, str(e), "invalid_passkey")
        challenge = str(client.get("challenge") or "")
        rec = webauthn.challenges.consume(challenge, "confirm")
        if not rec or rec.get("user_id") != uid:
            raise ApiError(400, "通行密钥确认已超时，请重试", "passkey_expired")
        pk = conn.execute(
            "SELECT * FROM passkeys WHERE credential_id=? AND user_id=?", (str(cred.get("id") or ""), uid)
        ).fetchone()
        if not pk:
            raise ApiError(401, "未找到对应的通行密钥", "unknown_passkey")
        try:
            res = webauthn.verify_assertion(cred, rec["origin"], rec["rp_id"], dict(pk), challenge)
        except ValueError as e:
            ai_confirm_limiter.fail(uid)
            audit(conn, "ai_stepup_failed", ctx["user"]["username"], "method=passkey")
            conn.commit()
            raise ApiError(400, str(e), "passkey_failed")
        conn.execute(
            "UPDATE passkeys SET sign_count=?, last_used_at=? WHERE id=?",
            (res["sign_count"], now_ts(), pk["id"]),
        )
        proof = "passkey"
    else:
        raise ApiError(400, "确认该操作需要验证身份：请输入动态验证码或使用通行密钥", "stepup_required")
    actions = ai_module.take_pending(conn, token, uid)
    if actions is None:
        raise ApiError(404, "操作已过期或不存在，请重新让 AI 生成", "action_expired")
    ai_confirm_limiter.reset(uid)
    audit(conn, "ai_stepup_verified", ctx["user"]["username"], f"method={proof}")
    results = [_ai_apply_action(conn, ctx, act) for act in actions]
    audit(conn, "ai_actions_confirmed", ctx["user"]["username"],
          f"{sum(1 for r in results if r.get('ok'))}/{len(results)} ok via {proof}; "
          + ", ".join(f"{r.get('tool')}={'ok' if r.get('ok') else 'fail'}" for r in results))
    conn.commit()
    return {"results": results, "verified_by": proof}


@route("POST", r"/api/ai/cancel")
def api_ai_cancel(ctx):
    body = ctx["json"]()
    ai_module.take_pending(ctx["conn"], str(body.get("token") or ""), ctx["user"]["id"])
    return {"ok": True}


@route("GET", r"/api/sites")
def api_sites(ctx):
    conn = ctx["conn"]
    rows = conn.execute("SELECT * FROM sites ORDER BY created_at ASC").fetchall()
    since = now_ts() - 7 * 86400
    out = []
    for r in rows:
        s = row_to_site(r)
        act = site_activity(conn, s["id"], since,
                            include_bots=bool((s.get("settings") or {}).get("track_bots")))
        s["stats_7d"] = {"pv": act["pv"], "uv": act["uv"]}
        s["last_hit"] = act["last_ts"]
        s["active"] = bool(act["last_ts"] and act["last_ts"] > now_ts() - 86400)
        out.append(s)
    return {"sites": out}


def _validate_site_payload(body, partial=False):
    out = {}
    if not partial or "name" in body:
        name = clean_text(body.get("name"), 80)
        if not name:
            raise ApiError(400, "站点名称不能为空", "invalid_name")
        out["name"] = name
    if not partial or "domain" in body:
        domain = normalize_host(body.get("domain") or "")
        if not domain or not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", domain):
            raise ApiError(400, "请输入正确的域名，例如 example.com", "invalid_domain")
        out["domain"] = domain
    if "aliases" in body or not partial:
        aliases = body.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(",") if a.strip()]
        clean_aliases = []
        primary = out.get("domain") or normalize_host(body.get("domain") or "")
        for a in aliases:
            h = normalize_host(a)
            if h and re.fullmatch(r"[a-z0-9.-]+", h) and h != primary:
                clean_aliases.append(h)
        out["aliases"] = ",".join(dict.fromkeys(clean_aliases))
    if "timezone" in body or not partial:
        tz = clean_text(body.get("timezone"), 64) or "Asia/Shanghai"
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(tz)
        except Exception:
            raise ApiError(400, "无效的时区，例如 Asia/Shanghai", "invalid_timezone")
        out["timezone"] = tz
    if "archived" in body:
        out["archived"] = 1 if body.get("archived") else 0
    if "settings" in body:
        st = body.get("settings")
        if not isinstance(st, dict):
            raise ApiError(400, "settings 必须是对象", "invalid_settings")
        clean = {}
        if isinstance(st.get("exclude_paths"), list):
            clean["exclude_paths"] = [clean_text(x, 120) for x in st["exclude_paths"] if clean_text(x, 120)][:30]
        if "spa" in st:
            clean["spa"] = bool(st.get("spa"))
        if "enabled" in st:
            clean["enabled"] = bool(st.get("enabled"))
        if "retention_days" in st and st.get("retention_days") is not None:
            try:
                rd = int(st.get("retention_days"))
                clean["retention_days"] = max(1, min(1095, rd))
            except Exception:
                raise ApiError(400, "retention_days 必须是 1-1095 的整数", "invalid_retention")
        if "track_bots" in st:
            clean["track_bots"] = bool(st.get("track_bots"))
        out["settings"] = json.dumps(clean, ensure_ascii=False)
    return out


@route("POST", r"/api/sites")
def api_create_site(ctx):
    body = ctx["json"]()
    data = _validate_site_payload(body)
    conn = ctx["conn"]
    if conn.execute("SELECT 1 FROM sites WHERE domain=?", (data["domain"],)).fetchone():
        raise ApiError(409, "该主域名已存在站点", "duplicate_domain")
    now = now_ts()
    sid = new_site_id(conn)
    token = new_site_token()
    conn.execute(
        """INSERT INTO sites(id, name, domain, aliases, token, timezone, created_at, updated_at, archived, settings)
           VALUES(?,?,?,?,?,?,?,?,0,?)""",
        (sid, data["name"], data["domain"], data.get("aliases", ""), token,
         data.get("timezone", "Asia/Shanghai"), now, now, data.get("settings", "{}")),
    )
    audit(conn, "create_site", ctx["user"]["username"], f"{sid} {data['domain']}")
    conn.commit()
    return {"site": get_site_by_id(conn, sid)}


@route("GET", r"/api/sites/([a-z0-9]{4,16})")
def api_get_site(ctx):
    site = get_site_by_id(ctx["conn"], ctx["match"][0])
    if not site:
        raise ApiError(404, "站点不存在", "not_found")
    return {"site": site}


@route("PATCH", r"/api/sites/([a-z0-9]{4,16})")
def api_update_site(ctx):
    sid = ctx["match"][0]
    conn = ctx["conn"]
    if not get_site_by_id(conn, sid):
        raise ApiError(404, "站点不存在", "not_found")
    body = ctx["json"]()
    data = _validate_site_payload(body, partial=True)
    if not data:
        raise ApiError(400, "没有可更新的字段", "empty_update")
    if "domain" in data:
        dup = conn.execute("SELECT 1 FROM sites WHERE domain=? AND id!=?", (data["domain"], sid)).fetchone()
        if dup:
            raise ApiError(409, "该主域名已被其他站点使用", "duplicate_domain")
    data["updated_at"] = now_ts()
    cols = ", ".join(f"{k}=?" for k in data)
    conn.execute(f"UPDATE sites SET {cols} WHERE id=?", list(data.values()) + [sid])
    audit(conn, "update_site", ctx["user"]["username"], sid)
    conn.commit()
    return {"site": get_site_by_id(conn, sid)}


@route("DELETE", r"/api/sites/([a-z0-9]{4,16})")
def api_delete_site(ctx):
    sid = ctx["match"][0]
    conn = ctx["conn"]
    site = get_site_by_id(conn, sid)
    if not site:
        raise ApiError(404, "站点不存在", "not_found")
    conn.execute("DELETE FROM pageviews WHERE site_id=?", (sid,))
    conn.execute("DELETE FROM events WHERE site_id=?", (sid,))
    clear_site_diagnostics(conn, sid, definitions=True)
    conn.execute("DELETE FROM sites WHERE id=?", (sid,))
    audit(conn, "delete_site", ctx["user"]["username"], f"{sid} {site['domain']}")
    conn.commit()
    return {"ok": True}


@route("GET", r"/api/sites/([a-z0-9]{4,16})/verify")
def api_verify_site(ctx):
    conn = ctx["conn"]
    sid = ctx["match"][0]
    site = get_site_by_id(conn, sid)
    if not site:
        raise ApiError(404, "站点不存在", "not_found")
    now = now_ts()
    hits_24h = conn.execute(
        "SELECT COUNT(*) AS c FROM pageviews WHERE site_id=? AND ts>=?", (sid, now - 86400)
    ).fetchone()["c"]
    last = conn.execute("SELECT MAX(ts) AS t FROM pageviews WHERE site_id=?", (sid,)).fetchone()["t"]
    last_event = conn.execute("SELECT MAX(ts) AS t FROM events WHERE site_id=?", (sid,)).fetchone()["t"]
    last_ts = max(last or 0, last_event or 0)
    return {
        "verified": bool(last_ts),
        "active": bool(last_ts and last_ts > now - 3600),
        "hits_24h": hits_24h,
        "last_hit": last_ts or None,
    }


@route("GET", r"/api/stats")
def api_stats(ctx):
    conn = ctx["conn"]
    qs = ctx["query"]
    site_param = query_param(qs, "site", "all")
    site = None
    if site_param and site_param != "all":
        site = get_site_by_id(conn, site_param)
        if not site:
            raise ApiError(404, "站点不存在", "not_found")
    filters = {}
    for k in ("path", "country", "region", "city", "isp", "device", "browser", "os", "channel", "ref_host",
              "utm_source", "utm_campaign", "source_type", "lang"):
        v = query_param(qs, k, "")
        if v:
            filters[k] = v[:120]
    default_bot = "human"
    if site and (site.get("settings") or {}).get("track_bots"):
        default_bot = "all"
    bot = query_param(qs, "bot", default_bot)
    if bot in ("human", "bot", "all"):
        filters["bot"] = bot
    params = {
        "days": query_param(qs, "days", "7"),
        "from": query_param(qs, "from", ""),
        "to": query_param(qs, "to", ""),
        "granularity": query_param(qs, "granularity", ""),
        "tz": query_param(qs, "tz", ""),
    }
    data = build_stats(conn, site, params, filters)
    data["filters"] = filters
    compare = query_param(qs, "compare", "prev")
    if compare in ("prev", "yoy"):
        rng = resolve_range(params, site)
        prev = insights.prev_timeseries(conn, site["id"] if site else None, rng, filters, compare)
        data["compare"] = {"mode": compare, "start": prev["start"], "end": prev["end"], "timeseries": prev["series"]}
        if compare == "yoy":
            from stats import _pct as _p, _events_total
            ptot = insights.totals_between(conn, site["id"] if site else None, prev["start"], prev["end"], filters)
            ptot["events"] = _events_total(conn, site["id"] if site else None, prev["start"], prev["end"], filters)
            data["prev"] = ptot
            data["change"] = {k: _p(data["totals"].get(k, 0), ptot.get(k, 0)) for k in data["change"]}
    return data


def _export_query(conn, site, kind, start, end):
    if kind == "events":
        rows = conn.execute(
            """SELECT ts, site_id, name, path, props, country, device, browser, ip, visitor_id, session_id
               FROM events WHERE site_id=? AND ts>=? AND ts<? ORDER BY ts DESC LIMIT ?""",
            (site["id"], start, end, MAX_EXPORT_ROWS),
        ).fetchall()
        header = ["time_utc", "site_id", "name", "path", "props", "country", "device", "browser", "ip", "visitor_id", "session_id"]
    else:
        rows = conn.execute(
            """SELECT ts, site_id, path, title, hostname, referrer, ref_host, channel, source_type, country, region, city, isp,
                      device, browser, os, screen, lang, utm_source, utm_medium, utm_campaign, utm_term,
                      utm_content, duration_ms, engaged, ip, is_bot, is_new, visitor_id, session_id
               FROM pageviews WHERE site_id=? AND ts>=? AND ts<? ORDER BY ts DESC LIMIT ?""",
            (site["id"], start, end, MAX_EXPORT_ROWS),
        ).fetchall()
        header = ["time_utc", "site_id", "path", "title", "hostname", "referrer", "ref_host", "channel", "source_type",
                  "country", "region", "city", "isp", "device", "browser", "os", "screen", "lang", "utm_source", "utm_medium",
                  "utm_campaign", "utm_term", "utm_content", "duration_ms", "engaged", "ip", "is_bot", "is_new",
                  "visitor_id", "session_id"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for r in rows:
        vals = []
        for i, v in enumerate(tuple(r)):
            if i == 0:
                vals.append(datetime.fromtimestamp(v, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
            else:
                vals.append(v)
        writer.writerow(vals)
    return buf.getvalue()


@route("GET", r"/api/sites/([a-z0-9]{4,16})/export")
def api_export(ctx):
    conn = ctx["conn"]
    sid = ctx["match"][0]
    site = get_site_by_id(conn, sid)
    if not site:
        raise ApiError(404, "站点不存在", "not_found")
    qs = ctx["query"]
    kind = query_param(qs, "type", "pageviews")
    if kind not in ("pageviews", "events"):
        raise ApiError(400, "type 只支持 pageviews 或 events", "invalid_type")
    params = {"from": query_param(qs, "from", ""), "to": query_param(qs, "to", ""),
              "days": query_param(qs, "days", "30"), "tz": query_param(qs, "tz", "")}
    rng = resolve_range(params, site)
    csv_text = _export_query(conn, site, kind, rng["start"], rng["end"])
    filename = f"{site['id']}-{kind}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    return {
        "_raw": csv_text.encode("utf-8-sig"),
        "_content_type": "text/csv; charset=utf-8",
        "_headers": {"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    }


@route("POST", r"/api/collect", False)
def api_collect(ctx):
    ip = ctx["ip"]
    if not collect_limiter.allow(ip):
        return {"_status": 204}
    raw = ctx["body"]
    if not raw or len(raw) > MAX_PAYLOAD:
        raise ApiError(413, "payload too large", "too_large")
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise ApiError(400, "invalid json", "bad_request")
    if not isinstance(payload, dict):
        raise ApiError(400, "invalid payload", "bad_request")

    token = str(payload.get("s") or "")
    kind = str(payload.get("t") or "pageview").lower()
    conn = ctx["conn"]
    site = get_site_by_token(conn, token) if token else None
    if not site or site.get("archived"):
        raise ApiError(404, "unknown site", "unknown_site")
    if (site.get("settings") or {}).get("enabled") is False:
        return {"_status": 204}

    ua = get_header(ctx["headers"], "user-agent", "")
    origin = get_header(ctx["headers"], "origin", "") or get_header(ctx["headers"], "referer", "")
    if not same_origin_or_allowed(origin, site, ALLOW_ANY_ORIGIN):
        raise ApiError(403, "domain not allowed for this site", "origin_not_allowed")

    if kind == "ping":
        pid = str(payload.get("pid") or "")
        try:
            dur = int(payload.get("d") or 0)
        except Exception:
            dur = 0
        dur = max(0, min(dur, 4 * 3600 * 1000))
        engaged = 1 if (dur >= 3000 or payload.get("e")) else 0
        if re.fullmatch(r"[A-Za-z0-9_-]{8,40}", pid):
            conn.execute(
                """UPDATE pageviews
                   SET duration_ms = MAX(duration_ms, ?), engaged = MAX(engaged, ?)
                   WHERE id=? AND site_id=?""",
                (dur, engaged, pid, site["id"]),
            )
            conn.commit()
        return {"_status": 204}

    secret = ctx["secret"]
    geo = geo_resolver()
    bot = 1 if is_bot(ua) else 0

    if kind in ("perf", "error"):
        settings = site.get("settings") or {}
        if bot or settings.get(f"track_{kind}") is False:
            return {"_status": 204}
        if kind == "perf":
            rec = insights.build_perf(site, payload, ua)
            if rec and not excluded_by_settings(site, rec["path"]):
                pid = rec["pv_id"]
                if pid:
                    row = conn.execute("SELECT country FROM pageviews WHERE id=? AND site_id=?", (pid, site["id"])).fetchone()
                    rec["country"] = row["country"] if row else ""
                insights.insert_perf(conn, rec)
                conn.commit()
        else:
            rec = insights.build_error(site, payload, ip, ua, secret)
            if rec and not excluded_by_settings(site, rec["path"]):
                insights.insert_error(conn, rec)
                conn.commit()
        return {"_status": 204}

    if kind == "event":
        if bot:
            return {"_status": 204}
        name = clean_text(payload.get("n") or payload.get("name"), 64)
        if not name:
            return {"_status": 204}
        ev = build_event(site, payload, ip, ua, ctx["headers"], secret, geo, conn=conn)
        if excluded_by_settings(site, ev["path"]):
            return {"_status": 204}
        conn.execute(
            """INSERT INTO events(site_id, ts, visitor_id, session_id, name, path, props, country, device, browser, ip)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (ev["site_id"], ev["ts"], ev["visitor_id"], ev["session_id"], ev["name"], ev["path"],
             ev["props"], ev["country"], ev["device"], ev["browser"], ev["ip"]),
        )
        pid = str(payload.get("pid") or "")
        if re.fullmatch(r"[A-Za-z0-9_-]{8,40}", pid):
            conn.execute("UPDATE pageviews SET engaged=1 WHERE id=? AND site_id=?", (pid, site["id"]))
        conn.commit()
        return {"_status": 204}

    # default: pageview
    pv = build_pageview(site, payload, ip, ua, ctx["headers"], secret, geo, conn=conn)
    if excluded_by_settings(site, pv["path"]):
        return {"_status": 204}
    if bot and (site.get("settings") or {}).get("track_bots") is False:
        return {"_status": 204}
    exists = conn.execute("SELECT 1 FROM pageviews WHERE id=?", (pv["id"],)).fetchone()
    if exists:
        return {"_status": 204}
    pv["is_bot"] = bot
    seen = conn.execute(
        "SELECT 1 FROM pageviews WHERE site_id=? AND visitor_id=? LIMIT 1",
        (site["id"], pv["visitor_id"]),
    ).fetchone()
    pv["is_new"] = 0 if seen else 1
    conn.execute(
        """INSERT INTO pageviews(id, site_id, ts, visitor_id, session_id, path, title, hostname, referrer,
               ref_host, channel, country, region, city, isp, device, browser, os, screen, lang,
               utm_source, utm_medium, utm_campaign, utm_term, utm_content,
               ip, ua, source_type, is_bot, is_new)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (pv["id"], pv["site_id"], pv["ts"], pv["visitor_id"], pv["session_id"], pv["path"], pv["title"],
         pv["hostname"], pv["referrer"], pv["ref_host"], pv["channel"], pv["country"], pv["region"], pv["city"], pv["isp"],
         pv["device"], pv["browser"], pv["os"], pv["screen"], pv["lang"],
         pv["utm_source"], pv["utm_medium"], pv["utm_campaign"], pv["utm_term"], pv["utm_content"],
         pv["ip"], pv["ua"], pv["source_type"], pv["is_bot"], pv["is_new"]),
    )
    # Best-effort periodic retention check during ingest is skipped; a background task handles it.
    conn.commit()
    return {"_status": 204}


@route("POST", r"/api/collect/batch", False)
def api_collect_batch(ctx):
    """Server-side ingest used by log shippers (ip-service and other non-JS sites).

    Each hit: {"s": site token, "h": host, "p": path, "ts": unix seconds,
               "ip": client ip, "ua": user-agent, "r": referrer, "ti": title}
    """
    if not batch_limiter.allow(ctx["ip"]):
        return {"_status": 204}
    raw = ctx["body"]
    if not raw:
        raise ApiError(400, "empty body", "empty_body")
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise ApiError(400, "invalid json", "bad_request")
    hits = payload.get("hits") if isinstance(payload, dict) else None
    if not isinstance(hits, list):
        raise ApiError(400, "hits array expected", "bad_request")
    conn = ctx["conn"]
    secret = ctx["secret"]
    geo = geo_resolver()
    ipaddress = None
    accepted = 0
    sites_cache = {}
    for hit in hits[:MAX_BATCH_HITS]:
        if not isinstance(hit, dict):
            continue
        token = str(hit.get("s") or "")
        site = sites_cache.get(token)
        if site is None:
            site = get_site_by_token(conn, token) if token else None
            sites_cache[token] = site
        if not site or site.get("archived") or (site.get("settings") or {}).get("enabled") is False:
            continue
        host = clean_text(hit.get("h"), 120).lower()
        if host and not same_origin_or_allowed("https://" + host, site):
            continue
        ip = str(hit.get("ip") or "").strip()[:64]
        if ipaddress is None:
            import ipaddress as _ipaddress
            ipaddress = _ipaddress
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            ip = ""
        ua = str(hit.get("ua") or "")[:400]
        payload_hit = {
            "p": hit.get("p") or "/",
            "h": host,
            "ts": hit.get("ts"),
            "r": hit.get("r") or "",
            "ti": hit.get("ti") or "",
            "lg": hit.get("lg") or "",
            "pid": hit.get("pid"),
        }
        try:
            status = int(hit.get("st") or 0)
        except Exception:
            status = 0
        if status == 404 or status >= 500:
            # not a page view: keep it as a diagnostic record (404 page / server error)
            if not is_bot(ua):
                rec = insights.build_error(site, {
                    "k": "404" if status == 404 else "5xx", "p": payload_hit["p"], "r": payload_hit["r"],
                    "m": f"HTTP {status}", "src": "server",
                }, ip, ua, secret)
                if rec:
                    if hit.get("ts"):
                        try:
                            t = int(hit["ts"])
                            if abs(t - rec["ts"]) < 2 * 86400:
                                rec["ts"] = t
                        except Exception:
                            pass
                    insights.insert_error(conn, rec)
                    accepted += 1
            continue
        pv = build_pageview(site, payload_hit, ip, ua, {}, secret, geo, conn=conn)
        pv["is_bot"] = 1 if is_bot(ua) else 0
        if excluded_by_settings(site, pv["path"]):
            continue
        exists = conn.execute("SELECT 1 FROM pageviews WHERE id=?", (pv["id"],)).fetchone()
        if exists:
            continue
        seen = conn.execute(
            "SELECT 1 FROM pageviews WHERE site_id=? AND visitor_id=? LIMIT 1",
            (site["id"], pv["visitor_id"]),
        ).fetchone()
        pv["is_new"] = 0 if seen else 1
        conn.execute(
            """INSERT INTO pageviews(id, site_id, ts, visitor_id, session_id, path, title, hostname, referrer,
                   ref_host, channel, country, region, city, isp, device, browser, os, screen, lang,
                   utm_source, utm_medium, utm_campaign, utm_term, utm_content,
                   ip, ua, source_type, is_bot, is_new)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (pv["id"], pv["site_id"], pv["ts"], pv["visitor_id"], pv["session_id"], pv["path"], pv["title"],
             pv["hostname"], pv["referrer"], pv["ref_host"], pv["channel"], pv["country"], pv["region"], pv["city"], pv["isp"],
             pv["device"], pv["browser"], pv["os"], pv["screen"], pv["lang"],
             pv["utm_source"], pv["utm_medium"], pv["utm_campaign"], pv["utm_term"], pv["utm_content"],
             pv["ip"], pv["ua"], pv["source_type"], pv["is_bot"], pv["is_new"]),
        )
        accepted += 1
    conn.commit()
    return {"ok": True, "accepted": accepted, "received": len(hits)}


@route("GET", r"/api/visits")
def api_visits(ctx):
    conn = ctx["conn"]
    qs = ctx["query"]
    site_param = query_param(qs, "site", "all")
    site = None
    if site_param and site_param != "all":
        site = get_site_by_id(conn, site_param)
        if not site:
            raise ApiError(404, "站点不存在", "not_found")
    params = {
        "days": query_param(qs, "days", "7"),
        "from": query_param(qs, "from", ""),
        "to": query_param(qs, "to", ""),
        "tz": query_param(qs, "tz", ""),
    }
    rng = resolve_range(params, site)
    try:
        limit = int(query_param(qs, "limit", "50"))
        offset = int(query_param(qs, "offset", "0"))
    except Exception:
        limit, offset = 50, 0
    bot = query_param(qs, "bot", "human")
    if bot not in ("human", "bot", "all"):
        bot = "human"
    data = visits_page(
        conn,
        site["id"] if site else None,
        rng["start"],
        rng["end"],
        query_param(qs, "q", ""),
        bot,
        limit,
        offset,
    )
    data["range"] = {"start": rng["start"], "end": rng["end"]}
    return data


@route("GET", r"/api/visitor")
def api_visitor(ctx):
    qs = ctx["query"]
    vid = query_param(qs, "id", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,40}", vid):
        raise ApiError(400, "访客标识无效", "bad_visitor")
    site_param = query_param(qs, "site", "all")
    site_id = None
    if site_param and site_param != "all":
        site = get_site_by_id(ctx["conn"], site_param)
        if not site:
            raise ApiError(404, "站点不存在", "not_found")
        site_id = site["id"]
    return visitor_journey(ctx["conn"], vid, site_id)


@route("GET", r"/api/geo/status")
def api_geo_status(ctx):
    conn = ctx["conn"]
    st = geo_resolver().service.status()
    row = conn.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN country = '' AND ip != '' THEN 1 ELSE 0 END) AS missing,
                  SUM(CASE WHEN ip = '' THEN 1 ELSE 0 END) AS no_ip
           FROM pageviews"""
    ).fetchone()
    st["rows"] = {"total": row["total"] or 0, "missing": row["missing"] or 0, "no_ip": row["no_ip"] or 0}
    return st


@route("GET", r"/api/geo/lookup")
def api_geo_lookup(ctx):
    ip = query_param(ctx["query"], "ip", "").strip()[:64]
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        raise ApiError(400, "请输入有效的 IP 地址", "bad_ip")
    svc = geo_resolver().service
    res = svc.lookup_offline(ip)
    source = "offline"
    if not res and query_param(ctx["query"], "online", "1") != "0":
        res = svc.lookup_online(ip)
        source = "online"
    if res:
        svc.cache_put(ctx["conn"], ip, res)
        ctx["conn"].commit()
    return {"ip": ip, "found": bool(res), "source": source if res else "", "location": res or {}}


@route("POST", r"/api/geo/backfill")
def api_geo_backfill(ctx):
    conn = ctx["conn"]
    svc = geo_resolver().service
    if not svc.status()["ip2region_v4"]["exists"]:
        svc.ensure_data(force=False)
    res = geo_backfill(conn, svc, limit=20000, online=True)
    audit(conn, "geo_backfill", ctx["user"]["username"],
          f"fixed_rows={res['fixed_rows']} queued={res['queued_online']} remaining={res['remaining_rows']}")
    conn.commit()
    return {"ok": True, **res}


@route("POST", r"/api/geo/update-db")
def api_geo_update_db(ctx):
    svc = geo_resolver().service
    svc.ensure_data(force=True)
    audit(ctx["conn"], "geo_update_db", ctx["user"]["username"], "ip2region refresh requested")
    ctx["conn"].commit()
    return {"ok": True, "message": "已在后台下载最新 IP 离线库，完成后自动生效"}


# --------------------------------------------------------------------------- goals / funnels

def _site_required(conn, site_id):
    site = get_site_by_id(conn, site_id)
    if not site:
        raise ApiError(404, "站点不存在", "not_found")
    return site


def _range_from_query(qs, site):
    params = {"days": query_param(qs, "days", "7"), "from": query_param(qs, "from", ""),
              "to": query_param(qs, "to", ""), "tz": query_param(qs, "tz", "")}
    return resolve_range(params, site)


def _optional_site(conn, qs):
    sp = query_param(qs, "site", "all")
    if sp and sp != "all":
        return _site_required(conn, sp)
    return None


@route("GET", r"/api/sites/([a-z0-9]{4,16})/goals")
def api_goals(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    rng = _range_from_query(ctx["query"], site)
    filters = {"bot": "human"}
    rep = insights.goal_report(conn, site["id"], rng, filters)
    rep["funnels"] = insights.list_funnels(conn, site["id"])
    rep["range"] = {"start": rng["start"], "end": rng["end"], "prev_start": rng["prev_start"], "prev_end": rng["prev_end"]}
    return rep


@route("POST", r"/api/sites/([a-z0-9]{4,16})/goals")
def api_goal_create(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    try:
        gid = insights.save_goal(conn, site["id"], ctx["json"]())
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_goal")
    audit(conn, "goal_create", ctx["user"]["username"], f"{site['id']} #{gid}")
    conn.commit()
    return {"ok": True, "id": gid}


@route("PUT", r"/api/sites/([a-z0-9]{4,16})/goals/(\d+)")
def api_goal_update(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    try:
        insights.save_goal(conn, site["id"], ctx["json"](), int(ctx["match"][1]))
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_goal")
    except LookupError as e:
        raise ApiError(404, str(e), "not_found")
    audit(conn, "goal_update", ctx["user"]["username"], f"{site['id']} #{ctx['match'][1]}")
    conn.commit()
    return {"ok": True}


@route("DELETE", r"/api/sites/([a-z0-9]{4,16})/goals/(\d+)")
def api_goal_delete(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    n = conn.execute("DELETE FROM goals WHERE id=? AND site_id=?", (int(ctx["match"][1]), site["id"])).rowcount
    if not n:
        raise ApiError(404, "目标不存在", "not_found")
    audit(conn, "goal_delete", ctx["user"]["username"], f"{site['id']} #{ctx['match'][1]}")
    conn.commit()
    return {"ok": True}


@route("POST", r"/api/sites/([a-z0-9]{4,16})/funnels")
def api_funnel_create(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    try:
        fid = insights.save_funnel(conn, site["id"], ctx["json"]())
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_funnel")
    audit(conn, "funnel_create", ctx["user"]["username"], f"{site['id']} #{fid}")
    conn.commit()
    return {"ok": True, "id": fid}


@route("PUT", r"/api/sites/([a-z0-9]{4,16})/funnels/(\d+)")
def api_funnel_update(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    try:
        insights.save_funnel(conn, site["id"], ctx["json"](), int(ctx["match"][1]))
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_funnel")
    except LookupError as e:
        raise ApiError(404, str(e), "not_found")
    audit(conn, "funnel_update", ctx["user"]["username"], f"{site['id']} #{ctx['match'][1]}")
    conn.commit()
    return {"ok": True}


@route("DELETE", r"/api/sites/([a-z0-9]{4,16})/funnels/(\d+)")
def api_funnel_delete(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    n = conn.execute("DELETE FROM funnels WHERE id=? AND site_id=?", (int(ctx["match"][1]), site["id"])).rowcount
    if not n:
        raise ApiError(404, "漏斗不存在", "not_found")
    audit(conn, "funnel_delete", ctx["user"]["username"], f"{site['id']} #{ctx['match'][1]}")
    conn.commit()
    return {"ok": True}


@route("GET", r"/api/sites/([a-z0-9]{4,16})/funnels/(\d+)/report")
def api_funnel_report(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    row = conn.execute("SELECT * FROM funnels WHERE id=? AND site_id=?", (int(ctx["match"][1]), site["id"])).fetchone()
    if not row:
        raise ApiError(404, "漏斗不存在", "not_found")
    rng = _range_from_query(ctx["query"], site)
    steps = json.loads(row["steps"] or "[]")
    rep = insights.funnel_report(conn, site["id"], steps, rng["start"], rng["end"], {"bot": "human"})
    rep.update({"id": row["id"], "name": row["name"]})
    return rep


@route("POST", r"/api/sites/([a-z0-9]{4,16})/funnels/preview")
def api_funnel_preview(ctx):
    conn = ctx["conn"]
    site = _site_required(conn, ctx["match"][0])
    body = ctx["json"]()
    try:
        steps = [insights.normalize_step(s) for s in (body.get("steps") or [])][: insights.MAX_FUNNEL_STEPS]
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_funnel")
    if len(steps) < 2:
        raise ApiError(400, "漏斗至少需要 2 个步骤", "invalid_funnel")
    rng = _range_from_query(ctx["query"], site)
    return insights.funnel_report(conn, site["id"], steps, rng["start"], rng["end"], {"bot": "human"})


# --------------------------------------------------------------------------- performance / errors

@route("GET", r"/api/perf")
def api_perf(ctx):
    conn = ctx["conn"]
    qs = ctx["query"]
    site = _optional_site(conn, qs)
    rng = _range_from_query(qs, site)
    device = query_param(qs, "device", "")
    device = device if device in ("desktop", "mobile", "tablet") else ""
    return insights.perf_report(conn, site["id"] if site else None, rng["start"], rng["end"], rng["tz"], device)


@route("GET", r"/api/errors")
def api_errors(ctx):
    conn = ctx["conn"]
    qs = ctx["query"]
    site = _optional_site(conn, qs)
    rng = _range_from_query(qs, site)
    kind = query_param(qs, "kind", "")
    return insights.errors_report(conn, site["id"] if site else None, rng["start"], rng["end"], rng["tz"], kind)


@route("GET", r"/api/errors/samples")
def api_error_samples(ctx):
    conn = ctx["conn"]
    qs = ctx["query"]
    site = _optional_site(conn, qs)
    fp = query_param(qs, "fp", "")
    if not re.fullmatch(r"[0-9a-f]{16}", fp):
        raise ApiError(400, "fp 参数不正确", "bad_request")
    return {"samples": insights.error_samples(conn, site["id"] if site else None, fp)}


# --------------------------------------------------------------------------- notifications / alerts / reports

@route("GET", r"/api/notify")
def api_notify_get(ctx):
    conn = ctx["conn"]
    return {
        "channels": notify.public_channels(conn),
        "channel_types": notify.CHANNEL_TYPES,
        "smtp": notify.public_smtp(conn),
        "alerts": notify.list_alerts(conn),
        "alert_kinds": notify.ALERT_KINDS,
        "report": notify.get_report_config(conn),
        "mask": notify.MASK,
    }


@route("POST", r"/api/notify/channels")
def api_channel_create(ctx):
    conn = ctx["conn"]
    try:
        cid = notify.save_channel(conn, ctx["json"]())
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_channel")
    audit(conn, "notify_channel_create", ctx["user"]["username"], cid)
    conn.commit()
    return {"ok": True, "id": cid}


@route("PUT", r"/api/notify/channels/(ch_[0-9a-f]{8})")
def api_channel_update(ctx):
    conn = ctx["conn"]
    try:
        notify.save_channel(conn, ctx["json"](), ctx["match"][0])
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_channel")
    except LookupError as e:
        raise ApiError(404, str(e), "not_found")
    audit(conn, "notify_channel_update", ctx["user"]["username"], ctx["match"][0])
    conn.commit()
    return {"ok": True}


@route("DELETE", r"/api/notify/channels/(ch_[0-9a-f]{8})")
def api_channel_delete(ctx):
    conn = ctx["conn"]
    try:
        notify.delete_channel(conn, ctx["match"][0])
    except LookupError as e:
        raise ApiError(404, str(e), "not_found")
    audit(conn, "notify_channel_delete", ctx["user"]["username"], ctx["match"][0])
    conn.commit()
    return {"ok": True}


@route("POST", r"/api/notify/channels/(ch_[0-9a-f]{8})/test")
def api_channel_test(ctx):
    conn = ctx["conn"]
    ch = next((c for c in notify.get_channels(conn) if c.get("id") == ctx["match"][0]), None)
    if not ch:
        raise ApiError(404, "通知渠道不存在", "not_found")
    try:
        notify.send_to_channel(conn, ch, "Lyb Analytics 测试消息",
                               "这是一条测试消息。收到说明通知渠道配置正确。")
    except RuntimeError as e:
        audit(conn, "notify_channel_test_failed", ctx["user"]["username"], f"{ch['id']} {e}")
        conn.commit()
        raise ApiError(502, f"发送失败：{e}", "notify_failed")
    audit(conn, "notify_channel_test", ctx["user"]["username"], ch["id"])
    conn.commit()
    return {"ok": True}


@route("PUT", r"/api/notify/smtp")
def api_smtp_save(ctx):
    conn = ctx["conn"]
    try:
        notify.save_smtp(conn, ctx["json"]())
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_smtp")
    audit(conn, "notify_smtp_update", ctx["user"]["username"], "smtp settings updated")
    conn.commit()
    return {"ok": True, "smtp": notify.public_smtp(conn)}


@route("POST", r"/api/alerts")
def api_alert_create(ctx):
    conn = ctx["conn"]
    try:
        aid = notify.save_alert(conn, ctx["json"]())
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_alert")
    audit(conn, "alert_create", ctx["user"]["username"], f"#{aid}")
    conn.commit()
    return {"ok": True, "id": aid}


@route("PUT", r"/api/alerts/(\d+)")
def api_alert_update(ctx):
    conn = ctx["conn"]
    try:
        notify.save_alert(conn, ctx["json"](), int(ctx["match"][0]))
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_alert")
    except LookupError as e:
        raise ApiError(404, str(e), "not_found")
    audit(conn, "alert_update", ctx["user"]["username"], f"#{ctx['match'][0]}")
    conn.commit()
    return {"ok": True}


@route("DELETE", r"/api/alerts/(\d+)")
def api_alert_delete(ctx):
    conn = ctx["conn"]
    n = conn.execute("DELETE FROM alerts WHERE id=?", (int(ctx["match"][0]),)).rowcount
    if not n:
        raise ApiError(404, "告警规则不存在", "not_found")
    audit(conn, "alert_delete", ctx["user"]["username"], f"#{ctx['match'][0]}")
    conn.commit()
    return {"ok": True}


@route("POST", r"/api/alerts/(\d+)/check")
def api_alert_check(ctx):
    """Evaluate one rule now without sending anything (shows what it would report)."""
    conn = ctx["conn"]
    aid = int(ctx["match"][0])
    if not conn.execute("SELECT 1 FROM alerts WHERE id=?", (aid,)).fetchone():
        raise ApiError(404, "告警规则不存在", "not_found")
    return {"results": notify.run_alerts(conn, only_id=aid, dry_run=True)}


@route("GET", r"/api/alerts/history")
def api_alert_history(ctx):
    try:
        limit = int(query_param(ctx["query"], "limit", "100"))
    except ValueError:
        limit = 100
    return {"events": notify.alert_history(ctx["conn"], limit)}


@route("PUT", r"/api/reports/config")
def api_report_config(ctx):
    conn = ctx["conn"]
    try:
        cfg = notify.save_report_config(conn, ctx["json"]())
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_report")
    audit(conn, "report_config_update", ctx["user"]["username"],
          f"enabled={cfg['enabled']} period={cfg['period']} channels={len(cfg['channels'])}")
    conn.commit()
    return {"ok": True, "report": cfg}


@route("GET", r"/api/reports")
def api_reports(ctx):
    return {"reports": notify.list_reports(ctx["conn"])}


@route("GET", r"/api/reports/(\d+)")
def api_report_get(ctx):
    row = ctx["conn"].execute("SELECT * FROM reports WHERE id=?", (int(ctx["match"][0]),)).fetchone()
    if not row:
        raise ApiError(404, "报告不存在", "not_found")
    d = dict(row)
    try:
        d["delivery"] = json.loads(d["delivery"] or "[]")
    except Exception:
        d["delivery"] = []
    return d


@route("POST", r"/api/reports/generate")
def api_report_generate(ctx):
    conn = ctx["conn"]
    body = ctx["json"]()
    period = body.get("period") if body.get("period") in ("daily", "weekly", "monthly") else None
    site_id = body.get("site")
    if site_id:
        _site_required(conn, str(site_id))
    rep = notify.generate_report(conn, period=period, site_id=(str(site_id) if site_id is not None else None),
                                 send=bool(body.get("send")), with_ai=body.get("ai_summary"))
    audit(conn, "report_generate", ctx["user"]["username"],
          f"#{rep['id']} sent={bool(body.get('send'))} ok={sum(1 for d in rep['delivery'] if d.get('ok'))}")
    conn.commit()
    return rep


@route("POST", r"/api/sites/([a-z0-9]{4,16})/clear")
def api_clear_site(ctx):
    sid = ctx["match"][0]
    body = ctx["json"]()
    if body.get("confirm") != "DELETE":
        raise ApiError(400, "需要二次确认：请提交 confirm=DELETE", "confirm_required")
    conn = ctx["conn"]
    site = get_site_by_id(conn, sid)
    if not site:
        raise ApiError(404, "站点不存在", "not_found")
    pv = conn.execute("DELETE FROM pageviews WHERE site_id=?", (sid,)).rowcount
    ev = conn.execute("DELETE FROM events WHERE site_id=?", (sid,)).rowcount
    clear_site_diagnostics(conn, sid)
    audit(conn, "clear_site", ctx["user"]["username"], f"{sid} pv={pv} ev={ev}")
    conn.commit()
    return {"ok": True, "deleted_pageviews": pv, "deleted_events": ev}


# --------------------------------------------------------------------------- HTTP plumbing

def make_cookie(value, secure, max_age):
    parts = [f"{SESSION_COOKIE}={value}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LybAnalytics/" + VERSION
    sys_version = ""

    def log_message(self, fmt, *args):
        if os.environ.get("SEO_QUIET"):
            return
        sys.stderr.write("[%s] %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.address_string(), fmt % args))

    def do_OPTIONS(self):
        self._send(204, b"", headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "86400",
        })

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def _read_body(self, limit=None):
        limit = limit or MAX_PAYLOAD
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise ApiError(413, "请求体过大", "too_large")
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _handle(self, method):
        started = time.time()
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        db_path = self.server.db_path
        conn = None
        try:
            if not path.startswith("/api/"):
                if method != "GET":
                    raise ApiError(404, "not found", "not_found")
                self._serve_static(path)
                return

            conn = connect(db_path)
            conn.execute("PRAGMA foreign_keys=ON")
            ip = client_ip(self.headers, self.client_address[0] if self.client_address else "")
            token = auth.parse_cookies(self.headers.get("Cookie", "")).get(SESSION_COOKIE)
            user = get_session_user(conn, token) if token else None
            sess = get_session(conn, token) if (token and not user) else None
            mfa_required = bool(sess and not sess["mfa_ok"])
            proto = (get_header(self.headers, "x-forwarded-proto", "") or "").split(",")[0].strip().lower()
            is_https = proto == "https" or bool(get_header(self.headers, "cf-visitor", "").find("https") >= 0)

            ctx = {
                "conn": conn,
                "headers": self.headers,
                "ip": ip,
                "query": qs,
                "match": [],
                "user": user,
                "mfa_required": mfa_required,
                "is_https": is_https,
                "body": b"",
                "secret": None,
                "method": method,
                "path": path,
            }
            ctx["secret"] = get_secret(conn) if path in ("/api/collect", "/api/collect/batch") else None

            def json_body(limit=MAX_PAYLOAD):
                if not ctx["body"]:
                    raise ApiError(400, "empty body", "empty_body")
                try:
                    data = json.loads(ctx["body"].decode("utf-8", "replace"))
                except Exception:
                    raise ApiError(400, "invalid json", "bad_request")
                if not isinstance(data, dict):
                    raise ApiError(400, "json object expected", "bad_request")
                return data

            ctx["json"] = json_body

            matched = None
            for m, pattern, auth_required, fn in ROUTES:
                if m != method:
                    continue
                mo = pattern.match(path)
                if mo:
                    matched = (pattern, auth_required, fn, mo)
                    break
            if not matched:
                raise ApiError(404, "接口不存在", "not_found")
            _, auth_required, fn, mo = matched

            body_limit = BODY_LIMITS.get(path, MAX_PAYLOAD)

            # CSRF guard for cookie-authenticated write operations
            if (auth_required or path.startswith("/api/auth/")) and method in ("POST", "PATCH", "PUT", "DELETE"):
                origin = get_header(self.headers, "Origin", "")
                host = get_header(self.headers, "Host", "")
                if origin:
                    if normalize_host(origin) != normalize_host(host):
                        raise ApiError(403, "跨站请求被拒绝", "csrf")
                if not ctx["body"] and int(self.headers.get("Content-Length") or 0) > 0:
                    ctx["body"] = self._read_body(body_limit)

            if not ctx["body"] and method in ("POST", "PATCH", "PUT") and path != "/api/auth/logout":
                ctx["body"] = self._read_body(body_limit)

            if auth_required and not user:
                raise ApiError(401, "请先登录", "unauthorized")

            ctx["match"] = list(mo.groups())
            result = fn(ctx)

            if isinstance(result, dict) and "_raw" in result:
                self._send(result.get("_status", 200), result["_raw"],
                           content_type=result.get("_content_type", "application/octet-stream"),
                           headers=result.get("_headers"))
                return
            if isinstance(result, dict) and "_status" in result:
                extra = {}
                if ctx.get("set_cookie"):
                    extra["Set-Cookie"] = ctx["set_cookie"]
                if path.startswith("/api/collect") or path.startswith("/api/"):
                    extra["Access-Control-Allow-Origin"] = "*"
                self._send(result["_status"], b"", headers=extra)
                return
            headers = {}
            if ctx.get("set_cookie"):
                headers["Set-Cookie"] = ctx["set_cookie"]
            if path.startswith("/api/collect"):
                headers["Access-Control-Allow-Origin"] = "*"
            self._send_json(200, result, headers=headers)
        except ApiError as e:
            self._send_json(e.status, {"error": e.message, "code": e.code})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            try:
                self._send_json(500, {"error": "服务器内部错误", "code": "internal_error"})
            except Exception:
                pass
        finally:
            if conn is not None:
                conn.close()
            if os.environ.get("SEO_ACCESS_LOG"):
                sys.stderr.write("%s %s %s %.1fms\n" % (method, path, getattr(self, "last_status", "-"), (time.time() - started) * 1000))

    def _send_json(self, status, obj, headers=None):
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, body, content_type="application/json; charset=utf-8", headers=headers)

    def _send(self, status, body, content_type="text/plain; charset=utf-8", headers=None):
        self.last_status = status
        if status == 204:
            self.send_response(204)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        hdrs = {
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "strict-origin-when-cross-origin",
        }
        if headers:
            hdrs.update(headers)
        if hdrs.get("Cache-Control") is None and status == 200 and "json" in content_type:
            hdrs["Cache-Control"] = "no-store"
        self.send_response(status)
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _serve_static(self, path):
        if path in ("/t.js", "/tracker.js"):
            try:
                with open(TRACKER_FILE, "rb") as f:
                    data = f.read()
            except OSError:
                raise ApiError(404, "tracker not found", "not_found")
            self._send(200, data, content_type="application/javascript; charset=utf-8", headers={
                "Cache-Control": "public, max-age=600",
                "Access-Control-Allow-Origin": "*",
            })
            return

        rel = path.lstrip("/")
        if not rel:
            rel = "index.html"
        static_root = os.path.realpath(STATIC_DIR)
        candidate = os.path.realpath(os.path.join(static_root, rel))
        if not candidate.startswith(static_root + os.sep) and candidate != static_root:
            raise ApiError(403, "forbidden", "forbidden")
        if not os.path.isfile(candidate):
            # SPA history fallback for client-side routes
            if "." in os.path.basename(path) and not path.endswith(".html"):
                raise ApiError(404, "not found", "not_found")
            candidate = os.path.join(static_root, "index.html")
            if not os.path.isfile(candidate):
                raise ApiError(404, "frontend not built", "not_built")
        ctype = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        with open(candidate, "rb") as f:
            data = f.read()

        is_asset = "/assets/" in candidate
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable" if is_asset else "no-cache",
            "Content-Security-Policy": (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
                "frame-ancestors 'self'; base-uri 'self'"
            ),
            "X-Frame-Options": "SAMEORIGIN",
        }
        # gzip text assets when client supports it
        accept = get_header(self.headers, "Accept-Encoding", "")
        if "gzip" in accept and len(data) > 1024 and (
            ctype.startswith("text/") or "javascript" in ctype or "json" in ctype or "svg" in ctype
        ):
            data = gzip.compress(data, compresslevel=6)
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = "Accept-Encoding"
        self._send(200, data, content_type=ctype, headers=headers)


class AnalyticsServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, addr, handler, db_path):
        self.db_path = db_path
        super().__init__(addr, handler)


# --------------------------------------------------------------------------- CLI

def snippet_for(site, base_url=None):
    base = (base_url or os.environ.get("SEO_PUBLIC_URL") or "https://seo.lyb-world.com").rstrip("/")
    return (
        f'<script defer src="{base}/t.js" data-site="{site["token"]}"></script>'
    )


def cmd_serve(args):
    db_path = args.db
    init_db(db_path)
    conn = connect(db_path)
    get_secret(conn)
    admin_file = os.path.join(os.path.dirname(os.path.abspath(db_path)), "initial-admin.txt")
    created = ensure_admin(conn, args.username, args.password, admin_file)
    conn.close()
    if created:
        print("=" * 60)
        print("Initial admin account created")
        print(f"  username: {created['username']}")
        print(f"  password: {created['password']}")
        if created.get("generated"):
            print(f"  written to: {admin_file}")
        print("=" * 60, flush=True)
    def _retention_loop():
        default_days = int(os.environ.get("SEO_RETENTION_DAYS") or 365)
        max_rows = int(os.environ.get("SEO_MAX_ROWS_PER_SITE") or 300000)
        while True:
            try:
                c = connect(db_path)
                res = prune_data(c, default_days, max_rows)
                c.close()
                if res["pageviews"] or res["events"]:
                    print(f"retention: removed pageviews={res['pageviews']} events={res['events']}", flush=True)
            except Exception as exc:  # never crash the server because of cleanup
                print(f"retention error: {exc}", flush=True)
            time.sleep(1800)

    threading.Thread(target=_retention_loop, name="retention", daemon=True).start()

    geo_svc = geo_resolver(db_path).service
    geo_svc.ensure_data()

    def _geo_backfill_loop():
        # Fill historical rows that were stored before a geo source was available.
        time.sleep(5)
        for _ in range(120):  # wait up to ~10 min for a first download
            if geo_svc.status()["ip2region_v4"]["exists"]:
                break
            time.sleep(5)
        while True:
            try:
                c = connect(db_path)
                res = geo_backfill(c, geo_svc, limit=20000, online=True)
                c.close()
                if res["fixed_rows"] or res["queued_online"]:
                    print(f"geo backfill: fixed_rows={res['fixed_rows']} queued={res['queued_online']} "
                          f"remaining={res['remaining_rows']}", flush=True)
            except Exception as exc:
                print(f"geo backfill error: {exc}", flush=True)
            geo_svc.ensure_data()
            time.sleep(3600)

    threading.Thread(target=_geo_backfill_loop, name="geo-backfill", daemon=True).start()

    def _monitor_loop():
        # alert rules + scheduled reports; SEO_MONITOR=0 turns both off
        if os.environ.get("SEO_MONITOR", "1") == "0":
            return
        time.sleep(30)
        while True:
            try:
                c = connect(db_path)
                fired = notify.run_alerts(c)
                for f in fired:
                    print(f"alert: {f.get('title')}", flush=True)
                rep = notify.run_scheduled_report(c)
                if rep:
                    print(f"report sent: {rep['title']}", flush=True)
                c.close()
            except Exception as exc:
                print(f"monitor error: {exc}", flush=True)
            time.sleep(300)

    threading.Thread(target=_monitor_loop, name="monitor", daemon=True).start()
    httpd = AnalyticsServer((args.host, args.port), Handler, db_path)
    print(f"Lyb Analytics {VERSION} listening on http://{args.host}:{args.port} (db={db_path})", flush=True)

    def _stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _stop)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def cmd_init(args):
    init_db(args.db)
    conn = connect(args.db)
    get_secret(conn)
    created = ensure_admin(conn, args.username, args.password,
                           os.path.join(os.path.dirname(os.path.abspath(args.db)), "initial-admin.txt"))
    if created:
        print(json.dumps(created, ensure_ascii=False))
    elif args.reset:
        now = now_ts()
        pw = args.password or secrets.token_urlsafe(12)
        conn.execute("UPDATE users SET password_hash=?, updated_at=? WHERE username=?", (hash_password(pw), now, args.username))
        if conn.total_changes == 0:
            conn.execute("INSERT INTO users(username, password_hash, created_at, updated_at) VALUES(?,?,?,?)",
                         (args.username, hash_password(pw), now, now))
        conn.commit()
        print(json.dumps({"username": args.username, "password": pw, "reset": True}, ensure_ascii=False))
    else:
        print("admin already exists (use --reset to set a new password)")
    conn.close()


def cmd_add_site(args):
    init_db(args.db)
    conn = connect(args.db)
    domain = normalize_host(args.domain)
    if not domain:
        print("invalid domain", file=sys.stderr)
        sys.exit(2)
    existing = conn.execute("SELECT * FROM sites WHERE domain=?", (domain,)).fetchone()
    if existing:
        site = row_to_site(existing)
        print(f"site already exists: {site['id']} {site['domain']}")
    else:
        now = now_ts()
        sid = new_site_id(conn)
        token = new_site_token()
        aliases = ",".join(normalize_host(a) for a in (args.aliases or []) if normalize_host(a))
        conn.execute(
            """INSERT INTO sites(id, name, domain, aliases, token, timezone, created_at, updated_at, archived, settings)
               VALUES(?,?,?,?,?,?,?,?,0,'{}')""",
            (sid, args.name or domain, domain, aliases, token, args.timezone, now, now),
        )
        conn.commit()
        site = get_site_by_id(conn, sid)
        print(f"created site: {site['id']} {site['domain']}")
    print(snippet_for(site, args.base_url))
    conn.close()


def cmd_list_sites(args):
    init_db(args.db)
    conn = connect(args.db)
    since = now_ts() - 7 * 86400
    for r in conn.execute("SELECT * FROM sites ORDER BY created_at").fetchall():
        s = row_to_site(r)
        a = site_activity(conn, s["id"], since)
        last = datetime.fromtimestamp(a["last_ts"], tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if a["last_ts"] else "never"
        print(f"{s['id']}  {s['domain']:<32}  {s['name']:<20}  7d PV={a['pv']:<7} UV={a['uv']:<6} last={last}")
    conn.close()


def cmd_reset_password(args):
    init_db(args.db)
    conn = connect(args.db)
    now = now_ts()
    pw = args.password or secrets.token_urlsafe(12)
    row = conn.execute("SELECT id FROM users WHERE username=?", (args.username,)).fetchone()
    if row:
        conn.execute("UPDATE users SET password_hash=?, updated_at=? WHERE id=?", (hash_password(pw), now, row["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
    else:
        conn.execute("INSERT INTO users(username, password_hash, created_at, updated_at) VALUES(?,?,?,?)",
                     (args.username, hash_password(pw), now, now))
    conn.commit()
    print(f"username={args.username}\npassword={pw}")
    conn.close()


def cmd_prune(args):
    init_db(args.db)
    conn = connect(args.db)
    cutoff = now_ts() - args.days * 86400
    pv = conn.execute("DELETE FROM pageviews WHERE ts < ?", (cutoff,)).rowcount
    ev = conn.execute("DELETE FROM events WHERE ts < ?", (cutoff,)).rowcount
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now_ts(),))
    conn.commit()
    print(f"pruned pageviews={pv} events={ev} older than {args.days} days")
    conn.close()


def cmd_backfill_geo(args):
    init_db(args.db)
    svc = geo_resolver(args.db).service
    if args.download:
        print("downloading ip2region data…", flush=True)
        svc.ensure_data(force=True, wait=True)
    conn = connect(args.db)
    total = {"fixed_rows": 0, "queued_online": 0}
    while True:
        res = geo_backfill(conn, svc, limit=20000, online=not args.offline_only)
        total["fixed_rows"] += res["fixed_rows"]
        total["queued_online"] += res["queued_online"]
        if res["fixed_rows"] == 0:
            break
    conn.close()
    if total["queued_online"]:
        print(f"waiting for {total['queued_online']} online lookups…", flush=True)
        deadline = time.time() + max(10, args.wait)
        while time.time() < deadline and svc.status()["queue"]:
            time.sleep(1)
    st = svc.status()
    conn = connect(args.db)
    remaining = conn.execute("SELECT COUNT(*) FROM pageviews WHERE country='' AND ip != ''").fetchone()[0]
    conn.close()
    print(json.dumps({**total, "remaining_rows": remaining, "online_ok": st["online_ok"],
                      "online_fail": st["online_fail"]}, ensure_ascii=False))


def build_parser():
    p = argparse.ArgumentParser(prog="lyb-analytics", description="Lyb Analytics backend")
    p.add_argument("--db", default=default_db_path(), help="SQLite database path (default: SEO_DB or ./data/analytics.db)")
    sub = p.add_subparsers(dest="command")

    s = sub.add_parser("serve", help="run the HTTP server")
    s.add_argument("--db", default=argparse.SUPPRESS, help="SQLite database path (alternative to the global --db)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument("--username", default=None)
    s.add_argument("--password", default=None)
    s.set_defaults(func=cmd_serve)

    i = sub.add_parser("init", help="initialize the database and admin user")
    i.add_argument("--username", default="admin")
    i.add_argument("--password", default=None)
    i.add_argument("--reset", action="store_true")
    i.set_defaults(func=cmd_init)

    a = sub.add_parser("add-site", help="create a site and print its snippet")
    a.add_argument("--name", default="")
    a.add_argument("--domain", required=True)
    a.add_argument("--aliases", nargs="*", default=[])
    a.add_argument("--timezone", default="Asia/Shanghai")
    a.add_argument("--base-url", default="")
    a.set_defaults(func=cmd_add_site)

    l = sub.add_parser("list-sites", help="list sites with 7d traffic")
    l.set_defaults(func=cmd_list_sites)

    r = sub.add_parser("reset-password", help="reset an admin password")
    r.add_argument("--username", default="admin")
    r.add_argument("--password", default=None)
    r.set_defaults(func=cmd_reset_password)

    pr = sub.add_parser("prune", help="delete data older than N days")
    pr.add_argument("--days", type=int, default=365)
    pr.set_defaults(func=cmd_prune)

    g = sub.add_parser("backfill-geo", help="fill country/region/city/ISP for stored visits")
    g.add_argument("--download", action="store_true", help="download / refresh the ip2region data first")
    g.add_argument("--offline-only", action="store_true", help="do not call the online lookup API")
    g.add_argument("--wait", type=int, default=120, help="seconds to wait for queued online lookups")
    g.set_defaults(func=cmd_backfill_geo)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 1
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
