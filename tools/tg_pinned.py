"""Show the channel's top pinned message id (no secrets printed)."""
import os, requests
tok = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or os.getenv("TG_TOKEN")
chat = os.getenv("TELEGRAM_CHAT_ID") or "@ilamazondeals"
r = requests.get(f"https://api.telegram.org/bot{tok}/getChat", params={"chat_id": chat}, timeout=20).json()
pm = (r.get("result") or {}).get("pinned_message") or {}
print("PINNED_TOP", pm.get("message_id"), (pm.get("caption") or pm.get("text") or "")[:60].replace("\n", " "), "ok" if r.get("ok") else r)
