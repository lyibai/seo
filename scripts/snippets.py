#!/usr/bin/env python3
"""Print an HTML snippet for every site already registered (from the database).

Run on the server:
  python3 scripts/snippets.py --db /var/lib/seo-analytics/analytics.db --base-url https://seo.lyb-world.com
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))
from db import connect, default_db_path, row_to_site  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=default_db_path())
    ap.add_argument("--base-url", default=os.environ.get("SEO_PUBLIC_URL", "https://seo.lyb-world.com"))
    args = ap.parse_args()
    conn = connect(args.db)
    for row in conn.execute("SELECT * FROM sites ORDER BY created_at").fetchall():
        s = row_to_site(row)
        print(f"{s['name']} ({s['domain']}):")
        print(f'  <script defer src="{args.base_url.rstrip("/")}/t.js" data-site="{s["token"]}"></script>')
    conn.close()


if __name__ == "__main__":
    main()
