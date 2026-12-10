"""Which shops sell a brand through the affiliate API, with commission, sales, rating and price.
Usage: python tools/ali_brand_stores.py "Nike shoes" "Skechers" ..."""
import sys, collections, time
sys.path.insert(0, "tools")
import aliexpress as a

for kw in sys.argv[1:]:
    shops = collections.defaultdict(lambda: {"n": 0, "sold": 0, "comm": set(), "rate": [], "price": [], "url": "", "ex": ""})
    for page in (1, 2, 3):
        try:
            r = a.call("aliexpress.affiliate.product.query", keywords=kw, page_no=page, page_size=50, target_currency="USD",
                       target_language="EN", ship_to_country="IL", sort="LAST_VOLUME_DESC", tracking_id=a.TRACKING_ID)
            prods = a._products(r)
        except Exception as e:
            print("ERR", kw, str(e)[:80]); prods = []
        for p in prods:
            s = shops[p.get("shop_name") or p.get("shop_id")]
            s["n"] += 1; s["sold"] += int(p.get("lastest_volume") or 0)
            s["comm"].add(p.get("commission_rate")); s["url"] = p.get("shop_url", "")
            if p.get("evaluate_rate"): s["rate"].append(float(str(p["evaluate_rate"]).rstrip("%")))
            s["price"].append(float(p.get("target_sale_price") or 0))
            if not s["ex"]: s["ex"] = (p.get("product_title") or "")[:60]
        time.sleep(1)
    print(f"\n##### {kw}: {len(shops)} shops")
    for name, s in sorted(shops.items(), key=lambda x: -x[1]["sold"])[:12]:
        r = sum(s["rate"]) / len(s["rate"]) if s["rate"] else 0
        print(f"SHOP {name} | items {s['n']} | sold {s['sold']} | rating {r:.1f}% | comm {sorted(c for c in s['comm'] if c)} "
              f"| ${min(s['price']):.0f}-{max(s['price']):.0f} | {s['url']} | e.g. {s['ex']}")
