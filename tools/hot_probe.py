"""How many portal Hot Deals pass our filters: python tools/hot_probe.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.argv = [sys.argv[0]]
import bot, aliexpress
tot = ok = 0
for page in (1, 2, 3):
    for p in aliexpress.hot_products(page=page, page_size=50):
        tot += 1
        if bot.ali_ok(p):
            ok += 1
            print("PASS", p.get("target_sale_price"), p.get("lastest_volume"), p.get("evaluate_rate"), (p.get("product_title") or "")[:70])
print(f"{ok}/{tot} hot deals pass")
