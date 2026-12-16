"""Ingest helpers: validation, privacy-preserving visitor hashing, UA/geo/channel."""
import hashlib
import ipaddress
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlsplit

from db import normalize_host, site_domains
from ua import is_bot, parse_ua

MAX_PAYLOAD = 16 * 1024

SEARCH_ENGINES = (
    "google.", "bing.com", "baidu.com", "yahoo.", "duckduckgo.com", "yandex.",
    "sogou.com", "so.com", "ecosia.org", "search.brave.com", "startpage.com",
    "naver.com", "daum.net", "qwant.com", "ask.com",
)
SOCIAL_NETWORKS = (
    "facebook.com", "fb.com", "t.co", "twitter.com", "x.com", "linkedin.com",
    "lnkd.in", "instagram.com", "pinterest.", "reddit.com", "weibo.com",
    "zhihu.com", "douyin.com", "tiktok.com", "youtube.com", "youtu.be",
    "t.me", "telegram.me", "whatsapp.com", "wechat.com", "threads.net",
    "mastodon.", "bsky.app", "quora.com", "78.ng", "medium.com",
)


def now_ts():
    return int(time.time())


def get_header(headers, name, default=""):
    if headers is None:
        return default
    v = headers.get(name)
    if v is None:
        try:
            v = headers.get(name.lower())
        except Exception:
            v = None
    return v if v is not None else default


def client_ip(headers, remote_addr=""):
    for name in ("cf-connecting-ip", "true-client-ip", "x-real-ip", "x-client-ip"):
        v = (get_header(headers, name) or "").strip()
        if v:
            return v.split(",")[0].strip()
    xff = (get_header(headers, "x-forwarded-for") or "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return (remote_addr or "").strip()


def is_public_ip(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (addr.is_private or addr.is_loopback or addr.is_reserved or addr.is_link_local or addr.is_multicast)


def parse_referrer(ref):
    if not ref:
        return "", ""
    try:
        sp = urlsplit(ref)
        host = normalize_host(sp.netloc)
        path = (sp.path or "/")[:300]
        return host, f"{sp.scheme}://{sp.netloc}{path}"[:512]
    except Exception:
        return "", ""


def classify_channel(utm_source, utm_medium, ref_host, hostname, page_url=""):
    src = (utm_source or "").lower()
    med = (utm_medium or "").lower()
    ref = (ref_host or "").lower()
    host = (hostname or "").lower()
    glcid = False
    if page_url:
        try:
            qs = parse_qs(urlsplit(page_url).query)
            glcid = any(k in qs for k in ("gclid", "gbraid", "wbraid", "msclkid", "dclid"))
        except Exception:
            glcid = False

    if med in ("email", "e-mail", "newsletter") or "email" in src:
        return "Email"
    if med in ("cpc", "ppc", "paidsearch", "paid_search", "cpm", "paid") or glcid:
        if any(s in src for s in SOCIAL_NETWORKS):
            return "Paid Social"
        if med in ("display", "banner"):
            return "Display"
        return "Paid Search"
    if med in ("social", "social-media", "social_media", "paid-social", "paid_social"):
        return "Paid Social" if med.startswith("paid") else "Organic Social"
    if med in ("display", "banner", "affiliate"):
        return "Display" if med in ("display", "banner") else "Referral"
    if src and any(s in src for s in SEARCH_ENGINES):
        return "Organic Search"
    if src and any(s in src for s in SOCIAL_NETWORKS):
        return "Organic Social"
    if not ref or (host and ref == normalize_host(host)):
        return "Direct"
    if any(s in ref for s in SEARCH_ENGINES):
        return "Organic Search"
    if any(s in ref for s in SOCIAL_NETWORKS):
        return "Organic Social"
    return "Referral"


def clean_text(value, max_len=200):
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    value = unicodedata.normalize("NFC", value)
    value = "".join(ch for ch in value if ch == "\t" or ord(ch) >= 32)[:max_len]
    return value.strip()


def clean_path(value):
    if not value or not isinstance(value, str):
        return "/"
    v = value.strip()
    if "://" in v:
        try:
            v = urlsplit(v).path or "/"
        except Exception:
            v = "/"
    v = v.split("?", 1)[0].split("#", 1)[0]
    if not v.startswith("/"):
        v = "/" + v
    v = re.sub(r"/{2,}", "/", v)
    if len(v) > 1 and v.endswith("/"):
        v = v[:-1]
    return unquote(v)[:512] or "/"


def parse_tracking_url(raw_url):
    """Extract path, hostname and UTM params from the tracked page URL."""
    out = {"path": "/", "hostname": "", "utms": {}}
    if not raw_url or not isinstance(raw_url, str):
        return out
    try:
        sp = urlsplit(raw_url[:2048])
        out["path"] = clean_path(sp.path or "/")
        out["hostname"] = normalize_host(sp.netloc)
        qs = parse_qs(sp.query, keep_blank_values=False)
        mapping = {
            "utm_source": "utm_source", "utm_medium": "utm_medium",
            "utm_campaign": "utm_campaign", "utm_term": "utm_term",
            "utm_content": "utm_content", "utm_id": "utm_content",
        }
        for qk, field in mapping.items():
            if qk in qs and qs[qk]:
                out["utms"][field] = clean_text(qs[qk][0], 120).lower()
    except Exception:
        pass
    return out


def same_origin_or_allowed(origin_or_ref, site, allow_any=False):
    """Tracker origin must match the site primary domain or one of its aliases."""
    if allow_any:
        return True
    if not origin_or_ref:
        return True  # non-browser clients / privacy-stripped referrers; public ingest is rate-limited
    host = normalize_host(origin_or_ref)
    if not host:
        return True
    allowed = site_domains(site)
    if not allowed:
        return True
    if host in allowed:
        return True
    for a in allowed:
        if host.endswith("." + a):
            return True
    return False


class GeoResolver:
    """Country/region/city from CDN headers or an optional MaxMind mmdb (geoip2)."""

    def __init__(self, db_path=None):
        self.reader = None
        self.db_path = db_path or os.environ.get("GEOIP_DB", "")
        if self.db_path and os.path.exists(self.db_path):
            try:
                import geoip2.database  # type: ignore
                self.reader = geoip2.database.Reader(self.db_path)
            except Exception:
                self.reader = None

    def resolve(self, ip, headers):
        country = clean_text(get_header(headers, "cf-ipcountry") or get_header(headers, "x-vercel-ip-country"), 8).upper()
        region = clean_text(unquote(get_header(headers, "cf-region") or get_header(headers, "x-vercel-ip-country-region")), 80)
        city = clean_text(unquote(get_header(headers, "cf-ipcity") or get_header(headers, "x-vercel-ip-city")), 80)
        if country and country not in ("XX", "T1"):
            return {"country": country, "region": region, "city": city}
        if self.reader and ip and is_public_ip(ip):
            try:
                r = self.reader.city(ip)
                return {
                    "country": (r.country.iso_code or "").upper(),
                    "region": r.subdivisions.most_specific.name or "",
                    "city": r.city.name or "",
                }
            except Exception:
                pass
        return {"country": "", "region": "", "city": ""}


def daily_salt(secret, day=None):
    day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"{secret}|{day}"


def visitor_id(secret, site_id, ip, ua, day=None, client_vid=None):
    """Prefer the anonymous client id (localStorage vv_id); fall back to salted IP+UA hash."""
    if isinstance(client_vid, str) and re.fullmatch(r"[A-Za-z0-9_-]{12,40}", client_vid):
        return client_vid
    raw = f"{daily_salt(secret, day)}|{site_id}|{ip}|{ua}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def mask_ip(ip):
    """Mask the last octet(s) of an IPv4/IPv6 address for non-superadmin display."""
    if not ip:
        return ""
    if "." in ip and ":" not in ip:
        parts = ip.split(".")
        if len(parts) == 4:
            return f"{parts[0]}.{parts[1]}.{parts[2]}.***"
    if ":" in ip:
        groups = ip.split(":")
        keep = max(2, len(groups) // 2)
        return ":".join(groups[:keep] + ["****"])
    return "***"


def source_type_for_channel(channel):
    c = (channel or "").lower()
    if "search" in c:
        return "search"
    if "social" in c:
        return "social"
    if c == "direct":
        return "direct"
    return "external"


def session_id_from(visitor, payload):
    sid = payload.get("sid")
    if isinstance(sid, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,32}", sid):
        return sid
    bucket = int(time.time()) // 1800
    return hashlib.sha256(f"{visitor}|{bucket}".encode()).hexdigest()[:16]


def build_pageview(site, payload, ip, ua, headers, secret, geo):
    ua_info = parse_ua(ua)
    tracked = parse_tracking_url(payload.get("u") or "")
    path = clean_path(payload.get("p") or tracked["path"])
    hostname = clean_text(payload.get("h") or tracked["hostname"], 120).lower()
    if not hostname:
        hostname = site.get("domain", "")
    ref_host, ref_norm = parse_referrer(clean_text(payload.get("r"), 800))
    utms = tracked["utms"]
    for k in ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content"):
        if payload.get(k):
            utms[k] = clean_text(str(payload[k]), 120).lower()
    vid = visitor_id(secret, site["id"], ip, ua, client_vid=payload.get("vid"))
    sid = session_id_from(vid, payload)
    geo_info = geo.resolve(ip, headers)
    channel = classify_channel(utms.get("utm_source"), utms.get("utm_medium"), ref_host, hostname, payload.get("u") or "")
    screen = clean_text(payload.get("sc"), 20)
    if not screen and payload.get("sw"):
        try:
            screen = f"{int(payload.get('sw'))}x{int(payload.get('sh') or 0)}"[:20]
        except Exception:
            screen = ""
    pid = payload.get("pid")
    if not (isinstance(pid, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,40}", pid)):
        pid = hashlib.sha256(f"{sid}|{path}|{time.time()}".encode()).hexdigest()[:24]
    now = int(time.time())
    try:
        ts = int(payload.get("ts"))
    except Exception:
        ts = 0
    if ts <= 0 or ts > now + 300 or ts < now - 400 * 86400:
        ts = now
    return {
        "id": pid,
        "site_id": site["id"],
        "ts": ts,
        "visitor_id": vid,
        "session_id": sid,
        "path": path,
        "title": clean_text(payload.get("ti"), 180),
        "hostname": hostname,
        "referrer": ref_norm,
        "ref_host": ref_host,
        "channel": channel,
        "country": geo_info["country"],
        "region": geo_info["region"],
        "city": geo_info["city"],
        "device": ua_info["device"],
        "browser": ua_info["browser"],
        "os": ua_info["os"],
        "screen": screen,
        "lang": clean_text(payload.get("lg") or get_header(headers, "accept-language", "").split(",")[0], 16),
        "utm_source": utms.get("utm_source", ""),
        "utm_medium": utms.get("utm_medium", ""),
        "utm_campaign": utms.get("utm_campaign", ""),
        "utm_term": utms.get("utm_term", ""),
        "utm_content": utms.get("utm_content", ""),
        "ip": ip,
        "ua": ua[:400],
        "source_type": source_type_for_channel(channel),
        "is_bot": 0,
        "is_new": 0,
    }


def build_event(site, payload, ip, ua, headers, secret, geo):
    name = clean_text(payload.get("n") or payload.get("e"), 64)
    if not name:
        raise ValueError("missing event name")
    props = payload.get("pr")
    if props is None:
        props = payload.get("p") if isinstance(payload.get("p"), dict) else None
    if props is not None and not isinstance(props, dict):
        props = {"value": props}
    try:
        props_json = json.dumps(props or {}, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        props_json = "{}"
    if len(props_json) > 2048:
        props_json = json.dumps({"_truncated": True}, ensure_ascii=False)
    vid = visitor_id(secret, site["id"], ip, ua, client_vid=payload.get("vid"))
    sid = session_id_from(vid, payload)
    tracked = parse_tracking_url(payload.get("u") or "")
    geo_info = geo.resolve(ip, headers)
    ua_info = parse_ua(ua)
    return {
        "site_id": site["id"],
        "ts": int(time.time()),
        "visitor_id": vid,
        "session_id": sid,
        "name": name,
        "path": clean_path(payload.get("p") or tracked["path"]),
        "props": props_json,
        "country": geo_info["country"],
        "device": ua_info["device"],
        "browser": ua_info["browser"],
        "ip": ip,
    }


def excluded_by_settings(site, path):
    settings = site.get("settings") or {}
    for prefix in settings.get("exclude_paths") or []:
        if isinstance(prefix, str) and prefix and (path == prefix or path.startswith(prefix)):
            return True
    return False
