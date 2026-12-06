"""Send Matt (owner chat only) a draft of a grouped post: up to 3 items as one album, numbered photos,
one caption with a link per item. Never posts to the channel.
  python tools/group_preview.py <id> <id> <id>   (ids from data/site_deals.json)
"""
import json
import sys
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import requests
from PIL import Image, ImageDraw, ImageFont
import bot

ROOT = bot.ROOT
NAVY, GOLD = (16, 28, 58), (214, 170, 84)
FONT = ROOT / "assets" / "fonts" / "Heebo-900.ttf"
NUMS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]

# Short Hebrew names for the draft (the bot would make these with its usual short_name step).
NAMES = {
    "B0DWX9HVK5": "Columbia Voodoo Falls 590, מעיל פוך",
    "B0CLRB4QLM": "Columbia Ascender, ג'קט סופטשל",
    "B07GFPDQWB": "Tommy Hilfiger Ultra Loft, מעיל פוך קל שמתקפל",
}


def numbered(photo, n):
    im = Image.open(BytesIO(photo)).convert("RGB")
    d = ImageDraw.Draw(im)
    r, cx, cy = 70, 110, 110
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=NAVY, outline=GOLD, width=8)
    f = ImageFont.truetype(str(FONT), 92)
    d.text((cx, cy - 6), str(n), font=f, fill=(255, 255, 255), anchor="mm")
    buf = BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def main(ids):
    deals = {d["id"]: d for d in json.loads((ROOT / "data" / "site_deals.json").read_text())}
    items = [deals[i] for i in ids]
    R = bot.RLM
    lines = [f"{R}🧥 <b>3 ג'קטים של מותגים לגברים</b>", f"{R}בחרו את שלכם:", ""]
    for n, it in enumerate(items, 1):
        name = NAMES.get(it["id"]) or it.get("title_he") or it.get("title_en")
        lines.append(f"{R}{NUMS[n - 1]} <b>{bot.esc(name)}</b>")
        p = f"{R}💰 <b>{bot.esc(bot.shekels(it['price']).replace('~', ''))}</b>"
        if it.get("was"):
            p += f" במקום <s>{bot.esc(bot.shekels(it['was']).replace('~', ''))}</s>"
        if it.get("discount"):
            p += f" · {bot.esc(it['discount'])} הנחה"
        if it.get("rating"):
            p += f" · ⭐ {bot.esc(it['rating'])}"
        lines.append(p)
        lines.append(f'{R}👉 <a href="{bot.esc(it["link"])}">לקנייה באמזון</a>')
        lines.append("")
    lines.append(f"{R}🇮🇱 משלוח חינם לישראל בהזמנה מעל $49")
    text = "\n".join(lines)
    print(text)

    files, media = {}, []
    for n, it in enumerate(items, 1):
        ph = bot.square_photo(it["img"])
        if not ph:
            print("no photo for", it["id"])
            continue
        files[f"p{n}"] = (f"p{n}.jpg", numbered(ph, n), "image/jpeg")
        media.append({"type": "photo", "media": f"attach://p{n}"})
    media[0].update(caption=text, parse_mode="HTML")
    owner = bot.CONFIG["owner_chat_id"]
    api = f"https://api.telegram.org/bot{bot.TG_TOKEN}"
    requests.post(f"{api}/sendMessage", data={"chat_id": owner, "text": "📝 טיוטה: פוסט קבוצתי (לא פורסם בערוץ)"}, timeout=20)
    r = requests.post(f"{api}/sendMediaGroup", data={"chat_id": owner, "media": json.dumps(media)}, files=files, timeout=120)
    print("sent", r.ok, r.text[:200])


if __name__ == "__main__":
    main(sys.argv[1:] or ["B0DWX9HVK5", "B0CLRB4QLM", "B07GFPDQWB"])
