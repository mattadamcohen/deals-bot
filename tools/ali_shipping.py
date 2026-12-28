"""Shipping cost to Israel for AliExpress products (affiliate API).
  python tools/ali_shipping.py 1005011883526136 [more ids]
Prints SHIP <id> <json> per product, or the API's error."""
import json, sys, time
sys.path.insert(0, "tools")
import aliexpress as a

for pid in [x for x in sys.argv[1:] if x.isdigit()]:
    try:
        time.sleep(1.5)
        p = a._products(a.call("aliexpress.affiliate.productdetail.get", product_ids=pid, target_currency="USD",
                               target_language="EN", country="IL", tracking_id=a.TRACKING_ID))[0]
        time.sleep(1.5)
        r = a.call("aliexpress.affiliate.product.shipping.get", product_id=pid, sku_id=p.get("sku_id"), ship_to_country="IL",
                   target_currency="USD", target_language="EN", target_sale_price=p.get("target_sale_price"), tax_rate="0")
        print("SHIP", pid, p.get("target_sale_price"), json.dumps(r)[:900])
    except Exception as e:
        print("SHIP", pid, "failed:", str(e)[:400])
