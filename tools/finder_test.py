"""Dry run of the deal finder: prints what the bot would send (no Telegram messages)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot
bot.tg = lambda method, **d: (print("TG", method, (d.get("caption") or d.get("text") or "")[:400].replace("\n", " | ")), {"ok": True})[1]
bot.tg_owner = lambda t: print("OWNER", t[:600].replace("\n", " | "))
st = {}
for q in ["אוזניות אלחוטיות עד 100 ש״ח", "מתנה לילד בן 8", "מנורת לילה לחדר ילדים"]:
    print("=====", q)
    bot.finder_request(st, {"from": {"id": 1, "username": "test"}, "chat": {"id": 1}, "text": q}, test=True)
