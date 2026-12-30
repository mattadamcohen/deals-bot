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
        "img": p.get("site_image") or p.get("image", ""), "link": (f"https://www.amazon.com/dp/{p['asin']}?tag={bot.AMAZON_TAG}" if store == "amazon" and p.get("asin") else p.get("link") or ""), "posted_at": p.get("posted_at", ""),
        "il": bool(p.get("ships_il")),
        "msg": [p.get("message_id")] + list(p.get("album_ids") or []),
    } if store != "amazon" else amazon_safe(p, store, th, sold, reviews)


def amazon_safe(p, store, th, sold, reviews):
    """Amazon (Dec 23, after the Associates review): no stored prices, discounts, ratings or review counts on the site.
    They go stale, and Amazon's policy wants live data, so the card sends people to Amazon for the current price."""
    return {
        "id": p["asin"], "store": store, "theme": th if th in THEMES else "other",
        "title_he": p.get("title_he") or p.get("title", ""), "title_en": p.get("title", ""),
        "price": "", "was": "", "discount": "", "rating": "", "reviews": "", "sold": "", "pop": 0,
        "img": p.get("site_image") or p.get("image", ""),
        "link": f"https://www.amazon.com/dp/{p['asin']}?tag={bot.AMAZON_TAG}",
        "posted_at": p.get("posted_at", ""), "il": bool(p.get("ships_il")),
        "msg": [p.get("message_id")] + list(p.get("album_ids") or []),
    }


ALIVE = ROOT / "data" / "tg_alive.json"  # Telegram post checks: {message_id: "gone" | last-checked ISO time}


def gone_posts(deals):
    """Message ids deleted from the channel (Matt, Dec 13), from Telegram's public post page.
    Rechecks each live post every few hours (newer posts more often), at most ~250 lookups a run."""
    import requests
    from concurrent.futures import ThreadPoolExecutor
    chan = (bot.CONFIG.get("channel_username") or "topildeals").lstrip("@")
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


def product_extra(d):
    """True extra fields for Google (Dec 14): a description and the brand when we know it.
    No shipping, returns or ratings: we're not the seller and the ratings belong to the store."""
    out = {"description": (d.get("title_en") or d.get("title_he") or "")[:300]}
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import ig_promo
        b = ig_promo.brand_of(d)
        if b:
            out["brand"] = {"@type": "Brand", "name": b}
    except Exception:
        pass
    return out


def ld_item(n, d, rate, seller=False):
    """One ItemList entry. Google needs offers/review/aggregateRating on every Product (Search Console, Dec 30),
    so items we show without a price (Amazon) go in as a plain listed page, not a Product."""
    name = (d.get("title_he") or d.get("title_en") or "")[:150]
    price = shekel(d["price"], rate)
    if not price:
        return {"@type": "ListItem", "position": n, "name": name, "url": d["link"], "image": d["img"]}
    offer = {"@type": "Offer", "price": str(price), "priceCurrency": "ILS",
             "availability": "https://schema.org/InStock", "url": d["link"]}
    if seller:
        offer["seller"] = {"@type": "Organization", "name": {"amazon": "Amazon", "ksp": "KSP"}.get(d["store"], "AliExpress")}
    return {"@type": "ListItem", "position": n, "item": {"@type": "Product", **product_extra(d), "name": name,
                                                         "image": d["img"], "offers": offer}}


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
            + (f'<div class="price"><span class="now" dir="ltr">₪{now:,}</span>'
               + (f'<span class="was" dir="ltr">₪{was:,}</span>' if was > now else "") + '</div>'
               if now else '<div class="price"><span class="now">למחיר העדכני באמזון</span></div>') +
            f'<div class="meta">{meta}</div><div class="ship">🇮🇱 משלוח לארץ</div>'
            f'<a class="buy" href="{h(d["link"])}" target="_blank" rel="noopener sponsored">לצפייה בדיל ←</a></div></article>')


def seo_blocks(deals, rate, built):
    """Static deal cards, JSON-LD, and the head tags Google reads (Dec 13, SEO step 1)."""
    top = deals[:STATIC_CARDS]
    cards = "".join(static_card(d, rate) for d in top)
    items = []
    for n, d in enumerate(top, 1):
        items.append(ld_item(n, d, rate, seller=True))
    ld = [{"@context": "https://schema.org", "@type": "WebSite", "name": "IL Deals", "url": f"https://{DOMAIN}/", "inLanguage": "he"},
          {"@context": "https://schema.org", "@type": "Organization", "name": "IL Deals", "url": f"https://{DOMAIN}/",
           "logo": f"https://{DOMAIN}/logo.png", "sameAs": ["https://t.me/topildeals", "https://www.instagram.com/topildeals/"]},
          {"@context": "https://schema.org", "@type": "ItemList", "name": "הדילים החמים של היום", "itemListElement": items}]
    head = (f'<link rel="canonical" href="https://{DOMAIN}/">\n<meta name="robots" content="index, follow, max-image-preview:large">\n'
            + "".join(f'<script type="application/ld+json">{json.dumps(x, ensure_ascii=False)}</script>\n' for x in ld))
    themes = sorted({d["theme"] for d in deals}, key=lambda t: list(CATS_HE).index(t) if t in CATS_HE else 99)
    seo_text = ('<section class="seo-about wrap"><h2>דילים מאמזון, אליאקספרס ו-KSP עם משלוח לישראל</h2>'
                '<p>IL Deals מוצאים כל יום את רבי המכר והמבצעים הכי משתלמים מאמזון, אליאקספרס ו-KSP, '
                'רק מוצרים שנשלחים לישראל, עם מחירים בשקלים. בדף יש ' + str(len(deals)) + ' דילים פעילים מ-' + str(SITE_DAYS) + ' הימים האחרונים בקטגוריות: '
                + ", ".join(CATS_HE[t] for t in themes if t in CATS_HE) + '. '
                'הדילים החדשים מתפרסמים קודם בערוץ הטלגרם שלנו: <a href="https://t.me/topildeals">t.me/topildeals</a>.</p>'
                + cat_nav() + '</section>')
    return head, cards, seo_text


CAT_PAGES = {  # SEO step 2 (Dec 13): one page per category, Hebrew title and intro written for the search
    "tech": ("גאדג׳טים וטק", "דילים על גאדג׳טים, טק וגיימינג מאמזון ואליאקספרס עם משלוח לישראל",
             "אוזניות, מטענים, אביזרים לטלפון, גיימינג ובית חכם: רבי המכר של אמזון, אליאקספרס ו-KSP במחירים הכי טובים שמצאנו."),
    "home": ("לבית", "דילים לבית מאמזון ואליאקספרס עם משלוח לישראל",
             "פתרונות אחסון, תאורה, ניקיון ושדרוגים קטנים לבית, רבי מכר במחירים משתלמים עם משלוח לישראל."),
    "kitchen": ("מטבח", "דילים למטבח: גאדג׳טים וכלי מטבח מאמזון ואליאקספרס",
                "כלי בישול, גאדג׳טים חכמים ומכשירי מטבח קטנים, מוצרים עם דירוג גבוה שנשלחים לישראל."),
    "kids": ("ילדים וצעצועים", "צעצועים ומשחקים לילדים במבצע מאמזון, אליאקספרס ו-KSP",
             "לגו, משחקי הרכבה, צעצועי STEM ומתנות לילדים בכל הגילאים, במחירים בשקלים ועם משלוח לישראל."),
    "fashion": ("אופנה", "אופנה במבצע: ג׳ינסים, מעילים ונעליים של מותגים מאמזון",
                "ביגוד ונעליים של מותגים מובילים כמו Levi's, Columbia, Nike, Under Armour ו-Tommy Hilfiger, לגברים ולנשים, עם משלוח לישראל."),
    "beauty": ("יופי וטיפוח", "דילים ליופי וטיפוח מאמזון ואליאקספרס עם משלוח לישראל",
               "טיפוח עור ושיער, מכשירי טיפוח ומוצרי יופי פופולריים במחירים משתלמים."),
    "sport": ("ספורט וטבע", "דילים לספורט, כושר וטיולים מאמזון ואליאקספרס",
              "ציוד כושר, ביגוד ספורט, קמפינג וטיולים: רבי מכר שנשלחים לישראל."),
    "car": ("לרכב", "אביזרים לרכב במבצע מאמזון ואליאקספרס עם משלוח לישראל",
            "מחזיקי טלפון, מטענים, ניקוי ואחסון לרכב, מוצרים קטנים ושימושיים במחירים נמוכים."),
}
CAT_MAX = 120
TG_SVG = ('<svg width="18" height="18" viewBox="0 0 24 24" fill="#fff"><path d="M21.9 4.3 18.6 20c-.2 1.1-.9 1.4-1.8.9l-5-3.7-2.4 2.3c-.3.3-.5.5-1 .5l.4-5.1 9.3-8.4c.4-.4-.1-.6-.6-.2L6 13.6l-5-1.6c-1.1-.3-1.1-1.1.2-1.6L20.5 3c.9-.3 1.7.2 1.4 1.3z"/></svg>')


def cat_nav(current=None, prefix="/"):
    return ('<nav class="catnav">' + "".join(
        f'<a href="{prefix}c/{k}/"{" class=on" if k == current else ""}>{v[0]}</a>' for k, v in CAT_PAGES.items()) + "</nav>")


def list_page(path, name, title, intro, ds, rate, css, nav):
    """One static listing page (category / brand / guide) at /<path>/."""
    url = f"https://{DOMAIN}/{path}/"
    prices = sorted(v for v in (shekel(d["price"], rate) for d in ds) if v)
    desc = (f"{len(ds)} דילים פעילים: {name}" + (f", החל מ-₪{prices[0]:,}" if prices else "") + f". {intro}")[:300]
    items = [ld_item(n, d, rate) for n, d in enumerate(ds[:60], 1)]
    ld = [{"@context": "https://schema.org", "@type": "ItemList", "name": title, "url": url, "itemListElement": items},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "IL Deals", "item": f"https://{DOMAIN}/"},
              {"@type": "ListItem", "position": 2, "name": name, "item": url}]}]
    page = f"""<!DOCTYPE html>
<html lang="he" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{h(title)} | IL Deals</title>
<meta name="description" content="{h(desc)}">
<link rel="canonical" href="{url}"><meta name="robots" content="index, follow, max-image-preview:large">
<meta property="og:title" content="{h(title)}"><meta property="og:description" content="{h(desc)}">
<meta property="og:url" content="{url}"><meta property="og:image" content="{h(ds[0]['img'])}"><meta property="og:locale" content="he_IL">
<link rel="icon" href="/logo.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Heebo:wght@400;500;700;900&display=swap" rel="stylesheet">
{"".join(f'<script type="application/ld+json">{json.dumps(x, ensure_ascii=False)}</script>' for x in ld)}
<style>{css}
.catnav{{display:flex;gap:8px;overflow-x:auto;padding:12px 16px}}.catnav a{{white-space:nowrap;padding:7px 14px;border-radius:999px;background:rgba(255,255,255,.08);color:#e8edf7;text-decoration:none;font-size:14px}}.catnav a.on{{background:#ffd23f;color:#111}}
.crumbs{{padding:10px 16px 0;font-size:13px;color:#aeb8d0}}.crumbs a{{color:#ffd23f}}
.cat-hero{{padding:6px 16px 4px}}.cat-hero h1{{font-size:24px;line-height:1.25;margin:6px 0}}.cat-hero p{{color:#aeb8d0;font-size:14px;line-height:1.6;margin:0 0 6px}}
.tgband{{margin:14px 16px;padding:14px;border-radius:16px;background:#1d4ed8;color:#fff;display:flex;gap:10px;align-items:center;justify-content:space-between}}.tgband a{{background:#ffd23f;color:#111;font-weight:700;padding:8px 14px;border-radius:999px;text-decoration:none;white-space:nowrap}}
.seo-about .catnav{{padding:10px 0 0;flex-wrap:wrap}}.catnav a{{display:inline-block;line-height:1.3}}
.quick{{padding:0 16px}}.quick .row{{display:flex;gap:8px;overflow-x:auto;align-items:center;padding:4px 0}}.quick .lbl{{color:#aeb8d0;font-size:13px;white-space:nowrap}}
.quick a{{white-space:nowrap;padding:6px 12px;border-radius:999px;background:rgba(255,255,255,.08);color:#e8edf7;text-decoration:none;font-size:13px}}.quick a.gift{{background:rgba(255,210,63,.16);color:#ffd23f}}
</style></head><body>
<header class="top"><div class="top-in">
  <a class="brand" href="/"><img src="/logo.png" alt="IL Deals"><div>IL Deals<small>דילים עם משלוח לישראל</small></div></a>
  <a class="tg-btn" href="https://t.me/topildeals" target="_blank" rel="noopener">{TG_SVG}<span>הצטרפו לערוץ</span></a>
</div></header>
<div class="crumbs"><a href="/">IL Deals</a> › {h(name)}</div>
<section class="cat-hero"><h1>{h(title)}</h1><p>{h(intro)} {len(ds)} דילים פעילים מ-{SITE_DAYS} הימים האחרונים, מעודכן כל יום.</p></section>
{nav}
<!--QUICKNAV-->
<div class="tgband"><span>🎁 הדילים החדשים עולים קודם בערוץ הטלגרם</span><a href="https://t.me/topildeals" target="_blank" rel="noopener">להצטרפות</a></div>
<main class="wrap"><div class="grid">{"".join(static_card(d, rate) for d in ds)}</div>
<p style="text-align:center;margin:20px 0"><a class="buy" style="display:inline-block;padding:12px 22px" href="/">לכל הדילים באתר ←</a></p></main>
<section class="seo-about wrap"><h2>שאלות נפוצות</h2>
<p><b>המחירים בשקלים מדויקים?</b> המחיר בשקלים הוא הערכה לפי שער הדולר היום. המחיר הסופי, המשלוח והמיסים מוצגים באתר החנות לפני התשלום.</p>
<p><b>המוצרים נשלחים לישראל?</b> אנחנו מפרסמים רק מוצרים שנשלחים לישראל. באמזון, משלוח חינם לישראל ניתן בדרך כלל בהזמנה מעל $49 ממוצרים משתתפים.</p>
<p><b>איפה רואים דילים חדשים קודם?</b> בערוץ הטלגרם שלנו, <a href="https://t.me/topildeals">t.me/topildeals</a>, שמתעדכן לאורך כל היום.</p>
{BRAND_NAV_HOLDER}</section>
<footer><div class="wrap"><b>IL Deals</b> · דילים מאמזון ואליאקספרס עם משלוח לישראל.<br>
גילוי נאות: הקישורים באתר הם קישורי שותפים. כשקונים דרכם אנחנו עשויים לקבל עמלה, בלי עלות נוספת לכם.<br>
As an Amazon Associate I earn from qualifying purchases. AliExpress links are affiliate links.<br>
📲 <a href="https://t.me/topildeals" target="_blank" rel="noopener"><b>t.me/topildeals</b></a> · 💬 <a href="https://whatsapp.com/channel/0029Vb9Ggq4LSmbhTbG8hj1E" target="_blank" rel="noopener"><b>ערוץ הוואטסאפ</b></a></div></footer>
</body></html>"""
    (DIST / path).mkdir(parents=True, exist_ok=True)
    (DIST / path / "index.html").write_text(page)


BRAND_NAV_HOLDER = "<!--BRANDNAV-->"
NOT_GIFT = re.compile(r"\b(sheets?|pillow ?cases?|screen protector|protector|case for|phone case|replacement|refills?|filters?|"
                      r"tape|hooks?|clips?|organizer|storage|cable|adapter|socks|underwear|briefs|boxer|shower|mop|vacuum bags?|cases?|cover|rugs?|mats?|bath|"
                      r"dust bags?|brush heads?|wipes|detergent|cleaner)\b", re.I)
BRAND_MIN = 6
BRAND_SKIP = {"NeeDoh", "Schylling"}  # knockoff-prone on AliExpress: no brand page


def brand_slug(b):
    return re.sub(r"[^a-z0-9]+", "-", b.lower().replace("'", "")).strip("-")


def category_pages(deals, rate, built, css):
    """Static /c/<theme>/ and /b/<brand>/ pages (SEO steps 2-3, Dec 13). Returns the paths written."""
    done = []
    for slug, (name, title, intro) in CAT_PAGES.items():
        ds = [d for d in deals if d["theme"] == slug and (slug != "fashion" or d["store"] == "amazon")][:CAT_MAX]  # fashion: branded Amazon only
        if len(ds) < 6:  # no thin pages
            continue
        list_page(f"c/{slug}", name, title, intro, ds, rate, css, cat_nav(slug))
        done.append(f"c/{slug}")
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import ig_promo as facets
        by = {}
        for d in deals:
            b = facets.brand_of(d)
            if b and b not in BRAND_SKIP:
                by.setdefault(b, []).append(d)
        brands = sorted([b for b, ds in by.items() if len(ds) >= BRAND_MIN], key=lambda b: -len(by[b]))
        bnav = ('<h2 style="margin-top:18px">מותגים במבצע</h2><nav class="catnav">' + "".join(
            f'<a href="/b/{brand_slug(b)}/">{h(b)}</a>' for b in brands) + "</nav>") if brands else ""
        for b in brands:
            ds = by[b][:CAT_MAX]
            list_page(f"b/{brand_slug(b)}", b, f"{b} במבצע: דילים על מוצרי {b} עם משלוח לישראל",
                      f"כל הדילים הפעילים על מוצרי {b} מאמזון, אליאקספרס ו-KSP, במחירים בשקלים ועם משלוח לישראל.",
                      ds, rate, css, cat_nav())
            done.append(f"b/{brand_slug(b)}")
        # gift guides by price (SEO step 4, Dec 13): best-rated / most popular deals under each budget
        for low, cap, gslug in ((0, 50, "gifts-under-50"), (50, 100, "gifts-under-100"), (100, 200, "gifts-under-200")):
            seen_t, ds = set(), []
            for d in sorted([d for d in deals if 0 < shekel(d["price"], rate) <= cap and d["theme"] != "other"
                             and not NOT_GIFT.search(d.get("title_en") or "")],
                            key=lambda d: (shekel(d["price"], rate) <= low, -(d.get("pop") or 0))):  # this budget's band first
                fam = re.sub(r"[^a-z]", "", (d.get("title_en") or "").lower())[:22]
                if fam not in seen_t:
                    seen_t.add(fam)
                    ds.append(d)
            ds = ds[:CAT_MAX]
            if len(ds) >= 12:
                list_page(f"g/{gslug}", f"מתנות עד ₪{cap}",
                          f"מתנות עד ₪{cap} מאמזון ואליאקספרס עם משלוח לישראל",
                          f"רעיונות למתנות עד {cap} ש״ח: רבי המכר הכי פופולריים מאמזון, אליאקספרס ו-KSP, לילדים, לבית, לגאדג׳טים ולאופנה, עם משלוח לישראל.",
                          ds, rate, css, cat_nav())
                done.append(f"g/{gslug}")
        gnav = '<h2 style="margin-top:18px">מתנות לפי תקציב</h2><nav class="catnav">' + "".join(
            f'<a href="/{p}/">מתנות עד ₪{p.split("-")[-1]}</a>' for p in done if p.startswith("g/")) + "</nav>"
        bnav = bnav + gnav
        quick = ('<div class="quick"><div class="row"><span class="lbl">🎁 מתנות:</span>' + "".join(
            f'<a class="gift" href="/{p}/">עד ₪{p.split("-")[-1]}</a>' for p in done if p.startswith("g/"))
            + '</div><div class="row"><span class="lbl">🏷️ מותגים:</span>' + "".join(
            f'<a href="/b/{brand_slug(b)}/">{h(b)}</a>' for b in brands) + '</div></div>')
        # home already has category chips (in-page filters), so only gifts and brands here
        globals()["HOME_QUICK"] = '<nav class="quick wrap" aria-label="מותגים ומתנות">' + quick[len('<div class="quick">'):-len("</div>")] + "</nav>"
        for p in done:  # brand links on every listing page, top and bottom
            f = DIST / p / "index.html"
            f.write_text(f.read_text().replace(BRAND_NAV_HOLDER, bnav).replace("<!--QUICKNAV-->", quick))
        globals()["HOME_BRAND_NAV"] = bnav
    except Exception as e:
        print("brand pages failed:", e)
    return done


HOME_BRAND_NAV = ""


def write_extras(built, cats=()):
    (DIST / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: https://{DOMAIN}/sitemap.xml\n")
    (DIST / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f'<url><loc>https://{DOMAIN}/</loc><lastmod>{built[:10]}</lastmod><changefreq>hourly</changefreq><priority>1.0</priority></url>\n'
        + "".join(f'<url><loc>https://{DOMAIN}/{c}/</loc><lastmod>{built[:10]}</lastmod><changefreq>daily</changefreq><priority>{"0.8" if c.startswith(("c/", "g/")) else "0.7"}</priority></url>\n' for c in cats)
        + '</urlset>\n')


def main():
    posts = load(ROOT / "data" / "posts.json", [])
    store = {d["id"]: d for d in load(STORE, [])}
    for p in posts:
        if p.get("asin") and p.get("image"):
            d = slim(p)
            if d["link"]:
                store[p["asin"]] = d
    cutoff = (datetime.now(timezone.utc) - timedelta(days=SITE_DAYS)).isoformat()
    keep = (datetime.now(timezone.utc) - timedelta(days=bot.CONFIG.get("site_history_days", 120))).isoformat()
    removed = set(str(x) for x in load(REMOVED, []))
    history = [d for d in store.values()  # the store keeps the full history (dashboard); the site shows SITE_DAYS
               if d["posted_at"] >= keep and not removed & {str(m) for m in d["msg"] if m} and d["id"] not in removed]
    deals = [d for d in history if d["posted_at"] >= cutoff]
    for d in history:  # older Amazon links carried the closed store's tag or its campaign ids: point them all at the current store (Dec 27)
        m = re.search(r"amazon\.com/dp/([A-Z0-9]{10})", d.get("link") or "")
        if m and bot.AMAZON_TAG:
            d["link"] = f"https://www.amazon.com/dp/{m.group(1)}?tag={bot.AMAZON_TAG}"
    try:
        gone = gone_posts(deals)
        deals = [d for d in deals if not gone & {str(m) for m in d["msg"] if m}]
        history = [d for d in history if not gone & {str(m) for m in d["msg"] if m}]
    except Exception as e:
        print("telegram check failed:", e)
    history.sort(key=lambda d: d["posted_at"], reverse=True)
    STORE.write_text(json.dumps(history, ensure_ascii=False, indent=0))
    deals = [dict(d) for d in deals]
    for d in deals:  # Amazon cards on the site: no stored prices, discounts or ratings (Dec 23)
        if d["store"] == "amazon":
            d.update(price="", was="", discount="", rating="", reviews="", sold="", pop=0)
    deals.sort(key=lambda d: d["posted_at"], reverse=True)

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
    css = re.search(r"<style>(.*?)</style>", (SITE / "template.html").read_text(), re.S).group(1)
    cats = category_pages(deals, rate, built, css)
    write_extras(built, cats)
    if HOME_BRAND_NAV or globals().get("HOME_BRAND_NAV"):
        idx = DIST / "index.html"
        t = idx.read_text().replace("</nav></section>", "</nav>" + globals()["HOME_BRAND_NAV"] + "</section>", 1)
        if globals().get("HOME_QUICK"):  # categories, brands and gift guides right under the hero (Matt, Dec 13)
            t = t.replace('<main class="wrap">', globals()["HOME_QUICK"] + '<main class="wrap">', 1)
        idx.write_text(t)
    for f in (SITE / "static").glob("*"):  # files served as-is at the site root (e.g. Google Search Console verification)
        shutil.copy(f, DIST / f.name)
    if (ROOT / "data" / "site_img").exists():  # photos kept from Telegram (KSP), served from our own domain
        shutil.copytree(ROOT / "data" / "site_img", DIST / "img")
    try:
        today_page(history, rate)
    except Exception as e:
        print("today page failed:", e)
    print(f"site: {len(pub)} deals, rate {rate}, -> {DIST}")


def today_page(history, rate):
    """israelideals.com/today: the link in the Instagram bio. Today's Instagram deals + the Telegram channel (Dec 27)."""
    try:
        ids = json.loads((ROOT / "data" / "ig_today.json").read_text()).get("ids", [])
    except Exception:
        ids = []
    try:
        stories = json.loads((ROOT / "data" / "ig_today.json").read_text()).get("stories", [])
    except Exception:
        stories = []
    by = {d["id"]: d for d in history}
    nums = {i: n for n, i in enumerate(stories, 1)}
    try:
        tlinks = json.loads((ROOT / "data" / "ig_today.json").read_text()).get("links", {})
    except Exception:
        tlinks = {}
    items = [by[i] for i in stories if i in by][::-1] + [by[i] for i in ids if i in by and i not in nums]
    if len(items) < 3:  # fall back to the newest deals so the page is never empty
        items += [d for d in sorted(history, key=lambda d: d.get("posted_at", ""), reverse=True) if d not in items][:6 - len(items)]
    names = (json.loads((ROOT / "config.json").read_text()).get("ig_names") or {})
    from html import escape as h
    cards = []
    for d in items[:20]:
        nm = (names.get(d["id"]) or {}).get("name") or d.get("title_he") or d.get("title_en") or ""
        if d.get("store") == "amazon":
            price = '<b class="amz">למחיר העדכני באמזון</b>'
        else:
            try:
                usd = float(re.sub(r"[^\d.]", "", d.get("price") or "") or 0)
            except ValueError:
                usd = 0
            price = f'<b>₪{round(usd * rate)}</b>' if usd else ""
        link = (tlinks.get(d["id"]) or d.get("link") or "")
        if not link.startswith("http"):
            continue
        num = f'<em>#{nums[d["id"]]}</em> ' if d["id"] in nums else ""
        cards.append(f'<a class="c" href="{h(link)}" target="_blank" rel="noopener sponsored"><img src="{h(d.get("img") or "")}" alt="" loading="lazy">'
                     f'<span class="n">{num}{h(nm[:70])}</span>{price}<span class="go">לדיל ←</span></a>')
    page = f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>הדילים של היום | TopILDeals</title><meta name="robots" content="noindex">
<style>body{{margin:0;font-family:Heebo,Arial,sans-serif;background:#0B1B2E;color:#fff}}.w{{max-width:520px;margin:0 auto;padding:18px}}
h1{{font-size:30px;margin:8px 0 2px;text-align:center}}h1 i{{color:#ff7a00;font-style:normal}}p.s{{text-align:center;color:#b8c4dd;margin:0 0 16px}}
.tg{{display:block;text-align:center;background:linear-gradient(#ffc41e,#ff5800);color:#0B1B2E;font-weight:900;font-size:20px;padding:14px;border-radius:40px;text-decoration:none;margin:10px 0 18px}}
.c{{display:grid;grid-template-columns:96px 1fr;grid-template-rows:auto auto auto;gap:2px 12px;background:#fff;color:#10182c;border-radius:16px;padding:10px;margin:10px 0;text-decoration:none}}
.c img{{grid-row:1/4;width:96px;height:96px;object-fit:contain;border-radius:10px;background:#f4f5f8}}.n{{font-weight:800;font-size:16px}}
.c em{{font-style:normal;background:#ff5800;color:#fff;border-radius:10px;padding:0 6px}}.c b{{color:#ff5800;font-size:22px}}.c b.amz{{font-size:16px}}.go{{color:#1846be;font-weight:800}}small{{display:block;color:#8b97b5;text-align:center;margin-top:18px}}</style></head>
<body><div class="w"><h1>Top<i>IL</i>Deals</h1><p class="s">למה לשלם כפול? הדילים מהאינסטגרם של היום 👇<br>ראיתם דיל בסטורי? חפשו את המספר שלו</p>
<a class="tg" href="https://t.me/topildeals">✈️ כל הדילים בטלגרם: t.me/topildeals</a>{''.join(cards)}
<a class="tg" style="background:#25D366;color:#fff" href="https://whatsapp.com/channel/0029Vb9Ggq4LSmbhTbG8hj1E">💬 הצטרפו לערוץ הוואטסאפ</a>
<a class="tg" href="https://israelideals.com/">🌐 עוד מאות דילים באתר</a>
<small>קישורי שותפים: אם תקנו דרכם נקבל עמלה קטנה, בלי תוספת מחיר עבורכם. המחירים באלי נבדקים בזמן הפרסום ועשויים להשתנות.</small></div></body></html>"""
    (DIST / "today").mkdir(parents=True, exist_ok=True)
    (DIST / "today" / "index.html").write_text(page)


if __name__ == "__main__":
    main()
