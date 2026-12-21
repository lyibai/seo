"""IP geolocation for Lyb Analytics (stdlib only).

Resolution order for every hit (first non-empty wins):

1. CDN headers (Cloudflare ``cf-ipcountry`` / Vercel ``x-vercel-ip-*``).
2. Local cache table ``geo_cache`` (filled by every successful lookup).
3. Offline ip2region xdb (IPv4 + IPv6, Chinese names, province / city / ISP).
   Data: https://github.com/lionsoul2014/ip2region (Apache-2.0). The reader is a
   small re-implementation of the official searcher (structure 3.0), ported
   from ``lyibai/Ip-service`` ``app/geo_sources.py``. Files are downloaded in the
   background when missing or older than 14 days.
4. Optional MaxMind-format mmdb through ``geoip2`` when that package and a
   database happen to be installed (``GEOIP_DB``).
5. Online lookup API (default: the project's own ip-service ``/api/geo``),
   queued and resolved in a background thread so ingest never waits on the
   network. Results update the stored rows and the cache.

Nothing is ever guessed: when every source fails the fields stay empty and the
UI shows "未知".
"""
from __future__ import annotations

import ipaddress
import json
import mmap
import os
import queue
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import unquote

_UA = {"User-Agent": "lyb-analytics/1.0"}
CACHE_TTL = 30 * 86400
IP2R_REFRESH = 14 * 86400
DEFAULT_API = "https://ip.lyb-world.com/api/geo?ip={ip}"

IP2REGION_URLS = {
    4: [
        "https://raw.githubusercontent.com/lionsoul2014/ip2region/master/data/ip2region_v4.xdb",
        "https://gitee.com/lionsoul/ip2region/raw/master/data/ip2region_v4.xdb",
    ],
    6: [
        "https://raw.githubusercontent.com/lionsoul2014/ip2region/master/data/ip2region_v6.xdb",
        "https://gitee.com/lionsoul/ip2region/raw/master/data/ip2region_v6.xdb",
    ],
}

# ISO 3166 code -> Chinese short name, used to label online results and the UI.
ISO_ZH = {
    "CN": "中国", "HK": "中国香港", "MO": "中国澳门", "TW": "中国台湾", "US": "美国", "JP": "日本",
    "KR": "韩国", "SG": "新加坡", "GB": "英国", "DE": "德国", "FR": "法国", "CA": "加拿大",
    "AU": "澳大利亚", "NZ": "新西兰", "RU": "俄罗斯", "IN": "印度", "BR": "巴西", "NL": "荷兰",
    "IT": "意大利", "ES": "西班牙", "SE": "瑞典", "CH": "瑞士", "TH": "泰国", "VN": "越南",
    "MY": "马来西亚", "ID": "印度尼西亚", "PH": "菲律宾", "TR": "土耳其", "UA": "乌克兰",
    "PL": "波兰", "IE": "爱尔兰", "FI": "芬兰", "NO": "挪威", "DK": "丹麦", "BE": "比利时",
    "AT": "奥地利", "PT": "葡萄牙", "CZ": "捷克", "RO": "罗马尼亚", "HU": "匈牙利",
    "IL": "以色列", "AE": "阿联酋", "SA": "沙特阿拉伯", "ZA": "南非", "EG": "埃及",
    "MX": "墨西哥", "AR": "阿根廷", "CL": "智利", "CO": "哥伦比亚", "PE": "秘鲁",
    "PK": "巴基斯坦", "BD": "孟加拉国", "KH": "柬埔寨", "MM": "缅甸", "LA": "老挝",
    "MN": "蒙古", "KZ": "哈萨克斯坦", "IR": "伊朗", "IQ": "伊拉克", "NG": "尼日利亚",
    "KE": "肯尼亚", "GR": "希腊", "BG": "保加利亚", "RS": "塞尔维亚", "HR": "克罗地亚",
    "LT": "立陶宛", "LV": "拉脱维亚", "EE": "爱沙尼亚", "LU": "卢森堡", "IS": "冰岛",
    "SK": "斯洛伐克", "SI": "斯洛文尼亚", "BY": "白俄罗斯", "MD": "摩尔多瓦", "GE": "格鲁吉亚",
    "AM": "亚美尼亚", "AZ": "阿塞拜疆", "UZ": "乌兹别克斯坦", "NP": "尼泊尔", "LK": "斯里兰卡",
    "QA": "卡塔尔", "KW": "科威特", "OM": "阿曼", "JO": "约旦", "LB": "黎巴嫩", "MA": "摩洛哥",
    "DZ": "阿尔及利亚", "TN": "突尼斯", "VE": "委内瑞拉", "EC": "厄瓜多尔", "UY": "乌拉圭",
    "PA": "巴拿马", "CR": "哥斯达黎加", "SC": "塞舌尔", "CY": "塞浦路斯", "MT": "马耳他",
}
ZH_ISO = {v: k for k, v in ISO_ZH.items()}
ZH_ISO.update({"香港": "HK", "澳门": "MO", "台湾": "TW"})


def _u16(buf, off):
    return buf[off] | (buf[off + 1] << 8)


def _u32(buf, off):
    return buf[off] | (buf[off + 1] << 8) | (buf[off + 2] << 16) | (buf[off + 3] << 24)


class XdbReader:
    """Memory-mapped, thread-safe reader for one ip2region xdb file (structure 2/3)."""

    HEADER_LEN = 256
    VECTOR_COLS = 256
    VECTOR_SIZE = 8

    def __init__(self, path):
        self.path = str(path)
        with open(self.path, "rb") as fh:
            self._mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        head = self._mm[:self.HEADER_LEN]
        structure = _u16(head, 0)
        ip_version = _u16(head, 16) if structure >= 3 else 4
        if ip_version not in (4, 6):
            raise ValueError("unsupported xdb ip version")
        self.version = ip_version
        self.byte_num = 4 if ip_version == 4 else 16
        self.index_size = 14 if ip_version == 4 else 38

    def close(self):
        try:
            self._mm.close()
        except Exception:
            pass

    def _cmp(self, ip, off):
        mm = self._mm
        if self.byte_num == 4:
            for i in range(4):  # IPv4 index entries are little-endian
                a, b = ip[i], mm[off + 3 - i]
                if a != b:
                    return -1 if a < b else 1
            return 0
        seg = mm[off:off + 16]
        return -1 if ip < seg else (1 if ip > seg else 0)

    def search(self, ip):
        packed = ipaddress.ip_address(ip).packed
        if len(packed) != self.byte_num:
            return ""
        mm = self._mm
        idx = self.HEADER_LEN + packed[0] * self.VECTOR_COLS * self.VECTOR_SIZE + packed[1] * self.VECTOR_SIZE
        s_ptr, e_ptr = _u32(mm, idx), _u32(mm, idx + 4)
        if s_ptr == 0 or e_ptr == 0:
            return ""
        low, high = 0, (e_ptr - s_ptr) // self.index_size
        nb = self.byte_num
        while low <= high:
            mid = (low + high) >> 1
            ptr = s_ptr + mid * self.index_size
            if self._cmp(packed, ptr) < 0:
                high = mid - 1
            elif self._cmp(packed, ptr + nb) > 0:
                low = mid + 1
            else:
                d_len = _u16(mm, ptr + 2 * nb)
                d_ptr = _u32(mm, ptr + 2 * nb + 2)
                return mm[d_ptr:d_ptr + d_len].decode("utf-8", "replace") if d_len else ""
        return ""


def _clean(value, max_len=80):
    value = str(value or "").strip()
    if value in ("", "0", "-", "None", "null", "XX", "T1"):
        return ""
    return value[:max_len]


def parse_ip2region(raw):
    """``国家|省份|城市|ISP|ISO`` (3.x data) or ``国家|区域|省份|城市|ISP`` (2.x data)."""
    if not raw:
        return None
    parts = raw.split("|")
    if len(parts) >= 5 and re.fullmatch(r"[A-Za-z]{2}", _clean(parts[4])):
        country, region, city, isp, iso = (_clean(p) for p in parts[:5])
    elif len(parts) >= 5:
        country, _area, region, city, isp = (_clean(p) for p in parts[:5])
        iso = ""
    else:
        parts = (parts + [""] * 4)[:4]
        country, region, city, isp = (_clean(p) for p in parts)
        iso = ""
    iso = iso.upper()
    if len(iso) != 2:
        iso = ZH_ISO.get(country, "")
        if not iso and country == "中国":
            iso = "CN"
    for prefix, code in (("香港", "HK"), ("澳门", "MO"), ("台湾", "TW")):
        if iso == "CN" and region and region.startswith(prefix):
            iso, region = code, ""
            break
    if region and city and region == city and not city.endswith("市"):
        city = ""
    if region == "内网IP" or city == "内网IP":
        return None
    if not (iso or country):
        return None
    return {"country": iso or "", "region": region, "city": city, "isp": isp, "source": "ip2region"}


def _download(urls, dest, min_bytes, timeout=300):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    for url in urls:
        url = (url or "").strip()
        if not url:
            continue
        try:
            req = urllib.request.Request(url, headers=_UA)
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    fh.write(chunk)
            if tmp.stat().st_size >= min_bytes:
                XdbReader(tmp).close()  # validate before swapping in
                tmp.replace(dest)
                return True
        except Exception:
            pass
        try:
            tmp.unlink()
        except Exception:
            pass
    return False


def is_public_ip(ip):
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def _header(headers, name):
    if headers is None:
        return ""
    try:
        v = headers.get(name)
        if v is None:
            v = headers.get(name.lower())
    except Exception:
        v = None
    return v or ""


class GeoService:
    """Thread-safe resolver shared by ingest, backfill and the API."""

    def __init__(self, data_dir=None, api_url=None, db_path=None, auto_download=None):
        self._explicit_dir = bool(data_dir or os.environ.get("SEO_GEO_DIR"))
        if data_dir or os.environ.get("SEO_GEO_DIR"):
            base = data_dir or os.environ.get("SEO_GEO_DIR")
        elif db_path:
            base = os.path.join(os.path.dirname(os.path.abspath(db_path)), "geo")  # next to analytics.db
        else:
            base = os.path.join(os.environ.get("SEO_DATA_DIR") or os.path.join(os.getcwd(), "data"), "geo")
        self.data_dir = Path(base)
        env_api = os.environ.get("SEO_GEO_API")
        if api_url is None:
            api_url = DEFAULT_API if env_api is None else env_api
        self.api_url = (api_url or "").strip()
        self.db_path = db_path
        if auto_download is None:
            auto_download = os.environ.get("SEO_GEO_AUTO_DOWNLOAD", "1").lower() not in ("0", "false", "no")
        self.auto_download = auto_download
        self._readers = {}
        self._lock = threading.Lock()
        self._fetching = False
        self._mmdb = None
        self._mmdb_tried = False
        self._queue = queue.Queue(maxsize=5000)
        self._queued = set()
        self._worker = None
        self._api_fail_until = 0
        self.stats = {"online_ok": 0, "online_fail": 0, "offline_hits": 0, "backfilled": 0}

    # ----------------------------------------------------------------- offline
    def xdb_path(self, version):
        env = os.environ.get("IP2REGION_V%d_DB" % version, "").strip()
        return Path(env) if env else self.data_dir / ("ip2region_v%d.xdb" % version)

    def _reader(self, version):
        p = self.xdb_path(version)
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return None
        hit = self._readers.get(version)
        if hit and hit[0] == mtime:
            return hit[1]
        with self._lock:
            hit = self._readers.get(version)
            if hit and hit[0] == mtime:
                return hit[1]
            try:
                reader = XdbReader(p)
                if reader.version != version:
                    reader.close()
                    return None
            except Exception:
                return None
            self._readers[version] = (mtime, reader)
            return reader

    def ensure_data(self, force=False, wait=False):
        """Download missing / stale ip2region files (background unless wait=True)."""
        if not self.auto_download and not force:
            return
        with self._lock:
            if self._fetching:
                return
            todo = []
            for v in (4, 6):
                p = self.xdb_path(v)
                try:
                    stale = time.time() - p.stat().st_mtime > IP2R_REFRESH
                except OSError:
                    stale = True
                if force or stale:
                    todo.append(v)
            if not todo:
                return
            self._fetching = True

        def run():
            try:
                for v in todo:
                    extra = os.environ.get("IP2REGION_V%d_URL" % v, "")
                    _download([extra] + IP2REGION_URLS[v], self.xdb_path(v), 1 << 20)
            finally:
                with self._lock:
                    self._fetching = False

        if wait:
            run()
        else:
            threading.Thread(target=run, name="geo-download", daemon=True).start()

    def _mmdb_lookup(self, ip):
        if not self._mmdb_tried:
            self._mmdb_tried = True
            path = os.environ.get("GEOIP_DB", "")
            if path and os.path.exists(path):
                try:
                    import geoip2.database  # type: ignore
                    self._mmdb = geoip2.database.Reader(path)
                except Exception:
                    self._mmdb = None
        if not self._mmdb:
            return None
        try:
            r = self._mmdb.city(ip)
            code = (r.country.iso_code or "").upper()
            if not code:
                return None
            return {"country": code, "region": r.subdivisions.most_specific.name or "",
                    "city": r.city.name or "", "isp": "", "source": "mmdb"}
        except Exception:
            return None

    def lookup_offline(self, ip):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return None
        if not addr.is_global:
            return None
        reader = self._reader(addr.version)
        if reader is not None:
            try:
                res = parse_ip2region(reader.search(str(addr)))
            except Exception:
                res = None
            if res:
                self.stats["offline_hits"] += 1
                return res
        return self._mmdb_lookup(str(addr))

    # ------------------------------------------------------------------ online
    def lookup_online(self, ip, timeout=6):
        if not self.api_url or not is_public_ip(ip) or time.time() < self._api_fail_until:
            return None
        url = self.api_url.replace("{ip}", urllib.parse.quote(ip)) if "{ip}" in self.api_url \
            else self.api_url + ("&" if "?" in self.api_url else "?") + "ip=" + urllib.parse.quote(ip)
        try:
            req = urllib.request.Request(url, headers={**_UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(256 * 1024).decode("utf-8", "replace"))
        except Exception:
            self.stats["online_fail"] += 1
            if self.stats["online_fail"] % 5 == 0:
                self._api_fail_until = time.time() + 300  # back off after repeated failures
            return None
        res = parse_online(data)
        if res:
            self.stats["online_ok"] += 1
        return res

    # ------------------------------------------------------------------- cache
    def _cache_get(self, conn, ip):
        try:
            row = conn.execute("SELECT country, region, city, isp, ts FROM geo_cache WHERE ip=?", (ip,)).fetchone()
        except sqlite3.Error:
            return None
        if not row or time.time() - (row[4] or 0) > CACHE_TTL:
            return None
        if not row[0]:
            return None
        return {"country": row[0], "region": row[1], "city": row[2], "isp": row[3], "source": "cache"}

    @staticmethod
    def cache_put(conn, ip, res):
        try:
            conn.execute(
                """INSERT OR REPLACE INTO geo_cache(ip, country, region, city, isp, source, ts)
                   VALUES(?,?,?,?,?,?,?)""",
                (ip, res.get("country", ""), res.get("region", ""), res.get("city", ""),
                 res.get("isp", ""), res.get("source", ""), int(time.time())),
            )
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------ public
    def resolve(self, ip, headers=None, conn=None):
        """Best available location; never blocks on the network."""
        country = _clean(_header(headers, "cf-ipcountry") or _header(headers, "x-vercel-ip-country"), 8).upper()
        if country:
            return {
                "country": country,
                "region": _clean(unquote(_header(headers, "cf-region") or _header(headers, "x-vercel-ip-country-region"))),
                "city": _clean(unquote(_header(headers, "cf-ipcity") or _header(headers, "x-vercel-ip-city"))),
                "isp": "", "source": "cdn",
            }
        empty = {"country": "", "region": "", "city": "", "isp": "", "source": ""}
        if not ip or not is_public_ip(ip):
            return empty
        if conn is not None:
            hit = self._cache_get(conn, ip)
            if hit:
                return hit
        res = self.lookup_offline(ip)
        if res:
            if conn is not None:
                self.cache_put(conn, ip, res)
            return res
        self.enqueue(ip)
        return empty

    def enqueue(self, ip):
        if not self.api_url or not self.db_path or ip in self._queued:
            return
        try:
            self._queue.put_nowait(ip)
            self._queued.add(ip)
        except queue.Full:
            return
        self._start_worker()

    def _start_worker(self):
        if self._worker and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._work, name="geo-online", daemon=True)
        self._worker.start()

    def _work(self):
        while True:
            try:
                ip = self._queue.get(timeout=30)
            except queue.Empty:
                return
            try:
                res = self.lookup_online(ip)
                if res:
                    conn = sqlite3.connect(self.db_path, timeout=15)
                    try:
                        self.cache_put(conn, ip, res)
                        apply_to_rows(conn, ip, res)
                        conn.commit()
                    finally:
                        conn.close()
            except Exception:
                pass
            finally:
                self._queued.discard(ip)
                time.sleep(0.2)  # be gentle with the upstream API

    def bind_db(self, db_path):
        """Attach the analytics DB; keep geo files next to it unless a directory was configured."""
        self.db_path = db_path
        if not self._explicit_dir and db_path:
            self.data_dir = Path(os.path.join(os.path.dirname(os.path.abspath(db_path)), "geo"))
            self._readers = {}

    def status(self):
        out = {"api_url": self.api_url, "auto_download": self.auto_download,
               "queue": self._queue.qsize(), "downloading": self._fetching, **self.stats}
        for v in (4, 6):
            p = self.xdb_path(v)
            exists = p.exists()
            out["ip2region_v%d" % v] = {
                "exists": exists,
                "size": p.stat().st_size if exists else 0,
                "updated_at": int(p.stat().st_mtime) if exists else 0,
            }
        out["ready"] = out["ip2region_v4"]["exists"] or bool(self.api_url)
        return out


def parse_online(data):
    """Normalise ip-service ``/api/geo`` (and ip-api / ipwho.is style) JSON."""
    if not isinstance(data, dict):
        return None
    loc = data.get("location") if isinstance(data.get("location"), dict) else data
    code = _clean(loc.get("country_code") or loc.get("countryCode") or loc.get("country_iso"), 4).upper()
    if len(code) != 2:
        return None
    region = _clean(loc.get("region_zh") or loc.get("region") or loc.get("regionName"))
    city = _clean(loc.get("city_zh") or loc.get("city"))
    conn_info = loc.get("connection") if isinstance(loc.get("connection"), dict) else {}
    isp = _clean(loc.get("isp") or loc.get("org") or conn_info.get("isp") or conn_info.get("org"))
    return {"country": code, "region": region, "city": city, "isp": isp, "source": "online"}


def apply_to_rows(conn, ip, res):
    """Fill rows of this IP that are still missing a location."""
    n = conn.execute(
        """UPDATE pageviews SET country=?, region=?, city=?, isp=?
           WHERE ip=? AND country=''""",
        (res.get("country", ""), res.get("region", ""), res.get("city", ""), res.get("isp", ""), ip),
    ).rowcount
    conn.execute("UPDATE events SET country=? WHERE ip=? AND country=''", (res.get("country", ""), ip))
    return n


def backfill(conn, geo, limit=20000, online=True):
    """Resolve historical rows that have an IP but no country. Returns counts."""
    rows = conn.execute(
        """SELECT DISTINCT ip FROM pageviews WHERE country='' AND ip != '' LIMIT ?""", (int(limit),)
    ).fetchall()
    fixed_ips = 0
    fixed_rows = 0
    queued = 0
    for r in rows:
        ip = r[0]
        res = geo.lookup_offline(ip)
        if res:
            geo.cache_put(conn, ip, res)
            fixed_rows += apply_to_rows(conn, ip, res)
            fixed_ips += 1
        elif online and is_public_ip(ip):
            geo.enqueue(ip)
            queued += 1
    # events-only IPs
    for r in conn.execute("SELECT DISTINCT ip FROM events WHERE country='' AND ip != '' LIMIT ?", (int(limit),)):
        res = geo.lookup_offline(r[0])
        if res:
            conn.execute("UPDATE events SET country=? WHERE ip=? AND country=''", (res["country"], r[0]))
    conn.commit()
    geo.stats["backfilled"] += fixed_rows
    remaining = conn.execute("SELECT COUNT(*) FROM pageviews WHERE country='' AND ip != ''").fetchone()[0]
    return {"ips": len(rows), "fixed_ips": fixed_ips, "fixed_rows": fixed_rows,
            "queued_online": queued, "remaining_rows": remaining}
