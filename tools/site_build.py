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


STATIC_CARDS = 60  # deals written straight into the HTML so Google can read them (Dec 13); JS redraws on load
CATS_HE = {"tech": "טק וגיימינג", "home": "לבית", "kitchen": "מטבח", "kids": "ילדים וצעצועים", "fashion": "אופנה",
           "beauty": "יופי וטיפוח", "sport": "ספורט וטבע", "car": "לרכב", "other": "עוד"}


def h(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def shekel(price, rate):
    v = num(price)
    return v if "₪" in str(price) else round(v * rate)


def static_card(d, rate):
    store = {"amazon": "<i>a</i> Amazon", "ksp": "KSP"}.get(d["store"], "AliExpress")
    now, was = shekel(d["price"], rate), shekel(d.get("was"), rate) if d.get("was") else 0
    off = int(num(d.get("discount")) or 0)
    title = d.get("title_he") or d.get("title_en") or ""
    meta = ""
    if d.get("rating"):
        meta += f'{"⭐" if d["store"] == "amazon" else "👍"} <b dir="ltr">{h(d["rating"])}</b>'
    if d.get("sold"):
        meta += f' 🔥 <b dir="ltr">{h(d["sold"])}+</b> נמכרו'
    elif d.get("reviews"):
        meta += f' <b dir="ltr">{h(d["reviews"])}</b> ביקורות'
    return (f'<article class="card"><a class="img" href="{h(d["link"])}" target="_blank" rel="noopener sponsored">'
            f'<img src="{h(d["img"])}" alt="{h(title)}" loading="lazy" width="400" height="400">'
            f'<span class="badge b-store {h(d["store"])}">{store}</span>'
            + (f'<span class="badge b-off" dir="ltr">-{off}%</span>' if off >= 10 else "") +
            f'</a><div class="body"><h3 class="t">{h(title)}</h3>'
            f'<div class="price"><span class="now" dir="ltr">₪{now:,}</span>'
            + (f'<span class="was" dir="ltr">₪{was:,}</span>' if was > now else "") +
            f'</div><div class="meta">{meta}</div><div class="ship">🇮🇱 משלוח לארץ</div>'
            f'<a class="buy" href="{h(d["link"])}" target="_blank" rel="noopener sponsored">לצפייה בדיל ←</a></div></article>')


def seo_blocks(deals, rate, built):
    """Static deal cards, JSON-LD, and the head tags Google reads (Dec 13, SEO step 1)."""
    top = deals[:STATIC_CARDS]
    cards = "".join(static_card(d, rate) for d in top)
    items = []
    for n, d in enumerate(top, 1):
        items.append({"@type": "ListItem", "position": n, "item": {
            "@type": "Product", "name": (d.get("title_he") or d.get("title_en") or "")[:150], "image": d["img"],
            "offers": {"@type": "Offer", "price": str(shekel(d["price"], rate)), "priceCurrency": "ILS",
                       "availability": "https://schema.org/InStock", "url": d["link"],
                       "seller": {"@type": "Organization", "name": {"amazon": "Amazon", "ksp": "KSP"}.get(d["store"], "AliExpress")}}}})
    ld = [{"@context": "https://schema.org", "@type": "WebSite", "name": "IL Deals", "url": f"https://{DOMAIN}/", "inLanguage": "he"},
          {"@context": "https://schema.org", "@type": "Organization", "name": "IL Deals", "url": f"https://{DOMAIN}/",
           "logo": f"https://{DOMAIN}/logo.png", "sameAs": ["https://t.me/ilamazondeals", "https://www.instagram.com/ilamazondeals/"]},
          {"@context": "https://schema.org", "@type": "ItemList", "name": "הדילים החמים של היום", "itemListElement": items}]
    head = (f'<link rel="canonical" href="https://{DOMAIN}/">\n<meta name="robots" content="index, follow, max-image-preview:large">\n'
            + "".join(f'<script type="application/ld+json">{json.dumps(x, ensure_ascii=False)}</script>\n' for x in ld))
    themes = sorted({d["theme"] for d in deals}, key=lambda t: list(CATS_HE).index(t) if t in CATS_HE else 99)
    seo_text = ('<section class="seo-about wrap"><h2>דילים מאמזון, אליאקספרס ו-KSP עם משלוח לישראל</h2>'
                '<p>IL Deals מוצאים כל יום את רבי המכר והמבצעים הכי משתלמים מאמזון, אליאקספרס ו-KSP, '
                'רק מוצרים שנשלחים לישראל, עם מחירים בשקלים. בדף יש ' + str(len(deals)) + ' דילים פעילים מ-14 הימים האחרונים בקטגוריות: '
                + ", ".join(CATS_HE[t] for t in themes if t in CATS_HE) + '. '
                'הדילים החדשים מתפרסמים קודם בערוץ הטלגרם שלנו: <a href="https://t.me/ilamazondeals">t.me/ilamazondeals</a>.</p></section>')
    return head, cards, seo_text


def write_extras(built):
    (DIST / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: https://{DOMAIN}/sitemap.xml\n")
    (DIST / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f'<url><loc>https://{DOMAIN}/</loc><lastmod>{built[:10]}</lastmod><changefreq>hourly</changefreq><priority>1.0</priority></url>\n'
        '</urlset>\n')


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
    built = datetime.now(timezone.utc).isoformat(timespec="minutes")
    html = html.replace("/*BUILT*/", built)
    head, cards, seo_text = seo_blocks(deals, rate, built)
    html = html.replace("</head>", head + "</head>", 1)
    html = html.replace('<div class="grid" id="grid"></div>', f'<div class="grid" id="grid">{cards}</div>', 1)
    html = html.replace('<h1 data-i="h1"></h1>', '<h1 data-i="h1">הדילים <em>הכי חמים</em><br>מאמזון ואליאקספרס</h1>', 1)
    html = html.replace('<p data-i="sub"></p>', '<p data-i="sub">רבי מכר שנבחרו בקפידה, עם משלוח לישראל ומחירים בשקלים. מתעדכן כל יום.</p>', 1)
    html = html.replace('<div class="toast" id="toast"></div>', seo_text + '<div class="toast" id="toast"></div>', 1)
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    (DIST / "index.html").write_text(html)
    (DIST / "CNAME").write_text(DOMAIN + "\n")
    shutil.copy(ROOT / "assets" / "ilamazondeals-logo.png", DIST / "logo.png")
    write_extras(built)
    for f in (SITE / "static").glob("*"):  # files served as-is at the site root (e.g. Google Search Console verification)
        shutil.copy(f, DIST / f.name)
    if (ROOT / "data" / "site_img").exists():  # photos kept from Telegram (KSP), served from our own domain
        shutil.copytree(ROOT / "data" / "site_img", DIST / "img")
    print(f"site: {len(pub)} deals, rate {rate}, -> {DIST}")


if __name__ == "__main__":
    main()
