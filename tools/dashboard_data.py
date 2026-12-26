"""Collect channel, site and commission numbers into data/dashboard.json (run on request by Matt)."""
import collections, datetime as dt, json, os, sys, time
from pathlib import Path
import requests
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
D = ROOT / "data"
now = dt.datetime.now(dt.timezone.utc)
out = {"generated_at": now.isoformat()}
il = lambda s: (dt.datetime.fromisoformat(s.replace("Z", "+00:00")) + dt.timedelta(hours=2)).date().isoformat()

# Telegram
tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
subs = None
try:
    subs = requests.get(f"https://api.telegram.org/bot{tok}/getChatMemberCount", params={"chat_id": chat}, timeout=30).json().get("result")
except Exception as e:
    print("tg err", e)
hist_f = D / "subs_history.json"
hist = json.loads(hist_f.read_text()) if hist_f.exists() else []
if subs is not None:
    hist = [h for h in hist if h["date"] != il(now.isoformat())] + [{"date": il(now.isoformat()), "subs": subs}]
    hist_f.write_text(json.dumps(hist, indent=0))
st = json.loads((D / "state.json").read_text())
ent = st.get("giveaway_entries", {})
refs = st.get("giveaway_refs", {})
out["telegram"] = {
    "subscribers": subs, "subs_history": hist,
    "giveaway_entries": len(ent),
    "entries_by_day": sorted(collections.Counter(il(v["at"]) for v in ent.values() if v.get("at")).items()),
    "entries_via": dict(collections.Counter(v.get("via", "?") for v in ent.values())),
    "referral_links": len(refs), "referral_joins": sum(len(r.get("joined", [])) for r in refs.values()),
    "winner_chosen": bool(st.get("giveaway_winner")),
}

# Posts (website store keeps the full history)
deals = json.loads((D / "site_deals.json").read_text())
removed = set(json.loads((D / "site_removed.json").read_text())) if (D / "site_removed.json").exists() else set()
deals = [d for d in deals if d.get("posted_at") and d["id"] not in removed]
out["posts"] = {
    "total": len(deals),
    "by_day": sorted(collections.Counter(il(d["posted_at"]) for d in deals).items()),
    "by_store": dict(collections.Counter(d["store"] for d in deals)),
    "by_theme": dict(collections.Counter(d.get("theme", "other") for d in deals).most_common()),
    "ships_from_israel": sum(1 for d in deals if d.get("il")),
    "first": min(d["posted_at"] for d in deals)[:10],
}

# Instagram
try:
    import instagram as ig
    c, b = ig.get(f"https://graph.facebook.com/{ig.V}/{ig.ig_id()}", fields="username,followers_count,media_count")
    out["instagram"] = {"followers": b.get("followers_count"), "posts": b.get("media_count")} if c == 200 else {"error": str(b)[:120]}
except Exception as e:
    out["instagram"] = {"error": str(e)[:120]}

# AliExpress commissions (amounts come back in cents)
rows = {}
try:
    import aliexpress as a
    start = dt.datetime(2026, 11, 10)
    end = dt.datetime.utcnow() + dt.timedelta(hours=8)
    for stt in ("Payment Completed", "Buyer Confirmed Receipt", "Completed Settlement", "Invalid"):
        t = start
        while t < end:
            t2 = min(t + dt.timedelta(days=7), end)
            page = 1
            for attempt in range(6):  # retries a failed call (a partial fetch once dropped 16 orders, Dec 26) and pages past 50
                try:
                    r = a.call("aliexpress.affiliate.order.list", start_time=t.strftime("%Y-%m-%d %H:%M:%S"), end_time=t2.strftime("%Y-%m-%d %H:%M:%S"),
                               status=stt, page_no=page, page_size=50,
                               fields="order_id,paid_time,paid_amount,estimated_paid_commission,product_title,order_status")
                    res = (r or {}).get("result") or r or {}
                    got = ((res.get("orders") or {}).get("order")) or []
                    for o in got:
                        rows[o["order_id"]] = o
                    if len(got) < 50:
                        break
                    page += 1
                except Exception as e:
                    if "empty" in str(e).lower() or "no result" in str(e).lower():
                        break
                    time.sleep(3)
            t = t2
            time.sleep(1.2)
except Exception as e:
    print("ali err", e)
cents = lambda x: round(float(x or 0) / 100, 2)
items = [{"date": (o.get("paid_time") or "")[:10], "status": o.get("order_status"), "sale": cents(o.get("paid_amount")),
          "commission": cents(o.get("estimated_paid_commission")), "title": (o.get("product_title") or "")[:60]} for o in rows.values()]
items.sort(key=lambda x: x["date"])
valid = [i for i in items if i["status"] != "Invalid"]
byday = collections.defaultdict(lambda: [0, 0.0, 0.0])
for i in valid:
    b = byday[i["date"]]; b[0] += 1; b[1] += i["sale"]; b[2] += i["commission"]
out["aliexpress"] = {
    "items": len(valid), "sales": round(sum(i["sale"] for i in valid), 2), "commission": round(sum(i["commission"] for i in valid), 2),
    "settled": round(sum(i["commission"] for i in valid if i["status"] == "Completed Settlement"), 2),
    "invalid_items": len(items) - len(valid),
    "by_status": dict(collections.Counter(i["status"] for i in items)),
    "by_day": [[d, n, round(s, 2), round(c, 2)] for d, (n, s, c) in sorted(byday.items())],
    "orders": items,
}
out["amazon"] = {"connected": False, "note": "Amazon Associates has no reporting API for this account; numbers are entered by hand."}
man = D / "amazon_manual.json"
if man.exists():
    out["amazon"].update(json.loads(man.read_text()))
(D / "dashboard.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
print(json.dumps({k: v for k, v in out.items() if k not in ("posts",)}, ensure_ascii=False)[:1500])
