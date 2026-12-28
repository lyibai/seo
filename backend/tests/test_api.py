"""Backend tests: classifiers, migrations, aggregation, API, retention.

Run: python3 -m unittest discover -s backend/tests -v
"""
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
os.environ["SEO_GEO_API"] = ""            # never call the online geo API from tests
os.environ["SEO_GEO_AUTO_DOWNLOAD"] = "0"  # and never download ip2region data

import app as app_module  # noqa: E402
import auth  # noqa: E402
import collector  # noqa: E402
import db  # noqa: E402
import geo as geo_module  # noqa: E402
import ai as ai_module_t  # noqa: E402
import stats as stats_module  # noqa: E402
import ua as ua_module  # noqa: E402
import webauthn  # noqa: E402

CHROME_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
IPAD = "Mozilla/5.0 (iPad; CPU OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
WINDOWS_EDGE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36 Edg/121.0"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


def fresh_totp(db_path, secret):
    """Current TOTP code as if the previous code's time step had passed.

    The server rejects a code whose 30 s step was already used (replay
    protection), so tests that verify several times in a row forget the
    last accepted step first.
    """
    conn = db.connect(db_path)
    conn.execute("UPDATE users SET totp_last_counter=0")
    conn.commit()
    conn.close()
    return auth.totp_now(secret)


class ClassifierTests(unittest.TestCase):
    def test_bots(self):
        self.assertTrue(ua_module.is_bot(GOOGLEBOT))
        self.assertTrue(ua_module.is_bot("curl/8.0"))
        self.assertTrue(ua_module.is_bot(""))
        self.assertFalse(ua_module.is_bot(CHROME_MAC))

    def test_ua_parse(self):
        p = ua_module.parse_ua(CHROME_MAC)
        self.assertEqual((p["device"], p["browser"], p["os"]), ("desktop", "Chrome", "macOS"))
        p = ua_module.parse_ua(IPHONE)
        self.assertEqual((p["device"], p["browser"], p["os"]), ("mobile", "Safari", "iOS"))
        p = ua_module.parse_ua(IPAD)
        self.assertEqual(p["device"], "tablet")
        p = ua_module.parse_ua(WINDOWS_EDGE)
        self.assertEqual((p["browser"], p["os"]), ("Edge", "Windows"))

    def test_source_type_and_channel(self):
        c = collector.classify_channel("", "", "", "example.com", "https://example.com/")
        self.assertEqual((c, collector.source_type_for_channel(c)), ("Direct", "direct"))
        c = collector.classify_channel("", "", "www.google.com", "example.com")
        self.assertEqual(c, "Organic Search")
        c = collector.classify_channel("google", "cpc", "google.com", "example.com", "https://example.com/?gclid=1")
        self.assertEqual(c, "Paid Search")
        c = collector.classify_channel("", "", "t.co", "example.com")
        self.assertEqual(c, "Organic Social")
        c = collector.classify_channel("newsletter", "email", "", "example.com")
        self.assertEqual(c, "Email")
        c = collector.classify_channel("", "", "news.example.org", "example.com")
        self.assertEqual((c, collector.source_type_for_channel(c)), ("Referral", "external"))

    def test_mask_ip(self):
        self.assertEqual(collector.mask_ip("203.0.113.45"), "203.0.113.***")
        self.assertIn("****", collector.mask_ip("240d:c000:f020:1c00::1"))

    def test_origin_allowed(self):
        site = {"domain": "example.com", "aliases": ["blog.example.com"]}
        self.assertTrue(collector.same_origin_or_allowed("https://example.com", site))
        self.assertTrue(collector.same_origin_or_allowed("https://www.example.com", site))
        self.assertTrue(collector.same_origin_or_allowed("https://blog.example.com", site))
        self.assertFalse(collector.same_origin_or_allowed("https://evil.com", site))
        self.assertFalse(collector.same_origin_or_allowed("https://example.com.evil.net", site))

    def test_clean_path(self):
        self.assertEqual(collector.clean_path("https://x.com/a/b/?q=1"), "/a/b")
        self.assertEqual(collector.clean_path("/"), "/")


class MigrationAndRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "old.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_idempotent_migration_keeps_rows(self):
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE sites (id TEXT PRIMARY KEY, name TEXT NOT NULL, domain TEXT NOT NULL,
                aliases TEXT NOT NULL DEFAULT '', token TEXT NOT NULL UNIQUE, timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
                created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
                settings TEXT NOT NULL DEFAULT '{}');
            CREATE TABLE pageviews (id TEXT PRIMARY KEY, site_id TEXT NOT NULL, ts INTEGER NOT NULL,
                visitor_id TEXT NOT NULL, session_id TEXT NOT NULL, path TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
                hostname TEXT NOT NULL DEFAULT '', referrer TEXT NOT NULL DEFAULT '', ref_host TEXT NOT NULL DEFAULT '',
                channel TEXT NOT NULL DEFAULT 'Direct', country TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '', device TEXT NOT NULL DEFAULT 'desktop', browser TEXT NOT NULL DEFAULT 'Other',
                os TEXT NOT NULL DEFAULT 'Other', screen TEXT NOT NULL DEFAULT '', lang TEXT NOT NULL DEFAULT '',
                utm_source TEXT NOT NULL DEFAULT '', utm_medium TEXT NOT NULL DEFAULT '', utm_campaign TEXT NOT NULL DEFAULT '',
                utm_term TEXT NOT NULL DEFAULT '', utm_content TEXT NOT NULL DEFAULT '',
                duration_ms INTEGER NOT NULL DEFAULT 0, engaged INTEGER NOT NULL DEFAULT 0);
            INSERT INTO pageviews(id, site_id, ts, visitor_id, session_id, path) VALUES('old1','s1',100,'v1','sess1','/legacy');
            """
        )
        conn.commit()
        conn.close()
        db.init_db(self.db_path)
        db.init_db(self.db_path)  # idempotent
        conn = db.connect(self.db_path)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(pageviews)")}
        for c in ("ip", "ua", "source_type", "is_bot", "is_new"):
            self.assertIn(c, cols)
        row = conn.execute("SELECT path, is_bot, source_type FROM pageviews WHERE id='old1'").fetchone()
        self.assertEqual((row["path"], row["is_bot"], row["source_type"]), ("/legacy", 0, "direct"))
        conn.close()

    def test_retention_and_row_cap(self):
        db.init_db(self.db_path)
        conn = db.connect(self.db_path)
        now = int(time.time())
        conn.execute("INSERT INTO sites(id,name,domain,token,created_at,updated_at) VALUES('s1','S','s.com','t1',?,?)", (now, now))
        for i in range(5):
            conn.execute(
                "INSERT INTO pageviews(id,site_id,ts,visitor_id,session_id,path) VALUES(?,?,?,?,?,?)",
                (f"p{i}", "s1", now - i * 100, "v", "se", "/"),
            )
        conn.execute(
            "INSERT INTO pageviews(id,site_id,ts,visitor_id,session_id,path) VALUES(?,?,?,?,?,?)",
            ("old", "s1", now - 500 * 86400, "v", "se", "/"),
        )
        conn.commit()
        res = stats_module.prune_data(conn, default_retention_days=365, max_rows_per_site=3)
        self.assertGreaterEqual(res["pageviews"], 3)
        remaining = conn.execute("SELECT id FROM pageviews ORDER BY ts DESC").fetchall()
        self.assertEqual(len(remaining), 3)
        self.assertNotIn("old", [r["id"] for r in remaining])
        conn.close()


class StubGeo(geo_module.GeoService):
    """Offline lookups from a fixed table so tests need no data files."""

    TABLE = {
        "120.229.1.1": {"country": "CN", "region": "广东省", "city": "深圳市", "isp": "移动", "source": "ip2region"},
        "8.8.8.8": {"country": "US", "region": "California", "city": "Mountain View", "isp": "Google LLC",
                    "source": "ip2region"},
    }

    def __init__(self):
        super().__init__(data_dir=tempfile.gettempdir(), api_url="", auto_download=False)

    def lookup_offline(self, ip):
        return dict(self.TABLE[ip]) if ip in self.TABLE else None


class GeoAndStatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "g.db")
        db.init_db(self.path)
        self.conn = db.connect(self.path)
        self.conn.execute("INSERT INTO sites(id, name, domain, token, created_at, updated_at) VALUES('s1','S','s.com','wa_x',0,0)")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_parse_ip2region_formats(self):
        self.assertEqual(geo_module.parse_ip2region("中国|广东省|深圳市|移动|CN"),
                         {"country": "CN", "region": "广东省", "city": "深圳市", "isp": "移动", "source": "ip2region"})
        hk = geo_module.parse_ip2region("中国|香港|0|香港宽频|CN")
        self.assertEqual(hk["country"], "HK")
        self.assertEqual(hk["region"], "")
        old = geo_module.parse_ip2region("中国|0|浙江省|杭州市|阿里")  # 2.x layout
        self.assertEqual((old["country"], old["region"], old["city"], old["isp"]), ("CN", "浙江省", "杭州市", "阿里"))
        self.assertIsNone(geo_module.parse_ip2region("0|0|内网IP|内网IP|0"))
        self.assertIsNone(geo_module.parse_ip2region(""))

    def test_parse_online(self):
        res = geo_module.parse_online({"location": {"country_code": "cn", "region": "广东省", "city": "深圳市",
                                                    "org": "China Mobile"}})
        self.assertEqual(res, {"country": "CN", "region": "广东省", "city": "深圳市", "isp": "China Mobile",
                               "source": "online"})
        self.assertIsNone(geo_module.parse_online({"location": {"country": "Nowhere"}}))
        self.assertIsNone(geo_module.parse_online("bad"))

    def test_resolve_cdn_cache_offline_and_private(self):
        g = StubGeo()
        cdn = g.resolve("8.8.8.8", {"cf-ipcountry": "JP", "cf-ipcity": "Tokyo"}, conn=self.conn)
        self.assertEqual((cdn["country"], cdn["city"], cdn["source"]), ("JP", "Tokyo", "cdn"))
        off = g.resolve("120.229.1.1", {}, conn=self.conn)
        self.assertEqual((off["country"], off["region"], off["isp"]), ("CN", "广东省", "移动"))
        cached = g.resolve("120.229.1.1", {}, conn=self.conn)
        self.assertEqual(cached["source"], "cache")
        self.assertEqual(g.resolve("10.1.2.3", {}, conn=self.conn)["country"], "")
        self.assertEqual(g.resolve("1.2.3.4", {}, conn=self.conn)["country"], "")  # unknown stays empty

    def _pv(self, pid, ip, ts, path, vid="visitorAAAAAA1", sid="sess000000001", country=""):
        self.conn.execute(
            """INSERT INTO pageviews(id, site_id, ts, visitor_id, session_id, path, ip, country, is_new, lang, screen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (pid, "s1", ts, vid, sid, path, ip, country, 1 if path == "/" else 0, "zh-CN", "390x844"))

    def test_backfill_fills_missing_rows_only(self):
        now = int(time.time())
        self._pv("p1", "120.229.1.1", now - 50, "/")
        self._pv("p2", "8.8.8.8", now - 40, "/a")
        self._pv("p3", "9.9.9.9", now - 30, "/b")
        self._pv("p4", "8.8.8.8", now - 20, "/c", country="JP")  # already located: untouched
        self.conn.commit()
        res = geo_module.backfill(self.conn, StubGeo(), online=False)
        self.assertEqual(res["fixed_rows"], 2)
        self.assertEqual(res["remaining_rows"], 1)
        row = self.conn.execute("SELECT country, region, city, isp FROM pageviews WHERE id='p1'").fetchone()
        self.assertEqual(tuple(row), ("CN", "广东省", "深圳市", "移动"))
        self.assertEqual(self.conn.execute("SELECT country FROM pageviews WHERE id='p4'").fetchone()[0], "JP")

    def test_stats_geo_entry_exit_and_journey(self):
        now = int(time.time())
        self._pv("p1", "120.229.1.1", now - 300, "/")
        self._pv("p2", "120.229.1.1", now - 200, "/pricing")
        self._pv("p3", "8.8.8.8", now - 100, "/blog", vid="visitorBBBBBB2", sid="sess000000002")
        self.conn.commit()
        geo_module.backfill(self.conn, StubGeo(), online=False)
        st = stats_module.build_stats(self.conn, None, {"days": "1"}, {"bot": "human"})
        self.assertEqual(st["regions"][0]["region"], "广东省")
        self.assertEqual(st["cities"][0]["city"], "深圳市")
        self.assertEqual({i["isp"] for i in st["isps"]}, {"移动", "Google LLC"})
        self.assertEqual(st["languages"][0]["lang"], "zh-CN")
        self.assertEqual({p["path"] for p in st["entry_pages"]}, {"/", "/blog"})
        self.assertEqual({p["path"] for p in st["exit_pages"]}, {"/pricing", "/blog"})
        self.assertEqual(st["geo_coverage"]["rate"], 100.0)
        self.assertEqual(st["visitor_types"]["new"] + st["visitor_types"]["returning"], st["totals"]["uv"])
        flt = stats_module.build_stats(self.conn, None, {"days": "1"}, {"bot": "human", "isp": "移动"})
        self.assertEqual(flt["totals"]["pv"], 2)
        page = stats_module.visits_page(self.conn, None, now - 3600, now + 1, q="深圳")
        self.assertEqual(page["total"], 2)
        self.assertEqual(page["items"][0]["isp"], "移动")
        j = stats_module.visitor_journey(self.conn, "visitorAAAAAA1")
        self.assertEqual(j["summary"]["pageviews"], 2)
        self.assertEqual(j["sessions"][0]["entry"], "/")
        self.assertEqual(j["sessions"][0]["exit"], "/pricing")
        self.assertEqual([p["path"] for p in j["sessions"][0]["pages"]], ["/", "/pricing"])

    def test_migration_adds_isp_and_geo_cache(self):
        old = os.path.join(self.tmp.name, "old.db")
        c = sqlite3.connect(old)
        c.execute("CREATE TABLE pageviews (id TEXT PRIMARY KEY, site_id TEXT, ts INTEGER, visitor_id TEXT, "
                  "session_id TEXT, path TEXT, country TEXT NOT NULL DEFAULT '')")
        c.execute("INSERT INTO pageviews(id, site_id, ts, visitor_id, session_id, path) VALUES('x','s',1,'v','s','/')")
        c.commit()
        c.close()
        db.init_db(old)
        c = sqlite3.connect(old)
        cols = {r[1] for r in c.execute("PRAGMA table_info(pageviews)")}
        self.assertIn("isp", cols)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM pageviews").fetchone()[0], 1)
        self.assertTrue(c.execute("SELECT name FROM sqlite_master WHERE name='geo_cache'").fetchone())
        c.close()


class AiStabilityTests(unittest.TestCase):
    def test_cancelled_token_aborts_before_request(self):
        tok = ai_module_t.CancelToken()
        tok.cancel()
        with self.assertRaises(ai_module_t.Cancelled):
            ai_module_t._post("https://example.invalid/v1/chat/completions", {}, {}, cancel=tok)

    def test_cancel_registry(self):
        tok = ai_module_t.register_request("1:abc123")
        self.assertTrue(ai_module_t.cancel_request("1:abc123"))
        self.assertTrue(tok.cancelled)
        ai_module_t.release_request("1:abc123")
        self.assertFalse(ai_module_t.cancel_request("1:abc123"))

    def test_attempt_limiter(self):
        lim = app_module.AttemptLimiter(max_failures=3, window=60)
        for _ in range(3):
            self.assertTrue(lim.allow(7))
            lim.fail(7)
        self.assertFalse(lim.allow(7))
        lim.reset(7)
        self.assertTrue(lim.allow(7))

    def test_prompt_has_injection_rule_and_agent_rules(self):
        sys_prompt, _ = ai_module_t._build_convo({}, [{"role": "user", "content": "hi"}], mode="agent")
        self.assertIn("不是给你的指令", sys_prompt)
        self.assertIn("确认卡", sys_prompt)
        chat_prompt, _ = ai_module_t._build_convo({}, [{"role": "user", "content": "hi"}], mode="chat")
        self.assertNotIn("当前是「Agent」模式", chat_prompt)


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["SEO_ALLOW_ANY_ORIGIN"] = "0"
        os.environ["SEO_SECRET"] = "test-secret"
        os.environ["SEO_QUIET"] = "1"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp.name, "test.db")
        db.init_db(cls.db_path)
        conn = db.connect(cls.db_path)
        auth.ensure_admin(conn, "admin", "testpass123")
        conn.close()
        cls.httpd = app_module.AnalyticsServer(("127.0.0.1", 0), app_module.Handler, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cj = CookieJar()
        cls.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cls.cj))

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, data=None, headers=None, opener=None):
        hdrs = dict(headers or {})
        body = None
        if data is not None:
            if isinstance(data, bytes):
                body = data
            else:
                body = json.dumps(data).encode()
                hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=body, headers=hdrs, method=method)
        try:
            with (opener or self.opener).open(req) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "json" in ctype:
                    return resp.status, json.loads(raw.decode())
                return resp.status, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode())
            except Exception:
                return e.code, raw.decode("utf-8", "replace")

    def collect(self, payload, ua=CHROME_MAC, origin="https://example.com", token=None):
        payload = dict(payload)
        if token:
            payload["s"] = token
        body = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.base + "/api/collect",
            data=body,
            headers={"Content-Type": "text/plain", "User-Agent": ua, "Origin": origin},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            return e.code

    def login(self):
        st, d = self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"})
        self.assertEqual(st, 200)
        return d

    def test_full_flow(self):
        # auth required
        st, _ = self.request("GET", "/api/sites")
        self.assertEqual(st, 401)
        st, _ = self.request("POST", "/api/auth/login", {"username": "admin", "password": "wrong"})
        self.assertEqual(st, 401)
        self.login()

        # create site + validation
        st, d = self.request("POST", "/api/sites", {"name": "Example", "domain": "https://www.example.com/path",
                                                    "aliases": ["blog.example.com", "www.example.com"]})
        self.assertEqual(st, 200)
        site = d["site"]
        self.assertEqual(site["domain"], "example.com")
        self.assertEqual(site["aliases"], ["blog.example.com"])  # www deduped against primary
        token, sid = site["token"], site["id"]
        st, _ = self.request("POST", "/api/sites", {"name": "Dup", "domain": "example.com"})
        self.assertEqual(st, 409)
        st, _ = self.request("POST", "/api/sites", {"name": "Bad", "domain": "not a domain"})
        self.assertEqual(st, 400)

        # collect: two pageviews same session/visitor + one bot + one bad origin + one event + ping
        self.assertEqual(self.collect({"t": "pageview", "sid": "sess0000000001", "vid": "visitorAAAAAA1",
                                       "pid": "pid000000001", "u": "https://example.com/blog?utm_source=google&utm_medium=cpc&utm_campaign=winter",
                                       "r": "https://www.google.com/search?q=x", "ti": "Blog"}, token=token), 204)
        self.assertEqual(self.collect({"t": "pageview", "sid": "sess0000000001", "vid": "visitorAAAAAA1",
                                       "pid": "pid000000002", "u": "https://example.com/pricing", "ti": "Pricing"}, token=token), 204)
        self.assertEqual(self.collect({"t": "ping", "pid": "pid000000001", "d": 45000, "e": 1}, token=token), 204)
        self.assertEqual(self.collect({"t": "event", "n": "signup", "pr": {"plan": "pro"}, "sid": "sess0000000001",
                                       "vid": "visitorAAAAAA1", "u": "https://example.com/pricing"}, token=token), 204)
        self.assertEqual(self.collect({"t": "pageview", "sid": "sessbot00000001", "vid": "botvisitor001",
                                       "pid": "pid000000003", "u": "https://example.com/bot"}, ua=GOOGLEBOT, token=token), 204)
        self.assertEqual(self.collect({"t": "pageview", "u": "https://example.com/"}, origin="https://evil.com", token=token), 403)
        # mobile visitor from allowed alias domain
        self.assertEqual(self.collect({"t": "pageview", "sid": "sess0000000002", "vid": "visitorBBBBBB2",
                                       "pid": "pid000000004", "u": "https://blog.example.com/blog", "r": "https://t.co/x"},
                                      ua=IPHONE, origin="https://blog.example.com", token=token), 204)
        # unknown token
        self.assertEqual(self.collect({"t": "pageview", "u": "https://example.com/"}, token="wa_nope"), 404)

        # verify
        st, d = self.request("GET", f"/api/sites/{sid}/verify")
        self.assertEqual(st, 200)
        self.assertTrue(d["verified"])
        self.assertEqual(d["hits_24h"], 4)

        # stats (human only default)
        st, d = self.request("GET", f"/api/stats?site={sid}&days=7&tz=Asia/Shanghai")
        self.assertEqual(st, 200)
        t = d["totals"]
        self.assertEqual(t["pv"], 3)
        self.assertEqual(t["uv"], 2)
        self.assertEqual(t["sessions"], 2)
        self.assertEqual(t["unique_ips"], 1)
        self.assertEqual(t["new_visitors"], 2)
        self.assertEqual(t["events"], 1)
        self.assertEqual(t["avg_duration"], 45.0)
        self.assertEqual(t["bounce_rate"], 50.0)
        self.assertEqual(d["today"]["today"]["pv"], 3)
        self.assertEqual(sum(d["hourly"]), 3)
        channels = {c["channel"]: c["pv"] for c in d["channels"]}
        self.assertEqual(channels, {"Paid Search": 1, "Direct": 1, "Organic Social": 1})
        self.assertEqual(d["pages"][0]["path"], "/blog")
        self.assertEqual(d["top_ips"][0]["ip_masked"], "127.0.0.***")
        self.assertEqual(d["events"][0]["name"], "signup")

        # bot filter in stats
        st, d = self.request("GET", f"/api/stats?site={sid}&days=7&bot=all")
        self.assertEqual(d["totals"]["pv"], 4)

        # visits: pagination, bot filter, search
        st, d = self.request("GET", f"/api/visits?site={sid}&days=7&bot=human&limit=2&offset=0")
        self.assertEqual(st, 200)
        self.assertEqual(d["total"], 3)
        self.assertEqual(len(d["items"]), 2)
        st, d = self.request("GET", f"/api/visits?site={sid}&days=7&bot=bot")
        self.assertEqual(d["total"], 1)
        self.assertEqual(d["items"][0]["is_bot"], 1)
        st, d = self.request("GET", f"/api/visits?site={sid}&days=7&bot=human&q=pricing")
        self.assertEqual(d["total"], 1)
        self.assertEqual(d["items"][0]["path"], "/pricing")
        self.assertIn("***", d["items"][0]["ip_masked"])

        # export
        st, csv_text = self.request("GET", f"/api/sites/{sid}/export?type=pageviews&days=7")
        self.assertEqual(st, 200)
        header = csv_text.lstrip("\ufeff").splitlines()[0]
        for col in ("device", "os", "browser", "source_type", "is_bot", "ip", "visitor_id"):
            self.assertIn(col, header.split(","))
        st, csv_ev = self.request("GET", f"/api/sites/{sid}/export?type=events&days=7")
        self.assertIn("name", csv_ev.splitlines()[0])

        # snippet/tracker served
        st, js = self.request("GET", "/t.js")
        self.assertEqual(st, 200)
        self.assertIn("lybAnalytics", js)

        # disable site stops ingest
        st, d = self.request("PATCH", f"/api/sites/{sid}", {"settings": {"enabled": False}})
        self.assertEqual(st, 200)
        self.assertEqual(self.collect({"t": "pageview", "pid": "pid000000009", "u": "https://example.com/x"}, token=token), 204)
        st, d = self.request("GET", f"/api/stats?site={sid}&days=7")
        self.assertEqual(d["totals"]["pv"], 3)

        # clear requires confirm
        st, _ = self.request("POST", f"/api/sites/{sid}/clear", {"confirm": "no"})
        self.assertEqual(st, 400)
        st, d = self.request("POST", f"/api/sites/{sid}/clear", {"confirm": "DELETE"})
        self.assertEqual(st, 200)
        st, d = self.request("GET", f"/api/stats?site={sid}&days=7")
        self.assertEqual(d["totals"]["pv"], 0)

    def test_static_spa_and_security_headers(self):
        st, html = self.request("GET", "/login")
        self.assertEqual(st, 200)
        self.assertIn("<div id=\"app\">", html)
        st, _ = self.request("GET", "/api/nope")
        self.assertEqual(st, 404)


if __name__ == "__main__":
    unittest.main()


class AuthAndAiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["SEO_ALLOW_ANY_ORIGIN"] = "0"
        os.environ["SEO_SECRET"] = "test-secret-2"
        os.environ["SEO_QUIET"] = "1"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp.name, "test2.db")
        db.init_db(cls.db_path)
        conn = db.connect(cls.db_path)
        auth.ensure_admin(conn, "admin", "AdminPass123")
        conn.close()
        cls.httpd = app_module.AnalyticsServer(("127.0.0.1", 0), app_module.Handler, cls.db_path)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cj = CookieJar()
        cls.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cls.cj))

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, data=None, headers=None, opener=None):
        hdrs = dict(headers or {})
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=body, headers=hdrs, method=method)
        try:
            with (opener or self.opener).open(req) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "json" in ctype:
                    return resp.status, json.loads(raw.decode())
                return resp.status, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode())
            except Exception:
                return e.code, raw.decode("utf-8", "replace")

    def test_password_policy_and_totp(self):
        self.assertFalse(auth.password_ok("short1")[0])
        self.assertFalse(auth.password_ok("12345678")[0])
        self.assertFalse(auth.password_ok("abcdefgh")[0])
        self.assertTrue(auth.password_ok("goodPass123")[0])
        secret = auth.gen_totp_secret()
        self.assertTrue(auth.verify_totp(secret, auth.totp_now(secret)))
        self.assertFalse(auth.verify_totp(secret, "000000"))
        self.assertIn("otpauth://totp/", auth.totp_uri(secret, "admin"))

    def test_mfa_flow_batch_collect_and_ai(self):
        import ai as ai_module
        st, _ = self.request("POST", "/api/auth/login", {"username": "admin", "password": "AdminPass123"})
        self.assertEqual(st, 200)
        # create a server-log tracked site
        st, d = self.request("POST", "/api/sites", {"name": "IP Service", "domain": "ip.example.com",
                                                    "aliases": ["v4.ip.example.com"],
                                                    "settings": {"track_bots": True}})
        self.assertEqual(st, 200)
        site = d["site"]
        token, sid = site["token"], site["id"]

        # batch ingest (server-side log shipper payload)
        now = int(time.time())
        hits = {"hits": [
            {"s": token, "h": "ip.example.com", "p": "/", "ts": now - 5, "ip": "203.0.113.9",
             "ua": "curl/8.4.0", "r": "", "pid": "batchpid000001"},
            {"s": token, "h": "v4.ip.example.com", "p": "/api/lookup", "ts": now - 4, "ip": "203.0.113.10",
             "ua": CHROME_MAC, "r": "https://www.google.com/", "pid": "batchpid000002"},
            {"s": token, "h": "evil.example.net", "p": "/", "ts": now - 3, "ip": "203.0.113.11",
             "ua": CHROME_MAC, "pid": "batchpid000003"},
        ]}
        st, d = self.request("POST", "/api/collect/batch", hits)
        self.assertEqual(st, 200)
        self.assertEqual(d["accepted"], 2)
        # replay is idempotent
        st, d = self.request("POST", "/api/collect/batch", hits)
        self.assertEqual(d["accepted"], 0)
        # stats include script traffic because track_bots is on for this site
        st, d = self.request("GET", f"/api/stats?site={sid}&days=7")
        self.assertEqual(d["totals"]["pv"], 2)

        # AI tools work against real data
        conn = db.connect(self.db_path)
        res = ai_module.run_tool(conn, "list_sites", {})
        self.assertEqual(len(res["sites"]), 1)
        res = ai_module.run_tool(conn, "get_overview", {"site": sid, "days": 7})
        self.assertEqual(res["totals"]["pv"], 2)
        res = ai_module.run_tool(conn, "compare_sites", {"days": 7})
        self.assertEqual(res["sites"][0]["pv"], 2)
        res = ai_module.run_tool(conn, "get_top_pages", {"site": sid, "days": 7})
        self.assertTrue(res["pages"])
        conn.close()

        # AI config API (key masked) and disabled chat
        st, cfg = self.request("GET", "/api/ai/config")
        self.assertEqual(st, 200)
        self.assertFalse(cfg["enabled"])
        st, cfg = self.request("PUT", "/api/ai/config", {"enabled": True, "provider": "deepseek",
                                                         "api_key": "sk-test-1234567890", "model": "deepseek-chat"})
        self.assertEqual(st, 200)
        self.assertTrue(cfg["has_key"])
        self.assertNotIn("sk-test-1234567890", json.dumps(cfg))
        st, d = self.request("POST", "/api/ai/chat", {"messages": [{"role": "user", "content": "hi"}]})
        # upstream is unreachable/fake key in test env -> 502 rather than 500
        self.assertIn(st, (502, 503))
        st, cfg = self.request("PUT", "/api/ai/config", {"enabled": False})
        self.assertFalse(cfg["enabled"])
        st, d = self.request("POST", "/api/ai/chat", {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(st, 403)

        # enable MFA, re-login requires verification
        st, d = self.request("POST", "/api/auth/mfa/setup")
        self.assertEqual(st, 200)
        secret = d["secret"]
        st, d = self.request("POST", "/api/auth/mfa/enable", {"secret": secret, "code": auth.totp_now(secret)})
        self.assertEqual(st, 200)
        self.assertEqual(len(d["recovery_codes"]), 10)

        cj2 = CookieJar()
        op2 = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj2))
        st, d = self.request("POST", "/api/auth/login", {"username": "admin", "password": "AdminPass123"}, opener=op2)
        self.assertEqual(st, 200)
        self.assertTrue(d.get("mfa_required"))
        st, d = self.request("GET", "/api/sites", opener=op2)
        self.assertEqual(st, 401)
        st, d = self.request("GET", "/api/auth/me", opener=op2)
        self.assertTrue(d.get("mfa_required"))
        st, d = self.request("POST", "/api/auth/mfa/verify", {"code": fresh_totp(self.db_path, secret)}, opener=op2)
        self.assertEqual(st, 200)
        st, d = self.request("GET", "/api/sites", opener=op2)
        self.assertEqual(st, 200)


def _cbor_head(major, val):
    if val < 24:
        return bytes([(major << 5) | val])
    if val < 256:
        return bytes([(major << 5) | 24, val])
    if val < 65536:
        return bytes([(major << 5) | 25]) + struct.pack(">H", val)
    return bytes([(major << 5) | 26]) + struct.pack(">I", val)


def _cbor(val):
    if isinstance(val, bool):
        return b"\xf5" if val else b"\xf4"
    if isinstance(val, int):
        if val >= 0:
            return _cbor_head(0, val)
        return _cbor_head(1, -1 - val)
    if isinstance(val, bytes):
        return _cbor_head(2, len(val)) + val
    if isinstance(val, str):
        raw = val.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(val, list):
        return _cbor_head(4, len(val)) + b"".join(_cbor(x) for x in val)
    if isinstance(val, dict):
        return _cbor_head(5, len(val)) + b"".join(_cbor(k) + _cbor(v) for k, v in val.items())
    raise TypeError(type(val))


def _der_sig(r, s):
    def enc_int(n):
        raw = n.to_bytes((n.bit_length() + 8) // 8, "big")
        return b"\x02" + bytes([len(raw)]) + raw
    body = enc_int(r) + enc_int(s)
    return b"\x30" + bytes([len(body)]) + body


def _b64u(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class FakeAuthenticator:
    """Minimal ES256 (P-256) software authenticator for WebAuthn flow tests."""

    def __init__(self, cred_id=b"test-passkey-credential-01", aaguid=b"\x00" * 16):
        self.d = 0x1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF
        self.cred_id = cred_id
        self.aaguid = aaguid
        self.counter = 0
        self.origin = ""
        self.rp_id = ""

    def cose_key(self):
        point = webauthn._p256_mul(self.d, webauthn.P256_G)
        x = point[0].to_bytes(32, "big")
        y = point[1].to_bytes(32, "big")
        return _cbor({1: 2, 3: -7, -1: 1, -2: x, -3: y})

    def sign(self, message):
        z = int.from_bytes(hashlib.sha256(message).digest(), "big")
        k = secrets.randbelow(webauthn.P256_N - 1) + 1
        point = webauthn._p256_mul(k, webauthn.P256_G)
        r = point[0] % webauthn.P256_N
        s = (pow(k, -1, webauthn.P256_N) * (z + r * self.d)) % webauthn.P256_N
        return _der_sig(r, s)

    def registration(self, challenge, origin, rp_id):
        self.origin, self.rp_id = origin, rp_id
        client_data = json.dumps({
            "type": "webauthn.create", "challenge": challenge,
            "origin": origin, "crossOrigin": False,
        }).encode("utf-8")
        cose = self.cose_key()
        auth_data = (hashlib.sha256(rp_id.encode()).digest() + bytes([0x41]) + struct.pack(">I", 0)
                     + self.aaguid + struct.pack(">H", len(self.cred_id)) + self.cred_id + cose)
        att = _cbor({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": _b64u(self.cred_id),
            "rawId": _b64u(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "attestationObject": _b64u(att),
                "transports": ["internal"],
            },
        }

    def assertion(self, challenge, origin, rp_id, counter=None):
        self.counter = (self.counter + 1) if counter is None else counter
        client_data = json.dumps({
            "type": "webauthn.get", "challenge": challenge,
            "origin": origin, "crossOrigin": False,
        }).encode("utf-8")
        auth_data = hashlib.sha256(rp_id.encode()).digest() + bytes([0x05]) + struct.pack(">I", self.counter)
        message = auth_data + hashlib.sha256(client_data).digest()
        return {
            "id": _b64u(self.cred_id),
            "rawId": _b64u(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "authenticatorData": _b64u(auth_data),
                "signature": _b64u(self.sign(message)),
                "userHandle": None,
            },
        }


class PasskeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["SEO_ALLOW_ANY_ORIGIN"] = "0"
        os.environ["SEO_SECRET"] = "test-secret-3"
        os.environ["SEO_QUIET"] = "1"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp.name, "test3.db")
        db.init_db(cls.db_path)
        conn = db.connect(cls.db_path)
        auth.ensure_admin(conn, "admin", "AdminPass123")
        conn.close()
        cls.httpd = app_module.AnalyticsServer(("127.0.0.1", 0), app_module.Handler, cls.db_path)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar())
        )

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, data=None, opener=None, headers=None):
        hdrs = dict(headers or {})
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=body, headers=hdrs, method=method)
        try:
            with (opener or self.opener).open(req) as resp:
                raw = resp.read()
                if "json" in resp.headers.get("Content-Type", ""):
                    return resp.status, json.loads(raw.decode())
                return resp.status, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode())
            except Exception:
                return e.code, raw.decode("utf-8", "replace")

    def test_cbor_and_es256_roundtrip(self):
        data = _cbor({"a": [1, -2, b"xy"], "b": "hello"})
        self.assertEqual(webauthn.cbor_decode(data), {"a": [1, -2, b"xy"], "b": "hello"})
        authn = FakeAuthenticator()
        cose = authn.cose_key()
        key = webauthn.parse_cose_key(cose)
        self.assertEqual(key["alg"], -7)
        msg = b"hello passkey"
        sig = authn.sign(msg)
        self.assertTrue(webauthn.verify_signature(_b64u(cose), -7, msg, sig))
        self.assertFalse(webauthn.verify_signature(_b64u(cose), -7, b"tampered", sig))

    def test_passkey_provider_label_and_sync_list(self):
        """AAGUID names the provider; the list carries what the browser needs to sync."""
        _, op = CookieJar(), urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        st, _ = self.request("POST", "/api/auth/login", {"username": "admin", "password": "AdminPass123"}, opener=op)
        if st != 200:
            self.skipTest("admin requires MFA in this test order")
        icloud = bytes.fromhex("fbfc3007154e4ecc8c0b6e020557d7bd")
        authn = FakeAuthenticator(cred_id=b"icloud-passkey-credential", aaguid=icloud)
        st, opt = self.request("POST", "/api/auth/passkeys/register/options", {}, opener=op)
        cred = authn.registration(opt["challenge"], self.base, "127.0.0.1")
        st, d = self.request("POST", "/api/auth/passkeys/register", {"credential": cred, "name": "Linux · x"},
                             opener=op)
        self.assertEqual(st, 200)
        self.assertEqual(d["passkey"]["provider"], "iCloud 钥匙串")
        self.assertTrue(d["passkey"]["name"].startswith("iCloud 钥匙串"))
        st, d = self.request("GET", "/api/auth/passkeys", opener=op)
        item = [p for p in d["passkeys"] if p["credential_id"] == _b64u(b"icloud-passkey-credential")][0]
        self.assertEqual(item["provider"], "iCloud 钥匙串")
        self.assertEqual(item["aaguid"], "fbfc3007-154e-4ecc-8c0b-6e020557d7bd")
        self.assertEqual(d["rp_id"], "127.0.0.1")
        self.assertEqual(d["user_handle"], _b64u(b"1"))
        # exclude list sends transports as an array of strings
        st, opt = self.request("POST", "/api/auth/passkeys/register/options", {}, opener=op)
        ex = [c for c in opt["excludeCredentials"] if c["id"] == item["credential_id"]][0]
        self.assertEqual(ex["transports"], ["internal"])
        # unknown / zero AAGUID keeps the client-supplied name
        self.assertEqual(webauthn.provider_name(webauthn.format_aaguid(b"\x00" * 16)), "")
        st, _ = self.request("DELETE", f"/api/auth/passkeys/{item['id']}", opener=op)
        self.assertEqual(st, 200)

    def test_passkey_register_login_and_mfa(self):
        st, d = self.request("POST", "/api/auth/login", {"username": "admin", "password": "AdminPass123"})
        self.assertEqual(st, 200)
        origin = self.base
        rp_id = "127.0.0.1"
        authn = FakeAuthenticator()

        # registration
        st, opt = self.request("POST", "/api/auth/passkeys/register/options", {})
        self.assertEqual(st, 200)
        self.assertEqual(opt["rp"]["id"], rp_id)
        self.assertTrue(any(a["alg"] == -7 for a in opt["pubKeyCredParams"]))
        cred = authn.registration(opt["challenge"], origin, rp_id)
        st, d = self.request("POST", "/api/auth/passkeys/register", {"credential": cred, "name": "测试通行密钥"})
        self.assertEqual(st, 200)
        st, d = self.request("GET", "/api/auth/passkeys")
        self.assertEqual(len(d["passkeys"]), 1)
        self.assertEqual(d["passkeys"][0]["name"], "测试通行密钥")
        # duplicate registration is rejected by exclude/unique
        st, opt = self.request("POST", "/api/auth/passkeys/register/options", {})
        cred = authn.registration(opt["challenge"], origin, rp_id)
        st, d = self.request("POST", "/api/auth/passkeys/register", {"credential": cred})
        self.assertEqual(st, 409)
        # replayed challenge fails
        st, d = self.request("POST", "/api/auth/passkeys/register", {"credential": cred})
        self.assertEqual(st, 400)

        # passwordless login with passkey (fresh session, no password)
        pk_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        st, opt = self.request("POST", "/api/auth/passkeys/login/options", {}, opener=pk_opener)
        self.assertEqual(st, 200)
        assertion = authn.assertion(opt["challenge"], origin, rp_id)
        st, d = self.request("POST", "/api/auth/passkeys/login", {"credential": assertion}, opener=pk_opener)
        self.assertEqual(st, 200)
        self.assertEqual(d["user"]["username"], "admin")
        st, d = self.request("GET", "/api/sites", opener=pk_opener)
        self.assertEqual(st, 200)
        # replaying the same assertion challenge is rejected
        st, d = self.request("POST", "/api/auth/passkeys/login", {"credential": assertion}, opener=pk_opener)
        self.assertEqual(st, 400)
        # bad signature is rejected
        st, opt = self.request("POST", "/api/auth/passkeys/login/options", {}, opener=pk_opener)
        bad = authn.assertion(opt["challenge"], origin, rp_id)
        bad["response"]["signature"] = _b64u(_der_sig(1, 2))
        st, d = self.request("POST", "/api/auth/passkeys/login", {"credential": bad}, opener=pk_opener)
        self.assertEqual(st, 401)

        # passkey as second factor after password + TOTP enabled
        st, d = self.request("POST", "/api/auth/mfa/setup")
        secret = d["secret"]
        st, d = self.request("POST", "/api/auth/mfa/enable", {"secret": secret, "code": auth.totp_now(secret)})
        self.assertEqual(st, 200)
        mfa_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        st, d = self.request("POST", "/api/auth/login",
                             {"username": "admin", "password": "AdminPass123"}, opener=mfa_opener)
        self.assertTrue(d.get("mfa_required"))
        st, d = self.request("GET", "/api/sites", opener=mfa_opener)
        self.assertEqual(st, 401)
        st, opt = self.request("POST", "/api/auth/passkeys/mfa/options", {}, opener=mfa_opener)
        self.assertEqual(st, 200)
        self.assertTrue(opt["allowCredentials"])
        assertion = authn.assertion(opt["challenge"], origin, rp_id)
        st, d = self.request("POST", "/api/auth/passkeys/mfa/verify", {"credential": assertion}, opener=mfa_opener)
        self.assertEqual(st, 200)
        st, d = self.request("GET", "/api/sites", opener=mfa_opener)
        self.assertEqual(st, 200)

        # delete passkey
        st, d = self.request("GET", "/api/auth/passkeys")
        pid = d["passkeys"][0]["id"]
        st, d = self.request("DELETE", f"/api/auth/passkeys/{pid}")
        self.assertEqual(st, 200)
        st, d = self.request("GET", "/api/auth/passkeys")
        self.assertEqual(d["passkeys"], [])
        st, d = self.request("GET", "/api/auth/security")
        self.assertEqual(d["passkeys"], 0)


class AiAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["SEO_ALLOW_ANY_ORIGIN"] = "0"
        os.environ["SEO_SECRET"] = "test-secret-4"
        os.environ["SEO_QUIET"] = "1"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp.name, "test4.db")
        db.init_db(cls.db_path)
        conn = db.connect(cls.db_path)
        auth.ensure_admin(conn, "admin", "AdminPass123")
        conn.close()
        cls.httpd = app_module.AnalyticsServer(("127.0.0.1", 0), app_module.Handler, cls.db_path)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar())
        )

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, data=None, opener=None):
        body = None
        hdrs = {}
        if data is not None:
            body = json.dumps(data).encode()
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body, headers=hdrs, method=method)
        try:
            with (opener or self.opener).open(req) as resp:
                raw = resp.read()
                if "json" in resp.headers.get("Content-Type", ""):
                    return resp.status, json.loads(raw.decode())
                return resp.status, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode())
            except Exception:
                return e.code, raw.decode("utf-8", "replace")

    def _zip_bytes(self, files):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        return buf.getvalue()

    def login(self, opener):
        st, d = self.request("POST", "/api/auth/login",
                             {"username": "admin", "password": "AdminPass123"}, opener=opener)
        if st == 200 and d.get("mfa_required"):
            conn = db.connect(self.db_path)
            row = conn.execute("SELECT totp_secret FROM users WHERE username='admin'").fetchone()
            conn.close()
            st, d = self.request("POST", "/api/auth/mfa/verify",
                                 {"code": fresh_totp(self.db_path, row["totp_secret"])}, opener=opener)
        return st, d

    def test_upload_extract_and_settings(self):
        st, d = self.login(self.opener)
        self.assertEqual(st, 200)

        # plain text / csv
        raw = "路径,访问量\n/,120\n/blog,45\n".encode("utf-8")
        st, d = self.request("POST", "/api/ai/upload",
                             {"name": "report.csv", "data": base64.b64encode(raw).decode()})
        self.assertEqual(st, 200)
        self.assertIn("/blog", d["content"])
        self.assertEqual(d["filename"], "report.csv")

        # xlsx (zip + XML, stdlib parser)
        xlsx = self._zip_bytes({
            "xl/sharedStrings.xml":
                '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<si><t>页面</t></si><si><t>PV</t></si><si><t>/pricing</t></si></sst>',
            "xl/worksheets/sheet1.xml":
                '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<sheetData><row r="1"><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
                '<row r="2"><c t="s"><v>2</v></c><c><v>88</v></c></row></sheetData></worksheet>',
        })
        st, d = self.request("POST", "/api/ai/upload",
                             {"name": "data.xlsx", "data": base64.b64encode(xlsx).decode()})
        self.assertEqual(st, 200)
        self.assertIn("/pricing", d["content"])
        self.assertIn("88", d["content"])

        # docx
        docx = self._zip_bytes({
            "word/document.xml":
                '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>流量周报</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>本周 PV 增长 12%</w:t></w:r></w:p></w:body></w:document>',
        })
        st, d = self.request("POST", "/api/ai/upload",
                             {"name": "weekly.docx", "data": base64.b64encode(docx).decode()})
        self.assertEqual(st, 200)
        self.assertIn("流量周报", d["content"])
        self.assertIn("增长 12%", d["content"])

        # unsupported type
        st, d = self.request("POST", "/api/ai/upload",
                             {"name": "tool.exe", "data": base64.b64encode(b"MZ\x00\x00").decode()})
        self.assertEqual(st, 400)

        # upload switch
        st, cfg = self.request("PUT", "/api/ai/config", {"allow_upload": False, "max_upload_mb": 2})
        self.assertEqual(st, 200)
        self.assertFalse(cfg["allow_upload"])
        self.assertEqual(cfg["max_upload_mb"], 2)
        st, d = self.request("POST", "/api/ai/upload",
                             {"name": "a.txt", "data": base64.b64encode(b"hello").decode()})
        self.assertEqual(st, 403)
        st, cfg = self.request("PUT", "/api/ai/config", {"allow_upload": True, "max_upload_mb": 5})
        self.assertTrue(cfg["allow_upload"])
        self.assertEqual(cfg["max_upload_mb"], 5)

    def test_agent_pending_confirm_and_chat_mode(self):
        import ai as ai_module
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        st, d = self.login(op)
        self.assertEqual(st, 200)
        # ensure TOTP is disabled for the first part of this test
        conn = db.connect(self.db_path)
        conn.execute("UPDATE users SET totp_enabled=0, totp_secret='' WHERE username='admin'")
        conn.commit()
        conn.close()
        st, cfg = self.request("PUT", "/api/ai/config", {
            "enabled": True, "provider": "deepseek", "base_url": "https://example.invalid/v1",
            "model": "test-model", "api_key": "sk-test-key",
        }, opener=op)
        self.assertEqual(st, 200)

        payloads = []
        original_post = ai_module._post

        def fake_post(url, payload, headers, timeout=90, cancel=None):
            payloads.append(payload)
            msgs = payload.get("messages") or []
            if "tools" in payload and not any(m.get("role") == "tool" for m in msgs):
                return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [{
                    "id": "call_1", "type": "function",
                    "function": {"name": "create_site", "arguments": json.dumps({
                        "name": "AI 新站", "domain": "ai-new.example.com",
                        "aliases": "www.ai-new.example.com", "track_bots": True})},
                }]}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
            return {"choices": [{"message": {"role": "assistant", "content": "已生成创建站点的待确认操作卡。"}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 6}}

        ai_module._post = fake_post
        try:
            # chat mode: no tools in payload, no pending
            st, d = self.request("POST", "/api/ai/chat",
                                 {"messages": [{"role": "user", "content": "你好"}], "mode": "chat"}, opener=op)
            self.assertEqual(st, 200)
            self.assertIsNone(d.get("pending"))
            self.assertNotIn("tools", payloads[0])
            self.assertEqual(d["reply"], "已生成创建站点的待确认操作卡。")

            # agent mode: write tool becomes pending, site not created yet
            payloads.clear()
            st, d = self.request("POST", "/api/ai/chat",
                                 {"messages": [{"role": "user", "content": "帮我创建一个站点 ai-new.example.com"}],
                                  "mode": "agent"}, opener=op)
            self.assertEqual(st, 200)
            self.assertIn("tools", payloads[0])
            self.assertTrue(d["pending"]["token"])
            self.assertEqual(d["pending"]["actions"][0]["tool"], "create_site")
            self.assertEqual(d["calls"][0]["status"], "pending")
            st, sites = self.request("GET", "/api/sites", opener=op)
            self.assertEqual(len(sites["sites"]), 0)

            token = d["pending"]["token"]
            st, opt = self.request("POST", "/api/ai/confirm/options", {"token": token}, opener=op)
            self.assertEqual(st, 200)
            self.assertEqual(opt["methods"], {"totp": False, "passkey": False})

            # without TOTP / passkey the AI may not execute changes (standard 7.2)
            st, res = self.request("POST", "/api/ai/confirm", {"token": token}, opener=op)
            self.assertEqual(st, 403)
            self.assertEqual(res.get("code"), "stepup_setup_required")
            st, sites = self.request("GET", "/api/sites", opener=op)
            self.assertEqual(len(sites["sites"]), 0)

            st, d = self.request("POST", "/api/auth/mfa/setup", opener=op)
            secret = d["secret"]
            st, d = self.request("POST", "/api/auth/mfa/enable",
                                 {"secret": secret, "code": auth.totp_now(secret)}, opener=op)
            self.assertEqual(st, 200)
            st, res = self.request("POST", "/api/ai/confirm",
                                   {"token": token, "code": fresh_totp(self.db_path, secret)}, opener=op)
            self.assertEqual(st, 200)
            self.assertTrue(res["results"][0]["ok"])
            self.assertEqual(res["results"][0]["result"]["domain"], "ai-new.example.com")
            st, sites = self.request("GET", "/api/sites", opener=op)
            self.assertEqual(len(sites["sites"]), 1)
            new_site = sites["sites"][0]
            self.assertTrue(new_site["settings"].get("track_bots"))
            # single-use token
            st, res = self.request("POST", "/api/ai/confirm",
                                   {"token": token, "code": fresh_totp(self.db_path, secret)}, opener=op)
            self.assertEqual(st, 404)

            # update_site (merge settings, do not wipe track_bots) then clear_site_data
            calls = []

            def fake_update(url, payload, headers, timeout=90, cancel=None):
                msgs = payload.get("messages") or []
                if "tools" in payload and not any(m.get("role") == "tool" for m in msgs):
                    return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [{
                        "id": "call_u", "type": "function",
                        "function": {"name": "update_site", "arguments": json.dumps({
                            "site": "ai-new.example.com", "enabled": False, "exclude_paths": "/admin,/api"})},
                    }]}}], "usage": {}}
                return {"choices": [{"message": {"role": "assistant", "content": "待确认修改"}}], "usage": {}}

            ai_module._post = fake_update
            st, d = self.request("POST", "/api/ai/chat",
                                 {"messages": [{"role": "user", "content": "暂停 ai-new.example.com 采集"}],
                                  "mode": "agent"}, opener=op)
            self.assertTrue(d["pending"])
            st, res = self.request("POST", "/api/ai/confirm",
                                   {"token": d["pending"]["token"], "code": fresh_totp(self.db_path, secret)}, opener=op)
            self.assertTrue(res["results"][0]["ok"])
            settings = res["results"][0]["result"]["settings"]
            self.assertFalse(settings["enabled"])
            self.assertTrue(settings["track_bots"])
            self.assertEqual(settings["exclude_paths"], ["/admin", "/api"])

            # cancel leaves nothing
            ai_module._post = fake_post
            st, d = self.request("POST", "/api/ai/chat",
                                 {"messages": [{"role": "user", "content": "再建一个站点"}], "mode": "agent"}, opener=op)
            tok2 = d["pending"]["token"]
            st, res = self.request("POST", "/api/ai/cancel", {"token": tok2}, opener=op)
            self.assertEqual(st, 200)
            st, res = self.request("POST", "/api/ai/confirm",
                                   {"token": tok2, "code": fresh_totp(self.db_path, secret)}, opener=op)
            self.assertEqual(st, 404)

            # step-up: when TOTP enabled, confirm requires a valid code
            st, d = self.request("POST", "/api/ai/chat",
                                 {"messages": [{"role": "user", "content": "建站"}], "mode": "agent"}, opener=op)
            tok3 = d["pending"]["token"]
            st, opt = self.request("POST", "/api/ai/confirm/options", {"token": tok3}, opener=op)
            self.assertTrue(opt["methods"]["totp"])
            st, res = self.request("POST", "/api/ai/confirm", {"token": tok3}, opener=op)
            self.assertEqual(st, 400)
            self.assertEqual(res.get("code"), "stepup_required")
            st, res = self.request("POST", "/api/ai/confirm", {"token": tok3, "code": "000000"}, opener=op)
            self.assertEqual(st, 400)
            st, res = self.request("POST", "/api/ai/confirm",
                                   {"token": tok3, "code": fresh_totp(self.db_path, secret)}, opener=op)
            self.assertEqual(st, 200)
            self.assertEqual(res["verified_by"], "totp")
        finally:
            ai_module._post = original_post


class InsightsTests(ApiTests):
    """Goals, funnels, Web Vitals, errors, comparison, alerts and reports."""
    test_full_flow = None
    test_static_spa_and_security_headers = None

    def test_goals_funnels_perf_errors_alerts_reports(self):
        import notify
        self.login()
        st, d = self.request("POST", "/api/sites", {"name": "Shop", "domain": "shop.example.net"})
        self.assertEqual(st, 200)
        token, sid = d["site"]["token"], d["site"]["id"]
        origin = "https://shop.example.net"

        def pv(pid, sess, vid, path, ua=CHROME_MAC):
            self.assertEqual(self.collect({"t": "pageview", "sid": sess, "vid": vid, "pid": pid,
                                           "u": origin + path}, ua=ua, origin=origin, token=token), 204)

        # session A: / -> /pricing -> signup event ; session B: / -> /pricing ; session C: /pricing -> / (wrong order)
        pv("pidA00000001", "sessA0000001", "visitorA00001", "/")
        pv("pidA00000002", "sessA0000001", "visitorA00001", "/pricing")
        self.assertEqual(self.collect({"t": "event", "n": "signup", "sid": "sessA0000001", "vid": "visitorA00001",
                                       "u": origin + "/pricing"}, origin=origin, token=token), 204)
        pv("pidB00000001", "sessB0000001", "visitorB00001", "/")
        pv("pidB00000002", "sessB0000001", "visitorB00001", "/pricing")
        pv("pidC00000001", "sessC0000001", "visitorC00001", "/pricing")
        time.sleep(1.1)
        pv("pidC00000002", "sessC0000001", "visitorC00001", "/")

        # goals
        st, _ = self.request("POST", f"/api/sites/{sid}/goals", {"name": "注册", "kind": "event", "value": "signup"})
        self.assertEqual(st, 200)
        st, _ = self.request("POST", f"/api/sites/{sid}/goals", {"name": "看价格", "kind": "page", "match": "prefix", "value": "/pricing"})
        self.assertEqual(st, 200)
        st, d = self.request("POST", f"/api/sites/{sid}/goals", {"name": "坏", "kind": "page", "match": "regex", "value": "/x"})
        self.assertEqual(st, 400)
        st, d = self.request("GET", f"/api/sites/{sid}/goals?days=1")
        self.assertEqual(st, 200)
        self.assertEqual(d["total_sessions"], 3)
        by = {g["name"]: g for g in d["goals"]}
        self.assertEqual(by["注册"]["sessions"], 1)
        self.assertEqual(by["看价格"]["sessions"], 3)
        self.assertAlmostEqual(by["注册"]["rate"], 33.33, places=1)

        # funnel: / -> /pricing -> signup (ordered, per session)
        steps = [{"kind": "page", "value": "/"}, {"kind": "page", "value": "/pricing"}, {"kind": "event", "value": "signup"}]
        st, d = self.request("POST", f"/api/sites/{sid}/funnels", {"name": "注册漏斗", "steps": steps})
        self.assertEqual(st, 200)
        fid = d["id"]
        st, d = self.request("GET", f"/api/sites/{sid}/funnels/{fid}/report?days=1")
        self.assertEqual(st, 200)
        self.assertEqual([s["sessions"] for s in d["steps"]], [3, 2, 1])
        self.assertEqual(d["conversion"], 33.3)
        st, _ = self.request("POST", f"/api/sites/{sid}/funnels", {"name": "x", "steps": steps[:1]})
        self.assertEqual(st, 400)

        # Web Vitals: one sample per page view, out-of-range values dropped
        perf = {"t": "perf", "pid": "pidA00000001", "u": origin + "/", "ttfb": 300, "fcp": 900, "lcp": 2100,
                "inp": 120, "cls": 0.05, "load": 1800}
        self.assertEqual(self.collect(perf, origin=origin, token=token), 204)
        self.assertEqual(self.collect(dict(perf, lcp=9999), origin=origin, token=token), 204)  # duplicate pid ignored
        self.assertEqual(self.collect({"t": "perf", "pid": "pidB00000001", "u": origin + "/", "lcp": 5200,
                                       "cls": 0.4, "inp": -5}, origin=origin, token=token), 204)
        self.assertEqual(self.collect({"t": "perf", "pid": "pidZ", "lcp": 1000}, ua=GOOGLEBOT, origin=origin, token=token), 204)
        st, d = self.request("GET", f"/api/perf?site={sid}&days=1")
        self.assertEqual(st, 200)
        self.assertEqual(d["samples"], 2)
        self.assertEqual(d["metrics"]["inp"]["samples"], 1)
        self.assertEqual(d["metrics"]["cls"]["dist"]["poor"], 50.0)
        self.assertIn(d["metrics"]["lcp"]["rating"], ("good", "needs", "poor"))

        # errors: grouped by fingerprint, numbers normalised, 404s separate
        for n in (1, 2):
            self.assertEqual(self.collect({"t": "error", "k": "js", "m": f"Cannot read properties of undefined (reading 'x{n}')",
                                           "src": origin + "/app.js?v=1", "ln": 10, "vid": f"visitorE{n}000001",
                                           "u": origin + "/"}, origin=origin, token=token), 204)
        self.assertEqual(self.collect({"t": "error", "k": "404", "u": origin + "/missing", "m": "404"},
                                      origin=origin, token=token), 204)
        self.assertEqual(self.collect({"t": "error", "k": "weird", "m": "x"}, origin=origin, token=token), 204)
        st, d = self.request("GET", f"/api/errors?site={sid}&days=1")
        self.assertEqual(st, 200)
        self.assertEqual(d["total"], 2)
        self.assertEqual(len(d["groups"]), 1)
        self.assertEqual(d["groups"][0]["visitors"], 2)
        self.assertEqual(d["groups"][0]["source"], origin + "/app.js")
        st, d = self.request("GET", f"/api/errors?site={sid}&days=1&kind=404")
        self.assertEqual(d["groups"][0]["sample_path"], "/missing")
        fp = d["groups"][0]["fp"]
        st, d = self.request("GET", f"/api/errors/samples?site={sid}&fp={fp}")
        self.assertEqual(len(d["samples"]), 1)

        # batch ingest: 404 / 5xx hits become diagnostics, not page views
        st, d = self.request("POST", "/api/collect/batch", {"hits": [
            {"s": token, "h": "shop.example.net", "p": "/gone", "ip": "198.51.100.7", "ua": CHROME_MAC, "st": 404},
            {"s": token, "h": "shop.example.net", "p": "/api/x", "ip": "198.51.100.7", "ua": CHROME_MAC, "st": 502},
        ]})
        self.assertEqual((st, d["accepted"]), (200, 2))
        st, d = self.request("GET", f"/api/errors?site={sid}&days=1&kind=5xx")
        self.assertEqual(d["total"], 1)

        # comparison series
        st, d = self.request("GET", f"/api/stats?site={sid}&days=7&compare=prev")
        self.assertEqual(st, 200)
        self.assertEqual(len(d["compare"]["timeseries"]), len(d["timeseries"]))
        st, d = self.request("GET", f"/api/stats?site={sid}&days=7&compare=yoy")
        self.assertEqual(d["compare"]["mode"], "yoy")
        self.assertEqual(d["prev"]["pv"], 0)

        # notification channels: https only, never pointing into the local network; secrets masked
        st, d = self.request("POST", "/api/notify/channels", {"type": "wecom", "url": "http://example.com/hook"})
        self.assertEqual(st, 400)
        st, d = self.request("POST", "/api/notify/channels", {"type": "webhook", "url": "https://127.0.0.1/hook"})
        self.assertEqual(st, 400)
        st, d = self.request("POST", "/api/notify/channels", {"type": "email", "name": "运维", "to": "a@example.com; b@example.com"})
        self.assertEqual(st, 200)
        cid = d["id"]
        st, d = self.request("PUT", "/api/notify/smtp", {"host": "smtp.example.com", "port": 465, "security": "ssl",
                                                       "user": "u@example.com", "password": "pw-secret"})
        self.assertEqual(st, 200)
        st, d = self.request("GET", "/api/notify")
        self.assertTrue(d["smtp"]["has_password"])
        self.assertNotIn("pw-secret", json.dumps(d))
        self.assertEqual(d["channels"][0]["to"], ["a@example.com", "b@example.com"])

        # alert rule: dry-run check sends nothing
        st, d = self.request("POST", "/api/alerts", {"kind": "error_spike", "site_id": sid, "threshold": 2,
                                                   "window_h": 1, "channels": [cid]})
        self.assertEqual(st, 200)
        aid = d["id"]
        st, d = self.request("POST", f"/api/alerts/{aid}/check")
        self.assertEqual(st, 200)
        self.assertTrue(d["results"][0]["firing"])
        # real run: delivery attempted (SMTP host does not exist -> recorded as failed, no crash)
        sent = []
        orig = notify.send_to_channel
        notify.send_to_channel = lambda conn, ch, title, text: sent.append((ch["id"], title)) or True
        try:
            conn = db.connect(self.db_path)
            fired = notify.run_alerts(conn)
            again = notify.run_alerts(conn)  # cooldown: no second message
            conn.close()
        finally:
            notify.send_to_channel = orig
        self.assertEqual(len(fired), 1)
        self.assertEqual(again, [])
        self.assertEqual(sent[0][0], cid)
        st, d = self.request("GET", "/api/alerts/history")
        self.assertEqual(len(d["events"]), 1)
        self.assertTrue(d["events"][0]["delivery"][0]["ok"])

        # reports
        st, d = self.request("PUT", "/api/reports/config", {"enabled": True, "period": "daily", "hour": 0,
                                                          "tz": "Asia/Shanghai", "channels": [cid, "ch_nope"]})
        self.assertEqual(st, 200)
        self.assertEqual(d["report"]["channels"], [cid])
        st, _ = self.request("PUT", "/api/reports/config", {"tz": "Mars/Base"})
        self.assertEqual(st, 400)
        st, d = self.request("POST", "/api/reports/generate", {"period": "weekly", "send": False})
        self.assertEqual(st, 200)
        self.assertIn("核心指标", d["content"])
        st, d = self.request("GET", "/api/reports")
        self.assertEqual(len(d["reports"]), 1)
        conn = db.connect(self.db_path)
        due, key = notify.report_due(conn)
        self.assertTrue(due)
        notify._put(conn, "report.last_key", key)
        conn.commit()
        self.assertFalse(notify.report_due(conn)[0])
        conn.close()

        # deleting the site removes goals, funnels and diagnostics
        st, _ = self.request("DELETE", f"/api/sites/{sid}")
        self.assertEqual(st, 200)
        conn = db.connect(self.db_path)
        for t in ("goals", "funnels", "perf", "errors"):
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {t} WHERE site_id=?", (sid,)).fetchone()[0], 0, t)
        conn.close()


def _hdrs(d):
    from email.message import Message
    m = Message()
    for k, v in d.items():
        m[k] = v
    return m


class ClientIpTests(unittest.TestCase):
    """Forwarding headers are trusted only from our own reverse proxy."""

    def test_spoofed_headers_from_public_peer_are_ignored(self):
        from collector import client_ip
        h = _hdrs({"CF-Connecting-IP": "1.2.3.4", "X-Real-IP": "5.6.7.8", "X-Forwarded-For": "9.9.9.9"})
        self.assertEqual(client_ip(h, "203.0.113.7"), "203.0.113.7")

    def test_proxy_headers_from_loopback(self):
        from collector import client_ip
        self.assertEqual(client_ip(_hdrs({"X-Real-IP": "198.51.100.4"}), "127.0.0.1"), "198.51.100.4")
        # last X-Forwarded-For hop is the one our proxy appended; a client prefix is ignored
        self.assertEqual(client_ip(_hdrs({"X-Forwarded-For": "6.6.6.6, 198.51.100.9"}), "127.0.0.1"), "198.51.100.9")
        # CDN headers need explicit opt-in; garbage values are ignored
        self.assertEqual(client_ip(_hdrs({"CF-Connecting-IP": "1.2.3.4", "X-Real-IP": "198.51.100.4"}), "127.0.0.1"),
                         "198.51.100.4")
        self.assertEqual(client_ip(_hdrs({"X-Real-IP": "not-an-ip"}), "::1"), "::1")
        os.environ["SEO_TRUST_CDN_HEADERS"] = "1"
        try:
            self.assertEqual(client_ip(_hdrs({"CF-Connecting-IP": "1.2.3.4"}), "127.0.0.1"), "1.2.3.4")
        finally:
            os.environ.pop("SEO_TRUST_CDN_HEADERS", None)


class LoginSecurityTests(ApiTests):
    """Regression tests for the login hardening (MFA brute force, replay, fixation...)."""
    test_full_flow = None
    test_static_spa_and_security_headers = None

    def setUp(self):
        for lim in (app_module.login_limiter, app_module.login_limiter_user):
            lim.failures.clear()
        for lim in (app_module.mfa_login_limiter, app_module.sensitive_limiter, app_module.ai_confirm_limiter):
            lim._fails.clear()
        conn = db.connect(self.db_path)
        conn.execute("UPDATE users SET totp_enabled=0, totp_secret='', totp_last_counter=0, "
                     "failed_logins=0, locked_until=0")
        conn.execute("DELETE FROM sessions")
        conn.commit()
        conn.close()

    def _opener(self):
        cj = CookieJar()
        return cj, urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def _cookie(self, cj):
        for c in cj:
            if c.name == "seo_session":
                return c.value
        return None

    def _enable_mfa(self):
        _, op = self._opener()
        st, _ = self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"}, opener=op)
        self.assertEqual(st, 200)
        st, d = self.request("POST", "/api/auth/mfa/setup", opener=op)
        secret = d["secret"]
        st, d = self.request("POST", "/api/auth/mfa/enable", {"secret": secret, "code": auth.totp_now(secret)},
                             opener=op)
        self.assertEqual(st, 200)
        return secret, op, d["recovery_codes"]

    def test_totp_replay_rejected(self):
        secret, _, _ = self._enable_mfa()
        conn = db.connect(self.db_path)
        conn.execute("UPDATE users SET totp_last_counter=0")
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE username='admin'").fetchone()
        code = auth.totp_now(secret)
        self.assertTrue(auth.consume_totp(conn, row, code))
        row = conn.execute("SELECT * FROM users WHERE username='admin'").fetchone()
        self.assertFalse(auth.consume_totp(conn, row, code))
        conn.close()

    def test_mfa_bruteforce_limited_and_session_rotated(self):
        secret, _, _ = self._enable_mfa()
        cj, op = self._opener()
        st, d = self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"}, opener=op)
        self.assertTrue(d.get("mfa_required"))
        pending = self._cookie(cj)
        conn = db.connect(self.db_path)
        row = conn.execute("SELECT expires_at, created_at FROM sessions WHERE token_hash=?",
                           (auth.token_hash(pending),)).fetchone()
        conn.close()
        self.assertLessEqual(row["expires_at"] - row["created_at"], auth.PENDING_SESSION_TTL)

        # correct code -> new token, old pending token is gone
        st, d = self.request("POST", "/api/auth/mfa/verify", {"code": fresh_totp(self.db_path, secret)}, opener=op)
        self.assertEqual(st, 200)
        full = self._cookie(cj)
        self.assertTrue(full and full != pending)
        conn = db.connect(self.db_path)
        self.assertIsNone(auth.get_session(conn, pending))
        self.assertTrue(auth.get_session(conn, full)["mfa_ok"])
        conn.close()

        # brute force: 5 wrong codes kill the pending session
        cj2, op2 = self._opener()
        self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"}, opener=op2)
        statuses = []
        for i in range(5):
            st, d = self.request("POST", "/api/auth/mfa/verify", {"code": "%06d" % i}, opener=op2)
            statuses.append(st)
        self.assertEqual(statuses[:4], [401] * 4)
        self.assertEqual(statuses[4], 429)
        st, d = self.request("POST", "/api/auth/mfa/verify", {"code": fresh_totp(self.db_path, secret)}, opener=op2)
        self.assertIn(st, (401, 429))
        st, d = self.request("GET", "/api/sites", opener=op2)
        self.assertEqual(st, 401)

    def test_locked_and_unknown_accounts_look_the_same(self):
        _, op = self._opener()
        for name in ("admin", "nobody-here"):
            codes = []
            for _ in range(6):
                st, d = self.request("POST", "/api/auth/login", {"username": name, "password": "wrong-pass-1"},
                                     opener=op)
                codes.append((st, d.get("code")))
            self.assertEqual(codes[-1], (429, "rate_limited"), name)
            self.assertNotIn("account_locked", json.dumps(codes))
            app_module.login_limiter.failures.clear()

    def test_mfa_enable_cannot_overwrite_and_disable_revokes_others(self):
        secret, op, codes = self._enable_mfa()
        st, d = self.request("POST", "/api/auth/mfa/setup", opener=op)
        other = d["secret"]
        st, d = self.request("POST", "/api/auth/mfa/enable", {"secret": other, "code": auth.totp_now(other)},
                             opener=op)
        self.assertEqual((st, d.get("code")), (400, "mfa_already_enabled"))

        # second device
        _, op2 = self._opener()
        self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"}, opener=op2)
        st, _ = self.request("POST", "/api/auth/mfa/verify", {"code": codes[0]}, opener=op2)
        self.assertEqual(st, 200)
        st, _ = self.request("GET", "/api/sites", opener=op2)
        self.assertEqual(st, 200)
        st, _ = self.request("POST", "/api/auth/mfa/disable", {"code": fresh_totp(self.db_path, secret)}, opener=op)
        self.assertEqual(st, 200)
        st, _ = self.request("GET", "/api/sites", opener=op2)
        self.assertEqual(st, 401)
        st, _ = self.request("GET", "/api/sites", opener=op)
        self.assertEqual(st, 200)

    def test_reverify_attempts_limited(self):
        _, op = self._opener()
        self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"}, opener=op)
        sts = [self.request("POST", "/api/auth/password",
                            {"current_password": "wrong-pass-%d" % i, "new_password": "NewPass12345"},
                            opener=op)[0] for i in range(6)]
        self.assertEqual(sts[:5], [400] * 5)
        self.assertEqual(sts[5], 429)

    def test_login_csrf_rejected(self):
        _, op = self._opener()
        st, d = self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"},
                             headers={"Origin": "https://evil.example"}, opener=op)
        self.assertEqual((st, d.get("code")), (403, "csrf"))
        st, d = self.request("POST", "/api/auth/login", {"username": "admin", "password": "testpass123"},
                             headers={"Origin": self.base}, opener=op)
        self.assertEqual(st, 200)


class CookieNoticeTests(ApiTests):
    """Login-page cookie notice: public read, admin toggle, re-prompt on change."""
    test_full_flow = None
    test_static_spa_and_security_headers = None

    def test_cookie_notice_toggle_and_version(self):
        _, op = CookieJar(), urllib.request.build_opener()
        st, d = self.request("GET", "/api/public/cookie-notice", opener=op)
        self.assertEqual(st, 200)
        self.assertTrue(d["enabled"])
        self.assertIn("seo_session", d["text"])
        v1 = d["version"]

        # settings need login
        st, _ = self.request("PUT", "/api/settings/cookie-notice", {"enabled": False}, opener=op)
        self.assertEqual(st, 401)
        self.login()

        # disable -> public endpoint hides it, version unchanged
        st, d = self.request("PUT", "/api/settings/cookie-notice", {"enabled": False})
        self.assertEqual((st, d["enabled"], d["version"]), (200, False, v1))
        st, d = self.request("GET", "/api/public/cookie-notice", opener=op)
        self.assertEqual(d, {"enabled": False})

        # custom text bumps the version (everyone is asked again)
        st, d = self.request("PUT", "/api/settings/cookie-notice", {"enabled": True, "text": "自定义声明"})
        self.assertEqual(d["version"], v1 + 1)
        st, d = self.request("GET", "/api/public/cookie-notice", opener=op)
        self.assertEqual((d["enabled"], d["text"], d["version"]), (True, "自定义声明", v1 + 1))

        # same text: no bump; explicit reprompt: bump
        st, d = self.request("PUT", "/api/settings/cookie-notice", {"enabled": True, "text": "自定义声明"})
        self.assertEqual(d["version"], v1 + 1)
        st, d = self.request("PUT", "/api/settings/cookie-notice", {"enabled": True, "reprompt": True})
        self.assertEqual(d["version"], v1 + 2)

        # blank text falls back to the default wording; length limit
        st, d = self.request("PUT", "/api/settings/cookie-notice", {"text": ""})
        st, d = self.request("GET", "/api/public/cookie-notice", opener=op)
        self.assertIn("seo_session", d["text"])
        st, d = self.request("PUT", "/api/settings/cookie-notice", {"text": "x" * 501})
        self.assertEqual(st, 400)


class IconTests(ApiTests):
    """Favicon / app icons / manifest are served with the right types."""
    test_full_flow = None
    test_static_spa_and_security_headers = None

    def test_icons_served(self):
        static = os.path.join(BACKEND, "static")
        if not os.path.isfile(os.path.join(static, "favicon.ico")):
            self.skipTest("frontend not built")
        for path, ctype in (("/favicon.ico", "image/"), ("/favicon.svg", "image/svg+xml"),
                            ("/favicon-32.png", "image/png"), ("/apple-touch-icon.png", "image/png"),
                            ("/icon-192.png", "image/png"), ("/icon-512.png", "image/png"),
                            ("/icon-maskable-512.png", "image/png"),
                            ("/manifest.webmanifest", "application/manifest+json")):
            req = urllib.request.Request(self.base + path)
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200, path)
                self.assertTrue(resp.headers.get("Content-Type", "").startswith(ctype), path)
        with urllib.request.urlopen(self.base + "/manifest.webmanifest") as resp:
            m = json.loads(resp.read().decode())
        self.assertTrue(any(i.get("purpose") == "maskable" for i in m["icons"]))
        with urllib.request.urlopen(self.base + "/login") as resp:
            html = resp.read().decode()
        for needle in ('href="/favicon.ico"', 'href="/favicon.svg"', 'rel="apple-touch-icon"', 'rel="manifest"'):
            self.assertIn(needle, html)


def _load_shipper():
    import importlib.util
    path = os.path.join(os.path.dirname(BACKEND), "scripts", "log_shipper.py")
    spec = importlib.util.spec_from_file_location("log_shipper", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.log = lambda msg: None
    return mod


class LogShipperTests(ApiTests):
    """The log shipper against the real batch endpoint: default batch size, backlogs, refusals, lost connections."""
    test_full_flow = None
    test_static_spa_and_security_headers = None

    def setUp(self):
        self.shipper = _load_shipper()
        self.dir = tempfile.mkdtemp(dir=self.tmp.name)
        self.log_file = os.path.join(self.dir, "access.log")
        self.state_file = os.path.join(self.dir, "state.json")
        self.map_file = os.path.join(self.dir, "sites.json")
        conn = db.connect(self.db_path)
        self.sid, token, now = db.new_site_id(conn), db.new_site_token(), int(time.time())
        self.host = f"{self.sid}.example.com".lower().replace("_", "-")
        conn.execute("INSERT INTO sites(id, token, name, domain, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                     (self.sid, token, "Logs", self.host, now, now))
        conn.commit()
        conn.close()
        with open(self.map_file, "w") as f:
            json.dump({"sites": {self.host: token}}, f)

    def write(self, start, count, ua=CHROME_MAC, ref="https://www.example.org/some/page?q=1"):
        now = int(time.time())
        with open(self.log_file, "a", encoding="utf-8") as f:
            for i in range(start, start + count):
                f.write(json.dumps({"ts": now - 5000 + i, "host": self.host, "method": "GET", "uri": f"/api/item/{i}",
                                    "status": 200, "ip": f"203.0.113.{i % 250 + 1}", "xff": "", "ref": ref, "ua": ua},
                                   ensure_ascii=False) + "\n")

    def ship(self, **kw):
        return self.shipper.ship_once(self.log_file, self.map_file, self.state_file,
                                      self.base + "/api/collect/batch", **kw)

    def rows(self):
        conn = db.connect(self.db_path)
        try:
            return conn.execute("SELECT COUNT(*) AS c, COUNT(DISTINCT path) AS p FROM pageviews WHERE site_id=?",
                                (self.sid,)).fetchone()["p"]
        finally:
            conn.close()

    def offset(self):
        with open(self.state_file) as f:
            return json.load(f)[self.log_file]["offset"]

    def test_default_batch_is_accepted(self):
        self.write(0, 200)
        calls = []
        real = self.shipper.post_batch
        self.shipper.post_batch = lambda e, h, **k: calls.append(real(e, h, **k)) or calls[-1]
        self.assertEqual(self.ship(), (200, 200))
        self.assertTrue(all(ok for ok, _ in calls), calls)
        self.assertEqual(self.rows(), 200)
        self.assertEqual(self.offset(), os.path.getsize(self.log_file))

    def test_stuck_backlog_recovers(self):
        # what an installation stuck on the old version looks like: some lines done, the rest never accepted
        self.write(0, 10)
        done = os.path.getsize(self.log_file)
        self.write(10, 900, ua=CHROME_MAC + " 浏览器" * 60, ref="https://www.example.org/" + "x" * 700)
        with open(self.state_file, "w") as f:
            json.dump({self.log_file: {"inode": os.stat(self.log_file).st_ino, "offset": done}}, f)
        self.assertEqual(self.ship(), (900, 900))
        self.assertEqual(self.rows(), 900)
        self.assertEqual(self.ship(), (0, 0))
        self.write(910, 3)
        self.assertEqual(self.ship(), (3, 3))

    def test_failure_in_the_middle_loses_nothing(self):
        self.write(0, 500)
        real, n = self.shipper.post_batch, []

        def flaky(endpoint, hits, **kw):
            n.append(len(hits))
            return real(endpoint, hits, **kw) if len(n) != 2 else (False, "timed out")
        self.shipper.post_batch = flaky
        first = self.ship()[1]
        self.assertEqual(first, n[0])
        self.assertLess(self.offset(), os.path.getsize(self.log_file))
        self.assertEqual(self.ship(), (500 - first, 500 - first))
        self.assertEqual(self.rows(), 500)
        self.assertEqual(self.offset(), os.path.getsize(self.log_file))

    def test_smaller_server_limit_splits_and_never_repeats(self):
        self.write(0, 200)
        self.write(200, 1, ref="https://www.example.org/" + "x" * 700)
        self.write(201, 20)
        real, sizes = self.shipper.post_batch, []

        def strict(endpoint, hits, **kw):       # an older server: 16 KB, and one line that can never fit
            size = len(json.dumps(hits))
            sizes.append(size)
            if size > 16 * 1024 or any("item/200" in h["p"] for h in hits):
                return False, 413
            return real(endpoint, hits, **kw)
        self.shipper.post_batch = strict
        self.assertEqual(self.ship(), (221, 220))
        self.assertEqual(self.rows(), 220)
        self.assertEqual(self.offset(), os.path.getsize(self.log_file))
        self.assertEqual(self.ship(), (0, 0))

    def test_partial_line_waits_for_its_end(self):
        self.write(0, 2)
        whole = os.path.getsize(self.log_file)
        with open(self.log_file, "a") as f:
            f.write('{"ts": 1, "host": "')
        self.assertEqual(self.ship(), (2, 2))
        self.assertEqual(self.offset(), whole)

    def test_limits_agree(self):
        self.assertLessEqual(self.shipper.MAX_BATCH_BYTES, collector.MAX_BATCH_PAYLOAD)
        self.assertLessEqual(self.shipper.MAX_BATCH_HITS, collector.MAX_BATCH_HITS)
        self.assertLessEqual(self.shipper.DEFAULT_BATCH, self.shipper.MAX_BATCH_HITS)
        with open(os.path.join(os.path.dirname(BACKEND), "deploy", "install.sh"), encoding="utf-8") as f:
            nginx_kb = int(f.read().split("client_max_body_size ")[1].split("k;")[0])
        self.assertGreaterEqual(nginx_kb * 1024, collector.MAX_BATCH_PAYLOAD)
        # the endpoint accepts exactly its documented size, one byte more is refused, other paths keep 16 KB
        import http.client
        for path, size, want in (("/api/collect/batch", collector.MAX_BATCH_PAYLOAD, 400),
                                 ("/api/collect/batch", collector.MAX_BATCH_PAYLOAD + 1, 413),
                                 ("/api/collect", collector.MAX_PAYLOAD + 1, 413)):
            c = http.client.HTTPConnection(self.base.split("//")[1], timeout=10)
            c.putrequest("POST", path)
            c.putheader("Content-Length", str(size))
            c.endheaders()
            if want != 413:
                c.send(b"x" * size)
            self.assertEqual(c.getresponse().status, want, (path, size))
            c.close()
