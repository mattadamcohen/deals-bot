"""Price and shipping to Israel for given ASINs. Prints only, posts nothing."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot
a = bot.Amazon("safari"); a.load_cookies()
if not a.location_is_israel():
    a.set_location_israel()
for x in sys.argv[1:]:
    i = a.product(x)
    print("ITEM", x, i.get("price"), i.get("discount"), i.get("shipping"), i.get("title"))
