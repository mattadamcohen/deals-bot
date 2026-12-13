"""Build the israelideals.com site from what the bot posted to Telegram.
  python tools/site_build.py            -> site/dist/ (index.html, CNAME, logo)
Keeps a rolling store in data/site_deals.json (posts.json only holds the last 40):
deals expire after SITE_DAYS, and anything deleted from the Telegram channel is dropped.
"""
import json, re, shutil, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bot

SITE = ROOT / "site"
DIST = SITE / "dist"
STORE = ROOT / "data" / "site_deals.json"
REMOVED = ROOT / "data" / "site_removed.json"
SITE_DAYS = bot.CONFIG.get("site_days", 14)
DOMAIN = bot.CONFIG.get("site_domain", "israelideals.com")
THEMES = {"tech", "home", "kitchen", "kids", "fashion", "beauty", "sport", "car"}


def load(p, d):
    try:
        return json.loads(p.read_text())
    except Exception:
        return d


def num(s):
    s = re.sub(r"[^0-9.]", "", str(s or "").replace(",", ""))
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def slim(p):
    store = "aliexpress" if p.get("store") == "aliexpress" or str(p.get("asin", "")).startswith("ali-") else \
        "ksp" if p.get("store") == "ksp" or str(p.get("asin", "")).startswith("ksp-") else "amazon"
    th = bot.theme_of(p.get("category_slug"), p.get("category_en"), p.get("title"))
    sold, reviews = num(p.get("sold")), num(p.get("reviews"))
    return {
        "id": p["asin"], "store": store, "theme": th if th in THEMES else "other",
        "title_he": p.get("title_he") or p.get("title", ""), "title_en": p.get("title", ""),
        "price": p.get("price", ""), "was": p.get("was", ""), "discount": p.get("discount", ""),
        "rating": p.get("rating", ""), "reviews": p.get("reviews", ""), "sold": p.get("sold", ""),
        # "most purchased": AliExpress gives units sold; Amazon gives no sales count, so its review count stands in
        "pop": sold if store == "aliexpress" else reviews,
        "img": p.get("site_image") or p.get("image", ""), "link": p.get("link") or (f"https://www.amazon.com/dp/{p['asin']}?tag={bot.AMAZON_TAG}" if store == "amazon" else ""), "posted_at": p.get("posted_at", ""),
        "il": bool(p.get("ships_il")),
        "msg": [p.get("message_id")] + list(p.get("album_ids") or []),
    }


ALIVE = ROOT / "data" / "tg_alive.json"  # Telegram post checks: {message_id: "gone" | last-checked ISO time}


def gone_posts(deals):
    """Message ids deleted from the channel (Matt, Dec 13), from Telegram's public post page.
    Rechecks each live post every few hours (newer posts more often), at most ~250 lookups a run."""
    import requests
    from concurrent.futures import ThreadPoolExecutor
    chan = (bot.CONFIG.get("channel_username") or "ilamazondeals").lstrip("@")
    seen = load(ALIVE, {})
    now = datetime.now(timezone.utc)
    todo = []
    for d in deals:
        m = next((str(x) for x in d["msg"] if x), None)
        if not m or seen.get(m) == "gone":
            continue
        age_h = (now - datetime.fromisoformat(d["posted_at"])).total_seconds() / 3600 if d["posted_at"] else 999
        every = 1 if age_h < 48 else 6
        last = seen.get(m)
        if not last or (now - datetime.fromisoformat(last)).total_seconds() / 3600 >= every:
            todo.append((last or "", m))
    todo = [m for _, m in sorted(todo)[:250]]

    def check(m):
        try:
            r = requests.get(f"https://t.me/{chan}/{m}?embed=1&mode=tme", timeout=15,
                             headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                return m, None
            t = r.text
            if "tgme_widget_message_error" in t or "Post not found" in t:
                return m, "gone"
            return m, ("alive" if "tgme_widget_message_text" in t or "tgme_widget_message_photo" in t
                       or "tgme_widget_message_grouped" in t or "tgme_widget_message_video" in t else None)
        except Exception:
            return m, None

    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(check, todo))
    stamp = now.isoformat(timespec="minutes")
    gone = 0
    for m, st in res:
        if st == "gone":
            seen[m] = "gone"
            gone += 1
        elif st == "alive":
            seen[m] = stamp
    ALIVE.write_text(json.dumps(seen))
    print(f"telegram check: {len(todo)} posts looked up, {gone} newly deleted, "
          f"{sum(1 for v in seen.values() if v == 'gone')} deleted in all")
    return {m for m, v in seen.items() if v == "gone"}


def main():
    posts = load(ROOT / "data" / "posts.json", [])
    store = {d["id"]: d for d in load(STORE, [])}
    for p in posts:
        if p.get("asin") and p.get("image"):
            d = slim(p)
            if d["link"]:
                store[p["asin"]] = d
    cutoff = (datetime.now(timezone.utc) - timedelta(days=SITE_DAYS)).isoformat()
    removed = set(str(x) for x in load(REMOVED, []))
    deals = [d for d in store.values()
             if d["posted_at"] >= cutoff and not removed & {str(m) for m in d["msg"] if m} and d["id"] not in removed]
    try:
        gone = gone_posts(deals)
        deals = [d for d in deals if not gone & {str(m) for m in d["msg"] if m}]
    except Exception as e:
        print("telegram check failed:", e)
    deals.sort(key=lambda d: d["posted_at"], reverse=True)
    STORE.write_text(json.dumps(deals, ensure_ascii=False, indent=0))

    rate = bot.usd_ils() or load(ROOT / "data" / "fx.json", {}).get("rate") or 3.65
    pub = [{k: v for k, v in d.items() if k != "msg"} for d in deals]
    # filter facets (Nov 30): gender, brand and product type, worked out from the English title
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import ig_promo as facets
        for d in pub:
            t = (d.get("title_en") or "").lower()
            d["g"] = "men" if re.search(r"\bmen'?s\b|\bmens\b|\bfor men\b", t) else \
                     "women" if re.search(r"\bwomen'?s\b|\bwomens\b|\bladies\b|\bfor women\b", t) else ""
            d["b"] = facets.brand_of(d) or ""
            k = facets.kind_of(d)
            d["k"] = "" if k.startswith("other") else k
    except Exception as e:
        print("facets failed:", e)
    html = (SITE / "template.html").read_text()
    html = html.replace("/*DATA*/", "const PRODUCTS = " + json.dumps(pub, ensure_ascii=False) + ";")
    html = html.replace("/*RATE*/", str(round(rate, 4)))
    html = html.replace("/*BUILT*/", datetime.now(timezone.utc).isoformat(timespec="minutes"))
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    (DIST / "index.html").write_text(html)
    (DIST / "CNAME").write_text(DOMAIN + "\n")
    shutil.copy(ROOT / "assets" / "ilamazondeals-logo.png", DIST / "logo.png")
    if (ROOT / "data" / "site_img").exists():  # photos kept from Telegram (KSP), served from our own domain
        shutil.copytree(ROOT / "data" / "site_img", DIST / "img")
    print(f"site: {len(pub)} deals, rate {rate}, -> {DIST}")


if __name__ == "__main__":
    main()
