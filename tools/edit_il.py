"""Re-caption the channel's ships-from-Israel posts with the current wording (Matt, Dec 1: 'פטור ממס')."""
import json, os, sys, time
from pathlib import Path
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot

api = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}"
chat = os.environ["TELEGRAM_CHAT_ID"]
notes = {x["id"]: x for x in bot.CONFIG.get("scheduled_picks", [])}
for post in json.loads((bot.ROOT / "data" / "posts.json").read_text()):
    if not post.get("ships_il") or not post.get("message_id"):
        continue
    item = dict(post)
    pk = notes.get(str(post["asin"]).replace("ali-", ""), {})
    for k in ("note_he", "note_en", "title"):
        if pk.get(k):
            item[k] = pk[k]
    cat = {"slug": post.get("category_slug", ""), "en": post["category_en"], "he": post["category_he"]}
    text = bot.caption(item, cat)
    d = requests.post(f"{api}/editMessageCaption", data={"chat_id": chat, "message_id": post["message_id"],
                      "caption": text, "parse_mode": "HTML"}, timeout=30).json()
    print(post["message_id"], post["title"][:40], d.get("ok"), d.get("description", ""))
    time.sleep(1.5)
