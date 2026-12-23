"""Split data/dashboard.json into the JSON row files the IL Deals dashboard artifact reads (out/dash/*.json)."""
import collections, json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
d = json.loads((ROOT / "data" / "dashboard.json").read_text())
o = ROOT / "out" / "dash"; o.mkdir(parents=True, exist_ok=True)
t, p, a, ig = d["telegram"], d["posts"], d["aliexpress"], d.get("instagram", {})
kf = ROOT / "data" / "ksp_manual.json"
ksp = json.loads(kf.read_text()) if kf.exists() else {}
af = ROOT / "data" / "amazon_manual.json"
amz = json.loads(af.read_text()) if af.exists() else {}
THEME_HE = {"fashion": "Fashion", "tech": "Tech", "home": "Home & kitchen", "kids": "Kids & toys", "beauty": "Beauty",
            "sports": "Sports & outdoor", "other": "Other"}
files = {
 "kpi": [{"subscribers": t["subscribers"], "ig_followers": ig.get("followers"), "ig_posts": ig.get("posts"),
          "posts_total": p["total"], "posts_since": p["first"], "ships_il": p["ships_from_israel"],
          "ali_items": a["items"], "ali_sales": a["sales"], "ali_commission": a["commission"], "ali_settled": a["settled"],
          "ali_invalid": a["invalid_items"], "giveaway_entries": t["giveaway_entries"],
          "referral_links": t["referral_links"], "referral_joins": t["referral_joins"],
          "amz_clicks": d.get("amazon", {}).get("clicks"), "amz_items": d.get("amazon", {}).get("items_ordered"),
          "amz_revenue": d.get("amazon", {}).get("revenue"), "amz_commission": d.get("amazon", {}).get("commission"),
          "amz_as_of": d.get("amazon", {}).get("as_of"),
          "amz_cc_commission": amz.get("commission_creator_connections", 0),
          "amz_std_commission": amz.get("commission_standard", amz.get("commission")),
          "amz_shipped_items": amz.get("items_shipped"), "amz_shipped_revenue": amz.get("shipped_revenue"),
          "ksp_orders": ksp.get("orders"), "ksp_sales": ksp.get("sales"), "ksp_commission": ksp.get("commission"),
          "ksp_as_of": ksp.get("as_of"), "updated": d["generated_at"][:16].replace("T", " ") + " UTC"}],
 "subs": [{"date": h["date"], "subscribers": h["subs"]} for h in t["subs_history"]],
 "entries": [{"date": k, "entries": v} for k, v in t["entries_by_day"]],
 "posts_daily": [{"date": k, "posts": v} for k, v in p["by_day"]],
 "themes": [{"category": THEME_HE.get(k, k.title()), "posts": v} for k, v in p["by_theme"].items()],
 "stores": [{"store": {"amazon": "Amazon", "ksp": "KSP"}.get(k, "AliExpress"), "posts": v} for k, v in p["by_store"].items()],
 "ali_daily": [{"date": r[0], "items": r[1], "sales": r[2], "commission": r[3]} for r in a["by_day"]],
 "ali_orders": [{"n": i + 1, "date": r["date"], "status": "Cancelled" if r["status"] == "Invalid" else r["status"],
                 "product": r["title"], "sale": r["sale"], "commission": r["commission"]} for i, r in enumerate(reversed(a["orders"]))],
}
for k, v in files.items():
    (o / f"{k}.json").write_text(json.dumps(v, ensure_ascii=False))
print({k: len(v) for k, v in files.items()})
