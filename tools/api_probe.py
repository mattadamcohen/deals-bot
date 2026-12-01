"""Check which AliExpress Affiliate API methods this app key may call (prints OK / error code only)."""
import sys, time
sys.path.insert(0, "tools")
import aliexpress as a

T = a.TRACKING_ID
TESTS = {
    "product.query (basic)": ("aliexpress.affiliate.product.query", dict(keywords="vacuum", page_size=1, ship_to_country="IL", tracking_id=T)),
    "hotproduct.query (advanced)": ("aliexpress.affiliate.hotproduct.query", dict(keywords="vacuum", page_size=1, ship_to_country="IL", tracking_id=T)),
    "hotproduct.download (advanced)": ("aliexpress.affiliate.hotproduct.download", dict(category_id="44", page_size=1, tracking_id=T)),
    "featuredpromo.get (advanced)": ("aliexpress.affiliate.featuredpromo.get", dict(fields="promo_name")),
    "featuredpromo.products.get (advanced)": ("aliexpress.affiliate.featuredpromo.products.get", dict(page_size=1, country="IL", tracking_id=T)),
    "product.smartmatch (advanced)": ("aliexpress.affiliate.product.smartmatch", dict(keywords="vacuum", page_size=1, country="IL", tracking_id=T, device_id="x")),
    "order.list (orders)": ("aliexpress.affiliate.order.list", dict(start_time="2026-11-25 00:00:00", end_time="2026-12-01 00:00:00", page_size=1, status="Payment Completed")),
}
for name, (m, kw) in TESTS.items():
    try:
        r = a.call(m, **kw)
        print(f"OK      {name}")
    except Exception as e:
        print(f"BLOCKED {name}: {str(e)[:120]}")
    time.sleep(1.5)
