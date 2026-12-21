"""Query layer: range resolution, totals, timeseries, breakdowns, visits, retention."""
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from collector import mask_ip

DAY = 86400
HOUR = 3600

FILTER_KEYS = ("path", "country", "region", "city", "isp", "device", "browser", "os", "channel", "ref_host",
               "utm_source", "utm_campaign", "source_type", "lang")
EVENT_FILTER_KEYS = ("path", "country", "device", "browser")


def resolve_tz(name):
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return timezone.utc


def resolve_range(params, site=None, now=None):
    now = int(now if now is not None else time.time())
    tz_name = params.get("tz") or (site.get("timezone") if site else "UTC") or "UTC"
    tz = resolve_tz(tz_name)
    from_s = (params.get("from") or "").strip()
    to_s = (params.get("to") or "").strip()

    if from_s and to_s:
        try:
            d1 = date.fromisoformat(from_s)
            d2 = date.fromisoformat(to_s)
            if d2 < d1:
                d1, d2 = d2, d1
            if (d2 - d1).days > 366:
                d1 = d2 - timedelta(days=366)
            start = int(datetime.combine(d1, dtime.min, tzinfo=tz).timestamp())
            end_day = int(datetime.combine(d2 + timedelta(days=1), dtime.min, tzinfo=tz).timestamp())
            end = min(end_day, now + 1) if d2 >= datetime.fromtimestamp(now, tz).date() else end_day
            if end <= start:
                end = max(start + 1, min(now + 1, start + DAY))
        except Exception:
            from_s = to_s = ""
    if not (from_s and to_s):
        try:
            days = max(1, min(366, int(params.get("days") or 7)))
        except Exception:
            days = 7
        today = datetime.fromtimestamp(now, tz).date()
        start_day = today - timedelta(days=days - 1)
        start = int(datetime.combine(start_day, dtime.min, tzinfo=tz).timestamp())
        end = now + 1

    start = int(start)
    end = int(end)
    duration = max(1, end - start)
    prev_end = start
    prev_start = start - duration

    gran = (params.get("granularity") or "").lower()
    if gran not in ("hour", "day"):
        gran = "hour" if duration <= 2 * DAY else "day"

    return {
        "start": start,
        "end": end,
        "prev_start": prev_start,
        "prev_end": prev_end,
        "granularity": gran,
        "tz": tz_name,
        "duration": duration,
    }


def _bot_clause(filters, col=""):
    bot = (filters or {}).get("bot", "human")
    if bot == "all":
        return None, None
    if bot == "bot":
        return f"{col}is_bot = 1", None
    return f"{col}is_bot = 0", None


def _where(site_id, start, end, filters=None, table_alias=""):
    col = (table_alias + ".") if table_alias else ""
    clauses = [f"{col}ts >= ?", f"{col}ts < ?"]
    args = [start, end]
    if site_id:
        clauses.append(f"{col}site_id = ?")
        args.append(site_id)
    filters = filters or {}
    bot_clause, _ = _bot_clause(filters, col)
    if bot_clause:
        clauses.append(bot_clause)
    for key in FILTER_KEYS:
        val = filters.get(key)
        if val:
            clauses.append(f"{col}{key} = ?")
            args.append(val)
    return " AND ".join(clauses), args


def _events_where(site_id, start, end, filters=None, alias=""):
    col = (alias + ".") if alias else ""
    clauses = [f"{col}ts >= ?", f"{col}ts < ?"]
    args = [start, end]
    if site_id:
        clauses.append(f"{col}site_id = ?")
        args.append(site_id)
    for key in EVENT_FILTER_KEYS:
        val = (filters or {}).get(key)
        if val:
            clauses.append(f"{col}{key} = ?")
            args.append(val)
    return " AND ".join(clauses), args


def _pct(cur, prev):
    if prev in (None, 0):
        return None if not cur else 100.0
    return round((cur - prev) / prev * 100.0, 1)


def _totals(conn, site_id, start, end, filters):
    where, args = _where(site_id, start, end, filters)
    row = conn.execute(
        f"""SELECT COUNT(*) AS pv,
                   COUNT(DISTINCT visitor_id) AS uv,
                   COUNT(DISTINCT session_id) AS sessions,
                   COUNT(DISTINCT CASE WHEN ip != '' THEN ip END) AS unique_ips,
                   COUNT(DISTINCT CASE WHEN is_new = 1 THEN visitor_id END) AS new_visitors
            FROM pageviews WHERE {where}""",
        args,
    ).fetchone()
    pv, uv, sessions = row["pv"] or 0, row["uv"] or 0, row["sessions"] or 0
    bounce_rate = 0.0
    avg_duration = 0.0
    if sessions:
        srow = conn.execute(
            f"""SELECT SUM(CASE WHEN c = 1 AND dur < 10000 AND eng = 0 THEN 1 ELSE 0 END) AS bounces,
                       AVG(CASE WHEN dur > 0 THEN dur END) AS avg_dur
                FROM (SELECT session_id, COUNT(*) AS c, SUM(duration_ms) AS dur, SUM(engaged) AS eng
                      FROM pageviews WHERE {where} GROUP BY session_id)""",
            args,
        ).fetchone()
        bounce_rate = round((srow["bounces"] or 0) / sessions * 100.0, 1)
        avg_duration = round((srow["avg_dur"] or 0) / 1000.0, 1)
    return {
        "pv": pv,
        "uv": uv,
        "unique_ips": row["unique_ips"] or 0,
        "new_visitors": row["new_visitors"] or 0,
        "sessions": sessions,
        "bounce_rate": bounce_rate,
        "avg_duration": avg_duration,
        "views_per_session": round(pv / sessions, 2) if sessions else 0.0,
    }


def _events_total(conn, site_id, start, end, filters):
    where, args = _events_where(site_id, start, end, filters)
    return conn.execute(f"SELECT COUNT(*) AS c FROM events WHERE {where}", args).fetchone()["c"]


def _timeseries(conn, site_id, rng, filters):
    start, end, gran = rng["start"], rng["end"], rng["granularity"]
    bucket = HOUR if gran == "hour" else DAY
    tz = resolve_tz(rng["tz"])
    try:
        off = int((datetime.fromtimestamp(start, tz).utcoffset() or timedelta(0)).total_seconds())
    except Exception:
        off = 0
    where, args = _where(site_id, start, end, filters)
    rows = conn.execute(
        f"""SELECT CAST((ts + ?) / ? AS INTEGER) AS b,
                   COUNT(*) AS pv,
                   COUNT(DISTINCT visitor_id) AS uv,
                   COUNT(DISTINCT session_id) AS sessions
            FROM pageviews WHERE {where} GROUP BY b""",
        [off, bucket] + args,
    ).fetchall()
    mapped = {int(r["b"]) * bucket - off: r for r in rows}
    out = []
    first_local = ((start + off) // bucket) * bucket - off
    cur = first_local
    guard = 0
    while cur < end and guard < 2000:
        r = mapped.get(cur)
        out.append({
            "t": cur,
            "pv": r["pv"] if r else 0,
            "uv": r["uv"] if r else 0,
            "sessions": r["sessions"] if r else 0,
        })
        cur += bucket
        guard += 1
    return out


def _group_breakdown(conn, site_id, start, end, filters, column, limit=30, non_empty=True, alias=None):
    where, args = _where(site_id, start, end, filters)
    extra = f" AND {column} != ''" if non_empty else ""
    alias = alias or column
    rows = conn.execute(
        f"""SELECT {column} AS k, COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv,
                   COUNT(DISTINCT session_id) AS sessions
            FROM pageviews WHERE {where}{extra}
            GROUP BY {column} ORDER BY pv DESC LIMIT ?""",
        args + [limit],
    ).fetchall()
    total = sum(r["pv"] for r in rows) or 1
    return [{
        alias: r["k"],
        "pv": r["pv"],
        "uv": r["uv"],
        "sessions": r["sessions"],
        "share": round(r["pv"] / total * 100.0, 1),
    } for r in rows]


def _top_pages(conn, site_id, start, end, filters, limit=50):
    if site_id:
        where, args = _where(site_id, start, end, filters)
        rows = conn.execute(
            f"""SELECT path, COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv,
                       COUNT(DISTINCT session_id) AS sessions,
                       AVG(CASE WHEN duration_ms > 0 THEN duration_ms END) AS avg_ms
                FROM pageviews WHERE {where}
                GROUP BY path ORDER BY pv DESC LIMIT ?""",
            args + [limit],
        ).fetchall()
    else:
        where, args = _where(site_id, start, end, filters, "p")
        rows = conn.execute(
            f"""SELECT p.site_id AS site_id, COALESCE(s.name, p.site_id) AS site_name, p.path AS path,
                       COUNT(*) AS pv, COUNT(DISTINCT p.visitor_id) AS uv,
                       COUNT(DISTINCT p.session_id) AS sessions,
                       AVG(CASE WHEN p.duration_ms > 0 THEN p.duration_ms END) AS avg_ms
                FROM pageviews p LEFT JOIN sites s ON s.id = p.site_id
                WHERE {where}
                GROUP BY p.site_id, p.path ORDER BY pv DESC LIMIT ?""",
            args + [limit],
        ).fetchall()
    total = sum(r["pv"] for r in rows) or 1
    out = []
    for r in rows:
        item = {
            "path": r["path"],
            "pv": r["pv"],
            "uv": r["uv"],
            "sessions": r["sessions"],
            "avg_duration": round((r["avg_ms"] or 0) / 1000.0, 1),
            "share": round(r["pv"] / total * 100.0, 1),
        }
        if not site_id:
            item["site_id"] = r["site_id"]
            item["site_name"] = r["site_name"]
        out.append(item)
    return out


def _event_breakdown(conn, site_id, start, end, filters, limit=50):
    where, args = _events_where(site_id, start, end, filters)
    rows = conn.execute(
        f"""SELECT name, COUNT(*) AS count, COUNT(DISTINCT visitor_id) AS uv, MAX(ts) AS last_ts
            FROM events WHERE {where} GROUP BY name ORDER BY count DESC LIMIT ?""",
        args + [limit],
    ).fetchall()
    return [dict(r) for r in rows]


def _realtime(conn, site_id):
    now = int(time.time())
    args = [now - 30 * 60, now + 1]
    site_clause = ""
    if site_id:
        site_clause = " AND site_id = ?"
        args.append(site_id)
    row = conn.execute(
        f"""SELECT COUNT(*) AS views_30m, COUNT(DISTINCT visitor_id) AS uv_30m,
                   COUNT(DISTINCT session_id) AS sessions_30m
            FROM pageviews WHERE ts >= ? AND ts < ? AND is_bot = 0{site_clause}""",
        args,
    ).fetchone()
    active_5m = conn.execute(
        f"SELECT COUNT(DISTINCT visitor_id) AS c FROM pageviews WHERE ts >= ? AND ts < ? AND is_bot = 0{site_clause}",
        [now - 5 * 60, now + 1] + ([site_id] if site_id else []),
    ).fetchone()["c"]
    pages = conn.execute(
        f"""SELECT path, COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv
            FROM pageviews WHERE ts >= ? AND ts < ? AND is_bot = 0{site_clause}
            GROUP BY path ORDER BY pv DESC LIMIT 8""",
        args,
    ).fetchall()
    recent_args = [now - 30 * 60, now + 1] + ([site_id] if site_id else []) + [30]
    recent = conn.execute(
        f"""SELECT ts, site_id, path, title, country, region, city, isp, device, browser, os, channel, source_type
            FROM pageviews WHERE ts >= ? AND ts < ? AND is_bot = 0{site_clause}
            ORDER BY ts DESC LIMIT ?""",
        recent_args,
    ).fetchall()
    return {
        "active_5m": active_5m,
        "views_30m": row["views_30m"] or 0,
        "uv_30m": row["uv_30m"] or 0,
        "sessions_30m": row["sessions_30m"] or 0,
        "pages": [dict(r) for r in pages],
        "recent": [dict(r) for r in recent],
    }


def _today_snapshot(conn, site_id, tz_name, filters, now=None):
    now = int(now if now is not None else time.time())
    tz = resolve_tz(tz_name)
    today = datetime.fromtimestamp(now, tz).date()
    today_start = int(datetime.combine(today, dtime.min, tzinfo=tz).timestamp())
    yday_start = int(datetime.combine(today - timedelta(days=1), dtime.min, tzinfo=tz).timestamp())
    base_filters = dict(filters or {})
    base_filters.pop("bot", None)
    today_stats = _totals(conn, site_id, today_start, now + 1, base_filters)
    yday_stats = _totals(conn, site_id, yday_start, today_start, base_filters)
    return {
        "today": today_stats,
        "yesterday": yday_stats,
        "today_start": today_start,
        "yday_start": yday_start,
        "change": {
            "pv": _pct(today_stats["pv"], yday_stats["pv"]),
            "uv": _pct(today_stats["uv"], yday_stats["uv"]),
            "new_visitors": _pct(today_stats["new_visitors"], yday_stats["new_visitors"]),
            "unique_ips": _pct(today_stats["unique_ips"], yday_stats["unique_ips"]),
        },
    }


def _hourly(conn, site_id, start, end, filters, tz_name):
    tz = resolve_tz(tz_name)
    try:
        off = int((datetime.fromtimestamp(start, tz).utcoffset() or timedelta(0)).total_seconds())
    except Exception:
        off = 0
    where, args = _where(site_id, start, end, filters)
    rows = conn.execute(
        f"""SELECT CAST(((ts + ?) % 86400) / 3600 AS INTEGER) AS h, COUNT(*) AS pv
            FROM pageviews WHERE {where} GROUP BY h""",
        [off] + args,
    ).fetchall()
    out = [0] * 24
    for r in rows:
        if 0 <= r["h"] < 24:
            out[r["h"]] = r["pv"]
    return out


def _top_ips(conn, site_id, start, end, filters, limit=15):
    where, args = _where(site_id, start, end, filters)
    rows = conn.execute(
        f"""SELECT ip, COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv, MAX(ts) AS last_ts
            FROM pageviews WHERE {where} AND ip != ''
            GROUP BY ip ORDER BY pv DESC LIMIT ?""",
        args + [limit],
    ).fetchall()
    # location from the most recent located row of each IP (never mix columns of different rows)
    geo = {}
    for r in rows:
        g = conn.execute(
            """SELECT country, region, city, isp FROM pageviews
               WHERE ip = ? AND country != '' ORDER BY ts DESC LIMIT 1""", (r["ip"],)
        ).fetchone()
        geo[r["ip"]] = dict(g) if g else {"country": "", "region": "", "city": "", "isp": ""}
    rows = [{**dict(r), **geo[r["ip"]]} for r in rows]
    return [{
        "ip": r["ip"],
        "ip_masked": mask_ip(r["ip"]),
        "pv": r["pv"],
        "uv": r["uv"],
        "last_ts": r["last_ts"],
        "country": r["country"],
        "region": r["region"],
        "city": r["city"],
        "isp": r["isp"],
    } for r in rows]


def _geo_breakdown(conn, site_id, start, end, filters, level, limit=30):
    """Province (level=region) or city breakdown, keeping the country for labels."""
    where, args = _where(site_id, start, end, filters)
    cols = "country, region" if level == "region" else "country, region, city"
    rows = conn.execute(
        f"""SELECT {cols}, COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv
            FROM pageviews WHERE {where} AND {level} != ''
            GROUP BY {cols} ORDER BY pv DESC LIMIT ?""",
        args + [limit],
    ).fetchall()
    total = sum(r["pv"] for r in rows) or 1
    out = []
    for r in rows:
        d = dict(r)
        d["share"] = round(r["pv"] / total * 100.0, 1)
        out.append(d)
    return out


def _entry_exit(conn, site_id, start, end, filters, limit=15):
    """First / last page of every session in range (needs SQLite >= 3.25 window functions)."""
    where, args = _where(site_id, start, end, filters)
    out = {}
    for key, order in (("entry_pages", "ASC"), ("exit_pages", "DESC")):
        try:
            rows = conn.execute(
                f"""SELECT path, COUNT(*) AS sessions FROM (
                        SELECT path, ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY ts {order}) AS rn
                        FROM pageviews WHERE {where})
                    WHERE rn = 1 GROUP BY path ORDER BY sessions DESC LIMIT ?""",
                args + [limit],
            ).fetchall()
        except Exception:
            rows = []
        total = sum(r["sessions"] for r in rows) or 1
        out[key] = [{"path": r["path"], "sessions": r["sessions"],
                     "share": round(r["sessions"] / total * 100.0, 1)} for r in rows]
    return out


def _geo_coverage(conn, site_id, start, end, filters):
    where, args = _where(site_id, start, end, filters)
    row = conn.execute(
        f"""SELECT COUNT(*) AS total,
                   SUM(CASE WHEN country != '' THEN 1 ELSE 0 END) AS located,
                   SUM(CASE WHEN ip = '' THEN 1 ELSE 0 END) AS no_ip
            FROM pageviews WHERE {where}""",
        args,
    ).fetchone()
    total = row["total"] or 0
    located = row["located"] or 0
    return {"total": total, "located": located, "unknown": total - located, "no_ip": row["no_ip"] or 0,
            "rate": round(located / total * 100.0, 1) if total else None}


def build_stats(conn, site, params, filters=None):
    """Full dashboard payload for one site (site dict) or all sites (site=None)."""
    site_id = site["id"] if site else None
    filters = filters or {}
    rng = resolve_range(params, site)
    start, end = rng["start"], rng["end"]

    totals = _totals(conn, site_id, start, end, filters)
    totals["events"] = _events_total(conn, site_id, start, end, filters)
    prev = _totals(conn, site_id, rng["prev_start"], rng["prev_end"], filters)
    prev["events"] = _events_total(conn, site_id, rng["prev_start"], rng["prev_end"], filters)

    change = {}
    for k in ("pv", "uv", "sessions", "unique_ips", "new_visitors", "bounce_rate", "avg_duration", "events", "views_per_session"):
        change[k] = _pct(totals[k], prev[k])

    tz_name = rng["tz"]
    out = {
        "site": {"id": site["id"], "name": site["name"], "domain": site["domain"]} if site else None,
        "range": {
            "start": start,
            "end": end,
            "prev_start": rng["prev_start"],
            "prev_end": rng["prev_end"],
            "granularity": rng["granularity"],
            "tz": tz_name,
        },
        "totals": totals,
        "prev": prev,
        "change": change,
        "today": _today_snapshot(conn, site_id, tz_name, filters),
        "hourly": _hourly(conn, site_id, start, end, filters, tz_name),
        "timeseries": _timeseries(conn, site_id, rng, filters),
        "pages": _top_pages(conn, site_id, start, end, filters),
        "referrers": _group_breakdown(conn, site_id, start, end, filters, "ref_host", 30),
        "channels": _group_breakdown(conn, site_id, start, end, filters, "channel", 20, non_empty=False),
        "source_types": _group_breakdown(conn, site_id, start, end, filters, "source_type", 10, non_empty=False),
        "countries": _group_breakdown(conn, site_id, start, end, filters, "country", 60),
        "cities": _geo_breakdown(conn, site_id, start, end, filters, "city", 30),
        "regions": _geo_breakdown(conn, site_id, start, end, filters, "region", 30),
        "isps": _group_breakdown(conn, site_id, start, end, filters, "isp", 20),
        "languages": _group_breakdown(conn, site_id, start, end, filters, "lang", 20),
        "screens": _group_breakdown(conn, site_id, start, end, filters, "screen", 15),
        "geo_coverage": _geo_coverage(conn, site_id, start, end, filters),
        "devices": _group_breakdown(conn, site_id, start, end, filters, "device", 10),
        "browsers": _group_breakdown(conn, site_id, start, end, filters, "browser", 20),
        "os": _group_breakdown(conn, site_id, start, end, filters, "os", 20),
        "events": _event_breakdown(conn, site_id, start, end, filters, 50),
        "top_ips": _top_ips(conn, site_id, start, end, filters, 15),
        "realtime": _realtime(conn, site_id),
    }
    out.update(_entry_exit(conn, site_id, start, end, filters))
    out["visitor_types"] = {
        "new": totals["new_visitors"],
        "returning": max(0, totals["uv"] - totals["new_visitors"]),
    }

    where, args = _where(site_id, start, end, filters)
    out["sources"] = [{
        "source": r["utm_source"] or "(not set)",
        "medium": r["utm_medium"] or "(not set)",
        "pv": r["pv"],
        "uv": r["uv"],
        "sessions": r["sessions"],
    } for r in conn.execute(
        f"""SELECT utm_source, utm_medium, COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv,
                   COUNT(DISTINCT session_id) AS sessions
            FROM pageviews WHERE {where} AND (utm_source != '' OR utm_medium != '')
            GROUP BY utm_source, utm_medium ORDER BY pv DESC LIMIT 30""",
        args,
    ).fetchall()]
    out["campaigns"] = [{
        "campaign": r["utm_campaign"] or "(not set)",
        "source": r["utm_source"] or "(not set)",
        "medium": r["utm_medium"] or "(not set)",
        "pv": r["pv"],
        "uv": r["uv"],
        "sessions": r["sessions"],
    } for r in conn.execute(
        f"""SELECT utm_campaign, utm_source, utm_medium, COUNT(*) AS pv,
                   COUNT(DISTINCT visitor_id) AS uv, COUNT(DISTINCT session_id) AS sessions
            FROM pageviews WHERE {where} AND utm_campaign != ''
            GROUP BY utm_campaign, utm_source, utm_medium ORDER BY pv DESC LIMIT 30""",
        args,
    ).fetchall()]
    return out


def site_activity(conn, site_id, since, include_bots=False):
    bot_clause = "" if include_bots else " AND is_bot = 0"
    row = conn.execute(
        f"""SELECT COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv, MAX(ts) AS last_ts
            FROM pageviews WHERE site_id=? AND ts >= ?{bot_clause}""",
        (site_id, since),
    ).fetchone()
    last = conn.execute(
        f"SELECT MAX(ts) AS last_ts FROM pageviews WHERE site_id=?{bot_clause}", (site_id,)
    ).fetchone()["last_ts"]
    return {"pv": row["pv"], "uv": row["uv"], "last_ts": last}


def visits_page(conn, site_id, start, end, q="", bot="human", limit=50, offset=0):
    limit = max(1, min(200, int(limit)))
    offset = max(0, int(offset))
    clauses = ["p.ts >= ?", "p.ts < ?"]
    args = [start, end]
    if site_id:
        clauses.append("p.site_id = ?")
        args.append(site_id)
    if bot == "bot":
        clauses.append("p.is_bot = 1")
    elif bot == "human":
        clauses.append("p.is_bot = 0")
    q = (q or "").strip()[:120]
    if q:
        like = "%" + q.replace("%", "\\%").replace("_", "\\_") + "%"
        cols = ("path", "ip", "ref_host", "browser", "title", "country", "region", "city", "isp", "os")
        clauses.append("(" + " OR ".join(f"p.{c} LIKE ? ESCAPE '\\'" for c in cols) + ")")
        args += [like] * len(cols)
    where = " AND ".join(clauses)
    total = conn.execute(f"SELECT COUNT(*) AS c FROM pageviews p WHERE {where}", args).fetchone()["c"]
    rows = conn.execute(
        f"""SELECT p.ts, p.site_id, COALESCE(s.name, p.site_id) AS site_name, p.ip, p.path, p.title,
                   p.referrer, p.ref_host, p.channel, p.source_type, p.country, p.region, p.city, p.isp,
                   p.lang, p.screen,
                   p.device, p.os, p.browser, p.ua, p.is_bot, p.is_new, p.duration_ms,
                   p.visitor_id, p.session_id, p.utm_source, p.utm_medium, p.utm_campaign
            FROM pageviews p LEFT JOIN sites s ON s.id = p.site_id
            WHERE {where} ORDER BY p.ts DESC LIMIT ? OFFSET ?""",
        args + [limit, offset],
    ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["ip_masked"] = mask_ip(d.get("ip") or "")
        d["referrer"] = (d.get("referrer") or "")[:300]
        items.append(d)
    return {"total": total, "limit": limit, "offset": offset, "items": items}


def prune_data(conn, default_retention_days=365, max_rows_per_site=300_000, hard_cap_days=1095):
    """Enforce per-site retention and row caps. Returns counts removed."""
    now = int(time.time())
    removed_pv = 0
    removed_ev = 0
    sites = conn.execute("SELECT id, settings FROM sites").fetchall()
    for s in sites:
        days = default_retention_days
        try:
            import json as _json
            settings = _json.loads(s["settings"] or "{}")
            if settings.get("retention_days"):
                days = int(settings["retention_days"])
        except Exception:
            pass
        days = max(1, min(hard_cap_days, days))
        cutoff = now - days * DAY
        removed_pv += conn.execute("DELETE FROM pageviews WHERE site_id=? AND ts < ?", (s["id"], cutoff)).rowcount
        removed_ev += conn.execute("DELETE FROM events WHERE site_id=? AND ts < ?", (s["id"], cutoff)).rowcount
        # performance samples and error reports are diagnostics: keep at most 90 days
        diag_cutoff = max(cutoff, now - 90 * DAY)
        for table in ("perf", "errors"):
            try:
                conn.execute(f"DELETE FROM {table} WHERE site_id=? AND ts < ?", (s["id"], diag_cutoff))
            except Exception:
                pass
        if max_rows_per_site and max_rows_per_site > 0:
            cnt = conn.execute("SELECT COUNT(*) AS c FROM pageviews WHERE site_id=?", (s["id"],)).fetchone()["c"]
            if cnt > max_rows_per_site:
                excess = cnt - max_rows_per_site
                removed_pv += conn.execute(
                    """DELETE FROM pageviews WHERE id IN (
                           SELECT id FROM pageviews WHERE site_id=? ORDER BY ts ASC LIMIT ?)""",
                    (s["id"], excess),
                ).rowcount
    removed_pv += conn.execute("DELETE FROM pageviews WHERE ts < ?", (now - hard_cap_days * DAY,)).rowcount
    removed_ev += conn.execute("DELETE FROM events WHERE ts < ?", (now - hard_cap_days * DAY,)).rowcount
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
    for table, keep_days in (("alert_events", 180), ("reports", 400)):
        try:
            conn.execute(f"DELETE FROM {table} WHERE ts < ?", (now - keep_days * DAY,))
        except Exception:
            pass
    conn.commit()
    return {"pageviews": removed_pv, "events": removed_ev}


def visitor_journey(conn, visitor_id, site_id=None, limit=200):
    """All pageviews / events of one anonymous visitor, grouped by session (newest first)."""
    args = [visitor_id]
    site_clause = ""
    if site_id:
        site_clause = " AND site_id = ?"
        args.append(site_id)
    rows = conn.execute(
        f"""SELECT ts, site_id, session_id, path, title, ref_host, channel, country, region, city, isp,
                   device, os, browser, screen, lang, duration_ms, ip, is_bot, utm_source, utm_campaign
            FROM pageviews WHERE visitor_id = ?{site_clause} ORDER BY ts DESC LIMIT ?""",
        args + [max(1, min(500, int(limit)))],
    ).fetchall()
    events = conn.execute(
        f"""SELECT ts, session_id, name, path, props FROM events
            WHERE visitor_id = ?{site_clause} ORDER BY ts DESC LIMIT 200""",
        args,
    ).fetchall()
    sessions = {}
    order = []
    for r in rows:
        d = dict(r)
        d["ip_masked"] = mask_ip(d.get("ip") or "")
        sid = d["session_id"]
        if sid not in sessions:
            sessions[sid] = {"session_id": sid, "pages": [], "events": [], "start": d["ts"], "end": d["ts"],
                             "duration_ms": 0, "entry": "", "exit": d["path"], "source": d["ref_host"] or d["channel"]}
            order.append(sid)
        s = sessions[sid]
        s["pages"].append(d)
        s["start"] = min(s["start"], d["ts"])
        s["duration_ms"] += d["duration_ms"] or 0
        s["entry"] = d["path"]
        if d["ref_host"] or d["channel"]:
            s["source"] = d["ref_host"] or d["channel"]
    for e in events:
        if e["session_id"] in sessions:
            sessions[e["session_id"]]["events"].append(dict(e))
    for s in sessions.values():
        s["pages"].reverse()
        s["events"].reverse()
        s["pageviews"] = len(s["pages"])
    first = rows[-1] if rows else None
    last = rows[0] if rows else None
    summary = None
    if rows:
        summary = {
            "visitor_id": visitor_id,
            "first_seen": first["ts"],
            "last_seen": last["ts"],
            "pageviews": len(rows),
            "sessions": len(order),
            "country": last["country"], "region": last["region"], "city": last["city"], "isp": last["isp"],
            "device": last["device"], "os": last["os"], "browser": last["browser"],
            "screen": last["screen"], "lang": last["lang"],
        }
    return {"summary": summary, "sessions": [sessions[k] for k in order]}
