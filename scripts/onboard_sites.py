#!/usr/bin/env python3
"""Batch-onboard websites into Lyb Analytics.

Reads a plain-text site list (one site per line):

    # comments and blank lines are ignored
    个人博客, blog.example.com
    官网, example.com, www.example.com; docs.example.com

For every site the script creates it via the admin API (or reuses it if it already
exists) and prints the embed snippet. Optionally injects the snippet into static
HTML files with --html-dir.

Examples:
  python3 scripts/onboard_sites.py --api https://seo.lyb-world.com \
      --username admin --password '***' --file sites.txt --write-snippets snippets.json

  python3 scripts/onboard_sites.py --api http://127.0.0.1:8787 \
      --username admin --password '***' --file sites.txt \
      --html-dir /var/www/blog --write-snippets snippets.json
"""
import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

IGNORE_DIRS = {".git", "node_modules", "dist", "build", ".next", ".nuxt", "vendor"}


def parse_file(path):
    sites = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split(",") if p.strip()]
            if not parts:
                continue
            if len(parts) == 1:
                name, domain, aliases = parts[0], parts[0], []
            else:
                name, domain = parts[0], parts[1]
                aliases = []
                for extra in parts[2:]:
                    aliases.extend(a.strip() for a in extra.replace(";", " ").split() if a.strip())
            sites.append({"name": name, "domain": domain, "aliases": aliases})
    return sites


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, data=None):
        headers = {}
        body = None
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=20) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = {"error": raw.decode("utf-8", "replace")}
            return e.code, payload

    def login(self, username, password):
        st, d = self.call("POST", "/api/auth/login", {"username": username, "password": password})
        if st != 200:
            raise SystemExit(f"login failed ({st}): {d.get('error')}")
        return d


def snippet(base, token):
    return f'<script defer src="{base}/t.js" data-site="{token}"></script>'


def inject_html(root, snip, tokens, dry_run=False):
    changed = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
        for fn in filenames:
            if not fn.lower().endswith((".html", ".htm")):
                continue
            path = os.path.join(dirpath, fn)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    html = f.read()
            except (UnicodeDecodeError, OSError):
                continue
            if "data-site=" in html or "/t.js" in html:
                continue
            low = html.lower()
            idx = low.find("</head>")
            if idx == -1:
                continue
            new_html = html[:idx] + f"  {snip}\n" + html[idx:]
            if not dry_run:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(new_html)
            changed.append(path)
    return changed


def main():
    ap = argparse.ArgumentParser(description="Batch onboard sites into Lyb Analytics")
    ap.add_argument("--api", required=True, help="Analytics base URL, e.g. https://seo.lyb-world.com")
    ap.add_argument("--username", default=os.environ.get("SEO_ADMIN_USER", "admin"))
    ap.add_argument("--password", default=os.environ.get("SEO_ADMIN_PASSWORD", ""))
    ap.add_argument("--file", required=True, help="sites list file")
    ap.add_argument("--timezone", default="Asia/Shanghai")
    ap.add_argument("--write-snippets", default="", help="write JSON with sites and snippets to this file")
    ap.add_argument("--html-dir", default="", help="inject snippet into all .html files under this directory")
    ap.add_argument("--html-site", default="", help="only use this domain's snippet when injecting (default: first created)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not args.password:
        raise SystemExit("--password or SEO_ADMIN_PASSWORD is required")
    entries = parse_file(args.file)
    if not entries:
        raise SystemExit("no sites found in file")

    client = Client(args.api)
    client.login(args.username, args.password)
    st, existing = client.call("GET", "/api/sites")
    by_domain = {s["domain"]: s for s in existing.get("sites", [])}

    results = []
    for e in entries:
        if e["domain"] in by_domain:
            site = by_domain[e["domain"]]
            status = "exists"
        else:
            st, d = client.call("POST", "/api/sites", {
                "name": e["name"], "domain": e["domain"], "aliases": e["aliases"], "timezone": args.timezone,
            })
            if st != 200:
                print(f"[skip] {e['domain']}: {d.get('error')}", file=sys.stderr)
                continue
            site = d["site"]
            status = "created"
        snip = snippet(args.api.rstrip("/"), site["token"])
        results.append({"id": site["id"], "name": site["name"], "domain": site["domain"],
                        "token": site["token"], "snippet": snip, "status": status})
        print(f"[{status}] {site['name']:<16} {site['domain']:<30} {snip}")

    if args.write_snippets:
        with open(args.write_snippets, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(f"wrote {len(results)} snippets to {args.write_snippets}")

    if args.html_dir and results:
        target = None
        if args.html_site:
            target = next((r for r in results if r["domain"] == args.html_site), None)
            if not target:
                raise SystemExit(f"--html-site {args.html_site} not found in onboarded sites")
        else:
            target = results[0]
        changed = inject_html(args.html_dir, target["snippet"], {target["token"]}, dry_run=args.dry_run)
        verb = "would modify" if args.dry_run else "modified"
        print(f"{verb} {len(changed)} HTML files with snippet for {target['domain']}")
        for c in changed:
            print("  " + c)


if __name__ == "__main__":
    main()
