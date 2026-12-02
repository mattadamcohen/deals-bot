"""Dry check of the daily coupon deal: which hot product and code it would post."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot
r = bot.coupon_deal(bot.load_json(bot.STATE_FILE, {}))
if r:
    it, info, cat = r
    print("COUPON", it["asin"], info["price"], info["rating"], info["sold"], json.dumps(info["coupon"]), info["title"][:80])
    print(bot.caption(it | info, cat)[:900])
else:
    print("COUPON none")
# diagnostics
sys.path.insert(0, str(bot.ROOT / "tools"))
import aliexpress
tot = code = val = ok = 0
for page in range(1, 6):
    for p in aliexpress.hot_products(page=page, page_size=50):
        tot += 1
        if (p.get("promo_code_info") or {}).get("promo_code"):
            code += 1
            if code <= 3: print("SAMPLE", json.dumps(p["promo_code_info"])[:250])
        if bot.ali_coupon(p): val += 1
        if bot.ali_ok(p): ok += 1
print("DIAG hot", tot, "with code", code, "valid>=$2", val, "pass filters", ok)
tot = code = 0
for q in ("wireless earbuds", "smart watch", "kitchen gadgets", "robot vacuum", "led lamp"):
    for p in aliexpress.search(keywords=q, page_size=50):
        tot += 1; code += bool(bot.ali_coupon(p) and bot.ali_ok(p))
print("DIAG search", tot, "valid code + filters", code)
