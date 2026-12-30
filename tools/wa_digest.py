"""WhatsApp Channel helper (Matt, Dec 30).

WhatsApp has no API for posting to Channels, so at a few set times a day this sends Matt
(in his bot chat) the best deal posted to Telegram in the last few hours, ready to forward:
1) the photo (long-press > share to WhatsApp), 2) the text in WhatsApp format (tap to copy).

Config (config.json):
  "wa_digest": {"enabled": true, "hours": [10, 14, 20], "lookback_h": 4,
                "channel": "https://whatsapp.com/channel/..."}
State: data/wa_digest.json  {"sent": {<slot key>: <deal id>}, "ids": {<deal id>: <date>}}
Usage: python tools/wa_digest.py tick | preview
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config.json").read_text())
CFG = CONFIG.get("wa_digest", {})
OWNER = str(CONFIG.get("owner_chat_id", ""))
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TAG = os.getenv("AMAZON_TAG", "israelideals-20")
IL = ZoneInfo("Asia/Jerusalem")
STATE = ROOT / "data" / "wa_digest.json"
DEALS = ROOT / "data" / "site_deals.json"


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {"sent": {}, "ids": {}}


def num(v):
    try:
        return float(str(v).replace(",", "").replace("$", "").replace("%", "") or 0)
    except ValueError:
        return 0.0


def fx():
    try:
        return float(json.loads((ROOT / "data" / "fx.json").read_text()).get("rate", 3.6))
    except Exception:
        return 3.6


def link(d, short=False):
    if d.get("store") == "amazon":
        return f"https://www.amazon.com/dp/{d['id']}?tag={TAG}"
    if short and d.get("store") == "aliexpress":
        try:
            sys.path.insert(0, str(ROOT / "tools"))
            import aliexpress
            return aliexpress.link(f"https://www.aliexpress.com/item/{str(d['id']).split('-')[-1]}.html") or d.get("link", "")
        except Exception as e:
            print("short link failed", e)
    return d.get("link", "")


def name(d):
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import reel
        return reel.short_he(d.get("title_he") or d.get("title_en", ""))
    except Exception:
        return " ".join((d.get("title_he") or d.get("title_en", "")).split()[:6])


def pick(state, now):
    deals = json.loads(DEALS.read_text())
    since = now - timedelta(hours=CFG.get("lookback_h", 4))
    recent_ids = {i for i, day in state.get("ids", {}).items()
                  if day >= (now - timedelta(days=7)).date().isoformat()}
    cands = []
    for d in deals:
        try:
            t = datetime.fromisoformat(d.get("posted_at", ""))
        except ValueError:
            continue
        if t < since or d.get("id") in recent_ids or not d.get("img") or not link(d):
            continue
        if "-style" in (d.get("title_en", "") + d.get("title_he", "")).lower():
            continue  # knockoffs stay off WhatsApp, like Instagram
        score = d.get("pop") or num(d.get("reviews")) or num(d.get("sold"))
        score *= 1 + num(d.get("discount")) / 100
        cands.append((score, d))
    if not cands:
        return None
    return max(cands, key=lambda c: c[0])[1]


def text(d):
    price = num(d.get("price"))
    lines = [f"*{name(d)}*"]
    if price:
        p = f"💰 ${price:g} (בערך ₪{round(price * fx())})"
        if num(d.get("discount")):
            p += f" · {int(num(d['discount']))}% הנחה"
        lines.append(p)
    r = str(d.get("rating") or "")
    if r.endswith("%"):
        lines.append(f"👍 {r} שביעות רצון" + (f" · {d['sold']} נמכרו" if d.get("sold") else ""))
    elif r:
        lines.append(f"⭐ {r} מתוך 5" + (f" · {d['reviews']} ביקורות" if d.get("reviews") else ""))
    lines.append("🚚 משלוח חינם" if d.get("store") == "amazon" else "🚚 משלוח לארץ")
    lines += ["", f"👉 {link(d, short=True)}", "", "עוד דילים כל היום:", "✈️ טלגרם: t.me/topildeals", "🌐 באתר: israelideals.com"]
    return "\n".join(lines)


def tg(method, **data):
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}", data=data, timeout=30)
    print(method, r.status_code, r.text[:120])
    return r.ok


def send(d, label):
    tg("sendPhoto", chat_id=OWNER, photo=d["img"],
       caption=f"📲 וואטסאפ {label}: לחיצה ארוכה על התמונה > שיתוף > וואטסאפ > הערוץ")
    tg("sendMessage", chat_id=OWNER, text=text(d), disable_web_page_preview="true")


def main(cmd):
    if not CFG.get("enabled") or not OWNER:
        print("wa_digest: off")
        return
    state = load_state()
    now = datetime.now(timezone.utc)
    il = now.astimezone(IL)
    if cmd == "preview":
        d = pick(state, now) or pick(state, now + timedelta(hours=0))
        if d:
            send(d, "(בדיקה)")
        return
    slot = next((h for h in CFG.get("hours", []) if h <= il.hour < h + 2), None)
    if slot is None:
        return
    key = f"{il.date().isoformat()}-{slot}"
    if key in state["sent"]:
        return
    d = pick(state, now)
    if not d:
        print("wa_digest: nothing new for", key)
        return
    send(d, f"{slot}:00")
    state["sent"][key] = d["id"]
    state.setdefault("ids", {})[d["id"]] = il.date().isoformat()
    cut = (il - timedelta(days=14)).date().isoformat()
    state["sent"] = {k: v for k, v in state["sent"].items() if k[:10] >= cut}
    state["ids"] = {k: v for k, v in state["ids"].items() if v >= cut}
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tick")
