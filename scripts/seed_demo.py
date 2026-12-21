#!/usr/bin/env python3
"""Seed a DEMO database with synthetic traffic for local previews / screenshots.

Never run this against the production database.
  python3 scripts/seed_demo.py --db /tmp/demo.db --password demo12345
"""
import argparse
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))
import auth  # noqa: E402
import db  # noqa: E402

UAS = [
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36", "desktop", "Chrome", "macOS"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36 Edg/120.0", "desktop", "Edge", "Windows"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15", "desktop", "Safari", "macOS"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1", "mobile", "Safari", "iOS"),
    ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36", "mobile", "Chrome", "Android"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) Gecko/20100101 Firefox/122.0", "desktop", "Firefox", "Windows"),
    ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0 Safari/537.36", "desktop", "Chrome", "Linux"),
]
# (country ISO, province/state, city, ISP) — shaped like ip2region output
COUNTRIES = [("CN", "上海市", "上海市", "电信"), ("CN", "北京市", "北京市", "联通"), ("CN", "广东省", "深圳市", "移动"),
             ("US", "California", "San Jose", "Comcast"), ("SG", "", "", "Singtel"), ("JP", "东京都", "东京", "NTT"),
             ("KR", "首尔", "首尔", "KT"), ("AU", "New South Wales", "Sydney", "Telstra"), ("CN", "浙江省", "杭州市", "阿里云"),
             ("GB", "England", "London", "BT")]
SCREENS = ["1920x1080", "1440x900", "2560x1440", "390x844", "414x896", "1366x768"]
LANGS = ["zh-CN", "zh-CN", "zh-CN", "en-US", "zh-TW", "ja"]
CHANNELS = [
    ("Direct", "direct", "", "", ""),
    ("Organic Search", "search", "google", "", ""),
    ("Organic Search", "search", "bing", "", ""),
    ("Organic Social", "social", "twitter", "", ""),
    ("Referral", "external", "", "", ""),
    ("Paid Search", "search", "google", "cpc", "winter-launch"),
    ("Email", "direct", "newsletter", "email", "weekly-digest"),
]
PAGES = ["/", "/blog", "/blog/self-hosted-analytics", "/blog/nginx-sub-filter-guide", "/tools", "/about", "/pricing", "/docs", "/docs/quickstart"]
EVENTS = ["signup", "copy_snippet", "outbound_click", "download_guide"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/tmp/lyb-demo.db")
    ap.add_argument("--password", default="demo12345")
    ap.add_argument("--days", type=int, default=30)
    args = ap.parse_args()
    if os.path.exists(args.db):
        os.remove(args.db)
    for suffix in ("-wal", "-shm"):
        try:
            os.remove(args.db + suffix)
        except OSError:
            pass
    db.init_db(args.db)
    conn = db.connect(args.db)
    auth.ensure_admin(conn, "admin", args.password)
    rng = random.Random(20261216)
    now = int(time.time())
    sites_spec = [
        ("Lyb 博客", "lyb-world.com", "blog.lyb-world.com", "Asia/Shanghai", 1.0),
        ("工具箱", "tools.lyb-tools.com", "", "Asia/Shanghai", 0.55),
        ("产品官网", "lyb-world.com", "www.lyb-world.com", "Asia/Shanghai", 0.4),
        ("文档站", "docs.lyb-world.com", "", "Asia/Seoul", 0.22),
    ]
    sites = []
    for name, domain, aliases, tz, weight in sites_spec:
        sid = db.new_site_id(conn)
        token = db.new_site_token()
        conn.execute(
            """INSERT INTO sites(id,name,domain,aliases,token,timezone,created_at,updated_at,archived,settings)
               VALUES(?,?,?,?,?,?,?,?,0,'{}')""",
            (sid, name, domain, aliases, token, tz, now - args.days * 86400, now),
        )
        sites.append({"id": sid, "token": token, "domain": domain, "tz": tz, "weight": weight})

    for site in sites:
        visitors = [f"demo{rng.randrange(10 ** 9):09d}{i:02d}" for i in range(260)]
        for day in range(args.days):
            day_start = now - day * 86400
            base = int(60 * site["weight"] * (1 + 0.25 * (day % 7 in (0, 5, 6)) + rng.random() * 0.35))
            for _ in range(base):
                ts = day_start - rng.randrange(0, 86400)
                if ts < now - args.days * 86400:
                    continue
                visitor = rng.choice(visitors[: int(len(visitors) * (0.45 if day > 7 else 0.8))])
                sid = f"sess{rng.randrange(10 ** 12):012d}"
                ua, device, browser, os_name = rng.choices(UAS, weights=[28, 22, 12, 24, 8, 4, 2])[0]
                country, region, city, isp = rng.choices(COUNTRIES, weights=[30, 14, 14, 8, 6, 5, 4, 4, 12, 3])[0]
                screen = rng.choice(SCREENS[3:] if device == "mobile" else SCREENS[:3] + SCREENS[5:])
                lang = rng.choice(LANGS)
                chan = rng.choices(CHANNELS, weights=[38, 24, 6, 6, 8, 10, 8])[0]
                channel, source_type, utm_source, utm_medium, utm_campaign = chan
                if channel == "Referral":
                    ref_host = rng.choice(["news.ycombinator.com", "github.com", "juejin.cn", "v2ex.com", "sspai.com"])
                    ref = f"https://{ref_host}/item/123"
                elif channel == "Direct":
                    ref_host, ref = "", ""
                elif channel == "Organic Search":
                    ref_host = f"{utm_source}.com"
                    ref = f"https://www.{utm_source}.com/search?q=analytics"
                elif channel == "Organic Social":
                    ref_host = rng.choice(["t.co", "x.com", "weibo.com"])
                    ref = f"https://{ref_host}/status/1"
                else:
                    ref_host = f"{utm_source}.com"
                    ref = f"https://{ref_host}/campaign"
                page = rng.choices(PAGES, weights=[34, 18, 10, 8, 8, 5, 5, 6, 6])[0]
                pv_count = rng.choices([1, 2, 3, 4], weights=[58, 24, 12, 6])[0]
                for k in range(pv_count):
                    p = page if k == 0 else rng.choice(PAGES)
                    pts = ts + k * rng.randrange(30, 240)
                    pid = f"pv{rng.randrange(10 ** 15):015d}{k}"
                    dur = rng.choice([0, 0, 2500, 8000, 18000, 45000, 90000]) if k == 0 else rng.choice([3000, 12000, 40000])
                    conn.execute(
                        """INSERT INTO pageviews(id,site_id,ts,visitor_id,session_id,path,title,hostname,referrer,ref_host,channel,
                               country,region,city,isp,device,browser,os,screen,lang,utm_source,utm_medium,utm_campaign,duration_ms,engaged,
                               ip,ua,source_type,is_bot,is_new)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)""",
                        (pid, site["id"], min(pts, now - 1), visitor, sid, p, p.strip("/").replace("-", " ").title() or "首页",
                         site["domain"], ref, ref_host, channel, country, region, city, isp, device, browser, os_name,
                         screen, lang, utm_source, utm_medium, utm_campaign, dur, 1 if dur >= 3000 else 0,
                         f"203.0.113.{rng.randrange(1, 250)}", ua, source_type, 1),
                    )
                if rng.random() < 0.08:
                    name = rng.choice(EVENTS)
                    conn.execute(
                        "INSERT INTO events(site_id,ts,visitor_id,session_id,name,path,props,country,device,browser,ip) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (site["id"], min(ts + 15, now - 1), visitor, sid, name, page,
                         '{"plan":"pro"}' if name == "signup" else "{}", country, device, browser, "203.0.113.1"),
                    )
            # a few bot hits per day
            for _ in range(max(1, int(base * 0.08))):
                conn.execute(
                    "INSERT INTO pageviews(id,site_id,ts,visitor_id,session_id,path,channel,device,browser,os,ip,ua,source_type,is_bot,is_new) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,1)",
                    (f"bot{rng.randrange(10 ** 15):015d}", site["id"], day_start - rng.randrange(0, 86400), "botvisitor", "botsession", "/",
                     "Direct", "desktop", "Other", "Other", "198.51.100.7", "Googlebot/2.1", "direct"),
                )
    seed_diagnostics(conn, sites, rng, now, args.days)
    conn.commit()
    conn.close()
    print(f"demo database ready: {args.db} (admin / {args.password})")


def seed_diagnostics(conn, sites, rng, now, days):
    """Web Vitals samples, JS errors / 404s, goals and a funnel for the first site (demo only)."""
    import hashlib
    import json as _json
    devices = ["desktop", "mobile", "tablet"]
    for site in sites:
        pvs = conn.execute("SELECT id, ts, path, device, browser, country FROM pageviews WHERE site_id=? AND is_bot=0 "
                           "ORDER BY ts DESC LIMIT 4000", (site["id"],)).fetchall()
        for r in pvs:
            if rng.random() > 0.35:
                continue
            slow = 1.8 if r["path"].startswith("/blog/") else 1.0
            mob = 1.5 if r["device"] == "mobile" else 1.0
            lcp = int(rng.lognormvariate(7.45, 0.45) * slow * mob)
            conn.execute(
                "INSERT INTO perf(site_id,ts,pv_id,path,ttfb,fcp,lcp,inp,cls,load_ms,device,browser,country) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (site["id"], r["ts"] + 20, r["id"], r["path"], int(rng.lognormvariate(5.6, 0.5)), int(lcp * 0.6), lcp,
                 int(rng.lognormvariate(4.6, 0.6)) if rng.random() < 0.7 else None, int(rng.expovariate(1 / 60)),
                 int(lcp * 1.3), r["device"], r["browser"], r["country"]))
        errs = [("js", "TypeError: Cannot read properties of undefined (reading 'length')", "/assets/app.js", 214),
                ("js", "ReferenceError: gtag is not defined", "/blog", 1),
                ("resource", "img 加载失败", "https://cdn.example.com/cover.webp", 0),
                ("promise", "Failed to fetch", "", 0)]
        for _ in range(int(60 * (1 if site is sites[0] else 0.3))):
            kind, msg, src, line = rng.choices(errs, weights=[6, 3, 2, 2])[0]
            ts = now - rng.randrange(0, days * 86400)
            path = rng.choice(PAGES)
            fp = hashlib.sha1(f"{kind}|{msg}|{src}|{line}".encode()).hexdigest()[:16]
            conn.execute(
                "INSERT INTO errors(site_id,ts,kind,path,message,source,line,col,fp,referrer,browser,os,device,visitor_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (site["id"], ts, kind, path, msg, src, line, 12 if line else 0, fp, "", rng.choice(["Chrome", "Safari", "Edge"]),
                 rng.choice(["Windows", "macOS", "iOS", "Android"]), rng.choice(devices), f"v{rng.randrange(400)}"))
        for _ in range(int(25 * (1 if site is sites[0] else 0.3))):
            path = rng.choice(["/blog/old-post", "/wp-login.php", "/docs/v1", "/favicon.png"])
            fp = hashlib.sha1(f"404|{path}".encode()).hexdigest()[:16]
            conn.execute(
                "INSERT INTO errors(site_id,ts,kind,path,message,source,fp,referrer,browser,os,device,visitor_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (site["id"], now - rng.randrange(0, days * 86400), "404", path, "404 Not Found", "", fp,
                 rng.choice(["https://www.google.com/", "", "https://old.example.org/links"]), "Chrome", "Windows", "desktop",
                 f"v{rng.randrange(400)}"))
    first = sites[0]["id"]
    for name, kind, match, value in (("完成注册", "event", "exact", "signup"), ("阅读博客文章", "page", "prefix", "/blog/"),
                                     ("查看价格", "page", "exact", "/pricing")):
        conn.execute("INSERT INTO goals(site_id,name,kind,match,value,created_at) VALUES(?,?,?,?,?,?)",
                     (first, name, kind, match, value, now))
    steps = [{"kind": "page", "match": "exact", "value": "/", "label": "首页"},
             {"kind": "page", "match": "prefix", "value": "/blog", "label": "博客"},
             {"kind": "event", "match": "exact", "value": "signup", "label": "注册"}]
    conn.execute("INSERT INTO funnels(site_id,name,steps,created_at) VALUES(?,?,?,?)",
                 (first, "博客 → 注册", _json.dumps(steps, ensure_ascii=False), now))


if __name__ == "__main__":
    main()
