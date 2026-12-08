"""Resolve Amazon short links (link.amazon / amzn.to) to ASINs and the slug in the final URL.
  python tools/resolve_amz_links.py <url> <url> ...   (or env URLS)"""
import os, re, sys
import requests

H = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"}
urls = sys.argv[1:] or os.environ.get("URLS", "").split()
for u in urls:
    cur, chain = u, []
    for _ in range(8):
        try:
            r = requests.get(cur, headers=H, allow_redirects=False, timeout=20)
        except Exception as e:
            chain.append(f"ERR {e}"); break
        loc = r.headers.get("Location")
        if not loc:
            break
        cur = requests.compat.urljoin(cur, loc)
        chain.append(cur)
        if re.search(r"/(dp|gp/product)/[A-Z0-9]{10}", cur):
            break
    m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", cur)
    slug = re.search(r"amazon\.com/([^/]+)/dp/", cur)
    print("RESOLVED", u, m.group(1) if m else "NONE", slug.group(1) if slug else "", "|", cur[:160])
