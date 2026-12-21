"""Goals, funnels, Web Vitals and front-end error reports (stdlib only)."""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta

from collector import clean_path, clean_text, parse_tracking_url, session_id_from, visitor_id
from stats import DAY, _events_where, _pct, _where, resolve_tz
from ua import parse_ua

GOAL_KINDS = ("page", "event")
GOAL_MATCHES = ("exact", "prefix", "contains")
MAX_GOALS_PER_SITE = 50
MAX_FUNNELS_PER_SITE = 30
MAX_FUNNEL_STEPS = 8
FUNNEL_ROW_CAP = 400_000
ERROR_KINDS = ("js", "promise", "resource", "404", "5xx")
ERROR_HOURLY_CAP = 5000  # per site; protects the database from error storms

# Web Vitals thresholds (good <= first, poor > second). CLS is stored x1000.
VITALS = {
    "lcp": (2500, 4000),
    "inp": (200, 500),
    "cls": (100, 250),
    "fcp": (1800, 3000),
    "ttfb": (800, 1800),
}
VITAL_LIMITS = {"ttfb": 120_000, "fcp": 120_000, "lcp": 120_000, "inp": 60_000, "load_ms": 300_000}


# --------------------------------------------------------------------------- shared

def clear_site_diagnostics(conn, site_id, definitions=False):
    """Remove perf / error rows of a site; with definitions=True also its goals and funnels."""
    tables = ["perf", "errors"] + (["goals", "funnels"] if definitions else [])
    for t in tables:
        try:
            conn.execute(f"DELETE FROM {t} WHERE site_id=?", (site_id,))
        except Exception:
            pass


def _like_escape(v):
    return v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _match_sql(column, match, value):
    if match == "prefix":
        return f"{column} LIKE ? ESCAPE '\\'", _like_escape(value) + "%"
    if match == "contains":
        return f"{column} LIKE ? ESCAPE '\\'", "%" + _like_escape(value) + "%"
    return f"{column} = ?", value


def _match_py(match, value, subject):
    if match == "prefix":
        return subject.startswith(value)
    if match == "contains":
        return value in subject
    return subject == value


def normalize_step(raw):
    """Validate a goal / funnel step definition. Raises ValueError with a Chinese message."""
    if not isinstance(raw, dict):
        raise ValueError("步骤格式不正确")
    kind = str(raw.get("kind") or "page").lower()
    if kind not in GOAL_KINDS:
        raise ValueError("类型只支持 page（页面）或 event（事件）")
    match = str(raw.get("match") or "exact").lower()
    if match not in GOAL_MATCHES:
        raise ValueError("匹配方式只支持 exact / prefix / contains")
    value = str(raw.get("value") or "").strip()
    if kind == "page":
        if match == "contains":
            value = value[:200]
        else:
            value = clean_path(value) if value else ""
            if match == "prefix" and str(raw.get("value") or "").strip().endswith("/") and value != "/":
                value += "/"
    else:
        value = clean_text(value, 64)
    if not value:
        raise ValueError("请填写要匹配的页面路径或事件名")
    label = clean_text(raw.get("label") or "", 60)
    return {"kind": kind, "match": match, "value": value, "label": label}


# --------------------------------------------------------------------------- goals

def list_goals(conn, site_id):
    rows = conn.execute("SELECT * FROM goals WHERE site_id=? ORDER BY id", (site_id,)).fetchall()
    return [dict(r) for r in rows]


def save_goal(conn, site_id, body, goal_id=None):
    name = clean_text(body.get("name"), 60)
    if not name:
        raise ValueError("请填写目标名称")
    step = normalize_step(body)
    if goal_id:
        cur = conn.execute("UPDATE goals SET name=?, kind=?, match=?, value=? WHERE id=? AND site_id=?",
                           (name, step["kind"], step["match"], step["value"], goal_id, site_id))
        if not cur.rowcount:
            raise LookupError("目标不存在")
        return goal_id
    cnt = conn.execute("SELECT COUNT(*) AS c FROM goals WHERE site_id=?", (site_id,)).fetchone()["c"]
    if cnt >= MAX_GOALS_PER_SITE:
        raise ValueError(f"每个站点最多 {MAX_GOALS_PER_SITE} 个目标")
    cur = conn.execute("INSERT INTO goals(site_id, name, kind, match, value, created_at) VALUES(?,?,?,?,?,?)",
                       (site_id, name, step["kind"], step["match"], step["value"], int(time.time())))
    return cur.lastrowid


def _goal_counts(conn, site_id, goal, start, end, filters):
    if goal["kind"] == "event":
        where, args = _events_where(site_id, start, end, filters)
        cond, arg = _match_sql("name", goal["match"], goal["value"])
        r = conn.execute(
            f"""SELECT COUNT(*) AS hits, COUNT(DISTINCT session_id) AS sessions,
                       COUNT(DISTINCT visitor_id) AS visitors
                FROM events WHERE {where} AND {cond}""", args + [arg]).fetchone()
    else:
        where, args = _where(site_id, start, end, filters)
        cond, arg = _match_sql("path", goal["match"], goal["value"])
        r = conn.execute(
            f"""SELECT COUNT(*) AS hits, COUNT(DISTINCT session_id) AS sessions,
                       COUNT(DISTINCT visitor_id) AS visitors
                FROM pageviews WHERE {where} AND {cond}""", args + [arg]).fetchone()
    return {"hits": r["hits"] or 0, "sessions": r["sessions"] or 0, "visitors": r["visitors"] or 0}


def _session_total(conn, site_id, start, end, filters):
    where, args = _where(site_id, start, end, filters)
    r = conn.execute(f"SELECT COUNT(DISTINCT session_id) AS s, COUNT(DISTINCT visitor_id) AS v FROM pageviews WHERE {where}",
                     args).fetchone()
    return r["s"] or 0, r["v"] or 0


def goal_report(conn, site_id, rng, filters=None):
    """Conversions of every goal of one site for the range, with previous-period change."""
    filters = filters or {}
    sessions, visitors = _session_total(conn, site_id, rng["start"], rng["end"], filters)
    prev_sessions, _ = _session_total(conn, site_id, rng["prev_start"], rng["prev_end"], filters)
    out = []
    for g in list_goals(conn, site_id):
        cur = _goal_counts(conn, site_id, g, rng["start"], rng["end"], filters)
        prev = _goal_counts(conn, site_id, g, rng["prev_start"], rng["prev_end"], filters)
        rate = round(cur["sessions"] / sessions * 100, 2) if sessions else 0.0
        prev_rate = round(prev["sessions"] / prev_sessions * 100, 2) if prev_sessions else 0.0
        out.append({
            **g,
            **cur,
            "rate": rate,
            "prev_sessions": prev["sessions"],
            "prev_rate": prev_rate,
            "change": _pct(cur["sessions"], prev["sessions"]),
            "rate_change": round(rate - prev_rate, 2),
        })
    return {"total_sessions": sessions, "total_visitors": visitors, "goals": out}


# --------------------------------------------------------------------------- funnels

def list_funnels(conn, site_id):
    out = []
    for r in conn.execute("SELECT * FROM funnels WHERE site_id=? ORDER BY id", (site_id,)).fetchall():
        d = dict(r)
        try:
            d["steps"] = json.loads(d["steps"] or "[]")
        except Exception:
            d["steps"] = []
        out.append(d)
    return out


def save_funnel(conn, site_id, body, funnel_id=None):
    name = clean_text(body.get("name"), 60)
    if not name:
        raise ValueError("请填写漏斗名称")
    raw_steps = body.get("steps")
    if not isinstance(raw_steps, list) or len(raw_steps) < 2:
        raise ValueError("漏斗至少需要 2 个步骤")
    if len(raw_steps) > MAX_FUNNEL_STEPS:
        raise ValueError(f"漏斗最多 {MAX_FUNNEL_STEPS} 个步骤")
    steps = [normalize_step(s) for s in raw_steps]
    steps_json = json.dumps(steps, ensure_ascii=False)
    if funnel_id:
        cur = conn.execute("UPDATE funnels SET name=?, steps=? WHERE id=? AND site_id=?",
                           (name, steps_json, funnel_id, site_id))
        if not cur.rowcount:
            raise LookupError("漏斗不存在")
        return funnel_id
    cnt = conn.execute("SELECT COUNT(*) AS c FROM funnels WHERE site_id=?", (site_id,)).fetchone()["c"]
    if cnt >= MAX_FUNNELS_PER_SITE:
        raise ValueError(f"每个站点最多 {MAX_FUNNELS_PER_SITE} 个漏斗")
    cur = conn.execute("INSERT INTO funnels(site_id, name, steps, created_at) VALUES(?,?,?,?)",
                       (site_id, name, steps_json, int(time.time())))
    return cur.lastrowid


def funnel_report(conn, site_id, steps, start, end, filters=None):
    """Session-based ordered funnel: a session reaches step N only after steps 1..N-1, in order."""
    filters = filters or {}
    page_steps = [s for s in steps if s["kind"] == "page"]
    event_steps = [s for s in steps if s["kind"] == "event"]
    rows = []
    truncated = False
    if page_steps:
        where, args = _where(site_id, start, end, filters)
        conds, cargs = [], []
        for s in page_steps:
            c, a = _match_sql("path", s["match"], s["value"])
            conds.append(c)
            cargs.append(a)
        q = conn.execute(
            f"""SELECT session_id, visitor_id, ts, 'page' AS kind, path AS key FROM pageviews
                WHERE {where} AND ({' OR '.join(conds)}) ORDER BY ts LIMIT ?""",
            args + cargs + [FUNNEL_ROW_CAP]).fetchall()
        truncated = truncated or len(q) >= FUNNEL_ROW_CAP
        rows.extend(q)
    if event_steps:
        where, args = _events_where(site_id, start, end, filters)
        conds, cargs = [], []
        for s in event_steps:
            c, a = _match_sql("name", s["match"], s["value"])
            conds.append(c)
            cargs.append(a)
        q = conn.execute(
            f"""SELECT session_id, visitor_id, ts, 'event' AS kind, name AS key FROM events
                WHERE {where} AND ({' OR '.join(conds)}) ORDER BY ts LIMIT ?""",
            args + cargs + [FUNNEL_ROW_CAP]).fetchall()
        truncated = truncated or len(q) >= FUNNEL_ROW_CAP
        rows.extend(q)
    rows.sort(key=lambda r: (r["session_id"], r["ts"], 0 if r["kind"] == "page" else 1))

    n = len(steps)
    reached = [0] * n
    visitors = [set() for _ in range(n)]
    step_time = [[] for _ in range(n)]  # seconds from previous step
    cur_session, pos, last_ts = None, 0, 0
    for r in rows:
        if r["session_id"] != cur_session:
            cur_session, pos, last_ts = r["session_id"], 0, 0
        if pos >= n:
            continue
        s = steps[pos]
        if s["kind"] == r["kind"] and _match_py(s["match"], s["value"], r["key"]):
            reached[pos] += 1
            visitors[pos].add(r["visitor_id"])
            if pos > 0:
                step_time[pos].append(max(0, r["ts"] - last_ts))
            last_ts = r["ts"]
            pos += 1

    out = []
    first = reached[0] if n else 0
    for i, s in enumerate(steps):
        times = sorted(step_time[i])
        median = times[len(times) // 2] if times else None
        prev = reached[i - 1] if i else reached[0]
        out.append({
            **s,
            "sessions": reached[i],
            "visitors": len(visitors[i]),
            "of_first": round(reached[i] / first * 100, 1) if first else 0.0,
            "of_prev": round(reached[i] / prev * 100, 1) if prev else 0.0,
            "drop": (prev - reached[i]) if i else 0,
            "median_seconds": median,
        })
    overall = round(reached[-1] / first * 100, 1) if first and n else 0.0
    return {"steps": out, "conversion": overall, "truncated": truncated}


# --------------------------------------------------------------------------- collection

def _num(v, limit):
    try:
        f = float(v)
    except Exception:
        return None
    if f != f or f < 0 or f > limit:  # NaN / out of range
        return None
    return int(round(f))


def build_perf(site, payload, ua, geo_country=""):
    """Web Vitals sample of one page view, or None when it carries nothing usable."""
    vals = {}
    for key, src in (("ttfb", "ttfb"), ("fcp", "fcp"), ("lcp", "lcp"), ("inp", "inp"), ("load_ms", "load")):
        vals[key] = _num(payload.get(src), VITAL_LIMITS[key])
    try:
        cls = float(payload.get("cls"))
        vals["cls"] = int(round(cls * 1000)) if 0 <= cls <= 10 else None
    except Exception:
        vals["cls"] = None
    if all(v is None for v in vals.values()):
        return None
    tracked = parse_tracking_url(payload.get("u") or "")
    info = parse_ua(ua)
    pid = payload.get("pid")
    if not (isinstance(pid, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,40}", pid)):
        pid = ""
    return {
        "site_id": site["id"], "ts": int(time.time()), "pv_id": pid,
        "path": clean_path(payload.get("p") or tracked["path"]),
        "device": info["device"], "browser": info["browser"], "country": geo_country or "",
        **vals,
    }


def insert_perf(conn, rec):
    if rec["pv_id"] and conn.execute("SELECT 1 FROM perf WHERE site_id=? AND pv_id=? LIMIT 1",
                                     (rec["site_id"], rec["pv_id"])).fetchone():
        return False
    conn.execute(
        """INSERT INTO perf(site_id, ts, pv_id, path, ttfb, fcp, lcp, inp, cls, load_ms, device, browser, country)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rec["site_id"], rec["ts"], rec["pv_id"], rec["path"], rec["ttfb"], rec["fcp"], rec["lcp"],
         rec["inp"], rec["cls"], rec["load_ms"], rec["device"], rec["browser"], rec["country"]))
    return True


_NUM_RE = re.compile(r"\d+")
_HEX_RE = re.compile(r"\b[0-9a-f]{8,}\b", re.I)


def _strip_query(url):
    return (url or "").split("?", 1)[0].split("#", 1)[0]


def error_fingerprint(kind, message, source, line, path=""):
    if kind == "404":
        basis = f"404|{path}"
    else:
        msg = _HEX_RE.sub("#", _NUM_RE.sub("0", message or ""))[:200]
        basis = f"{kind}|{msg}|{_strip_query(source)}|{line}"
    return hashlib.sha1(basis.encode("utf-8", "replace")).hexdigest()[:16]


def build_error(site, payload, ip, ua, secret):
    kind = str(payload.get("k") or "js").lower()
    if kind not in ERROR_KINDS:
        return None
    tracked = parse_tracking_url(payload.get("u") or "")
    path = clean_path(payload.get("p") or tracked["path"])
    message = clean_text(payload.get("m"), 300)
    source = clean_text(_strip_query(str(payload.get("src") or "")), 300)
    try:
        line = max(0, min(10_000_000, int(payload.get("ln") or 0)))
        col = max(0, min(10_000_000, int(payload.get("cn") or 0)))
    except Exception:
        line = col = 0
    if kind != "404" and not message and not source:
        return None
    info = parse_ua(ua)
    ref = clean_text(_strip_query(str(payload.get("r") or "")), 300)
    vid = visitor_id(secret, site["id"], ip, ua, client_vid=payload.get("vid"))
    return {
        "site_id": site["id"], "ts": int(time.time()), "kind": kind, "path": path,
        "message": message, "source": source, "line": line, "col": col,
        "fp": error_fingerprint(kind, message, source, line, path),
        "referrer": ref, "browser": info["browser"], "os": info["os"], "device": info["device"],
        "visitor_id": vid,
    }


def insert_error(conn, rec):
    hour_ago = rec["ts"] - 3600
    n = conn.execute("SELECT COUNT(*) AS c FROM errors WHERE site_id=? AND ts>=?", (rec["site_id"], hour_ago)).fetchone()["c"]
    if n >= ERROR_HOURLY_CAP:
        return False
    # the same visitor repeating the same error on the same page within a minute counts once
    dup = conn.execute(
        "SELECT 1 FROM errors WHERE site_id=? AND fp=? AND visitor_id=? AND path=? AND ts>=? LIMIT 1",
        (rec["site_id"], rec["fp"], rec["visitor_id"], rec["path"], rec["ts"] - 60)).fetchone()
    if dup:
        return False
    conn.execute(
        """INSERT INTO errors(site_id, ts, kind, path, message, source, line, col, fp, referrer, browser, os, device, visitor_id)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rec["site_id"], rec["ts"], rec["kind"], rec["path"], rec["message"], rec["source"], rec["line"], rec["col"],
         rec["fp"], rec["referrer"], rec["browser"], rec["os"], rec["device"], rec["visitor_id"]))
    return True


# --------------------------------------------------------------------------- reports

def _site_clause(site_id, col="site_id"):
    return (f" AND {col}=?", [site_id]) if site_id else ("", [])


def _percentile(values, p=0.75):
    if not values:
        return None
    values = sorted(values)
    idx = min(len(values) - 1, max(0, int(round(p * (len(values) - 1)))))
    return values[idx]


def rate_vital(metric, value):
    if value is None:
        return ""
    good, poor = VITALS[metric]
    if value <= good:
        return "good"
    if value > poor:
        return "poor"
    return "needs"


def _day_key(ts, tz):
    return datetime.fromtimestamp(ts, tz).date().isoformat()


def perf_report(conn, site_id, start, end, tz_name="UTC", device=""):
    extra, eargs = _site_clause(site_id)
    dev_sql, dev_args = (" AND device=?", [device]) if device else ("", [])
    rows = conn.execute(
        f"""SELECT ts, path, ttfb, fcp, lcp, inp, cls, load_ms, device FROM perf
            WHERE ts>=? AND ts<?{extra}{dev_sql} ORDER BY ts LIMIT 300000""",
        [start, end] + eargs + dev_args).fetchall()
    metrics = {}
    for m in list(VITALS) + ["load_ms"]:
        vals = [r[m] for r in rows if r[m] is not None]
        p75 = _percentile(vals)
        dist = {"good": 0, "needs": 0, "poor": 0}
        if m in VITALS:
            for v in vals:
                dist[rate_vital(m, v)] += 1
        total = len(vals)
        metrics[m] = {
            "p75": p75,
            "samples": total,
            "rating": rate_vital(m, p75) if m in VITALS else "",
            "dist": {k: (round(v / total * 100, 1) if total else 0.0) for k, v in dist.items()} if m in VITALS else None,
        }
    # slowest pages by p75 LCP (pages with at least 3 samples)
    by_page = {}
    for r in rows:
        if r["lcp"] is not None:
            by_page.setdefault(r["path"], []).append(r["lcp"])
    pages = []
    for path, vals in by_page.items():
        if len(vals) < 3:
            continue
        p75 = _percentile(vals)
        pages.append({"path": path, "samples": len(vals), "lcp_p75": p75, "rating": rate_vital("lcp", p75)})
    pages.sort(key=lambda x: x["lcp_p75"], reverse=True)
    # daily p75 LCP / INP trend
    tz = resolve_tz(tz_name)
    days = {}
    for r in rows:
        d = days.setdefault(_day_key(r["ts"], tz), {"lcp": [], "inp": [], "cls": [], "fcp": []})
        for m in ("lcp", "inp", "cls", "fcp"):
            if r[m] is not None:
                d[m].append(r[m])
    trend = [{"day": k, "lcp": _percentile(v["lcp"]), "inp": _percentile(v["inp"]), "cls": _percentile(v["cls"]),
              "fcp": _percentile(v["fcp"]), "samples": len(v["lcp"])} for k, v in sorted(days.items())]
    devices = {}
    for r in rows:
        if r["lcp"] is not None:
            devices.setdefault(r["device"] or "other", []).append(r["lcp"])
    by_device = [{"device": k, "samples": len(v), "lcp_p75": _percentile(v)} for k, v in devices.items()]
    by_device.sort(key=lambda x: -x["samples"])
    return {"samples": len(rows), "metrics": metrics, "slow_pages": pages[:20], "trend": trend,
            "by_device": by_device, "thresholds": VITALS}


def errors_report(conn, site_id, start, end, tz_name="UTC", kind="", limit=50):
    extra, eargs = _site_clause(site_id)
    if kind == "404":
        kind_sql, kargs = " AND kind='404'", []
    elif kind in ("js", "promise", "resource", "5xx"):
        kind_sql, kargs = " AND kind=?", [kind]
    else:
        kind_sql, kargs = " AND kind!='404'", []
    base = f"ts>=? AND ts<?{extra}{kind_sql}"
    args = [start, end] + eargs + kargs
    groups = [dict(r) for r in conn.execute(
        f"""SELECT fp, kind, MAX(message) AS message, MAX(source) AS source, MAX(line) AS line, MAX(col) AS col,
                   COUNT(*) AS count, COUNT(DISTINCT visitor_id) AS visitors, COUNT(DISTINCT path) AS pages,
                   MIN(ts) AS first_seen, MAX(ts) AS last_seen, MAX(path) AS sample_path, MAX(site_id) AS site_id
            FROM errors WHERE {base} GROUP BY fp ORDER BY count DESC LIMIT ?""",
        args + [max(1, min(200, limit))]).fetchall()]
    for g in groups:
        g["browsers"] = [dict(r) for r in conn.execute(
            f"""SELECT browser AS name, COUNT(*) AS count FROM errors WHERE {base} AND fp=?
                GROUP BY browser ORDER BY count DESC LIMIT 3""", args + [g["fp"]]).fetchall()]
        if g["kind"] == "404":
            g["referrers"] = [dict(r) for r in conn.execute(
                f"""SELECT referrer AS name, COUNT(*) AS count FROM errors WHERE {base} AND fp=? AND referrer!=''
                    GROUP BY referrer ORDER BY count DESC LIMIT 3""", args + [g["fp"]]).fetchall()]
    total = conn.execute(f"SELECT COUNT(*) AS c, COUNT(DISTINCT visitor_id) AS v FROM errors WHERE {base}", args).fetchone()
    tz = resolve_tz(tz_name)
    days = {}
    for r in conn.execute(f"SELECT ts FROM errors WHERE {base} ORDER BY ts LIMIT 200000", args).fetchall():
        k = _day_key(r["ts"], tz)
        days[k] = days.get(k, 0) + 1
    pv_extra, pv_args = _site_clause(site_id)
    pv = conn.execute(f"SELECT COUNT(*) AS c FROM pageviews WHERE ts>=? AND ts<? AND is_bot=0{pv_extra}",
                      [start, end] + pv_args).fetchone()["c"]
    return {
        "total": total["c"] or 0,
        "visitors": total["v"] or 0,
        "per_1k_pv": round((total["c"] or 0) / pv * 1000, 2) if pv else None,
        "groups": groups,
        "trend": [{"day": k, "count": v} for k, v in sorted(days.items())],
    }


def error_samples(conn, site_id, fp, limit=20):
    extra, eargs = _site_clause(site_id)
    return [dict(r) for r in conn.execute(
        f"""SELECT ts, kind, path, message, source, line, col, referrer, browser, os, device FROM errors
            WHERE fp=?{extra} ORDER BY ts DESC LIMIT ?""", [fp] + eargs + [max(1, min(100, limit))]).fetchall()]


def diag_counts(conn, site_id, start, end):
    """Small summary used by reports, alerts and the AI."""
    extra, eargs = _site_clause(site_id)
    e = conn.execute(f"""SELECT SUM(kind!='404') AS js, SUM(kind='404') AS nf FROM errors
                         WHERE ts>=? AND ts<?{extra}""", [start, end] + eargs).fetchone()
    lcp = [r["lcp"] for r in conn.execute(f"SELECT lcp FROM perf WHERE ts>=? AND ts<? AND lcp IS NOT NULL{extra} LIMIT 100000",
                                          [start, end] + eargs).fetchall()]
    inp = [r["inp"] for r in conn.execute(f"SELECT inp FROM perf WHERE ts>=? AND ts<? AND inp IS NOT NULL{extra} LIMIT 100000",
                                          [start, end] + eargs).fetchall()]
    return {"js_errors": e["js"] or 0, "not_found": e["nf"] or 0,
            "lcp_p75": _percentile(lcp), "inp_p75": _percentile(inp), "perf_samples": len(lcp)}


def prev_timeseries(conn, site_id, rng, filters, compare="prev"):
    """Trend of the comparison period, aligned bucket-by-bucket with the current range."""
    from stats import _timeseries
    if compare == "yoy":
        tz = resolve_tz(rng["tz"])
        s = datetime.fromtimestamp(rng["start"], tz)
        e = datetime.fromtimestamp(rng["end"], tz)
        try:
            ps, pe = s.replace(year=s.year - 1), e.replace(year=e.year - 1)
        except ValueError:  # 29 Feb
            ps, pe = s - timedelta(days=365), e - timedelta(days=365)
        start, end = int(ps.timestamp()), int(pe.timestamp())
    else:
        start, end = rng["prev_start"], rng["prev_end"]
    shifted = dict(rng, start=start, end=end)
    series = _timeseries(conn, site_id, shifted, filters)
    return {"start": start, "end": end, "series": series}


def totals_between(conn, site_id, start, end, filters):
    from stats import _totals
    return _totals(conn, site_id, start, end, filters)


__all__ = [
    "clear_site_diagnostics", "list_goals", "save_goal", "goal_report", "list_funnels", "save_funnel",
    "funnel_report", "build_perf", "insert_perf", "build_error", "insert_error", "perf_report", "errors_report",
    "error_samples", "diag_counts", "prev_timeseries", "totals_between", "normalize_step", "rate_vital", "DAY",
    "session_id_from",
]
