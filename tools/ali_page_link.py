"""Make an affiliate link (tracking ID ilamazondeals) for any AliExpress page, e.g. a sale/venue page.
Usage: python tools/ali_page_link.py <url>"""
import sys
sys.path.insert(0, "tools")
import aliexpress as a

url = sys.argv[1]
for t in (0, 2):
    g = a.call("aliexpress.affiliate.link.generate", promotion_link_type=t, source_values=url, tracking_id=a.TRACKING_ID)
    links = (((g or {}).get("result") or g or {}).get("promotion_links") or {}).get("promotion_link") or []
    print(f"TYPE {t}:", [l.get("promotion_link") for l in links] or g)
