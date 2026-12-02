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
