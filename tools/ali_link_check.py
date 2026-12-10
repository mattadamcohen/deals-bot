"""Check that recently posted AliExpress links still carry affiliate tracking (no secrets printed).
For the last N AliExpress posts: follow the posted link, list the redirect hops and the affiliate
parameters on the final URL, then do the same for a freshly generated link for the same product,
and check the product is still in the affiliate program (commission rate)."""
import json, sys, time
from urllib.parse import urlparse, parse_qs, urljoin
import requests
sys.path.insert(0, "tools")
import aliexpress as a

N = int(sys.argv[1]) if len(sys.argv) > 1 else 8
UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
      "Accept-Language": "he-IL,he;q=0.9,en;q=0.8"}
AFF_KEYS = ("aff_fcid", "aff_fsk", "aff_platform", "aff_trace_key", "sk", "terminal_id", "afSmartRedirect", "af", "cv", "dp")


def follow(url):
    hops, s = [], requests.Session()
    for _ in range(8):
        try:
            r = s.get(url, headers=UA, allow_redirects=False, timeout=20)
        except Exception as e:
            hops.append(f"ERR {str(e)[:80]}")
            return hops, url, None
        hops.append(f"{r.status_code} {urlparse(url).netloc}{urlparse(url).path[:40]}")
        loc = r.headers.get("Location")
        if r.status_code in (301, 302, 303, 307, 308) and loc:
            url = urljoin(url, loc)
            continue
        return hops, url, r
    return hops, url, None


def aff(url):
    q = parse_qs(urlparse(url).query)
    return {k: (q[k][0][:24] if k != "aff_platform" else q[k][0]) for k in AFF_KEYS if k in q}


posts = [p for p in json.load(open("data/posts.json")) if p.get("store") == "aliexpress"][-N:]
for p in posts:
    pid = p["asin"].replace("ali-", "")
    print(f"\n=== msg {p.get('message_id')} product {pid} {p['title'][:45]}")
    hops, final, r = follow(p["link"])
    print("  POSTED hops:", " -> ".join(hops))
    print("  POSTED final:", urlparse(final).netloc + urlparse(final).path[:50])
    print("  POSTED aff:", aff(final) or "NONE")
    if r is not None:
        body = r.text[:200000]
        print("  POSTED page:", r.status_code, len(body), "bytes",
              "| removed" if ("no longer available" in body.lower() or "item-not-found" in body.lower()) else "")
    try:
        d = a.call("aliexpress.affiliate.productdetail.get", product_ids=pid, target_currency="USD",
                   target_language="EN", ship_to_country="IL", tracking_id=a.TRACKING_ID)
        prods = (((d or {}).get("result") or d or {}).get("products") or {}).get("product") or []
        print("  PROGRAM:", (f"in program, commission {prods[0].get('commission_rate')}, price ${prods[0].get('target_sale_price')}"
                             if prods else "NOT FOUND (not in affiliate program anymore?)"))
    except Exception as e:
        print("  PROGRAM: ERR", str(e)[:100])
    try:
        g = a.call("aliexpress.affiliate.link.generate", promotion_link_type=0,
                   source_values=f"https://www.aliexpress.com/item/{pid}.html", tracking_id=a.TRACKING_ID)
        links = (((g or {}).get("result") or g or {}).get("promotion_links") or {}).get("promotion_link") or []
        fresh = links[0].get("promotion_link") if links else None
        if fresh:
            hops2, final2, _ = follow(fresh)
            print("  FRESH hops:", " -> ".join(hops2))
            print("  FRESH aff:", aff(final2) or "NONE")
        else:
            print("  FRESH: link.generate returned nothing")
    except Exception as e:
        print("  FRESH: ERR", str(e)[:100])
    time.sleep(1.5)
