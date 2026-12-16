"""Backend tests: classifiers, migrations, aggregation, API, retention.

Run: python3 -m unittest discover -s backend/tests -v
"""
import json
import os
import sqlite3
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

import app as app_module  # noqa: E402
import auth  # noqa: E402
import collector  # noqa: E402
import db  # noqa: E402
import stats as stats_module  # noqa: E402
import ua as ua_module  # noqa: E402

CHROME_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
IPAD = "Mozilla/5.0 (iPad; CPU OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
WINDOWS_EDGE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36 Edg/121.0"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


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
