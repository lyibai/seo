"""Notification channels, alert rules and scheduled reports (stdlib only).

Channels: WeCom / DingTalk / Feishu / Slack robots, a generic JSON webhook, or e-mail via SMTP.
Secrets (webhook URLs, signing secrets, SMTP password) are stored in the settings table and
are never returned to the browser unmasked.
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import secrets as _secrets
import smtplib
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, time as dtime
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid

from stats import DAY, _pct, _totals, _top_pages, _group_breakdown, _geo_breakdown, resolve_tz
import insights

CHANNEL_TYPES = {
    "wecom": "企业微信机器人",
    "dingtalk": "钉钉机器人",
    "feishu": "飞书机器人",
    "slack": "Slack",
    "webhook": "通用 Webhook",
    "email": "邮件",
}
ALERT_KINDS = {
    "traffic_drop": "流量骤降",
    "traffic_spike": "流量激增",
    "no_data": "长时间无数据",
    "error_spike": "前端错误激增",
    "slow_lcp": "页面加载变慢",
}
MAX_CHANNELS = 20
MAX_ALERTS = 50
MASK = "••••••"
HTTP_TIMEOUT = 10
_lock = threading.Lock()


# --------------------------------------------------------------------------- settings storage

def _get(conn, key, default):
    try:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except Exception:
        return default
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return default


def _put(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), int(time.time())))


def get_channels(conn):
    v = _get(conn, "notify.channels", [])
    return v if isinstance(v, list) else []


def get_smtp(conn):
    v = _get(conn, "notify.smtp", {})
    return v if isinstance(v, dict) else {}


REPORT_DEFAULTS = {"enabled": False, "period": "weekly", "weekday": 1, "hour": 9, "tz": "Asia/Shanghai",
                   "site": "", "channels": [], "ai_summary": False}


def get_report_config(conn):
    v = _get(conn, "report.config", {})
    out = dict(REPORT_DEFAULTS)
    if isinstance(v, dict):
        out.update({k: v[k] for k in REPORT_DEFAULTS if k in v})
    return out


def _mask_url(url):
    if not url:
        return ""
    try:
        sp = urllib.parse.urlsplit(url)
        return f"{sp.scheme}://{sp.netloc}/{MASK}"
    except Exception:
        return MASK


def public_channels(conn):
    out = []
    for c in get_channels(conn):
        out.append({
            "id": c.get("id"), "name": c.get("name"), "type": c.get("type"),
            "type_label": CHANNEL_TYPES.get(c.get("type"), c.get("type")),
            "url": _mask_url(c.get("url")) if c.get("url") else "",
            "has_secret": bool(c.get("secret")),
            "to": c.get("to") or [],
            "enabled": c.get("enabled", True) is not False,
        })
    return out


def public_smtp(conn):
    s = get_smtp(conn)
    return {"host": s.get("host", ""), "port": s.get("port", 465), "security": s.get("security", "ssl"),
            "user": s.get("user", ""), "from": s.get("from", ""), "has_password": bool(s.get("password"))}


def _check_url(url):
    """Webhook targets must be public https endpoints (prevents requests into the server's own network)."""
    try:
        sp = urllib.parse.urlsplit(url)
    except Exception:
        raise ValueError("Webhook 地址格式不正确")
    if sp.scheme != "https" or not sp.hostname:
        raise ValueError("Webhook 地址必须以 https:// 开头")
    try:
        infos = socket.getaddrinfo(sp.hostname, sp.port or 443, proto=socket.IPPROTO_TCP)
    except Exception:
        raise ValueError(f"无法解析域名：{sp.hostname}")
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast:
            raise ValueError("Webhook 地址不能指向内网或本机")
    return url


def _emails(v):
    if isinstance(v, str):
        v = v.replace("；", ",").replace(";", ",").replace("\n", ",").split(",")
    out = []
    for e in v or []:
        e = str(e).strip()
        if e and "@" in e and len(e) <= 120 and " " not in e:
            out.append(e)
    return out[:20]


def save_channel(conn, body, channel_id=None):
    ctype = str(body.get("type") or "")
    if ctype not in CHANNEL_TYPES:
        raise ValueError("不支持的通知渠道类型")
    name = str(body.get("name") or "").strip()[:40] or CHANNEL_TYPES[ctype]
    channels = get_channels(conn)
    existing = next((c for c in channels if c.get("id") == channel_id), None) if channel_id else None
    if channel_id and not existing:
        raise LookupError("通知渠道不存在")
    rec = dict(existing or {})
    rec.update({"name": name, "type": ctype, "enabled": body.get("enabled", True) is not False})
    if ctype == "email":
        rec["to"] = _emails(body.get("to"))
        if not rec["to"]:
            raise ValueError("请填写至少一个收件人邮箱")
        rec.pop("url", None)
        rec.pop("secret", None)
    else:
        url = str(body.get("url") or "").strip()
        if url and MASK not in url:
            rec["url"] = _check_url(url)
        if not rec.get("url"):
            raise ValueError("请填写机器人 Webhook 地址")
        secret = body.get("secret")
        if body.get("clear_secret"):
            rec.pop("secret", None)
        elif isinstance(secret, str) and secret.strip() and MASK not in secret:
            rec["secret"] = secret.strip()[:200]
    if existing:
        channels = [rec if c.get("id") == channel_id else c for c in channels]
    else:
        if len(channels) >= MAX_CHANNELS:
            raise ValueError(f"最多 {MAX_CHANNELS} 个通知渠道")
        rec["id"] = "ch_" + _secrets.token_hex(4)
        channels.append(rec)
    _put(conn, "notify.channels", channels)
    return rec["id"]


def delete_channel(conn, channel_id):
    channels = get_channels(conn)
    left = [c for c in channels if c.get("id") != channel_id]
    if len(left) == len(channels):
        raise LookupError("通知渠道不存在")
    _put(conn, "notify.channels", left)


def save_smtp(conn, body):
    cur = get_smtp(conn)
    host = str(body.get("host") or "").strip()[:120]
    try:
        port = int(body.get("port") or 465)
    except Exception:
        raise ValueError("端口必须是数字")
    if not 1 <= port <= 65535:
        raise ValueError("端口范围 1–65535")
    security = str(body.get("security") or "ssl")
    if security not in ("ssl", "starttls", "none"):
        raise ValueError("加密方式只支持 ssl / starttls / none")
    rec = {"host": host, "port": port, "security": security,
           "user": str(body.get("user") or "").strip()[:120],
           "from": str(body.get("from") or "").strip()[:160]}
    pw = body.get("password")
    if body.get("clear_password"):
        pass
    elif isinstance(pw, str) and pw and MASK not in pw:
        rec["password"] = pw[:200]
    elif cur.get("password"):
        rec["password"] = cur["password"]
    _put(conn, "notify.smtp", rec)


def save_report_config(conn, body):
    cfg = get_report_config(conn)
    if "enabled" in body:
        cfg["enabled"] = bool(body.get("enabled"))
    if body.get("period") in ("daily", "weekly", "monthly"):
        cfg["period"] = body["period"]
    for k, lo, hi in (("weekday", 1, 7), ("hour", 0, 23)):
        if k in body:
            try:
                cfg[k] = max(lo, min(hi, int(body[k])))
            except Exception:
                raise ValueError(f"{k} 不正确")
    if body.get("tz"):
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(str(body["tz"]))
            cfg["tz"] = str(body["tz"])
        except Exception:
            raise ValueError("时区不正确，例如 Asia/Shanghai")
    if "site" in body:
        cfg["site"] = str(body.get("site") or "")[:16]
    if "channels" in body:
        ids = {c.get("id") for c in get_channels(conn)}
        cfg["channels"] = [c for c in (body.get("channels") or []) if c in ids][:10]
    if "ai_summary" in body:
        cfg["ai_summary"] = bool(body.get("ai_summary"))
    _put(conn, "report.config", cfg)
    return cfg


# --------------------------------------------------------------------------- delivery

def _http_json(url, payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8",
                                          "User-Agent": "LybAnalytics-Notify/1"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        body = resp.read(4096).decode("utf-8", "replace")
    try:
        j = json.loads(body or "{}")
    except Exception:
        j = {}
    # robot APIs answer 200 with an error code in the body
    code = j.get("errcode", j.get("code", 0)) if isinstance(j, dict) else 0
    if code not in (0, None, "0"):
        msg = j.get("errmsg") or j.get("msg") or body[:200]
        raise RuntimeError(f"对方返回错误：{msg}")
    return True


def _dingtalk_url(url, secret):
    if not secret:
        return url
    ts = str(int(time.time() * 1000))
    sign = base64.b64encode(hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256).digest())
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}timestamp={ts}&sign={urllib.parse.quote_plus(sign.decode())}"


def _feishu_sign(secret):
    ts = str(int(time.time()))
    sign = base64.b64encode(hmac.new(f"{ts}\n{secret}".encode(), b"", hashlib.sha256).digest()).decode()
    return ts, sign


def _clip_bytes(text, limit):
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[: limit - 30].decode("utf-8", "ignore") + "\n…（内容过长已截断）"


def _send_email(conn, channel, title, text):
    smtp = get_smtp(conn)
    if not smtp.get("host"):
        raise RuntimeError("尚未配置 SMTP 发信服务器")
    sender = smtp.get("from") or smtp.get("user")
    if not sender:
        raise RuntimeError("请填写发件人地址")
    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = Header(title, "utf-8")
    msg["From"] = formataddr((str(Header("Lyb Analytics", "utf-8")), sender)) if "<" not in sender else sender
    msg["To"] = ", ".join(channel.get("to") or [])
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid("lyb")
    ctx = ssl.create_default_context()
    if smtp.get("security") == "ssl":
        server = smtplib.SMTP_SSL(smtp["host"], int(smtp.get("port") or 465), timeout=20, context=ctx)
    else:
        server = smtplib.SMTP(smtp["host"], int(smtp.get("port") or 587), timeout=20)
        if smtp.get("security") == "starttls":
            server.starttls(context=ctx)
    try:
        if smtp.get("user") and smtp.get("password"):
            server.login(smtp["user"], smtp["password"])
        server.sendmail(sender.split("<")[-1].rstrip(">").strip(), channel.get("to") or [], msg.as_string())
    finally:
        try:
            server.quit()
        except Exception:
            pass


def send_to_channel(conn, channel, title, text):
    """Deliver one message. Raises RuntimeError with a readable reason on failure."""
    ctype = channel.get("type")
    try:
        if ctype == "email":
            _send_email(conn, channel, title, text)
            return True
        url = channel.get("url") or ""
        _check_url(url)
        secret = channel.get("secret") or ""
        md = f"### {title}\n\n{text}"
        if ctype == "wecom":
            return _http_json(url, {"msgtype": "markdown", "markdown": {"content": _clip_bytes(md, 4000)}})
        if ctype == "dingtalk":
            return _http_json(_dingtalk_url(url, secret),
                              {"msgtype": "markdown", "markdown": {"title": title[:60], "text": _clip_bytes(md, 18000)}})
        if ctype == "feishu":
            payload = {"msg_type": "text", "content": {"text": _clip_bytes(f"{title}\n\n{text}", 28000)}}
            if secret:
                payload["timestamp"], payload["sign"] = _feishu_sign(secret)
            return _http_json(url, payload)
        if ctype == "slack":
            return _http_json(url, {"text": _clip_bytes(f"*{title}*\n{text}", 38000)})
        return _http_json(url, {"source": "lyb-analytics", "title": title, "text": text, "markdown": md})
    except RuntimeError:
        raise
    except ValueError as e:
        raise RuntimeError(str(e))
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("SMTP 登录失败，请检查用户名和授权码")
    except Exception as e:  # network errors, timeouts, HTTP errors
        raise RuntimeError(f"{type(e).__name__}: {str(e)[:160]}")


def deliver(conn, channel_ids, title, text):
    """Send to several channels; returns a list of {id, name, ok, error}."""
    results = []
    by_id = {c.get("id"): c for c in get_channels(conn)}
    for cid in channel_ids or []:
        ch = by_id.get(cid)
        if not ch or ch.get("enabled") is False:
            continue
        try:
            send_to_channel(conn, ch, title, text)
            results.append({"id": cid, "name": ch.get("name"), "ok": True})
        except RuntimeError as e:
            results.append({"id": cid, "name": ch.get("name"), "ok": False, "error": str(e)})
    return results


# --------------------------------------------------------------------------- alerts

def list_alerts(conn):
    out = []
    for r in conn.execute("SELECT * FROM alerts ORDER BY id").fetchall():
        d = dict(r)
        try:
            d["channels"] = json.loads(d["channels"] or "[]")
        except Exception:
            d["channels"] = []
        try:
            d["state"] = json.loads(d.pop("last_state") or "{}")
        except Exception:
            d["state"] = {}
        d["enabled"] = bool(d["enabled"])
        d["kind_label"] = ALERT_KINDS.get(d["kind"], d["kind"])
        out.append(d)
    return out


def save_alert(conn, body, alert_id=None):
    kind = str(body.get("kind") or "")
    if kind not in ALERT_KINDS:
        raise ValueError("不支持的告警类型")
    name = str(body.get("name") or "").strip()[:60] or ALERT_KINDS[kind]
    site_id = str(body.get("site_id") or "")[:16]
    if site_id and not conn.execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone():
        raise ValueError("站点不存在")

    def num(key, default, lo, hi):
        try:
            v = float(body.get(key, default))
        except Exception:
            raise ValueError(f"{key} 必须是数字")
        return max(lo, min(hi, v))

    threshold = num("threshold", 50, 1, 10_000_000)
    window_h = int(num("window_h", 1, 1, 168))
    min_base = int(num("min_base", 20, 0, 10_000_000))
    cooldown_h = int(num("cooldown_h", 6, 1, 720))
    ids = {c.get("id") for c in get_channels(conn)}
    channels = [c for c in (body.get("channels") or []) if c in ids][:10]
    enabled = 1 if body.get("enabled", True) is not False else 0
    if alert_id:
        cur = conn.execute(
            """UPDATE alerts SET name=?, site_id=?, kind=?, threshold=?, window_h=?, min_base=?, cooldown_h=?,
                   channels=?, enabled=? WHERE id=?""",
            (name, site_id, kind, threshold, window_h, min_base, cooldown_h, json.dumps(channels), enabled, alert_id))
        if not cur.rowcount:
            raise LookupError("告警规则不存在")
        return alert_id
    if conn.execute("SELECT COUNT(*) AS c FROM alerts").fetchone()["c"] >= MAX_ALERTS:
        raise ValueError(f"最多 {MAX_ALERTS} 条告警规则")
    cur = conn.execute(
        """INSERT INTO alerts(name, site_id, kind, threshold, window_h, min_base, cooldown_h, channels, enabled, created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (name, site_id, kind, threshold, window_h, min_base, cooldown_h, json.dumps(channels), enabled, int(time.time())))
    return cur.lastrowid


def _pv(conn, site_id, start, end):
    return conn.execute("SELECT COUNT(*) AS c FROM pageviews WHERE site_id=? AND ts>=? AND ts<? AND is_bot=0",
                        (site_id, start, end)).fetchone()["c"]


def evaluate_rule(conn, rule, site, now=None):
    """Returns (firing: bool, title, detail, value). Pure read; no side effects."""
    now = int(now or time.time())
    w = int(rule["window_h"]) * 3600
    kind = rule["kind"]
    sid = site["id"]
    label = f"{site['name']}（{site['domain']}）"
    if kind in ("traffic_drop", "traffic_spike"):
        cur = _pv(conn, sid, now - w, now)
        bases = [_pv(conn, sid, now - w - k * 7 * DAY, now - k * 7 * DAY) for k in (1, 2, 3, 4)]
        base = sum(bases) / len(bases) if bases else 0
        if base < max(1, rule["min_base"]) and kind == "traffic_drop":
            return False, "", "", cur
        if kind == "traffic_drop":
            change = (cur - base) / base * 100 if base else 0
            firing = cur < base * (1 - rule["threshold"] / 100.0)
            word = "下降"
        else:
            change = (cur - base) / base * 100 if base else 100.0
            firing = cur >= max(1, rule["min_base"]) and cur > base * (1 + rule["threshold"] / 100.0)
            word = "上升"
        detail = (f"站点：{label}\n最近 {rule['window_h']} 小时浏览量 {cur}，"
                  f"过去 4 周同时段平均 {base:.1f}，{word} {abs(change):.1f}%（阈值 {rule['threshold']:g}%）。")
        return firing, f"{ALERT_KINDS[kind]}：{site['name']}", detail, cur
    if kind == "no_data":
        cur = _pv(conn, sid, now - w, now)
        had = _pv(conn, sid, now - 7 * DAY, now - w)
        firing = cur == 0 and had >= max(1, rule["min_base"])
        detail = (f"站点：{label}\n最近 {rule['window_h']} 小时没有收到任何访问数据（之前 7 天有 {had} 次浏览）。"
                  "请检查追踪脚本是否被移除、站点是否宕机或域名白名单是否变化。")
        return firing, f"{ALERT_KINDS[kind]}：{site['name']}", detail, cur
    if kind == "error_spike":
        cur = conn.execute("SELECT COUNT(*) AS c FROM errors WHERE site_id=? AND ts>=? AND kind!='404'",
                           (sid, now - w)).fetchone()["c"]
        firing = cur >= rule["threshold"]
        top = conn.execute("""SELECT message, COUNT(*) AS c FROM errors WHERE site_id=? AND ts>=? AND kind!='404'
                              GROUP BY fp ORDER BY c DESC LIMIT 3""", (sid, now - w)).fetchall()
        lines = "\n".join(f"- {r['message'][:120] or '(无消息)'} × {r['c']}" for r in top)
        detail = (f"站点：{label}\n最近 {rule['window_h']} 小时前端错误 {cur} 次（阈值 {rule['threshold']:g}）。"
                  + (f"\n最多的错误：\n{lines}" if lines else ""))
        return firing, f"{ALERT_KINDS[kind]}：{site['name']}", detail, cur
    if kind == "slow_lcp":
        vals = [r["lcp"] for r in conn.execute(
            "SELECT lcp FROM perf WHERE site_id=? AND ts>=? AND lcp IS NOT NULL LIMIT 50000", (sid, now - w)).fetchall()]
        p75 = insights._percentile(vals)
        firing = p75 is not None and len(vals) >= max(1, rule["min_base"]) and p75 > rule["threshold"]
        detail = (f"站点：{label}\n最近 {rule['window_h']} 小时最大内容绘制（LCP）p75 为 "
                  f"{(p75 or 0) / 1000:.2f} 秒（{len(vals)} 个样本，阈值 {rule['threshold'] / 1000:.2f} 秒）。")
        return firing, f"{ALERT_KINDS[kind]}：{site['name']}", detail, p75
    return False, "", "", None


def _rule_sites(conn, rule):
    if rule["site_id"]:
        rows = conn.execute("SELECT id, name, domain, settings FROM sites WHERE id=? AND archived=0", (rule["site_id"],)).fetchall()
    else:
        rows = conn.execute("SELECT id, name, domain, settings FROM sites WHERE archived=0").fetchall()
    out = []
    for r in rows:
        try:
            if (json.loads(r["settings"] or "{}") or {}).get("enabled") is False:
                continue
        except Exception:
            pass
        out.append(dict(r))
    return out


def run_alerts(conn, now=None, only_id=None, dry_run=False):
    """Evaluate enabled rules; notify on new incidents (respecting cooldown) and on recovery."""
    now = int(now or time.time())
    fired = []
    with _lock:
        for rule in list_alerts(conn):
            if only_id and rule["id"] != only_id:
                continue
            if not rule["enabled"] and not only_id:
                continue
            state = rule["state"] if isinstance(rule["state"], dict) else {}
            changed = False
            for site in _rule_sites(conn, rule):
                try:
                    firing, title, detail, value = evaluate_rule(conn, rule, site, now)
                except Exception as e:  # a broken rule must not stop the others
                    firing, title, detail, value = False, "", f"evaluate failed: {e}", None
                st = state.get(site["id"]) or {}
                if dry_run:
                    fired.append({"site_id": site["id"], "site": site["name"], "firing": firing,
                                  "title": title or f"{rule['kind_label']}：{site['name']}", "detail": detail})
                    continue
                if firing:
                    cool = st.get("fired", 0) + rule["cooldown_h"] * 3600
                    if not st.get("active") or now >= cool:
                        text = detail + f"\n时间：{datetime.fromtimestamp(now).strftime('%Y-%m-%d %H:%M')}"
                        res = deliver(conn, rule["channels"], title, text)
                        conn.execute(
                            "INSERT INTO alert_events(alert_id, ts, site_id, title, detail, delivery) VALUES(?,?,?,?,?,?)",
                            (rule["id"], now, site["id"], title, detail, json.dumps(res, ensure_ascii=False)))
                        st = {"active": True, "fired": now}
                        fired.append({"site_id": site["id"], "title": title, "delivery": res})
                        conn.execute("UPDATE alerts SET last_fired=? WHERE id=?", (now, rule["id"]))
                        changed = True
                elif st.get("active"):
                    title_ok = f"已恢复：{rule['kind_label']}：{site['name']}"
                    res = deliver(conn, rule["channels"], title_ok, detail or "指标已恢复正常。")
                    conn.execute(
                        "INSERT INTO alert_events(alert_id, ts, site_id, title, detail, delivery) VALUES(?,?,?,?,?,?)",
                        (rule["id"], now, site["id"], title_ok, detail, json.dumps(res, ensure_ascii=False)))
                    st = {"active": False, "fired": st.get("fired", 0), "recovered": now}
                    changed = True
                state[site["id"]] = st
            if changed and not dry_run:
                conn.execute("UPDATE alerts SET last_state=? WHERE id=?", (json.dumps(state), rule["id"]))
        if not dry_run:
            conn.commit()
    return fired


def alert_history(conn, limit=100):
    rows = conn.execute(
        """SELECT e.*, a.name AS rule_name, a.kind FROM alert_events e LEFT JOIN alerts a ON a.id=e.alert_id
           ORDER BY e.ts DESC LIMIT ?""", (max(1, min(500, limit)),)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["delivery"] = json.loads(d["delivery"] or "[]")
        except Exception:
            d["delivery"] = []
        out.append(d)
    return out


# --------------------------------------------------------------------------- reports

PERIOD_LABEL = {"daily": "日报", "weekly": "周报", "monthly": "月报"}


def period_range(period, tz_name, now=None):
    """Last complete day / ISO week (Mon–Sun) / calendar month in tz. Returns (start, end, key, label)."""
    tz = resolve_tz(tz_name)
    today = datetime.fromtimestamp(int(now or time.time()), tz).date()
    if period == "daily":
        d1 = today - timedelta(days=1)
        d2 = d1
        key = d1.isoformat()
    elif period == "monthly":
        first_this = today.replace(day=1)
        d2 = first_this - timedelta(days=1)
        d1 = d2.replace(day=1)
        key = d1.strftime("%Y-%m")
    else:
        d2 = today - timedelta(days=today.isoweekday())  # last Sunday
        d1 = d2 - timedelta(days=6)
        key = f"{d1.isocalendar()[0]}-W{d1.isocalendar()[1]:02d}"
    start = int(datetime.combine(d1, dtime.min, tzinfo=tz).timestamp())
    end = int(datetime.combine(d2 + timedelta(days=1), dtime.min, tzinfo=tz).timestamp())
    label = d1.isoformat() if d1 == d2 else f"{d1.isoformat()} ~ {d2.isoformat()}"
    return start, end, key, label


def _fmt_dur(sec):
    s = int(round(sec or 0))
    return f"{s // 60}分{s % 60:02d}秒" if s >= 60 else f"{s}秒"


def _chg(v):
    if v is None:
        return "—"
    return f"{'+' if v > 0 else ''}{v}%"


def build_report(conn, period="weekly", tz_name="Asia/Shanghai", site_id="", now=None, start=None, end=None):
    """Markdown report for the last complete period (or an explicit [start, end))."""
    if start is None or end is None:
        start, end, _key, label = period_range(period, tz_name, now)
    else:
        tz = resolve_tz(tz_name)
        label = f"{datetime.fromtimestamp(start, tz).date()} ~ {datetime.fromtimestamp(end - 1, tz).date()}"
    dur = end - start
    pstart, pend = start - dur, start
    f = {"bot": "human"}
    sid = site_id or None
    site = conn.execute("SELECT id, name, domain FROM sites WHERE id=?", (site_id,)).fetchone() if site_id else None
    scope = f"{site['name']}（{site['domain']}）" if site else "全部站点"
    cur = _totals(conn, sid, start, end, f)
    prev = _totals(conn, sid, pstart, pend, f)
    title = f"Lyb Analytics {PERIOD_LABEL.get(period, '报告')} · {scope} · {label}"
    lines = [f"**统计范围**：{label}（{tz_name}），与上一周期对比", ""]
    lines.append("**核心指标**")
    for k, name, fmt in (("pv", "浏览量", str), ("uv", "访客", str), ("sessions", "会话", str),
                         ("new_visitors", "新访客", str), ("bounce_rate", "跳出率", lambda v: f"{v}%"),
                         ("avg_duration", "平均停留", _fmt_dur)):
        lines.append(f"- {name}：{fmt(cur.get(k, 0))}（{_chg(_pct(cur.get(k, 0), prev.get(k, 0)))}）")
    pages = _top_pages(conn, sid, start, end, f, 5)
    if pages:
        lines += ["", "**热门页面**"] + [f"{i + 1}. {(p.get('site_name') + ' ') if p.get('site_name') else ''}{p['path']} — {p['pv']} 次浏览" for i, p in enumerate(pages)]
    refs = _group_breakdown(conn, sid, start, end, f, "ref_host", 5)
    if refs:
        lines += ["", "**主要来源**"] + [f"- {r['ref_host']}：{r['pv']} 次浏览" for r in refs]
    regions = _geo_breakdown(conn, sid, start, end, f, "region", 5)
    if regions:
        lines += ["", "**主要省份/地区**"] + [f"- {r['region']}：{r['uv']} 访客" for r in regions]
    if not site_id:
        per_site = conn.execute(
            """SELECT s.name, COUNT(*) AS pv, COUNT(DISTINCT p.visitor_id) AS uv FROM pageviews p
               JOIN sites s ON s.id=p.site_id WHERE p.ts>=? AND p.ts<? AND p.is_bot=0
               GROUP BY p.site_id ORDER BY pv DESC LIMIT 10""", (start, end)).fetchall()
        if per_site:
            lines += ["", "**各站点**"] + [f"- {r['name']}：{r['pv']} 浏览 / {r['uv']} 访客" for r in per_site]
    goal_sites = [site_id] if site_id else [r["site_id"] for r in conn.execute("SELECT DISTINCT site_id FROM goals").fetchall()]
    goal_lines = []
    for gs in goal_sites:
        rng = {"start": start, "end": end, "prev_start": pstart, "prev_end": pend}
        rep = insights.goal_report(conn, gs, rng, f)
        sname = conn.execute("SELECT name FROM sites WHERE id=?", (gs,)).fetchone()
        for g in rep["goals"][:8]:
            prefix = "" if site_id else f"[{sname['name'] if sname else gs}] "
            goal_lines.append(f"- {prefix}{g['name']}：{g['sessions']} 次转化，转化率 {g['rate']}%（{_chg(g['change'])}）")
    if goal_lines:
        lines += ["", "**转化目标**"] + goal_lines
    diag = insights.diag_counts(conn, sid, start, end)
    if diag["perf_samples"] or diag["js_errors"] or diag["not_found"]:
        lines += ["", "**性能与错误**"]
        if diag["lcp_p75"] is not None:
            lines.append(f"- LCP p75：{diag['lcp_p75'] / 1000:.2f} 秒（{insights.rate_vital('lcp', diag['lcp_p75'])}）")
        if diag["inp_p75"] is not None:
            lines.append(f"- INP p75：{diag['inp_p75']} 毫秒（{insights.rate_vital('inp', diag['inp_p75'])}）")
        lines.append(f"- 前端错误：{diag['js_errors']} 次；404 页面：{diag['not_found']} 次")
    n_alerts = conn.execute("SELECT COUNT(*) AS c FROM alert_events WHERE ts>=? AND ts<?" +
                            (" AND site_id=?" if site_id else ""),
                            (start, end, site_id) if site_id else (start, end)).fetchone()["c"]
    if n_alerts:
        lines += ["", f"**告警**：本周期触发 {n_alerts} 次，详见控制台「告警与报告」。"]
    return {"title": title, "content": "\n".join(lines), "start": start, "end": end, "label": label}


def ai_summary(conn, content):
    """Ask the configured model for a short Chinese summary. Returns '' when AI is unavailable."""
    try:
        import ai as ai_module
        cfg = ai_module.get_settings(conn)
        if cfg.get("enabled") not in ("1", "true", "True") or not cfg.get("api_key"):
            return ""
        prompt = ("下面是网站流量报告的数据。请用中文写 3–5 条要点：先说总体变化，再指出最值得关注的异常或机会，"
                  "最后给 1–2 条可执行建议。只依据给出的数据，不要编造数字。\n\n" + content)
        reply, _usage, _calls, _pending = ai_module.run_chat(
            conn, cfg, [{"role": "user", "content": prompt}], mode="chat", max_rounds=1)
        return (reply or "").strip()[:3000]
    except Exception:
        return ""


def generate_report(conn, period=None, site_id=None, send=True, channels=None, now=None, with_ai=None):
    cfg = get_report_config(conn)
    period = period or cfg["period"]
    site_id = cfg["site"] if site_id is None else site_id
    rep = build_report(conn, period, cfg["tz"], site_id, now)
    summary = ai_summary(conn, rep["content"]) if (cfg["ai_summary"] if with_ai is None else with_ai) else ""
    text = rep["content"] + (f"\n\n**AI 解读**\n{summary}" if summary else "")
    delivery = deliver(conn, cfg["channels"] if channels is None else channels, rep["title"], text) if send else []
    cur = conn.execute(
        """INSERT INTO reports(ts, period, start, end, site_id, title, content, ai_summary, delivery)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (int(now or time.time()), period, rep["start"], rep["end"], site_id or "", rep["title"], rep["content"],
         summary, json.dumps(delivery, ensure_ascii=False)))
    conn.commit()
    return {"id": cur.lastrowid, "title": rep["title"], "content": rep["content"], "ai_summary": summary,
            "delivery": delivery}


def report_due(conn, now=None):
    """(due, key) for the configured schedule: the period's key once its send time has passed."""
    cfg = get_report_config(conn)
    if not cfg["enabled"]:
        return False, ""
    now = int(now or time.time())
    tz = resolve_tz(cfg["tz"])
    local = datetime.fromtimestamp(now, tz)
    _s, _e, key, _l = period_range(cfg["period"], cfg["tz"], now)
    if local.hour < cfg["hour"]:
        return False, key
    if cfg["period"] == "weekly" and local.isoweekday() < cfg["weekday"]:
        return False, key
    last = _get(conn, "report.last_key", "")
    return (last != key), key


def run_scheduled_report(conn, now=None):
    due, key = report_due(conn, now)
    if not due:
        return None
    _put(conn, "report.last_key", key)  # mark first: a failing channel must not cause a send loop
    conn.commit()
    return generate_report(conn, now=now)


def list_reports(conn, limit=50):
    rows = conn.execute("SELECT id, ts, period, start, end, site_id, title, delivery FROM reports ORDER BY ts DESC LIMIT ?",
                        (max(1, min(200, limit)),)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["delivery"] = json.loads(d["delivery"] or "[]")
        except Exception:
            d["delivery"] = []
        out.append(d)
    return out
