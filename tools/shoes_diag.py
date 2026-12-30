"""What would the shoe slots post right now? Prints only, posts nothing."""
import re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot
a = bot.Amazon("safari"); a.load_cookies()
if not a.location_is_israel():
    a.set_location_israel()
for name in ("Women's brand shoes", "Men's brand shoes"):
    for _ in range(2):
        r = bot.pick_details({"store": "amazon_focus", "id": name}, lambda: a)
        if isinstance(r, tuple):
            i = r[1]
            print("PICK", name, "|", r[0]["asin"], i.get("price"), i.get("shipping"), i.get("title"), "| fashion:", bot.is_fashion_title(i.get("title")))
        else:
            print("PICK", name, "|", r)
