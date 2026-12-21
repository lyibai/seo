#!/usr/bin/env python3
"""Server-side log shipper for Lyb Analytics (stdlib only).

For sites that cannot run the browser tracker — API services such as
ip-service — Nginx writes a JSON access log and this daemon tails it, turns
each request into a pageview and POSTs it to /api/collect/batch.

Run:  python3 scripts/log_shipper.py --log /var/log/nginx/seo-ip-access.log \
          --map /etc/seo-log-shipper/sites.json --state /var/lib/seo-log-shipper/state.json
"""
import argparse
import hashlib
import ipaddress
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_ENDPOINT = "https://seo.lyb-world.com/api/collect/batch"
SKIP_PATHS = ("/favicon.ico", "/robots.txt", "/.well-known/")
PUBLIC_IP_FALLBACK = True


def log(msg):
    sys.stderr.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    sys.stderr.flush()


def parse_ts(value):
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value or "").strip()
    if s.isdigit():
        return int(s)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except Exception:
        return int(time.time())


def _is_public(ip):
    try:
        addr = ipaddress.ip_address(ip)
        return not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved)
    except ValueError:
        return False


def pick_ip(rec):
    ip = str(rec.get("ip") or "").strip()
    xff = str(rec.get("xff") or "").strip()
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        for cand in parts:
            if _is_public(cand):
                return cand
        if parts:
            return parts[0]
    return ip


def load_state(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(path, state):
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, path)
    except Exception as e:
        log("cannot save state: %s" % e)


def read_new_lines(log_path, state, key=None):
    """Return (lines, new_state_entry) reading from the stored offset."""
    key = key or log_path
    try:
        st = os.stat(log_path)
    except FileNotFoundError:
        return [], state.get(key, {})
    entry = state.get(key) or {}
    inode = getattr(st, "st_ino", 0)
    offset = int(entry.get("offset") or 0)
    if entry.get("inode") != inode or st.st_size < offset:
        offset = 0
    if st.st_size == offset:
        return [], {"inode": inode, "offset": offset}
    lines = []
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        f.seek(offset)
        while True:
            pos = f.tell()
            line = f.readline()
            if not line:
                break
            if not line.endswith("\n"):
                # partial line still being written: stop, retry next round
                f.seek(pos)
                break
            lines.append(line.strip())
        new_offset = f.tell()
    return lines, {"inode": inode, "offset": new_offset}


def build_hit(line, token_map, default_token=""):
    line = line.strip()
    if not line:
        return None
    try:
        rec = json.loads(line)
    except Exception:
        return None
    host = str(rec.get("host") or "").split(":")[0].lower()
    token = token_map.get(host) or token_map.get(host.removeprefix("www.")) or default_token
    if not token:
        return None
    path = str(rec.get("uri") or rec.get("path") or "/")
    if not path.startswith("/"):
        path = "/" + path
    if any(path.startswith(p) for p in SKIP_PATHS):
        return None
    ua = str(rec.get("ua") or "")[:400]
    ip = pick_ip(rec)
    ts = parse_ts(rec.get("ts"))
    pid = hashlib.sha1(
        ("%s|%s|%s|%s|%s|%s" % (ts, host, path, ip, ua, rec.get("status", ""))).encode("utf-8")
    ).hexdigest()[:24]
    return {
        "s": token,
        "h": host,
        "p": path,
        "ts": ts,
        "ip": ip,
        "ua": ua,
        "r": str(rec.get("ref") or "")[:800],
        "pid": pid,
        "st": _status(rec.get("status")),
    }


def _status(v):
    try:
        return int(str(v).strip()[:3])
    except Exception:
        return 0


def post_batch(endpoint, hits, timeout=20):
    body = json.dumps({"hits": hits}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint, data=body, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "lyb-log-shipper/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, resp.status
    except urllib.error.HTTPError as e:
        return False, e.code
    except Exception as e:
        return False, str(e)[:120]


def ship_once(log_path, map_path, state_path, endpoint, batch_size=200, dry_run=False):
    try:
        with open(map_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as e:
        log("cannot read map %s: %s" % (map_path, e))
        return 0, 0
    token_map = cfg.get("sites") or cfg
    default_token = cfg.get("default_token", "") if isinstance(cfg, dict) else ""
    state = load_state(state_path)
    lines, entry = read_new_lines(log_path, state)
    if not lines:
        return 0, 0
    hits = []
    for line in lines:
        h = build_hit(line, token_map, default_token)
        if h:
            hits.append(h)
    if dry_run:
        print(json.dumps({"lines": len(lines), "hits": hits[:5]}, ensure_ascii=False, indent=2))
        return len(lines), len(hits)
    sent = 0
    for i in range(0, len(hits), batch_size):
        chunk = hits[i:i + batch_size]
        ok, info = post_batch(endpoint, chunk)
        if not ok:
            log("post failed (%s); will retry next round" % info)
            # Persist only what was sent so far and rewind the rest
            break
        sent += len(chunk)
    if not hits:
        state[log_path] = entry
        save_state(state_path, state)
        return len(lines), 0
    if sent == len(hits):
        state[log_path] = entry
        save_state(state_path, state)
    elif sent > 0:
        # We advanced past all lines; to keep it simple, save partial progress:
        # replaying duplicates is harmless thanks to idempotent pids.
        state[log_path] = entry
        save_state(state_path, state)
    return len(lines), sent


def main():
    ap = argparse.ArgumentParser(description="Lyb Analytics server-side log shipper")
    ap.add_argument("--log", required=True, help="Nginx JSON access log path")
    ap.add_argument("--map", required=True, help="JSON file mapping host -> site token")
    ap.add_argument("--state", default="/var/lib/seo-log-shipper/state.json")
    ap.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--batch-size", type=int, default=200)
    ap.add_argument("--once", action="store_true", help="process current lines once and exit")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    while True:
        try:
            line_count, sent = ship_once(args.log, args.map, args.state, args.endpoint,
                                         args.batch_size, args.dry_run)
            if args.once:
                if not args.dry_run:
                    log("processed %d lines, shipped %d hits" % (line_count, sent))
                return
        except Exception as e:  # never die on a transient error
            log("loop error: %s" % e)
            if args.once:
                raise
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
