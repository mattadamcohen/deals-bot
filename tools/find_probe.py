"""Search AliExpress for named products and print the top matches (id, price, sold, rating, title)."""
import sys, time
sys.path.insert(0, "tools")
import aliexpress as a
QS = ["Baseus 67W GaN charger built-in cable", "Baseus 67W retractable cable charger", "SparkClear window cleaning robot",
      "window cleaning robot", "MBOSS baby monitor 5 inch", "baby monitor 5 inch camera", "Yanhama H5 vacuum", "Yanhama cordless vacuum"]
for q in QS:
    try:
        ps = a.search(keywords=q, page_size=20)
    except Exception as e:
        print("ERR", q, e); continue
    ps = sorted(ps, key=lambda p: -int(p.get("lastest_volume") or 0))[:6]
    print("Q", q)
    for p in ps:
        print("  P", p.get("product_id"), p.get("target_sale_price"), p.get("lastest_volume"), p.get("evaluate_rate"), (p.get("product_title") or "")[:110])
    time.sleep(1.5)
