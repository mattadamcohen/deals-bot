"""
Amazon best-seller -> Telegram channel bot.

Every run it:
  1. sets the Amazon.com delivery location to Israel,
  2. reads the Best Sellers list of a few categories (rotating through all of them),
  3. opens each top item and keeps only those showing FREE delivery to Israel,
  4. posts new ones to your Telegram channel (no repeats within REPOST_AFTER_DAYS).

Settings live in config.json. Secrets come from environment variables:
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (e.g. @mychannel), optional AMAZON_TAG.
Set DRY_RUN=1 to print posts instead of sending them.
"""

import html
import json
import os
import random
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests

ROOT = Path(__file__).parent
CONFIG = json.loads((ROOT / "config.json").read_text())
STATE_FILE = ROOT / "data" / "state.json"
DEBUG_DIR = ROOT / "debug"
BASE = "https://www.amazon.com"

DRY_RUN = os.getenv("DRY_RUN", "").lower() in ("1", "true", "yes")
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "")
OWNER_TEST = os.getenv("OWNER_TEST", "").lower() in ("1", "true", "yes")  # send test posts to Matt only
if OWNER_TEST:
    TG_CHAT = str(CONFIG.get("owner_chat_id", ""))
ALI_ON = bool(os.getenv("ALIEXPRESS_APP_KEY") and os.getenv("ALIEXPRESS_APP_SECRET"))
AMAZON_TAG = (os.getenv("AMAZON_TAG") or CONFIG.get("amazon_tag", "")).strip()


class Blocked(Exception):
    """Amazon served a captcha / robot check."""


# ---------------------------------------------------------------- utilities

def log(*a):
    print(*a, flush=True)


def save_debug(name, text):
    DEBUG_DIR.mkdir(exist_ok=True)
    (DEBUG_DIR / name).write_text(text or "", encoding="utf-8")


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"next_category": 0, "posted": {}, "not_free": {}}


def save_state(state):
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True))


def now():
    return datetime.now(timezone.utc)


def is_recent(iso, days):
    try:
        return now() - datetime.fromisoformat(iso) < timedelta(days=days)
    except Exception:
        return False


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def money(text):
    m = re.search(r"[\d,]+(?:\.\d+)?", text or "")
    return float(m.group().replace(",", "")) if m else 0.0


def big_image(url):
    # Amazon image URLs carry a size token like ._AC_UL300_SR300,200_. ; removing it gives the full image
    return re.sub(r"\._[^/]*?_\.(jpg|jpeg|png|webp)$", r".\1", url or "", flags=re.I)


# ---------------------------------------------------------------- amazon

COLOR_SIZE = re.compile(r"\b(black|white|blue|red|green|pink|purple|grey|gray|denim|cherry|navy|beige|brown|gold|silver|"
                        r"rose|yellow|orange|teal|clear|small|medium|large|xl|xxl|xs|mini|kids|adult|men'?s|women'?s|"
                        r"\d+(\.\d+)?\s*(oz|ml|l|ft|in|inch|cm|mm|pack|pcs|count|ct|piece|pieces|pk)?)\b", re.I)


def title_family(title):
    """Rough product-family key from a title: same brand + product words, ignoring color/size/pack details."""
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", (title or "").lower())
    t = re.split(r"[,|]| - ", t)[0]
    t = COLOR_SIZE.sub(" ", t)
    words = re.findall(r"[a-z][a-z'&+-]*", t)
    return " ".join(words[:4])


def price_text(el):
    """Text of an .a-price element: the hidden full price, or symbol + whole + fraction."""
    if el is None:
        return ""
    off = el.select_one(".a-offscreen")
    t = clean(off.get_text()) if off else ""
    if re.search(r"\d", t):
        return t
    whole = el.select_one(".a-price-whole")
    if whole:
        frac = el.select_one(".a-price-fraction")
        sym = el.select_one(".a-price-symbol")
        w = re.sub(r"[^\d,]", "", whole.get_text())
        return f"{clean(sym.get_text()) if sym else '$'}{w}.{clean(frac.get_text()) if frac else '00'}"
    t = clean(el.get_text())
    return t if re.search(r"\$\s*\d", t) else ""


def find_prices(soup, page):
    """(price, was) from a product page, trying the places Amazon puts prices for simple and multi-variant items."""
    price = was = ""
    for box_sel in ("#corePriceDisplay_desktop_feature_div", "#corePrice_feature_div", "#corePrice_desktop",
                    "#apex_desktop", "#apex_offerDisplay_desktop", "#desktop_buybox", "#buybox"):
        box = soup.select_one(box_sel)
        if not box:
            continue
        price = price or price_text(box.select_one(".priceToPay")) or price_text(
            next((e for e in box.select(".a-price") if "a-text-price" not in (e.get("class") or [])), None))
        was = was or price_text(box.select_one(".basisPrice .a-price, .a-price.a-text-price"))
        if price:
            break
    if not price:
        for sel in ("#priceblock_dealprice", "#priceblock_ourprice", "#priceblock_saleprice", "#price_inside_buybox",
                    "#tp_price_block_total_price_ww", "#sns-base-price", "#price"):
            el = soup.select_one(sel)
            if el:
                price = price_text(el) if el.select_one(".a-price, .a-offscreen") else clean(el.get_text())
                if re.search(r"\d", price):
                    break
                price = ""
    if not price:
        el = soup.select_one("#twister-plus-price-data-price")
        if el and el.get("value"):
            price = f"${float(el['value']):.2f}"
    if not price:
        m = re.search(r'"priceAmount"\s*:\s*([\d.]+)', page) or re.search(r'"displayPrice"\s*:\s*"\$([\d.,]+)"', page)
        if m:
            price = f"${float(m.group(1).replace(',', '')):.2f}"
    m = re.search(r"\$\s*[\d,]+(?:\.\d{2})?", price or "")
    price = m.group(0).replace(" ", "") if m else ""
    m = re.search(r"\$\s*[\d,]+(?:\.\d{2})?", was or "")
    was = m.group(0).replace(" ", "") if m else ""
    return price, was


CACHE_DIR = ROOT / ".cache"
COOKIES_F = CACHE_DIR / "amazon_cookies.json"
PRODUCTS_F = CACHE_DIR / "products.json"


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


class Amazon:
    def save_cookies(self):
        CACHE_DIR.mkdir(exist_ok=True)
        jar = [{"name": c.name, "value": c.value, "domain": c.domain} for c in self.s.cookies.jar]
        COOKIES_F.write_text(json.dumps(jar))

    def load_cookies(self):
        for c in load_json(COOKIES_F, []):
            self.s.cookies.set(c["name"], c["value"], domain=c["domain"])

    def location_is_israel(self):
        """Check the delivery location using a Best Sellers page (one request)."""
        page = self.get(BASE + "/gp/bestsellers/").text
        el = BeautifulSoup(page, "html.parser").select_one("#glow-ingress-line2")
        where = clean(el.get_text()) if el else "?"
        log(f"  saved session delivers to: {where}")
        return "israel" in where.lower()

    def __init__(self, impersonate="safari"):
        self.s = cffi_requests.Session(impersonate=impersonate)
        self.s.headers.update({"Accept-Language": "en-US,en;q=0.9"})
        # show prices in USD even with an Israeli delivery address
        self.s.cookies.set("i18n-prefs", "USD", domain=".amazon.com")
        self.requests_made = 0
        self.cache_hits = 0

    def get(self, url, **kw):
        if self.requests_made:
            time.sleep(random.uniform(*CONFIG["delay_seconds"]))
        self.requests_made += 1
        kw.setdefault("headers", {}).setdefault("referer", BASE + "/gp/bestsellers/")
        r = self.s.get(url, timeout=30, **kw)
        body = r.text
        if "validateCaptcha" in body or "Enter the characters you see below" in body or r.status_code == 503:
            save_debug("captcha.html", body)
            raise Blocked(f"robot check on {url} (HTTP {r.status_code})")
        return r

    def set_location_israel(self):
        # Amazon blocks the homepage for bots but serves Best Sellers pages, so start there
        home = self.get(BASE + "/gp/bestsellers/").text
        m = re.search(r'anti-csrftoken-a2z(?:&quot;|")\s*:\s*(?:&quot;|")(.*?)(?:&quot;|")', home)
        token1 = m.group(1) if m else ""
        sel = self.get(
            BASE + "/portal-migration/hz/glow/get-rendered-address-selections"
            "?deviceType=desktop&pageType=Gateway&storeContext=NoStoreName&actionSource=desktop-modal",
            headers={"anti-csrftoken-a2z": token1, "x-requested-with": "XMLHttpRequest"},
        ).text
        m2 = re.search(r'CSRF_TOKEN\s*:\s*"(.*?)"', sel)
        if not m2:
            save_debug("location_selector.html", sel)
            log("! could not find location token")
            return False
        self.requests_made += 1
        r = self.s.post(
            BASE + "/portal-migration/hz/glow/address-change?actionSource=glow",
            json={"locationType": "COUNTRY", "district": "IL", "countryCode": "IL",
                  "storeContext": "generic", "deviceType": "web", "pageType": "Gateway",
                  "actionSource": "glow"},
            headers={"anti-csrftoken-a2z": m2.group(1), "x-requested-with": "XMLHttpRequest"},
            timeout=30,
        )
        log(f"  location change -> HTTP {r.status_code}")
        check = BeautifulSoup(self.get(BASE + "/gp/bestsellers/").text, "html.parser").select_one("#glow-ingress-line2")
        where = clean(check.get_text()) if check else "?"
        log(f"  delivering to: {where}")
        return "israel" in where.lower()

    def search(self, query, require=()):
        """First organic (non-sponsored) search result whose title contains all `require` words. Returns ASIN or None."""
        from urllib.parse import quote_plus
        page = self.get(f"{BASE}/s?k={quote_plus(query)}").text
        soup = BeautifulSoup(page, "html.parser")
        for card in soup.select('div[data-component-type="s-search-result"][data-asin]'):
            asin = card.get("data-asin")
            if not re.fullmatch(r"[A-Z0-9]{10}", asin or "") or "AdHolder" in " ".join(card.get("class", [])):
                continue
            if card.select_one(".puis-sponsored-label-text, .s-sponsored-label-info-icon"):
                continue
            h = card.select_one("h2")
            title = (h.get_text(" ", strip=True) if h else "").lower()
            if all(w.lower() in title for w in require):
                return asin
        return None

    def search_all(self, query, require_any=(), max_usd=None):
        """All organic search results whose title contains any of `require_any`: [(asin, title)].
        max_usd: ask Amazon for items up to that price only (keeps automatic slots under the tax cap)."""
        from urllib.parse import quote_plus
        price = f"&rh=p_36%3A-{int(max_usd * 100)}" if max_usd else ""
        soup = BeautifulSoup(self.get(f"{BASE}/s?k={quote_plus(query)}{price}").text, "html.parser")
        out = []
        for card in soup.select('div[data-component-type="s-search-result"][data-asin]'):
            asin = card.get("data-asin")
            if not re.fullmatch(r"[A-Z0-9]{10}", asin or "") or "AdHolder" in " ".join(card.get("class", [])) \
                    or card.select_one(".puis-sponsored-label-text, .s-sponsored-label-info-icon"):
                continue
            # the h2 is sometimes just the brand ("Schylling"); match against the whole card text
            title = card.get_text(" ", strip=True)[:300]
            if not require_any or any(w.lower() in title.lower() for w in require_any):
                out.append((asin, title))
        return out

    def best_sellers(self, slug, page=1, kind="bestsellers"):
        url = f"{BASE}/gp/{kind}/{slug}/" + (f"?pg={page}" if page > 1 else "")
        page = self.get(url).text
        soup = BeautifulSoup(page, "html.parser")
        items, seen = [], set()

        # 1) the grid cards (rank badge + asin)
        for card in soup.select("#gridItemRoot, div.zg-grid-general-faceout, li.zg-item-immersion"):
            asin_el = card.select_one("[data-asin]") or card.select_one("div[id]")
            asin = asin_el.get("data-asin") or asin_el.get("id") if asin_el else None
            if not asin or not re.fullmatch(r"[A-Z0-9]{10}", asin or ""):
                link = card.select_one("a[href*='/dp/']")
                m = re.search(r"/dp/([A-Z0-9]{10})", link["href"]) if link else None
                asin = m.group(1) if m else None
            if not asin or asin in seen:
                continue
            seen.add(asin)
            rank = card.select_one(".zg-bdg-text")
            img = card.select_one("img")
            items.append({
                "asin": asin,
                "rank": int(re.sub(r"\D", "", rank.get_text()) or 0) if rank else len(items) + 1,
                "title": clean(img.get("alt")) if img else "",
                "image": big_image(img.get("src")) if img else "",
            })

        # 2) fallback: any product links in page order
        if not items:
            for m in re.finditer(r"/dp/([A-Z0-9]{10})", page):
                if m.group(1) not in seen:
                    seen.add(m.group(1))
                    items.append({"asin": m.group(1), "rank": len(items) + 1, "title": "", "image": ""})

        if not items:
            save_debug(f"bestsellers_{slug}.html", page)
        return sorted(items, key=lambda x: x["rank"])  # rank as shown on that list

    def product(self, asin):
        cache = load_json(PRODUCTS_F, {})
        hit = cache.get(asin)
        if hit and is_recent(hit.get("_at", ""), CONFIG.get("product_cache_hours", 6) / 24):
            self.cache_hits += 1
            return {k: v for k, v in hit.items() if k != "_at"}
        info = self._product(asin)
        if info["shipping"] in ("free", "paid", "no"):
            cache[asin] = {**info, "_at": now().isoformat()}
            cache = {a: v for a, v in cache.items() if is_recent(v.get("_at", ""), 1)}
            CACHE_DIR.mkdir(exist_ok=True)
            PRODUCTS_F.write_text(json.dumps(cache))
        return info

    def _product(self, asin):
        page = self.get(f"{BASE}/dp/{asin}").text
        soup = BeautifulSoup(page, "html.parser")

        def text(sel):
            el = soup.select_one(sel)
            return clean(el.get_text(" ")) if el else ""

        delivery = " ".join(filter(None, [
            text("#mir-layout-DELIVERY_BLOCK"),
            text("#deliveryBlockMessage"),
            text("#amazonGlobal_feature_div"),
            text("#exports_desktop_qualifiedBuybox_tlc_feature_div"),
        ]))
        if "israel" not in delivery.lower():
            # fallback: look for an Israel delivery message anywhere in the buy box area
            m = re.search(r"(FREE (?:delivery|Shipping)[^<]{0,120}Israel[^<]{0,80}|[^<>]{0,80}cannot be shipped to your selected delivery location)", page, re.I)
            if m:
                delivery += " " + clean(m.group(1))
        low = delivery.lower()
        if "cannot be shipped" in low or "currently unavailable" in text("#availability").lower():
            shipping = "no"
        elif "free" in low and "israel" in low:
            shipping = "free"
        elif "israel" in low:
            shipping = "paid"
        else:
            shipping = "unknown"
            save_debug(f"product_{asin}.html", page)

        price, was = find_prices(soup, page)
        if not price:
            save_debug(f"noprice_{asin}.html", page)
        discount = text("#corePriceDisplay_desktop_feature_div .savingsPercentage").lstrip("-")

        img = soup.select_one("#landingImage, #imgBlkFront")
        image = ""
        if img:
            image = img.get("data-old-hires") or ""
            if not image and img.get("data-a-dynamic-image"):
                try:
                    image = max(json.loads(img["data-a-dynamic-image"]).items(), key=lambda kv: kv[1][0])[0]
                except Exception:
                    pass
            image = image or img.get("src", "")

        gallery = []
        for u in re.findall(r'"hiRes":"(https://[^"]+?\.jpg)"', page):
            if u not in gallery and u != image:
                gallery.append(u)
        images = ([image] if image else []) + gallery[:CONFIG.get("photos_per_post", 3) - 1]
        vids = product_videos(page)
        video = vids[0] if vids else ""

        rating = text("#acrPopover .a-icon-alt").split(" out")[0]
        reviews = re.sub(r"[^\d,]", "", text("#acrCustomerReviewText"))

        m = re.search(r'"parentAsin"\s*:\s*"([A-Z0-9]{10})"', page)
        return {
            "parent_asin": m.group(1) if m else "",
            "title": text("#productTitle"),
            "price": price, "was": was if money(was) > money(price) > 0 else "", "discount": discount,
            "rating": rating, "reviews": reviews, "image": image, "images": images, "video": video,
            "shipping": shipping, "delivery_text": delivery[:200],
        }


# ---------------------------------------------------------------- telegram

def product_link(asin):
    return f"{BASE}/dp/{asin}" + (f"?tag={AMAZON_TAG}" if AMAZON_TAG else "")


_he_cache = {}


_he_failed = set()  # texts no translator could handle this run


def _translate_google(text):
    r = requests.get("https://translate.googleapis.com/translate_a/single",
                     params={"client": "gtx", "sl": "en", "tl": "iw", "dt": "t", "q": text}, timeout=15)
    return "".join(part[0] for part in r.json()[0] if part and part[0]).strip()


def _translate_mymemory(text):
    d = requests.get("https://api.mymemory.translated.net/get", params={"q": text, "langpair": "en|he"}, timeout=15).json()
    out = html.unescape((d.get("responseData") or {}).get("translatedText") or "").strip()
    return out if str(d.get("responseStatus")) == "200" and re.search("[א-ת]", out) else ""


def _translate_google_dict(text):
    """Fallback endpoint (Dec 30: translate.googleapis.com started answering runners with empty pages)."""
    r = requests.get("https://clients5.google.com/translate_a/t",
                     params={"client": "dict-chrome-ex", "sl": "en", "tl": "iw", "q": text}, timeout=15,
                     headers={"User-Agent": "Mozilla/5.0"})
    d = r.json()
    if isinstance(d, list) and d:
        x = d[0]
        out = x[0] if isinstance(x, list) else x
        return str(out).strip() if re.search("[א-ת]", str(out)) else ""
    return ""


def _translate_google_m(text):
    """Second fallback: the mobile web page."""
    r = requests.get("https://translate.google.com/m", params={"sl": "en", "tl": "iw", "q": text}, timeout=15,
                     headers={"User-Agent": "Mozilla/5.0"})
    m = re.search(r'class="result-container">(.*?)</div>', r.text, re.S)
    out = html.unescape(m.group(1)).strip() if m else ""
    return out if re.search("[א-ת]", out) else ""


# Brands that are also ordinary words: kept in English only when the title starts with them
AMBIGUOUS_BRANDS = {"gap", "polo", "boss", "reef", "keen", "diesel", "vans", "champion", "tile", "shark", "lee", "apple", "guess", "nimble",
                    "stanley", "ninja", "bali", "the drop", "tommy", "jordan", "native union", "echo", "ring", "anchor", "lodge", "dash", "hurley",
                    "brooks", "converse", "columbia", "nautica", "orient", "lucky brand", "kodiak", "timex", "oral-b", "bose"} - {"converse", "nautica", "timex", "oral-b", "bose"}


def brand_names():
    if not hasattr(brand_names, "v"):
        brand_names.v = sorted({*CONFIG.get("brands", []), *CONFIG.get("clothing_brands", []), *CONFIG.get("title_brands", [])}, key=len, reverse=True)
        brand_names.rx = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(b).replace("'", "['’]") for b in brand_names.v) + r")(?![\w-])", re.I)
    return brand_names.v


def mask_brands(text):
    """Swap every brand name for a token the translators leave alone: (masked text, [names as written])."""
    brand_names()
    found = []

    def sub(m):
        w = m.group(0)
        if (w.islower() and w.lower() != "adidas") or (w.lower() in AMBIGUOUS_BRANDS and m.start() > 0):
            return w
        found.append(w)
        return f"QX{len(found)}Z"
    return brand_names.rx.sub(sub, text), found


def to_hebrew(text):
    """Translate to Hebrew with brand names left in English, wherever they are in the text (Matt, Dec 31: "Cole Haan",
    never "קול האן"). If a translator loses a token, the brand is taken out first and added at the end."""
    if not text:
        return text
    masked, found = mask_brands(text)
    if not found:
        return translate_he(text)
    out = translate_he(masked)
    if masked in _he_failed:
        _he_failed.discard(masked)
        _he_failed.add(text)
        return text
    _he_failed.discard(text)
    if all(len(re.findall(rf"QX{i}Z", out, re.I)) == 1 for i in range(1, len(found) + 1)):
        for i, b in enumerate(found, 1):
            out = re.sub(rf"QX{i}Z", lambda m, b=b: b, out, flags=re.I)
        return out
    rest = re.sub(r"\s{2,}", " ", re.sub(r"QX\d+Z(?:['’]s)?", " ", masked)).strip(" ,-|")
    names = " ".join(dict.fromkeys(found))
    if not rest:
        return names
    out = translate_he(rest)
    if rest in _he_failed:
        _he_failed.discard(rest)
        _he_failed.add(text)
        return text
    return f"{out} {names}"


def plain_shoes(text):
    """Shoe terms translators get wrong ("dress shoes" -> "נעלי שמלה")."""
    text = re.sub(r"\bdress (?=(?:shoes?|sneakers?|oxfords?|loafers?|boots?)\b)", "elegant ", text, flags=re.I)
    return re.sub(r"\bslip-?ins?\b(?!\s+(?:shoes?|sneakers?))", "slip-on shoes", text, flags=re.I)


def translate_he(text):
    """Machine-translate a short English string to Hebrew. Retries, then a second service (Dec 28: titles went out in
    English when Google answered with an empty page). If all fail, returns the original and marks it in _he_failed."""
    if not text:
        return text
    if text in _he_cache:
        return _he_cache[text]
    for wait, translate in ((0, _translate_google), (0, _translate_google_dict), (0, _translate_google_m), (3, _translate_google), (0, _translate_mymemory)):
        time.sleep(wait)
        try:
            out = translate(plain_shoes(text))
        except Exception as e:
            log(f"  (translation failed, {translate.__name__}: {str(e)[:80]})")
            continue
        out = re.sub("[\u0591-\u05bd\u05bf-\u05c7]", "", out or "")  # no vowel points
        if out:
            _he_cache[text] = out
            _he_failed.discard(text)
            return out
    _he_failed.add(text)  # not cached, so the next call tries again
    return text


GENDER_WORDS = re.compile(r"^(men'?s|women'?s|womens|mens|unisex|kids'?|boys'?|girls'?|toddler|big|little|adult|youth|baby)$", re.I)
GENERIC_WORDS = re.compile(r"^(running|walking|training|trail|road|casual|dress|athletic|sports?|shoes?|sneakers?|boots?|sandals?|slippers?|"
                           r"quilted|lined|relaxed|regular|slim|straight|loose|fit|solid|stretch|stretchy|graphic|crew|crewneck|neck|v-neck|round|leather|suede|denim|knit|wool|"
                           r"winter|summer|rain|snow|packable|down|warm|soft|comfort|comfortable|breathable|premium|new|original|genuine|"
                           r"loafers?|oxfords?|derby|slip-?(?:ons?|ins?)|clogs?|jackets?|coats?|puffer|parka|vest|hoodie|pullover|sweatshirt|sweater|"
                           r"fleece|t-?shirts?|tees?|shirts?|polo|jeans|pants|shorts|leggings|joggers|socks|underwear|boxers?|briefs|"
                           r"bra|watch|watches|backpack|bags?|crossbody|tote|satchel|purse|shoulder|novelty|wallet|hat|cap|beanie|gloves|sunglasses|zip|full-?zip|quarter-?zip|"
                           r"hooded|long|short|sleeve|classic|cotton|lightweight|waterproof|insulated|cross|court|low|high|mid|top|"
                           r"pack|\d+-?pack|set|and|with|for|the|a|in)$", re.I)


NOT_BRANDS = {"WOMEN", "WOMENS", "WOMEN'S", "MENS", "MEN'S", "KIDS", "BOYS", "GIRLS", "MINI", "WIRELESS", "PACK", "SOLAR", "UPGRADED", "PORTABLE",
              "ELECTRIC", "MAGNETIC", "CHRISTMAS", "WATERPROOF", "HDMI", "USB-C", "iPhone", "iPad", "AirPods", "AirTag", "MagSafe", "WiFi", "LARGE", "SMALL"}


def brand_split(title):
    """(brand, model, rest) when the title starts with a known brand, else None (Matt, Dec 30: brand stays in English).
    model = the product-line words right after the brand (e.g. 'Charged Assert 11'), kept in English too."""
    names = brand_names()
    t = title.strip()
    first = t.split(" ")[0]  # unknown brand written like a name (OLEVS, LovinPet): Amazon titles open with the brand
    if not brand_names.rx.match(t) and re.fullmatch(r"[A-Za-z][A-Za-z&'’.-]*®?", first) and first not in NOT_BRANDS and len(first) > 3 \
            and (first.isupper() or re.search(r"[a-z][A-Z]", first)):
        names = [first]
    for b in names:
        if re.match(re.escape(b).replace("'", "['’]") + r"(?![\w-])", t, re.I):
            brand = t[:len(b)]
            if brand.islower() and b != brand.lower():
                brand = b
            if brand.islower() and brand not in ("adidas",):
                brand = b.title() if b.islower() else b
            words = t[len(b):].split()
            pre, model, i = [], [], 0
            while i < len(words) and GENDER_WORDS.match(words[i].strip(",")):
                pre.append(words[i]); i += 1
            while i < len(words) and len(model) < 5:
                w = words[i].strip(",")
                if w.isdigit() and i + 1 < len(words) and re.match(r"(?:mm|cm|ml|oz|inch|inches|in|pcs|pieces|count|pack|ct|qt|quart|w|gb|tb)\b", words[i + 1], re.I):
                    break  # a size or quantity ("18 mm"), not a model
                nxt = words[i + 1].strip(",") if i + 1 < len(words) else ""
                if re.fullmatch(r"high|low|mid|solid", w, re.I) and nxt[:1].isupper() and not GENERIC_WORDS.match(nxt):
                    model.append(w); i += 1  # part of a model name ("High Range", "Solid Cate"), not "High Top"
                    continue
                if GENERIC_WORDS.match(w) or not (w[:1].isupper() or any(ch.isdigit() for ch in w)) or w.endswith(","):
                    if w.endswith(",") and not GENERIC_WORDS.match(w) and (w[:1].isupper() or any(ch.isdigit() for ch in w)):
                        model.append(w); i += 1
                    break
                model.append(w); i += 1
            rest = " ".join(pre + words[i:]).strip(" ,-|")
            return brand, " ".join(model), rest
    return None


def he_title(text):
    """Hebrew title with the brand (and model line) left in English: 'נעלי ריצה לנשים Under Armour Charged Assert 11'."""
    sp = brand_split(text) if text else None
    if not sp or not sp[2]:
        return to_hebrew(text)
    brand, model, rest = sp
    if brand.lower() not in {b.lower() for b in CONFIG.get("clothing_brands", [])}:
        # Outside fashion the words after the brand describe the product ("Logitech Lift Vertical Ergonomic Wireless Mouse"),
        # so only the brand stays in English and the rest is translated (Dec 31).
        return to_hebrew(text) if mask_brands(text)[1] else f"{to_hebrew((model + ' ' + rest).strip())} {brand}".strip()
    return f"{to_hebrew(rest)} {brand}{(' ' + model) if model else ''}".strip()


def esc(text):
    return html.escape(text, quote=False)


def short(title, limit=140):
    return title if len(title) <= limit else title[:limit - 3].rsplit(" ", 1)[0] + "…"


def seasonal_lines(category_slug, lang):
    today = datetime.now(timezone(timedelta(hours=2))).date().isoformat()
    out = [x[lang] for x in CONFIG.get("seasons", []) if x["from"] <= today <= x["to"]]
    g = CONFIG.get("gift_season")
    if g and g["from"] <= today <= g["to"] and any(category_slug.startswith(c) for c in g["categories"]):
        out.append(g[lang])
        if today <= g.get("early_until", ""):
            out.append(g["early_" + lang])
    return out


def pick(options, v):
    """Pick variant v of a label (labels can be a single string or a list of variants)."""
    return options[v % len(options)] if isinstance(options, list) else options


def block(item, category, title, L, extra=(), v=0):
    ali = item.get("store") == "aliexpress"
    head = pick(L["pick_head"] if item.get("source") == "pick" else L["ali_head"] if ali
                else L["trending"] if item.get("source") == "movers-and-shakers" else L["rank"], v)
    intro = pick(L.get("intro", [""]), v // 3)
    lines = ([intro, ""] if intro else []) + [f"🔥 {esc(head.format(rank=item['rank'], category=category, sold=item.get('sold', '')))}", "",
                                              f"<b>{esc(short(title))}</b>", ""]
    if item.get("price"):
        p = f"💰 <b>{esc(shekels(item['price']))}</b>"
        if item.get("was"):
            p += f"  <s>{esc(shekels(item['was']))}</s>"
        if item.get("discount"):
            p += f"  ({esc(item['discount'])} {L['off']})"
        lines.append(p)
    cp = item.get("coupon")
    if cp:
        lines.append(f"🎟️ {pick(L['coupon'], v).format(code=f"<code>{esc(cp['code'])}</code>", off=f'${cp["off"]:g}', min=f'${cp["min"]:g}')}")
    if item.get("rating"):
        star = "👍" if ali else "⭐"
        lines.append(f"{star} {esc(item['rating'])}" + (f" ({item['reviews']})" if item.get("reviews") else ""))
    lines.append(f"🇮🇱 {pick(L['ali_shipping'] if ali else L['free_shipping'], v // 2)}")
    if extra:
        lines += ["", *extra]
    url = item.get("link") or product_link(item["asin"])
    lines.append(f'👉 <a href="{esc(url)}">{pick(L["ali_view"] if ali else L["view"], v // 4)}</a>')
    return "\n".join(lines)


XMAS = re.compile(r"\s*[-,|]?\s*\b(?:(?:great |perfect |cool |unique )?(?:christmas|xmas|holiday) (?:gifts?|presents?)(?: (?:for|ideas?)[^,|]*)?|stocking stuffers?(?: for [^,|]*)?|christmas|xmas)\b", re.I)


def drop_christmas(title):
    """Israeli audience: remove Christmas / stocking-stuffer wording from Amazon titles."""
    t = XMAS.sub("", title)
    return re.sub(r"\s{2,}", " ", re.sub(r"[\s,|-]+$", "", t)).strip() or title


RLM = "\u200f"  # keeps each line right-to-left even when it starts with a number or a brand name


def split_title(title):
    """'Brand Product, feature, feature' -> ('Brand Product', 'feature, feature')."""
    m = re.split(r"\s*[,|–—]\s*|\s+-\s+|\s+(?=with\s)", title, maxsplit=1)
    name = m[0].strip()
    rest = m[1].strip() if len(m) > 1 else ""
    if not rest and len(name) > 60:  # AliExpress titles often have no separators: split by length
        cut = name[:55].rsplit(" ", 1)[0]
        name, rest = cut, name[len(cut):].strip()
    if len(name) < 12 and rest:  # too short to stand alone (e.g. just a brand)
        name, rest = title[:70].rsplit(" ", 1)[0], title[len(title[:70].rsplit(" ", 1)[0]):].strip(" ,-|")
    return name, rest



BRAND_TYPES = [  # (English words in the title, search word, Hebrew with the article)
    (r"puffer|down jacket", "puffer jacket", "מעילי הפוך"), (r"hoodie|sweatshirt|pullover", "hoodie", "הקפוצ׳ונים"),
    (r"jacket|coat|parka|fleece|vest", "jacket", "הג׳קטים והמעילים"), (r"polo", "polo shirt", "חולצות הפולו"),
    (r"t-shirt|tee\b|t shirt", "t-shirt", "החולצות"), (r"shirt", "shirt", "החולצות"), (r"jeans", "jeans", "הג׳ינסים"),
    (r"pants|joggers|trousers|leggings", "pants", "המכנסיים"), (r"shorts", "shorts", "המכנסיים הקצרים"),
    (r"boots?\b", "boots", "המגפיים"), (r"sandal|slide|flip", "sandals", "הסנדלים"), (r"slipper", "slippers", "נעלי הבית"),
    (r"sneaker|shoe|trainer|running", "shoes", "הנעליים"), (r"socks", "socks", "הגרביים"), (r"underwear|boxer|brief", "underwear", "התחתונים"),
    (r"backpack", "backpack", "תיקי הגב"), (r"bag|tote|crossbody|wallet", "bag", "התיקים"), (r"watch", "watch", "השעונים"),
    (r"sunglasses", "sunglasses", "משקפי השמש"), (r"headphone|earbud|earphone", "headphones", "האוזניות"), (r"speaker", "speaker", "הרמקולים"),
]


def brand_link(item):
    """'לכל ה... של Columbia' with a link to that brand's products of the same type on Amazon (Matt, Dec 28,
    like הרגע קניתי's posts). Only for brands on our list."""
    if item.get("store") in ("aliexpress", "ksp") or item.get("style_of"):
        return ""
    title = item.get("title") or ""
    brand = None
    for b in sorted(set(CONFIG.get("brands", []) + CONFIG.get("clothing_brands", [])), key=len, reverse=True):
        if len(b) >= 3 and re.search(rf"(?i)(?<![a-z]){re.escape(b)}(?![a-z])", title[:60]):
            m = re.search(rf"(?i)(?<![a-z]){re.escape(b)}(?![a-z])", title)
            # the listing's brand usually opens the title ("POLO RALPH LAUREN ..."): take all of it for the filter
            pre = title[:m.start()]
            brand = title[:m.end()].strip() if 0 < m.start() <= 12 and not re.search(r"[,|:']|\b(men|women|boys?|girls?|kids?|unisex|the|new)\b", pre, re.I) else m.group(0)
            break
    if not brand:
        return ""
    if brand.isupper() and len(brand) > 4 or brand.islower():
        brand = brand.title()
    low = title.lower().replace(brand.lower(), " ")
    typ = next(((en, he) for rx, en, he in BRAND_TYPES if re.search(rx, low)), None)
    g = "men's" if re.search(r"\bmen'?s?\b|\bmens\b", low) and not re.search(r"\bwomen", low) else \
        "women's" if re.search(r"\bwomen'?s?\b|\bwomens\b", low) else "kids" if re.search(r"\b(boys?|girls?|kids?|toddler)\b", low) else ""
    q = " ".join(x for x in (brand, g, typ[0] if typ else "") if x)
    from urllib.parse import quote_plus
    url = f"{BASE}/s?k={quote_plus(q)}&rh=p_89%3A{quote_plus(brand)}" + (f"&tag={AMAZON_TAG}" if AMAZON_TAG else "")
    label = f"לכל {typ[1]} של {brand}" if typ else f"לכל המוצרים של {brand}"
    out = f'{RLM}🛍️ <a href="{esc(url)}">{esc(label)}</a>'
    # fashion brands: also all of the brand for men and for women (Matt, Dec 28)
    if brand.lower() in [b.lower() for b in CONFIG.get("clothing_brands", [])] or any(
            b.lower() in brand.lower() for b in CONFIG.get("clothing_brands", []) if len(b) > 3):
        tag = f"&tag={AMAZON_TAG}" if AMAZON_TAG else ""
        gl = [f'<a href="{esc(f"{BASE}/s?k={quote_plus(brand + chr(32) + w)}&rh=p_89%3A{quote_plus(brand)}{tag}")}">{he}</a>'
              for w, he in (("men", "גברים"), ("women", "נשים"))]
        out += f"\n{RLM}👕 כל {esc(brand)}: {gl[0]} · {gl[1]}"
    return out

def caption_short(item, title, title_he_name, desc_he):
    """Hebrew only, ~6 lines so the whole post fits under the photo (Matt, Nov 26). English stays on the website."""
    L = CONFIG["labels"]["he"]
    ali = item.get("store") == "aliexpress"
    ksp = item.get("store") == "ksp"
    v = item.setdefault("variant", random.randrange(1000))
    il = item.get("ships_il")  # ships from an AliExpress warehouse in Israel: say it up front (Matt, Dec 1)
    lines = ([f"{RLM}🇮🇱📦 <b>נשלח מישראל · פטור ממס</b>", ""] if il else []) + \
        ([f"{RLM}🎟️ <b>דיל היום עם קופון!</b>", ""] if item.get("coupon_deal") and item.get("coupon") else []) + [f"{RLM}<b>{esc(title_he_name)}</b>"]
    if desc_he:
        lines.append(f"{RLM}{esc(desc_he)}")
    lines.append("")
    if item.get("price"):
        p = f"{RLM}💰 <b>{esc(shekels(item['price']).replace('~', ''))}</b>"
        if item.get("was"):
            p += f" במקום <s>{esc(shekels(item['was']).replace('~', ''))}</s>"
        if item.get("discount"):
            p += f" · {esc(item['discount'])} {L['off']}"
        lines.append(p)
    cp = item.get("coupon")
    if cp:
        lines.append(f"{RLM}🎟️ קוד קופון <code>{esc(cp['code'])}</code>: ${cp['off']:g} הנחה מעל ${cp['min']:g}")
    if item.get("rating") and "%" in str(item["rating"]):
        lines.append(f"{RLM}👍 {round(float(str(item['rating']).rstrip('%')))}% דירוג חיובי" +
                     (f" · {esc(str(item['sold']))} נמכרו" if item.get("sold") else ""))
    elif item.get("rating"):
        r = f"{RLM}⭐ דירוג {esc(item['rating'])}"
        if item.get("reviews"):
            r += f" · {esc(str(item['reviews']))} ביקורות"
        lines.append(r)
    if ksp:
        lines.append(f"{RLM}🇮🇱 KSP: {esc(item.get('ship_he') or 'משלוח בארץ או איסוף מסניף, כולל אחריות')}")
    elif il:
        lines.append(f"{RLM}🇮🇱 <b>נשלח ממחסן בארץ</b>: משלוח מקומי, פטור ממס ובלי עמלות יבוא")
    else:
        lines.append(f"{RLM}🇮🇱 " + ("משלוח לארץ, עלות לפי האתר" if ali and item.get("ship_free") is not True else "משלוח חינם"))
    for k in ("note_he",):
        if item.get(k) and not (il and ("מכס" in item[k] or "ממס" in item[k] or "מחסן" in item[k])):
            lines.append(f"{RLM}{esc(item[k])}")
    url = item.get("link") or product_link(item["asin"])
    lines.append(f'{RLM}👉 <a href="{esc(url)}">{"לקנייה ב-KSP" if ksp else "לקנייה באליאקספרס" if ali else "לקנייה באמזון"}</a>')
    if CONFIG.get("brand_links", True):
        bl = brand_link(item)
        if bl:
            lines.append(bl)
    return "\n".join(lines)


def caption(item, category):
    L = CONFIG["labels"]
    title = strip_junk(drop_christmas(item["title"] or "Best seller"))
    if item.get("style_of"):  # unofficial "brand-style" item (e.g. NeeDoh-style squishy): never present it as the brand
        brand = item["style_of"]
        rest = re.sub(r"(?i)@|\bschylling\b|\bsuper\b(?=\s*nee)|\bnee[\s-]?doh\b", " ", title)
        rest = re.sub(r"\s{2,}", " ", rest).strip(" ,-|") or "squishy"
        title = f"{brand}-style {rest}"
        item["title"] = title  # the log and the website show the honest name too
        title_he = f"בסגנון {brand}: " + to_hebrew(short(rest))
    elif item.get("title_he_fixed"):  # Matt's own Hebrew title for a pick (Dec 22)
        title_he = item["title_he_fixed"]
    elif item.get("store") == "ksp":
        title_he = short(title)
    else:
        title_he = (he_title if item.get("store") in (None, "", "amazon") else to_hebrew)(short(title))
    item["title_he"] = title_he
    if CONFIG.get("caption_style") == "short":
        name, rest = split_title(title)
        heb = (lambda t: t) if item.get("store") == "ksp" else to_hebrew
        nheb = he_title if item.get("store") in (None, "", "amazon") else heb
        name_he = title_he.split(":")[0] + ": " + heb(short(name, 70)) if item.get("style_of") else nheb(short(name, 70))
        desc_he = heb(short(item.get("desc_he") or rest, 110)) if (item.get("desc_he") or rest) else ""
        if item.get("title_he_fixed"):
            name_he, desc_he = item["title_he_fixed"], ""
        return caption_short(item, title, name_he, desc_he)
    v = item.setdefault("variant", random.randrange(1000))  # same variant for both languages; stable on re-edits
    he = block(item, category["he"], title_he, L["he"], seasonal_lines(category["slug"], "he") + ([item["note_he"]] if item.get("note_he") else []), v)
    en = block(item, category["en"], title, L["en"], seasonal_lines(category["slug"], "en") + ([item["note_en"]] if item.get("note_en") else []), v)
    sep = pick(["〰️〰️〰️〰️〰️", "• • • • •", "➖➖➖➖➖", "✨✨✨"], v // 5)
    return he + f"\n\n{sep}\n\n" + en


def remember_post(item, category):
    """Save the post's details and product photo under data/ (used to make social videos)."""
    img_dir = ROOT / "data" / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    try:
        if item.get("image"):
            r = requests.get(item["image"], timeout=30)
            if r.ok:
                (img_dir / f"{item['asin']}.jpg").write_bytes(r.content)
    except Exception as e:
        log(f"  (image save failed: {e})")
    log_file = ROOT / "data" / "posts.json"
    posts = json.loads(log_file.read_text()) if log_file.exists() else []
    posts.append({k: item.get(k, "") for k in ("asin", "title", "title_he", "price", "was", "discount", "rating", "reviews", "rank", "source", "message_id", "image", "variant", "store", "link", "sold", "album_ids", "coupon", "video", "ships_il", "ship_free", "site_image")}
                 | {"category_slug": category["slug"], "category_en": category["en"], "category_he": category["he"],
                    "posted_at": now().isoformat()})
    posts = posts[-40:]
    keep = {p["asin"] for p in posts}
    for f in img_dir.glob("*.jpg"):
        if f.stem not in keep:
            f.unlink()
    log_file.write_text(json.dumps(posts, indent=1, ensure_ascii=False))


def is_big_deal(item):
    off = int(re.sub(r"\D", "", item.get("discount") or "") or 0)
    top = item.get("source") != "movers-and-shakers" and (item.get("rank") or 99) <= CONFIG.get("notify_max_rank", 3)
    return off >= CONFIG.get("notify_min_discount", 30) or top


def square_photo(url):
    """Download the product photo and center it on a white square, so Telegram shows it uncropped."""
    from io import BytesIO
    from PIL import Image
    try:
        im = Image.open(BytesIO(requests.get(url, timeout=30).content)).convert("RGB")
    except Exception as e:
        log(f"  (photo download failed: {e})")
        return None
    side = 1080
    im.thumbnail((side - 80, side - 80), Image.LANCZOS)
    canvas = Image.new("RGB", (side, side), (255, 255, 255))
    canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    buf = BytesIO()
    canvas.save(buf, "JPEG", quality=90)
    return buf.getvalue()



def product_videos(page):
    """Videos of this product only: the ones in the image block's "videos" list. The page also carries videos of
    other, related or sponsored products further down; taking the first .mp4 on the page posted a wrong video
    (bath crayons, Dec 28)."""
    out = []
    for m in re.finditer(r'"videos"\s*:\s*\[', page):
        seg = page[m.end():m.end() + 40000]
        depth, end = 1, len(seg)
        for k, ch in enumerate(seg):
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = k
                    break
        seg = seg[:end]
        # skip lists that belong to other products' widgets
        if re.search(r'"(?:sponsored|isSponsored|relatedProducts?)"\s*:\s*true', seg):
            continue
        for v in re.findall(r'"(https://m\.media-amazon\.com/images/S/[^"]+?\.mp4)"', seg):
            if v not in out:
                out.append(v)
        if out:
            break
    return out

def fetch_video(url):
    """Download a product video (mp4) if it's small enough for Telegram (bot upload limit ~50MB)."""
    if not url:
        return None
    try:
        r = requests.get(url, timeout=60, stream=True)
        if not r.ok or not (r.headers.get("content-type", "").startswith("video") or ".mp4" in url.lower()):
            return None
        data = b""
        for chunk in r.iter_content(1 << 20):
            data += chunk
            if len(data) > CONFIG.get("max_video_mb", 40) * (1 << 20):
                log("  (video too large, skipping it)")
                return None
        return data if len(data) > 50_000 else None
    except Exception as e:
        log(f"  (video download failed: {e})")
        return None


def disclose(text):
    """Affiliate disclosure on every channel post (Matt, Dec 23: Amazon requires it on social posts)."""
    line = CONFIG.get("disclosure_he", "")
    if CONFIG.get("amazon_paused") or not CONFIG.get("disclosure_in_posts", True):  # Matt, Dec 23 / Dec 27: off in posts, it's in the channel description
        return text
    if not line or line in text:
        return text
    visible = len(re.sub(r"<[^>]+>", "", text))
    if visible + len(line) + 3 > 1024:  # Telegram's caption limit: keep the post rather than fail it
        log("  (caption too long for the disclosure line)")
        return text
    return text + "\n\n" + RLM + esc(line)


def ali_ships_free(asin):
    """Matt, Dec 28: AliExpress posts say "משלוח חינם" when the store charges no shipping to Israel (checked per item)."""
    sys.path.insert(0, str(ROOT / "tools"))
    import aliexpress
    time.sleep(1.2)
    free = aliexpress.ships_free(str(asin).replace("ali-", ""))
    log(f"  AliExpress shipping {asin}: {'free' if free else 'unknown' if free is None else 'paid'}")
    return free


def send_telegram(item, category):
    """Post to the channel. Returns the Telegram message id (or True on a dry run), None on failure."""
    _he_failed.clear()
    if item.get("store") == "aliexpress" and not item.get("ships_il") and "ship_free" not in item:
        item["ship_free"] = ali_ships_free(item["asin"])
    text = disclose(caption(item, category))
    if _he_failed and not item.get("title_he_fixed"):  # channel posts are Hebrew only: wait for the next run (Matt, Dec 28)
        log(f"  no Hebrew translation right now, holding: {(item.get('title') or '')[:60]}")
        return None
    if DRY_RUN:
        log("---- DRY RUN post ----\n" + text + f"\n[image] {item.get('image')}\n")
        return True
    api = f"https://api.telegram.org/bot{TG_TOKEN}"
    urls = [u for u in (item.get("images") or []) if u][:CONFIG.get("photos_per_post", 3)]
    video = fetch_video(item.get("video")) if CONFIG.get("post_videos", True) else None
    log(f"  photos available: {len(urls)}, video: {'yes' if video else 'no'}")
    if video and len(urls) >= 3:
        urls = urls[:2]  # main photo, video, one more photo
    if len(urls) >= 2 or (video and urls):
        photos = [ph for ph in (square_photo(u) for u in urls) if ph]
        if len(photos) >= 2 or (video and photos):
            files = {f"p{i}": (f"p{i}.jpg", ph, "image/jpeg") for i, ph in enumerate(photos)}
            media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(len(photos))]
            if video:
                files["v0"] = ("v0.mp4", video, "video/mp4")
                media.insert(1, {"type": "video", "media": "attach://v0", "supports_streaming": True})
            media[0].update(caption=text, parse_mode="HTML")
            try:
                r = requests.post(f"{api}/sendMediaGroup", data={
                    "chat_id": TG_CHAT, "media": json.dumps(media),
                    "disable_notification": "false" if is_big_deal(item) else "true"},
                    files=files, timeout=180)
            except requests.exceptions.RequestException as e:  # upload timed out (big video): fall back to one photo (Dec 23)
                log(f"  album upload failed ({e}), sending a single photo")
                r = None
            if r is not None and r.ok:
                msgs = r.json()["result"]
                item["album_ids"] = [m["message_id"] for m in msgs]
                log(f"  sent as an album of {len(msgs)} items" + (" (with video)" if video else ""))
                return msgs[0]["message_id"]
            if r is not None:
                log(f"  album post failed ({r.text[:150]}), sending a single photo")
    if item.get("image"):
        photo = square_photo(item["image"])
        data = {"chat_id": TG_CHAT, "caption": text, "parse_mode": "HTML",
                "disable_notification": "false" if is_big_deal(item) else "true"}
        if photo:
            r = requests.post(f"{api}/sendPhoto", data=data, files={"photo": ("deal.jpg", photo, "image/jpeg")}, timeout=60)
        else:
            r = requests.post(f"{api}/sendPhoto", data={**data, "photo": item["image"]}, timeout=30)
        if r.ok:
            res = r.json()["result"]
            if not photo and item.get("store") == "ksp":  # KSP images can't be loaded from other sites: keep Telegram's copy for the website
                keep_tg_photo(api, res, item)
            return res["message_id"]
        log(f"  photo post failed ({r.text[:150]}), sending as text")
    msg = {"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML",
           "disable_notification": "false" if is_big_deal(item) else "true"}
    if item.get("link"):  # no photo could be sent: show the product page's own preview card, large and on top
        msg["link_preview_options"] = json.dumps({"url": item["link"], "prefer_large_media": True, "show_above_text": True})
    r = requests.post(f"{api}/sendMessage", data=msg, timeout=30)
    if not r.ok:
        log(f"  ! telegram error: {r.text[:300]}")
        return None
    return r.json()["result"]["message_id"]


def keep_tg_photo(api, res, item):
    """Save the largest size of a photo we just posted to data/site_img/, so the website shows it from our own domain."""
    try:
        fid = (res.get("photo") or [])[-1]["file_id"]
        path = requests.get(f"{api}/getFile", params={"file_id": fid}, timeout=30).json()["result"]["file_path"]
        data = requests.get(f"{api.replace('/bot', '/file/bot', 1)}/{path}", timeout=60).content
        name = re.sub(r"[^A-Za-z0-9_-]", "_", str(item.get("asin") or item.get("id"))) + ".jpg"
        out = ROOT / "data" / "site_img"
        out.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(data)
        item["site_image"] = f"img/{name}"
    except Exception as e:
        log(f"  could not keep the Telegram photo: {e}")


# ---------------------------------------------------------------- main

def discount_pct(info):
    m = re.search(r"\d+", info.get("discount") or "")
    if m:
        return int(m.group())
    was, price = money(info.get("was")), money(info.get("price"))
    return round((1 - price / was) * 100) if was > price > 0 else 0


def over_cap(info):
    """Israel: personal imports above $75 pay VAT/customs, so skip anything priced above the cap."""
    return money(info.get("price")) > CONFIG.get("max_price_usd", 75)


def arg(name, default=None):
    """--name value from the command line, else NAME env var, else default."""
    if f"--{name}" in sys.argv:
        return sys.argv[sys.argv.index(f"--{name}") + 1]
    return os.getenv(name.upper().replace("-", "_")) or default


POOL_F = ROOT / "data" / "pool.json"


def pool_add(it, info, category):
    pool = load_json(POOL_F, {})
    pool[it["asin"]] = {"it": it, "info": info, "category": category, "at": now().isoformat()}
    POOL_F.write_text(json.dumps(pool, ensure_ascii=False))


def pool_fresh(state):
    pool = load_json(POOL_F, {})
    fams = state.get("families", {})
    out = []
    for a, v in pool.items():
        if not is_recent(v["at"], CONFIG.get("reserve_hours", 12) / 24) or state["posted"].get(a) or over_cap(v["info"]):
            continue
        fs = [f for f in (v["info"].get("parent_asin"), title_family(v["info"].get("title"))) if f]
        if any(is_recent(fams.get(f, ""), CONFIG["repost_after_days"]) for f in fs):
            continue
        if clashes(state, v["info"].get("title"), (v.get("category") or {}).get("slug")):
            continue  # same rule as pool_take: count only deals that can actually post now, else check Amazon
        out.append(v)
    return out


def pool_take(state, keyfn=None):
    """Best still-fresh reserve deal that hasn't been posted (same product family rule applies)."""
    pool = {a: v for a, v in load_json(POOL_F, {}).items()
            if is_recent(v["at"], CONFIG.get("reserve_hours", 12) / 24) and not state["posted"].get(a) and not over_cap(v["info"])}
    def ok(v):
        fams = [f for f in (v["info"].get("parent_asin"), title_family(v["info"].get("title"))) if f]
        return not any(is_recent(state.get("families", {}).get(f, ""), CONFIG["repost_after_days"]) for f in fams)
    choices = [v for v in pool.values() if ok(v) and not clashes(state, v["info"].get("title"), (v.get("category") or {}).get("slug"))]
    POOL_F.write_text(json.dumps(pool, ensure_ascii=False))
    if not choices:
        return None
    best = max(choices, key=keyfn or (lambda v: (discount_pct(v["info"]), -(v["it"].get("rank") or 99))))
    pool.pop(best["it"]["asin"], None)
    POOL_F.write_text(json.dumps(pool, ensure_ascii=False))
    return best


# ---------------------------------------------------------------- aliexpress

# Family-friendly channel: never post adult, weapon, smoking/vape, drug or gambling items from AliExpress
ALI_BLOCK = re.compile(
    r"\b(sex\w*|adult|erotic\w*|lingerie|thong|g-?string|bdsm|fetish|bondage|nipple|vibrat\w*|dildo\w*|"
    r"masturbat\w*|condom\w*|lubric\w*|porn\w*|nude|naked|strip(?:per|tease)|seductive|18\+|"
    r"knife|knives|blade|dagger|machete|sword|gun|pistol|rifle|airsoft|ammo|bullet|holster|taser|stun|"
    r"pepper spray|brass knuckles?|baton|crossbow|slingshot|weapon\w*|tactical vest|"
    r"vape\w*|e-?cig\w*|cigarette\w*|hookah|shisha|bong|grinder|rolling paper|tobacco|smok(?:e|ing) pipe|"
    r"cannabis|weed|marijuana|420|kratom|gambling|casino|poker chips?|alcohol|beer|wine|vodka|whiskey|"
    r"tattoo|piercing|hair removal|breast|butt lift|slimming|diet pills?|fat burn\w*|weight loss|"
    r"halloween mask|skull|devil|satan\w*|zombie|blood|horror|creepy|scary|fnaf|five nights?|freddy|huggy|poppy playtime)\b", re.I)
# licensed characters / brands: on AliExpress these are almost always unofficial knockoffs,
# so they are only allowed from a brand's OFFICIAL store (see ali_queries entries with "official")
ALI_LICENSED = re.compile(
    r"\b(pok[eé]mon|pikachu|disney|marvel|spider-?man|avengers|"
    r"frozen|elsa|stitch|minnie|mickey|barbie|hello kitty|sanrio|kuromi|cinnamoroll|my melody|sonic|mario|"
    r"nintendo|minecraft|roblox|paw patrol|peppa|bluey|cocomelon|harry potter|star wars|naruto|anime|"
    r"labubu|squishmallows?|lego|nike|adidas|airpods?|stanley|owala|jellycat|uno|hot wheels|transformers|peppa pig|sesame street|tom and jerry|snoopy|garfield|batman|superman|dc comics)\b", re.I)
# what an official store may legitimately carry (licensed words must also come with the brand name in the title)
OFFICIAL_FAMILY = {
    "disney": {"disney", "marvel", "spider-man", "spiderman", "avengers", "frozen", "elsa", "stitch", "minnie", "mickey", "star wars"},
    "pop mart": {"labubu"}, "popmart": {"labubu"},
    "sanrio": {"sanrio", "hello kitty", "kuromi", "cinnamoroll", "my melody"},
}
ALI_BLOCK_CATS = re.compile(r"sex|adult|intimate|lingerie|underwear|tobacco|smok|cigarette|weapon|knife|knives|"
                            r"hunting|tattoo|novelty & special use", re.I)


JUNK = re.compile(r"\b(drop ?shipping|dropship|wholesale|free shipping|hot sale|hot selling|new arrivals?|best sellers?|"
                  r"factory (price|direct)|20\d\d new|new 20\d\d|in stock|fast delivery)\b[,;/ ]*", re.I)


def strip_junk(title):
    """Remove seller spam words AliExpress titles are full of (Dropshipping, Wholesale, 2025 New...)."""
    t = JUNK.sub("", title or "")
    return re.sub(r"\s{2,}", " ", t).strip(" ,-/|")


def is_clothing(title):
    return bool(CONFIG.get("clothing_regex") and re.search(CONFIG["clothing_regex"], title or "", re.I))


def branded_clothing(title):
    t = (title or "").lower()
    head = " ".join(t.split()[:6])  # the brand comes first in Amazon titles
    return any(b in head for b in CONFIG.get("clothing_brands", []))


def blocked(title):
    return bool(CONFIG.get("block_keywords") and re.search(CONFIG["block_keywords"], title or "", re.I))


def ali_coupon(p):
    """Store coupon on the product, if it's worth showing (>= $2 off) and still valid."""
    info = p.get("promo_code_info") or {}
    code = info.get("promo_code")
    if not code:
        return None
    m = re.search(r"get USD ([\d.]+) off", info.get("code_value") or "")
    off, mini = (float(m.group(1)) if m else 0), money(info.get("code_mini_spend"))
    end = (info.get("code_availabletime_end") or "")[:10]
    if off < CONFIG.get("coupon_min_off_usd", 2) or (end and end < now().date().isoformat()):
        return None
    return {"code": code, "off": off, "min": mini, "until": end}


def official_store(p, brand):
    """True if the product is sold by the brand's own official/flagship store on AliExpress."""
    shop = (p.get("shop_name") or "").lower()
    norm = re.sub(r"[^a-z0-9]", "", shop)
    return re.sub(r"[^a-z0-9]", "", brand.lower()) in norm and bool(re.search(r"official|flagship", shop))


def ali_ok(p, official=False):
    """Age-appropriate, popular, well-rated, under the price cap."""
    text = " ".join(str(p.get(k) or "") for k in ("product_title", "first_level_category_name", "second_level_category_name"))
    if ALI_BLOCK.search(text):
        return False
    hits = {m.lower() for m in ALI_LICENSED.findall(text)}
    if hits:
        if not official:
            return False
        brand = str(official).lower()
        fam = OFFICIAL_FAMILY.get(brand, set())
        title = (p.get("product_title") or "").lower()
        if brand not in title or any(h not in fam and h != brand for h in hits):
            return False
    cats = f"{p.get('first_level_category_name') or ''} {p.get('second_level_category_name') or ''}"
    if ALI_BLOCK_CATS.search(cats):
        return False
    if blocked(p.get("product_title")):
        return False
    if CONFIG.get("ali_only_block") and re.search(CONFIG["ali_only_block"], p.get("product_title") or "", re.I):
        return False  # Matt, Nov 29: less niche AliExpress stuff (creams, slime, jewelry, refills)
    if re.search(r"(?i)beauty|health|jewelry|hair extension|wigs|food|grocery|beverage|snack|drink", cats):
        return False
    if CONFIG.get("ali_allow") and not re.search(CONFIG["ali_allow"], p.get("product_title") or "", re.I):
        return False  # optional title allowlist; turned off Dec 10 (Matt: too harsh), kept as ali_allow_disabled in config
    if re.match(r"(?i)\s*(for|compatible with)\s", p.get("product_title") or ""):
        return False  # "For DJI/iPhone/Xiaomi ..." = accessory for something else (tech, home & storage, kitchen, toys, tools, travel)
    lo = CONFIG.get("ali_less_often")
    if lo and re.search(lo["regex"], p.get("product_title") or "", re.I) and random.random() < lo.get("skip_share", 0.75):
        return False  # outdoor/decorative lighting: allowed, just much less often (Matt, Nov 30)
    if is_clothing(p.get("product_title")) or re.search(r"(?i)apparel|clothing|underwear|sleepwear", cats):
        return False  # Matt, Nov 28: no clothing from AliExpress, only branded clothing from Amazon
    if CONFIG.get("ali_niche_block") and re.search(CONFIG["ali_niche_block"], (p.get("product_title") or "").lower()):
        return False  # parts / add-ons for one specific device or car: too niche for the channel
    if any(k in (p.get("product_title") or "").lower() for k, v in CONFIG.get("demote_keywords", {}).items() if v >= 35):
        return False  # bedding / linen: Matt wants much less of it
    price = money(p.get("target_sale_price"))
    if not price or price > CONFIG.get("max_price_usd", 75):
        return False
    title = (p.get("product_title") or "").lower()
    if price < CONFIG.get("ali_min_price_usd", 0) and not any(k in title for k in CONFIG.get("ali_min_price_exempt", [])):
        return False
    squishy = any(k in (p.get("product_title") or "").lower() for k in CONFIG.get("ali_min_price_exempt", []))
    if int(p.get("lastest_volume") or 0) < (CONFIG.get("ali_min_sold_exempt", 200) if squishy else CONFIG.get("ali_min_sold", 500)):
        return False
    # fake-capacity storage scam: "2TB" SD cards / flash drives / SSDs for a few dollars
    tl = (p.get("product_title") or "").lower()
    if re.search(r"\b(sd|tf|micro ?sd|memory|flash|usb|pen ?drive|ssd|hard drive|card)\b", tl) and \
            re.search(r"\b([1-9]\d*) ?tb\b", tl) and price < 60:
        return False
    return money(p.get("evaluate_rate")) >= CONFIG.get("ali_min_rating_pct", 90)


def ali_info(p):
    sold = int(p.get("lastest_volume") or 0)
    was = p.get("target_original_price")
    info = {"title": clean(p.get("product_title")), "price": f"${money(p.get('target_sale_price')):.2f}",
            "was": f"${money(was):.2f}" if money(was) > money(p.get("target_sale_price")) else "",
            "discount": p.get("discount") if money(p.get("discount")) >= 5 else "",
            "rating": p.get("evaluate_rate") or "", "image": p.get("product_main_image_url"),
            "images": ([p.get("product_main_image_url")] + [u for u in ((p.get("product_small_image_urls") or {}).get("string") or [])
                                                           if u != p.get("product_main_image_url")])[:CONFIG.get("photos_per_post", 3)],
            "link": p.get("promotion_link") or "", "store": "aliexpress",
            "sold": f"{sold // 1000},000" if sold >= 1000 else str(sold)}
    info["coupon"] = ali_coupon(p)
    info["video"] = p.get("product_video_url") or ""
    return info


def ali_pick(state):
    """Find one AliExpress deal: a random family-friendly search, best-selling first, not posted recently."""
    sys.path.insert(0, str(ROOT / "tools"))
    import aliexpress
    queries = CONFIG.get("ali_queries", [])
    tried = 0
    avoid = recent_themes(state)
    # Matt, Dec 11: two near-identical caster-wheel sets a day apart. A search that produced a post rests for a few days
    cool = (now() - timedelta(days=CONFIG.get("ali_query_cooldown_days", 4))).isoformat()
    used = {q for q, t in state.get("ali_query_used", {}).items() if t >= cool}
    fresh = [x for x in queries if theme_of(None, x.get("en"), x.get("q")) not in avoid and x.get("q") not in used] or \
        [x for x in queries if x.get("q") not in used] or queries
    picks = random.choices(fresh, weights=[x.get("weight", 1) for x in fresh], k=min(CONFIG.get("ali_searches", 4), len(fresh)))
    if arg("keyword"):  # targeted: e.g. --keyword "baseus security b1"
        kw = arg("keyword").lower()
        picks = [{"q": arg("keyword"), "require": arg("require", kw).lower(), "en": arg("category-en", "Top picks"), "he": arg("category-he", "בחירות שלנו")}]
    if not arg("keyword") and random.random() < CONFIG.get("ali_sale_share", 0.4):
        try:
            lists = aliexpress.sale_lists()
            if lists:
                name = random.choice(lists)
                picks = [{"q": name, "sale": True, "en": "AliExpress sale", "he": "מבצע אליאקספרס"}] + picks
        except Exception as e:
            log(f"  (AliExpress sale lists failed: {e})")
    if not arg("keyword") and random.random() < CONFIG.get("ali_hot_share", 0):
        # Matt, Dec 1: the portal's "Hot Deals" (popular + higher commission), still through every filter
        picks = [{"q": "hot deals", "hot": True, "en": "AliExpress hot deals", "he": "דילים חמים באליאקספרס"}] + picks
    for q in picks:
        tried += 1
        try:
            if q.get("hot"):
                prods = aliexpress.hot_products(page=random.randint(1, 8), page_size=50)
            else:
                prods = aliexpress.sale_products(q["q"], page=random.randint(1, 5)) if q.get("sale") else \
                    aliexpress.search(keywords=q["q"], page=1 if arg("keyword") else random.randint(1, 3), page_size=50)
        except Exception as e:
            log(f"  (AliExpress search '{q['q']}' failed: {e})")
            continue
        if q.get("official"):  # licensed toy brands: only from the brand's official store
            prods = [p for p in prods if official_store(p, q["official"])]
        good = [p for p in prods if ali_ok(p, official=q.get("official") or False)]
        if not good and arg("keyword") and arg("approved"):  # Matt approved this specific item: skip cap/sales filters
            good = [p for p in prods if not ALI_BLOCK.search(p.get("product_title") or "") and p.get("promotion_link")]
        if q.get("require"):  # brand searches: only that brand's own products, not "compatible with" items
            good = [p for p in good if q["require"] in (p.get("product_title") or "").lower()[:40]
                    and not re.search(r"\b(for|compatible)\b[^,]{0,25}" + re.escape(q["require"]), (p.get("product_title") or "").lower())]
        # most of the time prefer higher-value items ($25+) when the search has any
        dear = [p for p in good if money(p.get("target_sale_price")) >= CONFIG.get("preferred_min_price_usd", 25)]
        if dear and random.random() < CONFIG.get("higher_value_share", 0.6):
            good = dear
        log(f"[AliExpress · {q['q']}] {len(prods)} results, {len(good)} pass the filters")
        random.shuffle(good)
        good.sort(key=lambda p: -int(p.get("lastest_volume") or 0) * (1 + min(money(p.get("discount")), 60) / 100)
                  * (1.5 if p.get("product_video_url") else 1))
        for p in good[:CONFIG.get("ali_scan", 15)]:
            pid = f"ali-{p['product_id']}"
            fam = title_family(p.get("product_title"))
            if state["posted"].get(pid) or (fam and is_recent(state.get("families", {}).get(fam, ""), CONFIG["repost_after_days"])):
                continue
            if not p.get("promotion_link"):
                continue
            if clashes(state, p.get("product_title")):
                continue
            if (theme_of(None, q.get("en"), p.get("product_title")) or "") in avoid:
                continue
            info = ali_info(p)
            it = {"asin": pid, "rank": 0, "source": "aliexpress", "store": "aliexpress"}
            if not q.get("sale") and not q.get("hot"):
                used_log = state.setdefault("ali_query_used", {})
                used_log[q["q"]] = now().isoformat()
                for k in [k for k, t in used_log.items() if t < cool]:
                    used_log.pop(k)
            return it, info, {"slug": f"aliexpress/{q['q']}", "en": q["en"], "he": q["he"]}
    log(f"  no new AliExpress deal found in {tried} searches")
    return None


# ---------------------------------------------------------------- shekels

FX_F = ROOT / "data" / "fx.json"
_fx = {}


def usd_ils():
    """Today's USD->ILS rate (ECB via frankfurter, cached daily in data/fx.json). None if unknown."""
    if "rate" in _fx:
        return _fx["rate"]
    cached = load_json(FX_F, {})
    today = datetime.now(timezone.utc).date().isoformat()
    rate = cached.get("rate") if cached.get("date") == today else None
    if not rate:
        for url in ("https://api.frankfurter.app/latest?from=USD&to=ILS", "https://open.er-api.com/v6/latest/USD"):
            try:
                j = requests.get(url, timeout=15).json()
                rate = float((j.get("rates") or {}).get("ILS") or 0) or None
                if rate:
                    FX_F.write_text(json.dumps({"date": today, "rate": rate}))
                    break
            except Exception as e:
                log(f"  (exchange rate from {url.split('/')[2]} failed: {e})")
        if not rate and is_recent(cached.get("date", "") + "T00:00:00+00:00" if cached.get("date") else "", 7):
            rate = cached.get("rate")
    _fx["rate"] = rate
    return rate


def shekels(text):
    """'$12.99' -> '~₪47'. Leaves the text as is if it isn't dollars or the rate is unknown."""
    if not text or "$" not in text:
        return text
    usd, rate = money(text), usd_ils()
    if not usd or not rate:
        return text
    return f"~₪{round(usd * rate):,}"


# ---------------------------------------------------------------- variety

def product_type(title):
    t = f" {(title or '').lower()} "
    for k in CONFIG.get("product_types", []):  # list order matters: specific before generic
        if re.search(r"[\s\W]" + re.escape(k), t):
            return k
    return None


def brand_of(title):
    t = (title or "").lower()
    for b in CONFIG.get("brands", []):
        if t.startswith(b.lower() + " ") or f" {b.lower()} " in f" {t[:40]} ":
            return b.lower()
    return None


THEME_SLUGS = {
    "tech": ["electronics", "pc", "wireless", "photo", "videogames", "amazon-devices"],
    "kids": ["toys-and-games", "baby-products", "arts-crafts", "fashion/1040664", "fashion/1040666"],
    "fashion": ["fashion", "luggage"],
    "home": ["home-garden", "appliances", "hi", "lawn-garden", "industrial", "office-products"],
    "kitchen": ["kitchen"],
    "beauty": ["beauty", "hpc"],
    "sport": ["sporting-goods"],
    "pets": ["pet-supplies"],
    "car": ["automotive"],
}
THEME_LABELS = {  # AliExpress search labels (config ali_queries "en")
    "tech": ["tech", "work from home", "smart home", "gaming", "phone & tablet", "top brands"],
    "kids": ["squish", "fidget", "building", "kids", "plush", "arts & crafts", "baby", "official brand store"],
    "fashion": ["fashion", "bags", "accessories", "watches", "jewelry", "travel", "luggage"],
    "home": ["home", "outdoor lighting", "tools", "hanukkah", "school & office", "gift ideas"],
    "kitchen": ["kitchen", "coffee"],
    "sport": ["fitness", "outdoor"],
    "pets": ["pets"],
    "car": ["car"],
}
THEME_WORDS = [  # fallback from the product title
    ("kids", r"\b(kids?|children|toddler|baby|toy|toys|squish\w*|plush|lego|doll|puzzle|stem)\b"),
    ("tech", r"\b(charger|cable|power bank|earbuds|headphones?|speaker|mouse|keyboard|monitor|camera|usb|bluetooth|wifi|smart|ssd|phone|tablet|laptop|gaming)\b"),
    ("fashion", r"\b(shirt|t-shirt|hoodie|jacket|dress|pants|jeans|leggings|sweater|shoes|sneakers|slippers|boots|socks|bag|backpack|watch|jewelry|necklace|bracelet|earrings|sunglasses|wallet)\b"),
    ("kitchen", r"\b(kitchen|knife|pan|pot|blender|frother|coffee|espresso|air fryer|mug|tumbler|bottle|lunch)\b"),
    ("beauty", r"\b(skin|serum|moistur\w*|cleanser|hair|shampoo|makeup|lip|nail|perfume)\b"),
    ("sport", r"\b(fitness|yoga|gym|dumbbell|resistance band|massage gun|bike|camping|hiking)\b"),
    ("pets", r"\b(dog|cat|pet|puppy|kitten)\b"),
    ("car", r"\b(car|dash cam|vehicle)\b"),
    ("home", r"\b(lamp|light|decor|storage|organizer|curtain|rug|pillow|blanket|towel|vacuum|clean\w*|candle|frame|plant)\b"),
]


def theme_of(slug=None, label=None, title=None):
    slug = slug or ""
    for th, slugs in THEME_SLUGS.items():  # most specific slug first
        if slug in slugs:
            return th
    for th, slugs in THEME_SLUGS.items():
        if slug.split("/")[0] in slugs and slug.split("/")[0] != "fashion":
            return th
    if slug.startswith("fashion"):
        return "fashion"
    lab = (label or "").lower()
    for th, words in THEME_LABELS.items():
        if any(w in lab for w in words):
            return th
    for th, rx in THEME_WORDS:
        if re.search(rx, title or "", re.I):
            return th
    return None


def recent_themes(state):
    return state.get("recent_themes", [])[-CONFIG.get("theme_gap_posts", 2):]


def group_of(slug):
    g = (slug or "").split("/")[0]
    return None if g in ("aliexpress", "pick", "") else g


def bucket_of(title, slug=None):
    t = title or ""
    B = CONFIG.get("buckets", {})
    if (slug or "").startswith("fashion") or (B.get("fashion") and re.search(B["fashion"], t, re.I)):
        return "fashion"
    for b in ("organization", "tech"):
        if B.get(b) and re.search(B[b], t, re.I):
            return b
    return "other"


_VARIANT_WORDS = set("""black white grey gray navy blue red green pink purple yellow orange brown beige tan khaki olive
cream ivory silver gold rose peony teal charcoal camel small medium large xlarge xl xxl xs size pack pcs piece pieces
men mens women womens unisex""".split())


def product_key(title):
    """Words that name the product, without colour/size/variant words (Amazon gives each colour its own ASIN)."""
    head = re.split(r"\s[-|,(]\s?|,", (title or "").lower())[0]
    return {w for w in re.findall(r"[a-z0-9]+", head) if len(w) > 2 and w not in _VARIANT_WORDS}


def posted_same_product(title, days=None):
    """Same product (any colour/size/ASIN) posted in the last `days` days? Returns its title or None."""
    k = product_key(title)
    if len(k) < 3:
        return None
    since = (now() - timedelta(days=days or CONFIG.get("same_product_days", 7))).isoformat()
    for x in load_json(ROOT / "data" / "site_deals.json", []):
        if x.get("posted_at", "") >= since:
            o = product_key(x.get("title_en"))
            if o and len(k & o) / len(k | o) >= CONFIG.get("same_product_overlap", 0.8):
                return x.get("title_en")
    return None


def clashes(state, title, slug=None):
    """Variety across BOTH stores: no same product type in the last few posts, no same brand back to back."""
    if "recent_titles" not in state:  # first run with this rule: start from the posts log
        state["recent_titles"] = [x.get("title", "") for x in load_json(ROOT / "data" / "posts.json", [])][-12:]
    recent = state["recent_titles"]
    same = posted_same_product(title)
    if same:  # Matt, Dec 11: the Columbia Glennaker jacket went out twice under two colour ASINs
        return f"same product posted in the last {CONFIG.get('same_product_days', 7)} days ({same[:40]})"
    typ, brand = product_type(title), brand_of(title)
    if typ and typ in [product_type(x) for x in recent[-CONFIG.get("diversity_posts", 6):]]:
        return f"another {typ} was posted recently"
    if typ and CONFIG.get("type_cooldown_hours"):
        since = (now() - timedelta(hours=CONFIG["type_cooldown_hours"])).isoformat()
        if any(x.get("posted_at", "") >= since and product_type(x.get("title")) == typ
               for x in load_json(ROOT / "data" / "posts.json", [])[-120:]):
            return f"a {typ} was posted in the last {CONFIG['type_cooldown_hours']}h"
    if brand and brand in [brand_of(x) for x in recent[-CONFIG.get("brand_gap_posts", 4):]]:
        return f"{brand} was posted recently"
    for cap in CONFIG.get("weekly_caps", []):
        ex = cap.get("exclude")
        hit = lambda t: re.search(cap["pattern"], t or "", re.I) and not (ex and re.search(ex, t or "", re.I))
        if hit(title):
            since = (now() - timedelta(days=cap.get("days", 7))).isoformat()
            n = sum(1 for x in load_json(ROOT / "data" / "posts.json", [])
                    if x.get("posted_at", "") >= since and hit(x.get("title")))
            if n >= cap.get("max", 1):
                return f"weekly cap reached for {cap['name']}"
    bl = CONFIG.get("bucket_limits")
    if bl:  # Matt, Dec 1: split between fashion, tech, organization and other top sellers
        b = bucket_of(title, slug)
        if b in bl:
            last = load_json(ROOT / "data" / "posts.json", [])[-bl.get("window", 12):]
            if sum(1 for x in last if bucket_of(x.get("title"), x.get("category_slug")) == b) >= bl[b]:
                return f"enough {b} posts lately"
    th = theme_of(slug if slug and not slug.startswith(("aliexpress", "pick")) else None, None, title)
    if th and th in recent_themes(state):
        return f"another {th} item was just posted"
    g = group_of(slug)
    if g and g in state.get("recent_groups", [])[-CONFIG.get("group_gap_posts", 2):]:
        return f"another {g} item was one of the last Amazon posts"
    return None


# ---------------------------------------------------------------- Matt's picks (links sent to the bot)

def tg_owner(text):
    owner = str(CONFIG.get("owner_chat_id", ""))
    if owner and TG_TOKEN and not DRY_RUN:
        try:
            requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                          data={"chat_id": owner, "text": text, "disable_web_page_preview": "true"}, timeout=20)
        except Exception:
            pass


def resolve(url):
    try:
        return requests.get(url, timeout=20, allow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}).url
    except Exception:
        return url


def parse_pick(url):
    """Amazon or AliExpress product link (incl. short links) -> ('amazon', ASIN) / ('aliexpress', id) / None."""
    u = url
    if re.search(r"amzn\.to|a\.co/|amzn\.eu|link\.amazon|s\.click\.aliexpress|a\.aliexpress\.com|aliexpress\.com/e/", u):
        u = resolve(u)
    m = re.search(r"amazon\.[a-z.]+/(?:[^/]+/)?(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", u)
    if m:
        return "amazon", m.group(1)
    m = re.search(r"aliexpress\.[a-z.]+/item/(\d+)\.html", u) or re.search(r"[?&]productIds?=(\d+)", u)
    if m:
        return "aliexpress", m.group(1)
    return None


# ---------------------------------------------------------------- deal finder (people send the bot what they want)

FINDER_WELCOME = ("👋 היי! כאן הבוט של IL Deals.\n\n"
                  "🔎 מחפשים משהו מסוים? כתבו לנו בצורה ברורה מה אתם רוצים: סוג המוצר, מותג, מידה ותקציב, "
                  "ונשלח לכם אפשרויות עם משלוח חינם. אם משהו לא יהיה ברור, נשאל אתכם לפני שנשלח.\n\n"
                  "✍️ למשל: \"מעיל Columbia לגבר, מידה L, עד 300 ש״ח\"")


def to_english(text):
    try:
        r = requests.get("https://translate.googleapis.com/translate_a/single",
                         params={"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": text}, timeout=15)
        return "".join(part[0] for part in r.json()[0] if part and part[0]).strip() or text
    except Exception:
        return text


def amazon_session(state):
    """An Amazon session delivering to Israel, or None (blocked / location failed)."""
    if state.get("blocked_until", "") > now().isoformat():
        return None
    try:
        a = Amazon("safari")
        a.load_cookies()
        if COOKIES_F.exists() and a.location_is_israel():
            return a
        for profile in ("safari", "chrome"):
            a = Amazon(profile)
            if a.set_location_israel():
                a.save_cookies()
                return a
    except Exception as e:
        log(f"  amazon session failed: {e}")
    return None


def finder_amazon(state, queries, words, max_usd, want=2):
    """Up to `want` relevant Amazon items with a price and free shipping to Israel: [(asin, info)]."""
    amz = amazon_session(state)
    if not amz:
        return []
    def rel(t):
        t = t.lower()
        return sum(1 for w in words if w and w in t) / max(1, len(words))
    cands = []
    for q in queries[:2]:
        try:
            for asin, title in amz.search_all(q):
                if asin not in [c[0] for c in cands] and rel(title) >= (0.5 if len(words) > 1 else 1):
                    cands.append((asin, title))
        except Exception as e:
            log(f"  finder amazon search failed ({q}): {e}")
            break
        if len(cands) >= 6:
            break
    out = []
    for asin, _ in cands[:6]:
        try:
            info = amz.product(asin)
        except Exception as e:
            log(f"  finder amazon product failed ({asin}): {e}")
            break
        price = money(info.get("price"))
        if not price or info.get("shipping") in ("paid", "no") or (max_usd and price > max_usd):
            continue
        try:
            if info.get("rating") and float(info["rating"]) < 4.0:
                continue
        except ValueError:
            pass
        out.append((asin, info))
        if len(out) >= want:
            break
    return out


def finder_request(state, m, test=False):
    """Search Amazon and AliExpress for what someone asked for and reply with the 3 best options (Matt gets a copy)."""
    user, chat = m.get("from") or {}, (m.get("chat") or {}).get("id")
    text = re.sub(r"^(?:חפש|find)\s*[:：]?\s*", "", (m.get("text") or "").strip(), flags=re.I)[:200]
    if len(text) < 2:
        return
    day = israel_now().date().isoformat()
    lim = state.setdefault("finder_limits", {})
    key = f"{user.get('id')}:{day}"
    lim[key] = lim.get(key, 0) + 1
    state["finder_limits"] = {k: v for k, v in lim.items() if k.endswith(day)}
    if lim[key] > CONFIG.get("finder_per_day", 5) and not test:
        tg("sendMessage", chat_id=chat, text="הגעתם למכסת החיפושים להיום 🙏 נסו שוב מחר, ובינתיים יש המון דילים בערוץ: t.me/topildeals")
        return
    rate = usd_ils() or 3.7
    mx = re.search(r"(?:עד|מתחת\s*ל-?|under|below|max)\s*(\d{2,5})", text, re.I)
    max_usd = int(mx.group(1)) / rate if mx else None
    if mx and re.search(r"\$|dollar|דולר", text, re.I):
        max_usd = int(mx.group(1))
    query = to_english(re.sub(r"(?:עד|מתחת\s*ל-?|under|below|max)\s*\d{2,5}\s*(?:ש\"?ח|ש״ח|שקל\S*|₪|\$|dollars?|דולר)?", "", text, flags=re.I))
    query = re.sub(r"(?i)\b(i'?m looking for|looking for|i want|want|please|search|find)\b", "", query).strip(" .,!?")
    sys.path.insert(0, str(ROOT / "tools"))
    import aliexpress
    stop = r"\b(a|an|the|for|of|my|to|with|and|some|that|is|year|years|old)\b"
    simple = re.sub(r"\s+", " ", re.sub(stop, " ", re.sub(r"\d+", " ", query.lower()))).strip()
    simple = re.sub(r"\b(boy|girl)\b", lambda x: x.group(1) + "s", simple)
    if re.search(r"\bgift\b", simple):
        simple = re.sub(r"\bgift\b", "", simple).strip() + (" toys" if re.search(r"boy|girl|kid|child", simple) else " gift")
    variants = [query, simple, " ".join(simple.split()[:2])]
    words = [w.rstrip("s").replace("'", "") for w in re.findall(r"[a-z']{3,}", simple) if w not in ("room", "home", "kids", "kid")] or \
            [w.rstrip("s") for w in re.findall(r"[a-z']{3,}", simple)]

    def relevance(p):
        t = (p.get("product_title") or "").lower()
        return sum(1 for w in words if w and w in t) / max(1, len(words))
    prods, seen_q = [], set()
    for q in variants:
        q = q.strip()
        if not q or q in seen_q:
            continue
        seen_q.add(q)
        try:
            prods += aliexpress.search(keywords=q, page_size=50)
        except Exception as e:
            log(f"  finder search failed ({q}): {e}")
        if sum(1 for p in prods if ali_ok(p)) >= 8:
            break
    good, seen_ids, seen_names = [], set(), set()
    for p in prods:
        if p.get("product_id") in seen_ids:
            continue
        seen_ids.add(p.get("product_id"))
        name_key = " ".join(re.findall(r"[a-z0-9]+", (p.get("product_title") or "").lower())[:4])
        if name_key in seen_names:
            continue  # same product from another seller: keep the options different
        seen_names.add(name_key)
        price = money(p.get("target_sale_price"))
        if not p.get("promotion_link") or not price or (max_usd and price > max_usd):
            continue
        if not ali_ok(p) or int(p.get("lastest_volume") or 0) < 100:
            continue
        if relevance(p) < (0.5 if len(words) > 1 else 1):
            continue  # must actually be what they asked for
        good.append(p)
    import math
    good.sort(key=lambda p: (-round(relevance(p), 1), -(money(p.get("evaluate_rate")) * math.log10(10 + int(p.get("lastest_volume") or 0)))))
    amz_top = finder_amazon(state, [query, simple], words, max_usd) if CONFIG.get("finder_amazon", True) else []
    top = [("amazon", a) for a in amz_top] + [("ali", p) for p in good[:3 - len(amz_top)]]
    who = f"@{user['username']}" if user.get("username") else (user.get("first_name") or "someone")
    if not top:
        tg("sendMessage", chat_id=chat, text="לא מצאתי כרגע משהו שעומד בסטנדרט שלנו (דירוג גבוה ומשלוח לישראל) 🤔\n"
                                             "נסו לנסח קצת אחרת, ואנחנו נבדוק גם ידנית ונחזור אליכם 🙏")
        tg_owner(f"🔎 Finder: {who} asked \"{text}\" (searched: {query}). No good match, maybe answer by hand.")
        return
    tg("sendMessage", chat_id=chat, text=f"🔎 הנה מה שמצאתי בשבילכם: \"{text}\"")
    lines = []
    for i, (store, p) in enumerate(top, 1):
        if store == "amazon":
            asin, info = p
            url, shop = product_link(asin), "לקנייה באמזון"
            extra = f"\n{RLM}🚚 משלוח חינם"
        else:
            info = ali_info(p)
            try:
                url = aliexpress.link(f"https://www.aliexpress.com/item/{p['product_id']}.html") or info["link"]
            except Exception:
                url = info["link"]
            shop, extra = "לקנייה באליאקספרס", ""
        name = to_hebrew(short(info["title"], 70))
        cap = (f"{RLM}{i}. <b>{esc(name)}</b>\n{RLM}💰 {shekels(info['price'])}"
               + (f" · ⭐ {esc(info['rating'])}" if info.get("rating") else "")
               + (f" · נמכרו {esc(info['sold'])}" if info.get("sold") else "")
               + extra + f"\n{RLM}👉 <a href=\"{esc(url)}\">{shop}</a>")
        r = tg("sendPhoto", chat_id=chat, photo=info["image"], caption=cap, parse_mode="HTML") if info.get("image") else {}
        if not r.get("ok"):
            tg("sendMessage", chat_id=chat, text=cap, parse_mode="HTML", disable_web_page_preview="true")
        lines.append(f"{i}. [{store}] {info['title'][:60]} {info['price']} " + (p[0] if store == "amazon" else f"ali-{p['product_id']}"))
    tg("sendMessage", chat_id=chat, text="🛍️ רוצים עוד? פשוט כתבו חיפוש נוסף. ועוד דילים כל יום בערוץ: t.me/topildeals",
       disable_web_page_preview="true")
    tg_owner(f"🔎 Finder: {who} asked \"{text}\" (searched: {query})\n" + "\n".join(lines))
    log(f"  finder: {who} '{text}' -> {len(top)} results")


def ig_plan_tap(cb, owner):
    data = cb.get("data") or ""
    tg("answerCallbackQuery", callback_query_id=cb.get("id"))
    if str((cb.get("from") or {}).get("id")) != owner or not data.startswith("igp:"):
        return
    _, act, did = data.split(":", 2)
    if act not in ("ok", "no"):
        return
    f = ROOT / "data" / "ig_plan.json"
    try:
        st = json.loads(f.read_text())
    except Exception:
        return
    d = st.get("drafts", {}).get(did)
    if not d:
        tg_owner(f"לא מצאתי את הטיוטה {did}")
        return
    if d.get("status") == "posted":
        tg_owner("הפוסט הזה כבר פורסם.")
        return
    d["status"] = "approved" if act == "ok" else "skipped"
    d["decided"] = now().isoformat()
    f.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    when = d.get("slot", "")[:16].replace("T", " ")
    tg_owner(f"✅ אושר. יעלה לאינסטגרם ב-{when}." if act == "ok" else "⏭️ דילגתי, הפוסט לא יעלה.")
    m = cb.get("message") or {}
    if m.get("message_id"):
        tg("editMessageReplyMarkup", chat_id=owner, message_id=m["message_id"],
           reply_markup=json.dumps({"inline_keyboard": [[{"text": "✅ אושר" if act == "ok" else "⏭️ דולג", "callback_data": "igp:noop:x"}]]}))


def inbox(state):
    """Read messages Matt sent to the bot; product links go into the queue."""
    if not TG_TOKEN or DRY_RUN:
        return
    owner = str(CONFIG.get("owner_chat_id", ""))
    try:
        r = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates",
                         params={"offset": state.get("tg_offset", 0), "timeout": 0,
                                 "allowed_updates": json.dumps(["message", "chat_member", "callback_query"])}, timeout=30).json()
    except Exception as e:
        log(f"  (inbox failed: {e})")
        return
    if not r.get("ok", True):
        log(f"  (inbox: {str(r)[:200]})")
    kinds = [next((k for k in u if k != "update_id"), "?") for u in r.get("result", [])]
    if kinds:
        log(f"  inbox: {len(kinds)} updates {sorted(set(kinds))}")
    for u in r.get("result", []):
        state["tg_offset"] = u["update_id"] + 1
        if u.get("callback_query"):  # Approve / Skip taps on Instagram drafts (tools/ig_plan.py, Dec 27)
            log(f"  inbox: button tap {u['callback_query'].get('data')} from {(u['callback_query'].get('from') or {}).get('id')}")
            ig_plan_tap(u["callback_query"], owner)
            continue
        if u.get("chat_member"):
            track_members(state, u["chat_member"])
            giveaway_join(state, u["chat_member"])
            continue
        m = u.get("message") or {}
        if (m.get("text") or "").strip().lower() in ("/status", "סטטוס", "status") and giveaway_open():
            giveaway_status(state, m)
            continue
        if (m.get("text") or "").startswith("/start") and not giveaway_open() and "giveaway" not in (m.get("text") or ""):
            tg("sendMessage", chat_id=(m.get("chat") or {}).get("id"), text=FINDER_WELCOME)
            continue
        if str((m.get("chat") or {}).get("id")) == owner and (m.get("text") or "").strip() in ("אשר הגרלה", "/approve_draw"):
            state["giveaway_approved"] = now().isoformat()
            tg_owner("👍 Approved. The draw runs on the bot's next run (within 15 minutes).")
            continue
        if str((m.get("chat") or {}).get("id")) == owner and re.match(r"^(?:חפש|find)\s*[:：]", (m.get("text") or "").strip(), re.I):
            finder_request(state, m, test=True)  # Matt can test the finder: "חפש: ..."
            continue
        if (m.get("text") or "").startswith("/start") or (m.get("text") or "").strip() in ("הגרלה", "giveaway") or (
                str((m.get("chat") or {}).get("id")) != owner and giveaway_open()
                and re.search(r"(?i)הגרל|השתתפ|להשתתף|משתתף|כרטיס|giveaway|raffle|lottery", m.get("text") or "")):
            if str((m.get("chat") or {}).get("id")) != owner or "giveaway" in (m.get("text") or ""):
                giveaway_start(state, m)
                continue
        if str((m.get("chat") or {}).get("id")) != owner:
            win = state.get("giveaway_winner") or {}
            if win and str((m.get("from") or {}).get("id")) == str(win.get("id")):
                tg_owner(f"📩 Message from the giveaway winner: {(m.get('text') or '')[:300]}")
                tg("sendMessage", chat_id=m["chat"]["id"], text="תודה! קיבלנו, נשלח לך את הגיפט קארד בקרוב 🎁")
            elif (m.get("text") or "").strip() and CONFIG.get("finder_on", True):
                finder_request(state, m)
            elif (m.get("text") or "").strip():  # finder off (Matt, Dec 14): Matt answers by hand
                u = m.get("from") or {}
                state.setdefault("user_msgs", []).append({"at": now().isoformat(), "chat_id": m["chat"]["id"],
                    "name": f"{u.get('first_name', '')} {u.get('last_name', '')}".strip(), "username": u.get("username", ""),
                    "text": (m.get("text") or "")[:400]})  # so Claude can see who wrote last (Matt, Dec 18)
                state["user_msgs"] = state["user_msgs"][-30:]
                tg_owner(f"📩 Search request from {u.get('first_name', '')} {u.get('last_name', '')} "
                         f"(@{u.get('username', '-')}, chat {m['chat']['id']}):\n{(m.get('text') or '')[:400]}")
                tg("sendMessage", chat_id=m["chat"]["id"], text=CONFIG.get("finder_ack_he") or "תודה! 🙏 קיבלנו את ההודעה.\nכדי שנוכל לעזור, כתבו בבקשה בצורה ברורה מה אתם מחפשים: סוג המוצר, מותג, מידה ותקציב. נעבור על זה ונשלח לכם אפשרויות. אם משהו לא יהיה ברור, נשאל אתכם קודם.")
            continue
        text = (m.get("text") or m.get("caption") or "")
        if m.get("forward_origin") or m.get("forward_from") or m.get("forward_from_chat") or m.get("forward_date"):
            continue  # forwarded posts are just for reference, never queued
        explicit = re.search(r"(?i)\b(post|queue|add)\b|פרסם|תפרסם|לפרסם|תעלה|להעלות", text)
        urls = re.findall(r"https?://\S+", text)
        for ent in (m.get("entities") or []) + (m.get("caption_entities") or []):
            if ent.get("url"):
                urls.append(ent["url"])
        if not urls:
            if text.strip() and not text.startswith("/") and not m.get("photo") and CONFIG.get("finder_on", True):
                finder_request(state, m, test=True)  # Matt's plain-text messages run the finder too
            continue
        if not explicit:
            tg_owner("👀 Got the link, but I didn't queue it. To post it to the channel, send it again with the word "
                     "\"פרסם\" (or \"post\").")
            continue
        for url in dict.fromkeys(urls):
            found = parse_pick(url)
            if not found:
                tg_owner(f"🤔 I couldn't find an Amazon or AliExpress product in this link:\n{url}")
                continue
            store, pid = found
            q = state.setdefault("pick_queue", [])
            key = pid if store == "amazon" else f"ali-{pid}"
            if is_recent(state["posted"].get(key, ""), CONFIG["repost_after_days"]) and not re.search(r"(?i)again|שוב", text):
                tg_owner("🔁 This was already posted in the last 7 days, so I skipped it. Add \"שוב\" to post it again.")
                continue
            if any(x["store"] == store and x["id"] == pid for x in q):
                tg_owner("👍 Already in the queue")
                continue
            q.append({"store": store, "id": pid, "url": url, "at": now().isoformat()})
            tg_owner(f"✅ Added to the queue ({'Amazon' if store == 'amazon' else 'AliExpress'}). "
                     f"Position {len(q)}, it goes out on one of the next posting slots.")
            log(f"Queued Matt's pick: {store} {pid}")


# ---------------------------------------------------------------- $50 giveaway

def giveaway_cfg():
    g = CONFIG.get("giveaway") or {}
    return g if g.get("start") else None


def giveaway_open():
    g = giveaway_cfg()
    today = israel_now().date().isoformat()
    return bool(g) and g["start"] <= today <= g["end"]


def tg(method, **data):
    try:
        return requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", data=data, timeout=20).json()
    except Exception as e:
        log(f"  (telegram {method} failed: {e})")
        return {}


def is_member(user_id):
    r = tg("getChatMember", chat_id=TG_CHAT, user_id=user_id)
    return (r.get("result") or {}).get("status") in ("member", "administrator", "creator", "restricted")


def add_entrant(state, user, via):
    ent = state.setdefault("giveaway_entries", {})
    uid = str(user["id"])
    if uid in ent or user.get("is_bot"):
        return False
    ent[uid] = {"name": (user.get("first_name") or "")[:40], "username": user.get("username") or "",
                "via": via, "at": now().isoformat()}
    log(f"Giveaway entry #{len(ent)} ({via})")
    return True


REF_MAX = 10


def ref_link(state, uid):
    """Personal invite link for an entrant (created once by the bot, which is a channel admin)."""
    refs = state.setdefault("giveaway_refs", {})
    r = refs.setdefault(str(uid), {"link": "", "joined": []})
    if not r["link"]:
        res = tg("createChatInviteLink", chat_id=TG_CHAT, name=f"ref-{uid}"[:32])
        r["link"] = (res.get("result") or {}).get("invite_link", "")
        if r["link"]:
            state.setdefault("giveaway_link_owner", {})[r["link"]] = str(uid)
    return r["link"]


def share_buttons(link):
    from urllib.parse import quote
    g = giveaway_cfg() or {}
    msg = (f"🎁 מגרילים {g.get('prize_short', 'גיפט קארד של $50 לאמזון')}! מצטרפים לערוץ הדילים IL Deals "
           "(אמזון, אליאקספרס ו-KSP עם משלוח לארץ) ולוחצים \"להשתתף\" בהודעה המוצמדת 👇\n" + link)
    return json.dumps({"inline_keyboard": [
        [{"text": "📲 שיתוף בוואטסאפ", "url": "https://wa.me/?text=" + quote(msg)}],
        [{"text": "✈️ שיתוף בטלגרם", "url": "https://t.me/share/url?url=" + quote(link) + "&text=" + quote(msg.rsplit("\n", 1)[0])}],
    ]})


def ticket_no(state, uid):
    """Personal giveaway number = order of registration (Matt, Dec 31: everyone gets a number, the draw names a number)."""
    ent = state.get("giveaway_entries", {})
    order = sorted(ent, key=lambda u: ent[u].get("at", ""))
    return order.index(str(uid)) + 1 if str(uid) in ent else 0


def entries_of(state, uid, check=False):
    joined = (state.get("giveaway_refs", {}).get(str(uid)) or {}).get("joined", [])
    if check:
        joined = [j for j in joined if is_member(j)]
    return 1 + min(REF_MAX, len(joined))


def giveaway_status(state, m):
    user, chat = m.get("from") or {}, (m.get("chat") or {}).get("id")
    uid = str(user.get("id"))
    if uid not in state.get("giveaway_entries", {}):
        return giveaway_start(state, m)
    link = ref_link(state, uid)
    n = entries_of(state, uid)
    tg("sendMessage", chat_id=chat, disable_web_page_preview="true", reply_markup=share_buttons(link) if link else None, text=(
        f"🎟️ יש לך {n} כרטיסים בהגרלה (מתוך 11 אפשריים)\n"
        f"👥 חברים שהצטרפו דרכך: {n - 1}\n\n"
        f"כל חבר שמצטרף דרך הקישור האישי שלך = עוד כרטיס 🎁\n👉 {link}"))


def track_members(state, cm):
    """Count channel joins and leaves per Israel day (Matt, Dec 5). Telegram only reports these to admins' bots."""
    new = (cm.get("new_chat_member") or {}).get("status")
    old = (cm.get("old_chat_member") or {}).get("status")
    inside = ("member", "administrator", "creator", "restricted")
    kind = "joined" if new in inside and old not in inside else "left" if old in inside and new not in inside else ""
    if kind:
        day = israel_now().date().isoformat()
        d = state.setdefault("member_log", {}).setdefault(day, {"joined": 0, "left": 0})
        d[kind] += 1
        state["member_log"] = dict(sorted(state["member_log"].items())[-90:])


def giveaway_join(state, cm):
    """Someone joined the channel. They are NOT entered until they press the giveaway button (Matt, Dec 9);
    a join through a member's personal link still gives that member an extra ticket."""
    if not giveaway_open():
        return
    new, old = cm.get("new_chat_member") or {}, cm.get("old_chat_member") or {}
    if new.get("status") == "member" and old.get("status") in ("left", "kicked", None):
        user = new.get("user") or {}
        uid = str(user.get("id"))
        seen = state.setdefault("giveaway_seen", [])
        first_time = uid not in seen and uid not in state.get("giveaway_entries", {})
        if uid not in seen:
            seen.append(uid)
        link = ((cm.get("invite_link") or {}).get("invite_link") or "")
        owner = state.get("giveaway_link_owner", {}).get(link)
        if owner and owner != uid and first_time and not user.get("is_bot"):
            r = state["giveaway_refs"].setdefault(owner, {"link": link, "joined": []})
            if uid not in r["joined"]:
                r["joined"].append(uid)
                n = entries_of(state, owner)
                log(f"Giveaway referral: {owner} brought {uid} ({len(r['joined'])} so far)")
                name = (user.get("first_name") or "חבר/ה")[:30]
                more = "הגעת למקסימום, כל הכבוד! 🏆" if len(r["joined"]) >= REF_MAX else "ממשיכים? כל חבר נוסף = עוד כרטיס 👇"
                tg("sendMessage", chat_id=owner, text=f"🎉 {name} הצטרף/ה דרך הקישור שלך! יש לך עכשיו {n} כרטיסים בהגרלה.\n{more}")


def giveaway_start(state, m):
    """User pressed the giveaway button (opens the bot with /start giveaway)."""
    user, chat = m.get("from") or {}, (m.get("chat") or {}).get("id")
    g = giveaway_cfg()
    if not g:
        return
    if not giveaway_open():
        tg("sendMessage", chat_id=chat, text="ההגרלה לא פעילה כרגע. עקבו אחרי הערוץ לדילים והגרלות הבאות 🙏\nt.me/topildeals")
        return
    if not is_member(user.get("id")):
        tg("sendMessage", chat_id=chat, text="כמעט! 🙌 כדי להשתתף צריך להצטרף לערוץ קודם:\n👉 t.me/topildeals\n\n"
                                             "אחרי שהצטרפתם, שלחו כאן \"הגרלה\" ונבדוק שוב.")
        return
    new = add_entrant(state, user, "bot")
    draw = g["draw"]
    link = ref_link(state, user.get("id"))
    n = entries_of(state, user.get("id"))
    tg("sendMessage", chat_id=chat, disable_web_page_preview="true", parse_mode="HTML",
       reply_markup=share_buttons(link) if link else None, text=(
        f"✅ {'אתם בהגרלה!' if new else 'אתם כבר רשומים להגרלה 👍'}\n🎟️ המספר האישי שלכם בהגרלה: <b>#{ticket_no(state, user.get('id'))}</b>\n"
        f"יש לכם {n} {'כרטיס' if n == 1 else 'כרטיסים'}.\n\n"
        f"🚀 רוצים להגדיל את הסיכוי? הזמינו חברים!\n"
        f"כל חבר שמצטרף לערוץ דרך הקישור האישי שלכם = עוד כרטיס, עד 10 חברים (11 כרטיסים).\n\n"
        f"👇 הקישור האישי שלכם (או פשוט לחצו על הכפתורים לשיתוף):\n{link}\n\n"
        f"🎁 הפרס: {g.get('prize_he', 'גיפט קארד של $50 לאמזון')}\n"
        + (f"🗓️ ההגרלה כשנגיע ל-{g['goal']} חברים בערוץ (ולכל המאוחר ב-{draw[8:10]}.{draw[5:7]}). רק חברים שעדיין בערוץ בזמן ההגרלה נספרים.\n"
           if g.get("goal") else f"🗓️ ההגרלה ב-{draw[8:10]}/{draw[5:7]} ב-{g.get('draw_hour', 12)}:00. רק חברים שעדיין בערוץ בזמן ההגרלה נספרים.\n") +
        f"📊 לבדוק כמה כרטיסים יש לכם: שלחו כאן \"סטטוס\""))


def channel_count():
    r = tg("getChatMemberCount", chat_id=TG_CHAT)
    return int(r.get("result") or 0)


def giveaway_launch_text(n, g):
    if g.get("date_only"):  # Matt, Dec 14: fixed draw date, registration needed
        return (f"🎁 <b>מגרילים {esc(g['prize_short'])} בין חברי הערוץ!</b>\n"
                f"{esc(g.get('prize_note_he', ''))}\n\n"
                f"🗓️ ההגרלה ב-{g['draw'][8:10]}.{g['draw'][5:7]}, אוטומטית 🎲\n\n"
                "<b>איך משתתפים?</b>\n1️⃣ נשארים חברים בערוץ\n2️⃣ לוחצים \"להשתתף\" למטה ונרשמים\n\n"
                "👥 על כל חבר שמצטרף לערוץ דרך הקישור האישי שלכם, מקבלים עוד כרטיס (עד 11 כרטיסים)\n\n"
                f"📊 כבר {n} חברים בערוץ\n"
                "👇 לחצו להרשמה ולקבלת הקישור האישי שלכם")
    return (f"🎯 <b>יעד: {g['goal']} חברים בערוץ!</b>\n"
            f"כשנגיע ל-{g['goal']}, מגרילים <b>{esc(g['prize_short'])}</b> לאחד מחברי הקבוצה 🎁\n"
            f"{esc(g.get('prize_note_he', ''))}\n\n"
            "רוצים סיכוי גדול יותר? הזמינו חברים!\n"
            "👥 כל חבר שמצטרף דרך הקישור האישי שלכם = עוד כרטיס (עד 11 כרטיסים)\n\n"
            f"📊 כרגע: <b>{n}/{g['goal']}</b>\n"
            + (f"🗓️ ההגרלה ב-{g['draw'][8:10]}.{g['draw'][5:7]} ב-{g.get('draw_hour', 12)}:00, רק בין מי שלחץ \"להשתתף\"\n"
               if g.get("date_only") else f"🗓️ ההגרלה כשנגיע ל-{g['goal']}, ולכל המאוחר ב-{g['draw'][8:10]}.{g['draw'][5:7]}\n")
            + "👇 לחצו לקבלת הקישור האישי שלכם")


def giveaway_launch(state, test=False):
    """Post (and pin) the goal giveaway announcement; test=True sends it to Matt only."""
    g = giveaway_cfg()
    if not g or not g.get("goal"):
        return
    me = tg("getMe").get("result", {}).get("username", "")
    kb = json.dumps({"inline_keyboard": [[{"text": "🎁 להשתתף", "url": f"https://t.me/{me}?start=giveaway"}]]})
    chat = str(CONFIG.get("owner_chat_id")) if test else TG_CHAT
    n = channel_count()
    r = tg("sendMessage", chat_id=chat, parse_mode="HTML", reply_markup=kb, disable_web_page_preview="true",
           text=giveaway_launch_text(n, g))
    log(f"Giveaway launch{' (test to Matt)' if test else ''}: {str(r)[:120]}")
    if r.get("ok") and not test:
        mid = r["result"]["message_id"]
        state["giveaway_launch_msg"] = mid
        state["giveaway_last_count"] = n
        state["giveaway_last_milestone"] = n // 50 * 50
        tg("pinChatMessage", chat_id=TG_CHAT, message_id=mid, disable_notification="true")


def giveaway_progress(state):
    """Keep the pinned counter current, and post a short update every 50 new members."""
    g = giveaway_cfg()
    mid = state.get("giveaway_launch_msg")
    if not g or not g.get("goal") or not mid or state.get("giveaway_winner") or not giveaway_open():
        return
    n = channel_count()
    if n and n != state.get("giveaway_last_count"):
        me = tg("getMe").get("result", {}).get("username", "")
        kb = json.dumps({"inline_keyboard": [[{"text": "🎁 להשתתף", "url": f"https://t.me/{me}?start=giveaway"}]]})
        tg("editMessageText", chat_id=TG_CHAT, message_id=mid, parse_mode="HTML", reply_markup=kb,
           disable_web_page_preview="true", text=giveaway_launch_text(n, g))
        state["giveaway_last_count"] = n
    m = n // 50 * 50
    if n < g["goal"] and m > state.get("giveaway_last_milestone", 0) and not g.get("date_only"):
        state["giveaway_last_milestone"] = m
        tg("sendMessage", chat_id=TG_CHAT, parse_mode="HTML", disable_notification="true", text=(
            f"🔥 <b>{n}/{g['goal']}!</b> עוד {g['goal'] - n} חברים ומגרילים {esc(g['prize_short'])} 🎁\n"
            "שתפו את הקישור האישי שלכם (שלחו לבוט \"סטטוס\")"))


def giveaway_reminder(state, test=False):
    """Config giveaway["reminders"]: [{sid, at (UTC ISO), text_he: [lines]}] posted once with the "להשתתף" button (Matt, Dec 14)."""
    g = giveaway_cfg()
    if not g:
        return
    done = state.setdefault("giveaway_reminders_done", [])
    for r in g.get("reminders", []):
        if r["sid"] in done or (not test and r.get("at", "9") > now().isoformat()):
            continue
        me = tg("getMe").get("result", {}).get("username", "")
        kb = json.dumps({"inline_keyboard": [[{"text": r.get("button_he", "🎁 להשתתף"), "url": f"https://t.me/{me}?start=giveaway"}]]})
        n = channel_count()
        ent_n = len(state.get("giveaway_entries", {}))
        reg = f"https://t.me/{me}?start=giveaway"
        text = "\n".join(l.replace("{n}", str(n)).replace("{left}", str(max(0, g["goal"] - n))).replace("{reg}", reg).replace("{entries}", str(ent_n))
                         for l in r["text_he"])
        chat = str(CONFIG.get("owner_chat_id")) if test else TG_CHAT
        if r.get("image") and (ROOT / r["image"]).exists():
            try:
                with open(ROOT / r["image"], "rb") as fh:
                    res = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto", timeout=60,
                                        data={"chat_id": chat, "caption": text, "parse_mode": "HTML", "reply_markup": kb},
                                        files={"photo": fh}).json()
            except Exception as e:
                res = {"error": str(e)}
        else:
            res = tg("sendMessage", chat_id=chat, parse_mode="HTML", reply_markup=kb, disable_web_page_preview="true", text=text)
        log(f"Giveaway reminder {r['sid']}{' (test to Matt)' if test else ''}: {str(res)[:120]}")
        if res.get("ok") and not test:
            done.append(r["sid"])
        return


def text_posts(state, test=""):
    """Config "text_posts": [{sid, at (UTC ISO), until, text_he: [lines], button: [label, url], image: repo path}], each posted once (Matt, Dec 31).
    test = a sid: send that one to Matt only."""
    done = state.setdefault("text_posts_done", [])
    for p in CONFIG.get("text_posts", []):
        if test:
            if p["sid"] != test:
                continue
        elif DRY_RUN or p["sid"] in done or not p["at"] <= now().isoformat() <= p.get("until", "9"):
            continue
        kb = {"reply_markup": json.dumps({"inline_keyboard": [[{"text": p["button"][0], "url": p["button"][1]}]]})} if p.get("button") else {}
        chat, text, res = str(CONFIG.get("owner_chat_id")) if test else TG_CHAT, "\n".join(RLM + l if l else "" for l in p["text_he"]), {}
        if p.get("image"):  # picture in the repo, text as its caption
            try:
                with open(p["image"], "rb") as f:
                    res = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto", files={"photo": f}, timeout=60,
                                        data={"chat_id": chat, "parse_mode": "HTML", "caption": text, **kb}).json()
            except OSError as e:  # missing file or no connection. A timeout may still have gone out, so don't send twice
                log(f"  (text post image failed: {e})")
                if isinstance(e, requests.exceptions.ReadTimeout):
                    done.append(p["sid"])
                    return
        if not res.get("ok"):
            res = tg("sendMessage", chat_id=chat, parse_mode="HTML", disable_web_page_preview="true", text=text, **kb)
        log(f"Text post {p['sid']}{' (test to Matt)' if test else ''}: {str(res)[:160]}")
        if res.get("ok") and not test:
            done.append(p["sid"])
            save_state(state)
        return


def giveaway_draw(state):
    """On draw day (from 12:00), pick a random entrant who is still in the channel and announce."""
    g = giveaway_cfg()
    if not g or state.get("giveaway_winner") or DRY_RUN:
        return
    now_il = israel_now()
    subs = channel_count() if g.get("goal") else 0
    goal_hit = bool(g.get("goal")) and subs >= g["goal"] and not g.get("date_only")  # Matt, Dec 14: draw on the date only
    if not goal_hit and (now_il.date().isoformat() < g["draw"] or now_il.hour < g.get("draw_hour", 12)):
        return
    ent = state.get("giveaway_entries", {})
    if g.get("needs_approval") and not state.get("giveaway_approved"):
        # Matt confirms before anything is drawn (Dec 9)
        draw_utc = datetime.fromisoformat(f"{g['draw']}T{g.get('draw_hour', 12):02d}:00:00").replace(tzinfo=ZoneInfo("Asia/Jerusalem")).astimezone(timezone.utc).isoformat()
        if not state.get("giveaway_approval_asked") or state["giveaway_approval_asked"] < draw_utc:
            state["giveaway_approval_asked"] = now().isoformat()
            tickets = sum(entries_of(state, u) for u in ent)
            tg_owner(f"🎯 {'הגענו ל-' + str(subs) + ' חברים!' if goal_hit else 'הגיע מועד ההגרלה.'} "
                     f"{len(ent)} משתתפים, {tickets} כרטיסים.\nשלח כאן \"אשר הגרלה\" כדי להגריל ולהכריז על הזוכה בערוץ.")
        return
    # one ticket each + one per friend they brought who is still in the channel (max 10 extra)
    weights = {uid: entries_of(state, uid, check=True) for uid in ent}
    ids = []
    pool = dict(weights)
    while pool:  # weighted shuffle: draw without replacement
        uid = random.choices(list(pool), weights=list(pool.values()))[0]
        ids.append(uid)
        pool.pop(uid)
    tg_owner(f"🎟️ Draw tickets: {sum(weights.values())} across {len(weights)} entrants")
    for uid in ids:
        if is_member(uid):
            w = ent[uid]
            state["giveaway_winner"] = {"id": uid, **w, "at": now().isoformat()}
            save_state(state)  # save before announcing: a crash later in the run caused a second draw (Dec 1)
            shown = f"@{w['username']}" if w.get("username") else w.get("name") or "זוכה"
            tag = esc(shown) if w.get("username") else f'<a href="tg://user?id={uid}">{esc(shown)}</a>'  # tagged (Matt, Dec 9)
            prize = g.get("prize_short", "גיפט קארד של $50 לאמזון")
            head = (f"🎉 <b>הגענו ל-{g['goal']}! תודה לכולכם</b> 🙏" if g.get("goal") and channel_count() >= g["goal"]
                    else "🎉 <b>יש לנו זוכה!</b>")
            tg("sendMessage", chat_id=TG_CHAT, parse_mode="HTML", text=(
                f"{head}\n\n🎟️ המספר הזוכה: <b>#{ticket_no(state, uid)}</b>\nהזוכה ב-{esc(prize)} הוא/היא… {tag}! 🏆\n"
                f"השתתפו {len(ent)} חברי ערוץ. תודה לכולם, והגרלות נוספות בדרך 😉\n\n"
                f"לזוכה: שלחו לבוט הודעה תוך 72 שעות כדי לקבל את הפרס."))
            r = tg("sendMessage", chat_id=uid, text=g.get("winner_dm_he", "🎉 זכית בהגרלה! שלח/י כאן הודעה ונחזור אליך עם הפרס."))
            tg_owner(f"🎉 Giveaway winner: {shown} (id {uid}, entered via {w['via']}). "
                     f"{'Messaged them.' if r.get('ok') else 'Could not message them (never opened the bot); they were asked to message the bot.'} "
                     f"{len(ent)} entries in total.")
            return
    tg_owner("⚠️ Giveaway draw: no eligible entrants found.")


def all_focus():
    """config "focus" (NeeDoh) plus "focus_extra" (e.g. brand fashion), each with its own hours."""
    return [f for f in [CONFIG.get("focus") or {}] + list(CONFIG.get("focus_extra", [])) if f.get("hours")]


def focus_ali(fc, st):
    """Focus fallback on AliExpress (Matt, Nov 22): well-reviewed "brand-style" items, labelled as such."""
    a = fc.get("aliexpress") or {}
    if not a.get("queries"):
        return None
    sys.path.insert(0, str(ROOT / "tools"))
    import aliexpress
    cands, seen = [], set()
    for q in a["queries"]:
        try:
            prods = aliexpress.search(keywords=q, page_size=50)
        except Exception as e:
            log(f"  focus ali search failed: {e}")
            continue
        for p in prods:
            pid = str(p.get("product_id"))
            t = (p.get("product_title") or "").lower()
            if pid in seen or not p.get("promotion_link"):
                continue
            seen.add(pid)
            if not any(w in t for w in fc.get("require_any", [])) or ALI_BLOCK.search(t) \
                    or (a.get("avoid") and re.search(a["avoid"], t, re.I)):
                continue
            if money(p.get("evaluate_rate")) < a.get("min_rating", 95) or int(p.get("lastest_volume") or 0) < a.get("min_sold", 5000):
                continue
            key = f"ali-{pid}"
            if st.get("posted", {}).get(key) and is_recent(st["posted"][key], fc.get("repost_days", 14)):
                continue
            cands.append(p)
    if not cands:
        log("  focus ali: nothing suitable")
        return None
    p = random.choice(sorted(cands, key=lambda x: -int(x.get("lastest_volume") or 0))[:5])
    info = ali_info(p)
    info["style_of"] = fc.get("name", "")
    log(f"  focus ali: {p.get('product_id')} {info['title'][:60]}")
    return ({"asin": f"ali-{p['product_id']}", "rank": 0, "source": "pick", "store": "aliexpress"}, info,
            {"slug": "pick", "en": "Our pick", "he": "הבחירה שלנו"})


def coupon_deal(st):
    """Daily coupon deal (Matt, Dec 2): a hot AliExpress product that passes every filter and has a working store code."""
    sys.path.insert(0, str(ROOT / "tools"))
    import aliexpress
    cands = []
    for page in random.sample(range(1, 11), 6):
        try:
            prods = aliexpress.hot_products(page=page, page_size=50)
        except Exception as e:
            log(f"  coupon deal: hot products failed: {e}")
            continue
        for p in prods:
            key = f"ali-{p.get('product_id')}"
            if not p.get("promotion_link") or not ali_ok(p) or not ali_coupon(p):
                continue
            if st.get("posted", {}).get(key) and is_recent(st["posted"][key], CONFIG.get("repost_after_days", 7)):
                continue
            cands.append(p)
        if len(cands) >= 8:
            break
    if len(cands) < 3:  # codes are rare on the hot list: also scan a few regular searches
        qs = [q["q"] if isinstance(q, dict) else q for q in CONFIG.get("ali_queries", [])]
        for q in random.sample(qs, min(12, len(qs))):
            try:
                prods = aliexpress.search(keywords=q, page_size=50)
            except Exception:
                continue
            for p in prods:
                key = f"ali-{p.get('product_id')}"
                if p.get("promotion_link") and ali_ok(p) and ali_coupon(p) and not (
                        st.get("posted", {}).get(key) and is_recent(st["posted"][key], CONFIG.get("repost_after_days", 7))):
                    cands.append(p)
    if not cands:
        log("  coupon deal: no product with a valid code right now")
        return None
    # best value: biggest code relative to price, then popularity
    cands.sort(key=lambda p: -(ali_coupon(p)["off"] / max(money(p.get("target_sale_price")), 1)) * (1 + int(p.get("lastest_volume") or 0) / 5000))
    p = cands[0]
    info = ali_info(p)
    info["coupon_deal"] = True
    log(f"  coupon deal: {p.get('product_id')} {info['title'][:60]} code {info['coupon']}")
    return ({"asin": f"ali-{p['product_id']}", "rank": 0, "source": "pick", "store": "aliexpress"}, info,
            {"slug": "pick", "en": "Coupon deal", "he": "דיל עם קופון"})


def pick_details(pick, amz_factory):
    """Look up a queued pick. Returns (it, info, category) or a string with the reason it can't be posted."""
    cat = {"slug": "pick", "en": "Our pick", "he": "הבחירה שלנו"}
    if pick["store"] == "ksp":  # KSP blocks GitHub's servers, so the pick carries its own data (read in Matt's browser)
        price = float(pick.get("price") or 0)
        was = float(pick.get("was") or 0)
        ils = lambda v: f"₪{v:,.0f}" if float(v).is_integer() else f"₪{v:,.1f}"
        info = {"title": pick.get("title") or "", "price": ils(price), "was": ils(was) if was > price else "",
                "discount": f"{round(100 * (1 - price / was))}%" if was > price else "", "rating": "", "store": "ksp",
                "image": pick.get("image") or "", "images": pick.get("images") or [u for u in [pick.get("image")] if u], "desc_he": pick.get("desc_he") or "",
                "link": f"https://ksp.co.il/appkey/{CONFIG.get('ksp_aff', '22544')}/item/{pick['id']}", "sold": ""}
        for k in ("note_he", "note_en", "ship_he"):
            if pick.get(k):
                info[k] = pick[k]
        return ({"asin": f"ksp-{pick['id']}", "rank": 0, "source": "pick", "store": "ksp"}, info,
                {"slug": "pick", "en": "KSP deal", "he": "דיל KSP"})
    if pick["store"] == "ali_coupon":
        st = load_json(STATE_FILE, {}) if not isinstance(pick.get("_state"), dict) else pick["_state"]
        return coupon_deal(st) or "no coupon deal right now"
    if pick["store"] == "aliexpress_search":
        sys.path.insert(0, str(ROOT / "tools"))
        import aliexpress
        req = [w.lower() for w in pick.get("require", [])]
        found = None
        for q in [pick["id"]] + pick.get("alt", []):
            for p in aliexpress.search(keywords=q, page_size=50):
                t = (p.get("product_title") or "").lower()
                if all(w in t for w in req) and p.get("promotion_link") and money(p.get("evaluate_rate")) >= 85 \
                        and not ALI_BLOCK.search(t) and not (pick.get("avoid") and re.search(pick["avoid"], t)):
                    found = p
                    break
            if found:
                break
        if not found:
            return f"couldn't find \"{pick['id']}\" on AliExpress"
        pick = {**pick, "store": "aliexpress", "id": str(found["product_id"])}
    if pick["store"] == "amazon_focus":  # a brand Matt wants a steady selection of (e.g. NeeDoh)
        amz = amz_factory()
        if not amz:
            return None
        every = [CONFIG.get("focus") or {}] + list(CONFIG.get("focus_extra", []))  # incl. manual-only lists (hours [])
        fc = next((f for f in every if f.get("name") == pick.get("id")), CONFIG.get("focus", {}))
        st = load_json(STATE_FILE, {}) if not isinstance(pick.get("_state"), dict) else pick["_state"]
        recent_days = fc.get("repost_days", 14)
        seen = []
        qs = list(fc.get("queries", []))
        if fc.get("queries_per_run"):  # big query lists (fashion): a random few each time, for variety
            random.shuffle(qs)
            qs = qs[:fc["queries_per_run"]]
        for q in qs:
            for asin, title in amz.search_all(q, fc.get("require_any", []),
                                              None if fc.get("allow_over_cap") else CONFIG.get("max_price_usd", 75)):
                if asin in seen or (fc.get("avoid") and re.search(fc["avoid"], title, re.I)) or \
                        (fc.get("require_re") and not re.search(fc["require_re"], title, re.I)):
                    continue
                seen.append(asin)
        fresh = [a for a in seen if not (st.get("posted", {}).get(a) and is_recent(st["posted"][a], recent_days))]
        if not fresh:
            return focus_ali(fc, st) or "no new %s items right now" % fc.get("name", "focus")
        tried = []
        log(f"  focus {fc.get('name')}: {len(seen)} search results, {len(fresh)} not posted recently")
        for asin in fresh[:12]:  # first one that actually has a price and ships free to Israel
            info = amz.product(asin)
            if not info.get("price") or info.get("shipping") in ("paid", "no"):
                tried.append(asin)
                continue
            if over_cap(info) and not fc.get("allow_over_cap"):  # automatic slots stay under $75 (no import tax), Matt, Dec 7
                log(f"     {asin} {info.get('price')} is over the ${CONFIG.get('max_price_usd', 75)} cap, skipping")
                tried.append(asin)
                continue
            if not info.get("discount") and discount_pct(info):
                info["discount"] = f"{discount_pct(info)}%"
            return {"asin": asin, "rank": 0, "source": "pick"}, info, cat
        ali = focus_ali(fc, st)
        if ali:
            return ali
        return f"none of {len(tried)} {fc.get('name', 'focus')} items had a price with free shipping to Israel"
    if pick["store"] == "amazon_search":
        amz = amz_factory()
        if not amz:
            return None
        asin = None
        for q in [pick["id"]] + pick.get("alt", []):
            asin = amz.search(q, pick.get("require", []))
            if asin:
                break
        if not asin:
            return f"couldn't find \"{pick['id']}\" on Amazon"
        pick = {**pick, "store": "amazon", "id": asin}
    if pick["store"] == "aliexpress":
        sys.path.insert(0, str(ROOT / "tools"))
        import aliexpress
        res = aliexpress.call("aliexpress.affiliate.productdetail.get", product_ids=pick["id"],
                              target_currency="USD", target_language="EN", country="IL",
                              tracking_id=aliexpress.TRACKING_ID)
        prods = aliexpress._products(res)
        if not prods:
            return "AliExpress didn't return this product (it may not be in the affiliate program)"
        p = prods[0]
        info = ali_info(p)
        if pick.get("video"):  # Matt wants the product video and the API doesn't return one: URL found on the page
            info["video"] = pick["video"]
        if pick.get("title"):  # honest title when the listing's specs are implausible
            info["title"] = pick["title"]
        if not info["link"]:
            info["link"] = aliexpress.link(f"https://www.aliexpress.com/item/{pick['id']}.html") or ""
        if not info["link"]:
            return "no affiliate link available for this product"
        return {"asin": f"ali-{pick['id']}", "rank": 0, "source": "pick", "store": "aliexpress"}, info, cat
    amz = amz_factory()
    if not amz:
        return None  # Amazon unavailable right now: try again later
    info = amz.product(pick["id"])
    if not info.get("price"):
        return "no price found on Amazon"
    if info.get("shipping") in ("paid", "no") and not pick.get("ship_ok"):  # ship_ok: Matt checked shipping himself
        return "Amazon doesn't ship it free to Israel"
    if not info.get("discount") and discount_pct(info):
        info["discount"] = f"{discount_pct(info)}%"
    return {"asin": pick["id"], "rank": 0, "source": "pick"}, info, cat


def brand_pin(state, test=False):
    """Pinned brands post (config "brand_pin": image path + HTML caption). test: to Matt only; else post and pin."""
    b = CONFIG.get("brand_pin") or {}
    if not b:
        log("brand pin: no config")
        return
    chat = str(CONFIG.get("owner_chat_id", "")) if test else TG_CHAT
    if test:
        tg("sendMessage", chat_id=chat, text="📝 Pinned brands post PREVIEW (not posted):")
    try:
        with open(ROOT / b["image"], "rb") as f:
            r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
                              data={"chat_id": chat, "caption": "\n".join(b["caption_he"]), "parse_mode": "HTML"},
                              files={"photo": f}, timeout=60).json()
    except Exception as e:
        log(f"brand pin failed: {e}")
        return
    log(f"brand pin{' (test)' if test else ''}: {str(r)[:160]}")
    if r.get("ok") and not test:
        mid = r["result"]["message_id"]
        tg("pinChatMessage", chat_id=TG_CHAT, message_id=mid, disable_notification="true")
        state["brand_pin_msg"] = mid


# ---------------------------------------------------------------- coupon posts

def amazon_israel(state):
    """An Amazon session that delivers to Israel, or None (blocked / location not set)."""
    if state.get("blocked_until", "") > now().isoformat():
        return None
    a = Amazon("safari")
    a.load_cookies()
    if COOKIES_F.exists() and a.location_is_israel():
        return a
    for profile in ("safari", "chrome"):
        a = Amazon(profile)
        if a.set_location_israel():
            a.save_cookies()
            return a
    return None


GROUP_NUMS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]


def numbered_photo(photo, n):
    """Put a navy/gold number badge in the photo's corner so the album matches the caption's 1-2-3."""
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(BytesIO(photo)).convert("RGB")
    d = ImageDraw.Draw(im)
    r, c = 70, 110
    d.ellipse((c - r, c - r, c + r, c + r), fill=(16, 28, 58), outline=(214, 170, 84), width=8)
    d.text((c, c - 6), str(n), font=ImageFont.truetype(str(ROOT / "assets" / "fonts" / "Heebo-900.ttf"), 92),
           fill=(255, 255, 255), anchor="mm")
    buf = BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def group_due(cfg, state, local):
    """True when a group-post slot (config group_posts.hours, Israel time) has started and hasn't been filled yet.
    A missed slot is made up later the same day, at least min_gap_hours after the previous group post."""
    today = local.date().isoformat()
    slots = sum(local.hour >= h for h in cfg.get("hours") or [cfg.get("hour", 19)])
    sent = state.get("group_sent", {}).get(today, 0)
    if sent >= slots or state.get("group_tries", {}).get(today, 0) >= cfg.get("max_tries_per_slot", 3) * slots:
        return False
    last = state.get("last_group_at")
    return not last or (local - datetime.fromisoformat(last)).total_seconds() >= cfg.get("min_gap_hours", 2) * 3600


def group_post(state, test=False, force=False):
    """Twice a day (config "hours", Matt, Dec 8): 3 items from one category (men's jackets, jeans, sneakers, tech...) in one album, numbered photos,
    one caption with a link per item (Matt, Dec 6). The category rotates every post. test=True sends to Matt only."""
    if CONFIG.get("amazon_paused") and not test:
        return False
    cfg = CONFIG.get("group_posts") or {}
    rot = cfg.get("rotation") or []
    if not rot or (not cfg.get("enabled", True) and not test):
        return False
    today = israel_now().date().isoformat()
    tries = state.get("group_tries", {}).get(today, 0)
    if not force and not group_due(cfg, state, israel_now()):
        return False
    amz = amazon_israel(state)
    if not amz:
        log("Group post: Amazon isn't reachable right now")
        return False
    idx = state.get("group_idx", 0) % len(rot)
    g = rot[idx]
    every = [CONFIG.get("focus") or {}] + list(CONFIG.get("focus_extra", []))
    fc = next((f for f in every if f.get("name") == g.get("focus")), {})
    queries = list(g.get("queries") or fc.get("queries", []))
    random.shuffle(queries)
    req = g.get("require_any", fc.get("require_any", []))
    avoid = g.get("avoid", fc.get("avoid"))
    need = g.get("need")
    seen = []
    for q in queries[:g.get("queries_per_run", 3)]:
        for asin, title in amz.search_all(q, req, CONFIG.get("max_price_usd", 75)):
            if asin in seen or (avoid and re.search(avoid, title, re.I)) or (need and not re.search(need, title, re.I)) or blocked(title.lower()):
                continue
            if state["posted"].get(asin) and is_recent(state["posted"][asin], g.get("repost_days", 14)):
                continue
            seen.append(asin)
    random.shuffle(seen)
    found, brands, fams = [], set(), set()
    for asin in seen[:g.get("lookups", 10)]:
        info = amz.product(asin)
        if not info.get("price") or info.get("shipping") in ("paid", "no") or not info.get("image") or over_cap(info) \
                or float(info.get("rating") or 0) < g.get("min_rating", 4.2):
            continue
        b, fam = brand_of(info.get("title")), title_family(info.get("title"))
        if (b and b in brands) or (fam and fam in fams):
            continue  # three different brands/products, not three colours of one jacket
        if not info.get("discount") and discount_pct(info):
            info["discount"] = f"{discount_pct(info)}%"
        found.append((asin, info))
        brands.add(b); fams.add(fam)
    found.sort(key=lambda x: discount_pct(x[1]), reverse=True)
    found = found[:3]
    if len(found) < 3:
        log(f"Group post ({g.get('name')}): only {len(found)} good items, trying the next category later")
        if not test:
            state.setdefault("group_tries", {})[today] = tries + 1
            state["group_tries"] = {today: state["group_tries"][today]}
            state["group_idx"] = idx + 1
        return False
    if not send_group(state, g, found, test):
        return False
    if not test and not OWNER_TEST:
        state["group_sent"] = {today: state.get("group_sent", {}).get(today, 0) + 1}
        state["last_group_at"] = now().isoformat()
        state["group_idx"] = idx + 1
    return True


def send_group(state, g, found, test=False, edit=None):
    """Post [(asin, info)...] as one album with numbered photos and one caption, then record each item on its own
    (website, Instagram batches, repeats). Shared by the daily group post and Matt's own groups."""
    today = israel_now().date().isoformat()
    R = RLM
    lines = [f"{R}{g.get('emoji', '🔥')} <b>{esc(g['title_he'])}</b>", f"{R}{esc(g.get('sub_he', 'בחרו את שלכם:'))}", ""]
    items = []
    for n, (asin, info) in enumerate(found, 1):
        title = strip_junk(drop_christmas(info.get("title") or ""))
        name_en = short(split_title(title)[0], 60)
        b = brand_of(title)
        m = re.search(r"(?:the\s+)?" + re.escape(b), name_en, re.I) if b else None
        if info.get("name_he"):  # hand-written name (Matt's own groups)
            name_he = info["name_he"]
        elif m:  # brand stays in English, the rest in Hebrew (Matt, Dec 6): "Columbia מעיל פוך ..."
            rest = (name_en[:m.start()] + " " + name_en[m.end():]).strip(" ,-'’s")
            name_he = f"{name_en[m.start():m.end()]} {to_hebrew(rest)}".strip() if rest else name_en[m.start():m.end()]
        else:
            name_he = he_title(name_en)
        lines.append(f"{R}{GROUP_NUMS[n - 1]} <b>{esc(name_he)}</b>")
        p = f"{R}💰 <b>{esc(shekels(info['price']).replace('~', ''))}</b>"
        if info.get("was"):
            p += f" במקום <s>{esc(shekels(info['was']).replace('~', ''))}</s>"
        if info.get("discount"):
            p += f" · {esc(info['discount'])} הנחה"
        if info.get("rating"):
            p += f" · ⭐ {esc(info['rating'])}"
        lines.append(p)
        ali = info.get("store") == "aliexpress"
        url = info["link"] if ali else product_link(asin)
        lines.append(f'{R}👉 <a href="{esc(url)}">{"לקנייה באליאקספרס" if ali else "לקנייה באמזון"}</a>')
        lines.append("")
        items.append({"asin": asin, "rank": 0, "source": "group", "store": "aliexpress" if ali else "amazon", **{k: v for k, v in info.items() if v},
                      "title": title, "title_he": name_he, "link": url})
    if g.get("store_link"):  # a whole AliExpress store (Matt, Dec 12)
        lines.append(f'{R}🛍️ <a href="{esc(g["store_link"])}">{esc(g.get("store_link_he", "לכל המוצרים בחנות"))}</a>')
        lines.append("")
    footer = g.get("footer_he") or "🇮🇱 משלוח חינם"
    if "לפי האתר" in footer:  # AliExpress group: say free where the store says free (Matt, Dec 28)
        for it in items:
            it["ship_free"] = ali_ships_free(it["asin"])
        paid = [str(n) for n, it in enumerate(items, 1) if it["ship_free"] is not True]
        if not paid:
            footer = "🇮🇱 משלוח חינם"
        elif len(paid) < len(items):
            footer = f"🇮🇱 משלוח חינם ({'פריט' if len(paid) == 1 else 'פריטים'} {', '.join(paid)}: עלות לפי האתר)"
    lines.append(f"{R}{esc(footer)}")
    text = "\n".join(lines)
    if DRY_RUN:
        log("---- DRY RUN group post ----\n" + text)
        return True
    if edit:  # fix the caption of a group that's already in the channel
        r = tg("editMessageCaption", chat_id=TG_CHAT, message_id=edit, caption=disclose(text), parse_mode="HTML")
        log(f"Group edit {g['sid']} (message {edit}): {str(r)[:120]}\n{text}")
        return bool(r.get("ok"))
    files, media = {}, []
    for n, it in enumerate(items, 1):
        ph = square_photo(it["image"])
        if not ph:
            log(f"Group post: no photo for {it['asin']}")
            return False
        files[f"p{n}"] = (f"p{n}.jpg", numbered_photo(ph, n), "image/jpeg")
        media.append({"type": "photo", "media": f"attach://p{n}"})
    media[0].update(caption=disclose(text), parse_mode="HTML")
    chat = str(CONFIG.get("owner_chat_id")) if test else TG_CHAT
    if len(media) == 1:  # one-item "group" (Jan 2): an album needs 2+, so send the photo on its own
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
                          data={"chat_id": chat, "caption": disclose(text), "parse_mode": "HTML",
                                "disable_notification": "false" if test else "true"},
                          files={"photo": files["p1"]}, timeout=180)
        if r.ok:
            r._content = json.dumps({"ok": True, "result": [r.json()["result"]]}).encode()
    else:
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMediaGroup",
                          data={"chat_id": chat, "media": json.dumps(media), "disable_notification": "false" if test else "true"}, files=files, timeout=180)
    log(f"Group post ({g.get('name')}{', test to Matt' if test else ''}): {r.status_code} {r.text[:120]}")
    if not r.ok or test or OWNER_TEST:
        return r.ok
    ids = [m["message_id"] for m in r.json()["result"]]
    cat = {"slug": "group", "en": g.get("name", "Group"), "he": g["title_he"]}
    for it, mid in zip(items, ids):
        state["posted"][it["asin"]] = now().isoformat()
        it["message_id"] = mid
        it["album_ids"] = ids
        remember_post(it, cat)
        f = title_family(it.get("title"))
        if f:
            state.setdefault("families", {})[f] = now().isoformat()
    state["last_post_at"] = now().isoformat()
    state["day_counts"] = {today: state.get("day_counts", {}).get(today, 0) + 1}
    return True


def manual_reply(state):
    """Hand-made answer to a finder user (Matt's request): config "manual_reply" = {chat_id, intro_he, queries,
    require_any, need, avoid, max_usd, count, send}. send=false only logs the picks and tells Matt."""
    m = CONFIG.get("manual_reply") or {}
    for x in m.get("items", []):  # short links from Matt (link.amazon/...) -> ASIN (Dec 14)
        if x.get("url") and not x.get("asin"):
            p = parse_pick(x["url"])
            if p and p[0] == "amazon":
                x["asin"] = p[1]
            else:
                log(f"manual reply: couldn't read an ASIN from {x['url']}")
    fixed = {x["asin"]: x for x in m.get("items", []) if x.get("asin")}  # Matt's own picks for this user, with his notes
    ali = [x for x in m.get("items", []) if x.get("ali")]  # Matt's AliExpress picks: {ali, title_he, usd, was_usd, rating, sold, image, link, note_he}
    amz = amazon_israel(state) if (fixed or m.get("queries")) else None
    if not m or (not amz and not ali):
        log("manual reply: no config or Amazon unreachable")
        return
    seen = list(fixed)
    for q in ([] if fixed else m.get("queries", [])):
        for asin, title in amz.search_all(q, m.get("require_any", [])):
            if asin in seen or (m.get("avoid") and re.search(m["avoid"], title, re.I)) or \
                    (m.get("need") and not re.search(m["need"], title, re.I)):
                continue
            seen.append(asin)
    out, fams = [], set()
    for asin in (seen[:m.get("lookups", 20)] if amz else []):
        info = amz.product(asin)
        usd = money(info.get("price"))
        if asin in fixed:
            if not usd or not info.get("image"):
                log(f"manual reply: no price/photo for {asin} right now")
                continue
            info["note_he"] = fixed[asin].get("note_he", "")
            out.append((asin, info))
            continue
        if not usd or usd > m.get("max_usd", 9999) or info.get("shipping") in ("paid", "no") or not info.get("image") \
                or float(info.get("rating") or 0) < m.get("min_rating", 4.0):
            continue
        words = [w for w in re.sub(r"[^a-z0-9 ]", " ", (info.get("title") or "").lower()).split()
                 if w not in ("columbia", "men", "mens", "s", "the")]
        keys = {info.get("parent_asin"), title_family(info.get("title")), " ".join(words[:3])} - {None, ""}
        if keys & fams:
            continue  # same jacket in another colour/size
        fams |= keys
        out.append((asin, info))
        if len(out) >= m.get("count", 5):
            break
    for x in ali:
        out.append(("ali:" + str(x["ali"]), {"title_he": x["title_he"], "price": f"${x['usd']}",
                    "was": f"${x['was_usd']}" if x.get("was_usd") else "", "rating": x.get("rating", ""),
                    "sold": x.get("sold"), "image": x["image"], "note_he": x.get("note_he", ""), "link": x["link"],
                    "title": x["title_he"], "shipping": "ali"}))
    report = [f"{a} {i.get('price')} ship={i.get('shipping')} ⭐{i.get('rating')} {i.get('title', '')[:70]}" for a, i in out]
    log("manual reply picks:\n" + "\n".join(report))
    # draft: the exact messages go to Matt's chat; send: they go to the user
    chat = str(m["chat_id"]) if m.get("send") else str(CONFIG.get("owner_chat_id", ""))
    if not m.get("send"):
        tg_owner(f"📝 Manual reply DRAFT for {m.get('chat_id')} (not sent). This is exactly what they'll get:")
    tg("sendMessage", chat_id=chat, text=m.get("intro_he", "🔎 מצאתי בשבילכם עוד אפשרויות:"))
    for n, (asin, info) in enumerate(out, 1):
        if asin.startswith("ali:"):
            p = f"{RLM}💰 <b>{esc(shekels(info['price']).replace('~', ''))}</b>"
            if info.get("was"):
                p += f" במקום <s>{esc(shekels(info['was']).replace('~', ''))}</s>"
            stats = " · ".join(t for t in [f"👍 {info['rating']} דירוג חיובי" if info.get("rating") else "",
                                           f"{info['sold']:,} נמכרו" if info.get("sold") else ""] if t)
            cap = (f"{RLM}{n}. <b>{esc(info['title_he'])}</b>\n{p}" + (f"\n{RLM}{esc(stats)}" if stats else "")
                   + (f"\n{RLM}{esc(info['note_he'])}" if info.get("note_he") else "")
                   + f"\n{RLM}👉 <a href=\"{esc(info['link'])}\">לקנייה באליאקספרס</a>")
            r = tg("sendPhoto", chat_id=chat, photo=info["image"], caption=cap, parse_mode="HTML")
            if not r.get("ok"):
                tg("sendMessage", chat_id=chat, text=cap, parse_mode="HTML", disable_web_page_preview="true")
            continue
        name = to_hebrew(short(split_title(strip_junk(info["title"]))[0], 70))
        p = f"{RLM}💰 <b>{esc(shekels(info['price']).replace('~', ''))}</b>"
        if info.get("was"):
            p += f" במקום <s>{esc(shekels(info['was']).replace('~', ''))}</s>"
        cap = (f"{RLM}{n}. <b>{esc(name)}</b>\n{p}" + (f" · ⭐ {esc(info['rating'])}" if info.get("rating") else "")
               + (f"\n{RLM}{esc(info['note_he'])}" if info.get("note_he") else f"\n{RLM}🚚 משלוח חינם")
               + f"\n{RLM}👉 <a href=\"{esc(product_link(asin))}\">לקנייה באמזון</a>")
        r = tg("sendPhoto", chat_id=chat, photo=info["image"], caption=cap, parse_mode="HTML")
        if not r.get("ok"):
            tg("sendMessage", chat_id=chat, text=cap, parse_mode="HTML", disable_web_page_preview="true")
    tg("sendMessage", chat_id=chat, text=m.get("outro_he", "🛍️ רוצים עוד? פשוט כתבו חיפוש נוסף. ועוד דילים כל יום בערוץ: t.me/topildeals"),
       disable_web_page_preview="true")
    if m.get("send"):
        tg_owner(f"✅ Sent {len(out)} options to {chat}:\n" + "\n".join(report))



FASHION_EXTRA = re.compile(r"\b(sweaters|jackets|coats|hoodies|tees|dresses|skirts|bras|tops|shoes?|sneakers?|boots?|sandals?|slippers?|loafers?|clogs?|oxfords?|backpack|handbag|tote|purse|sunglasses|"
                           r"watch for (?:men|women)|belt|beanie|scarf|swimwear|activewear|jean|skorts?|loungewear|lounge set)\b", re.I)


def is_fashion_title(title):
    return bool(re.search(CONFIG["clothing_regex"], title or "", re.I) or FASHION_EXTRA.search(title or ""))


def is_fashion_slot(x):
    if x.get("store") == "amazon_focus":
        return bool(re.search(r"fashion|jeans|jacket|shoes|boots", str(x.get("id")), re.I))
    return is_fashion_title(x.get("title"))


def is_wear_title(t):
    """Clothing proper (jeans, shirts, jackets...), not shoes, bags or underwear (Matt, Jan 1)."""
    t = t or ""
    if re.search(r"\b(shoes?|sneakers?|boots?|oxfords?|loafers?|sandals?|slippers?|heels|pumps|socks|underwear|trunks|boxers?|briefs)\b", t, re.I):
        return False
    return bool(re.search(CONFIG.get("wear_regex", r"$^"), t, re.I))


def non_fashion_streak(test=None):
    """How many channel posts (an album counts once) went out since the last fashion one."""
    test = test or is_fashion_title
    n, seen = 0, set()
    for p in reversed(load_json(ROOT / "data" / "posts.json", [])):
        if test(p.get("title")):
            return n
        if p.get("message_id") not in seen:
            seen.add(p.get("message_id"))
            n += 1
    return n


def manual_group_post(state, test=False, edit=False):
    """Matt's own groups (config "manual_groups": {sid, title_he, emoji, asins, not_before}): one album in the channel,
    each item still its own deal on the website. Goes out at/after not_before, once."""
    done = state.setdefault("manual_groups_done", [])
    for g in CONFIG.get("manual_groups", []):
        if edit and (g["sid"] != arg("keyword") or not g.get("ali_ids")):
            continue
        if (g["sid"] in done and not edit) or (not test and g.get("not_before", "") > now().isoformat()):
            continue
        if CONFIG.get("amazon_paused") and not test and not g.get("ali_ids"):  # Amazon groups wait while Amazon is paused
            continue
        if test and arg("keyword") and arg("keyword") not in g["sid"]:  # preview one group by sid
            continue
        found = []
        if g.get("ali_ids"):  # AliExpress items by product id, with optional hand-written Hebrew names
            sys.path.insert(0, str(ROOT / "tools"))
            import aliexpress
            if g.get("store_url") and not g.get("store_link"):
                g["store_link"] = aliexpress.link(g["store_url"]) or g["store_url"]
            for pid in g["ali_ids"]:
                try:
                    time.sleep(1.2)  # the API allows ~1 call a second (a rate-limit error crashed the run, Dec 15)
                    res = aliexpress.call("aliexpress.affiliate.productdetail.get", product_ids=pid, target_currency="USD",
                                          target_language="EN", country="IL", tracking_id=aliexpress.TRACKING_ID)
                except Exception as e:
                    log(f"Manual group {g['sid']}: AliExpress lookup failed for {pid} ({str(e)[:80]})")
                    continue
                prods = aliexpress._products(res)
                if not prods:
                    log(f"Manual group {g['sid']}: AliExpress didn't return {pid}")
                    continue
                info = ali_info(prods[0])
                info["link"] = info["link"] or aliexpress.link(f"https://www.aliexpress.com/item/{pid}.html") or ""
                if g.get("names_he", {}).get(pid):
                    info["name_he"] = g["names_he"][pid]
                if info["link"] and info.get("image"):
                    found.append((f"ali-{pid}", info))
            if len(found) < min(2, len(g["ali_ids"])):  # a one-item "group" (honest-name single) is fine (Jan 2)
                log(f"Manual group {g['sid']}: only {len(found)} AliExpress items ok")
                continue  # don't let one stuck group block the ones after it (Jan 2: held 3 groups for 2 days)
            if edit:
                first = f"ali-{g['ali_ids'][0]}"
                mid = next((p.get("message_id") for p in reversed(load_json(ROOT / "data" / "posts.json", [])) if p["asin"] == first), None)
                if not mid or len(found) != len(g["ali_ids"]):  # never drop an item from a live post
                    log(f"Group edit {g['sid']}: message {mid}, {len(found)} of {len(g['ali_ids'])} items found, not editing")
                    return False
                return send_group(state, g, found, edit=mid)
            ok = send_group(state, g, found[:5], test)
            if ok and not test and not OWNER_TEST:
                done.append(g["sid"])
            return ok
        amz = amazon_israel(state)
        if not amz:
            log("Manual group: Amazon isn't reachable right now")
            return False
        for asin in g["asins"]:
            info = amz.product(asin)
            if not info.get("price") or info.get("shipping") in ("paid", "no") or not info.get("image"):
                log(f"Manual group {g['sid']}: skipping {asin} (no price/free shipping right now)")
                continue
            if not info.get("discount") and discount_pct(info):
                info["discount"] = f"{discount_pct(info)}%"
            if g.get("names_he", {}).get(asin):
                info["name_he"] = g["names_he"][asin]
            found.append((asin, info))
        if len(found) < 2:
            log(f"Manual group {g['sid']}: only {len(found)} items ok, will retry")
            continue
        ok = send_group(state, g, found[:5], test)
        if ok and not test and not OWNER_TEST:
            done.append(g["sid"])
        return ok
    return False


def ksp_cat_post(state, test=False):
    """A KSP category page as one post (Matt, Dec 9): 3 product photos as an album, a caption with the price range,
    and one affiliate link to the whole listing. Config "ksp_cat_posts": {sid, cat, caption_he, images, not_before}."""
    done = state.setdefault("ksp_cat_done", [])
    for g in CONFIG.get("ksp_cat_posts", []):
        if (test and arg("category") and g["sid"] != arg("category")) or g["sid"] in done \
                or (not test and g.get("not_before", "") > now().isoformat()):
            continue
        url = f"https://ksp.co.il/appkey/{CONFIG.get('ksp_affiliate', '22544')}/cat/{g['cat']}"
        text = "\n".join(f"{RLM}{l}" if l else "" for l in g["caption_he"]) + f'\n\n{RLM}👉 <a href="{esc(url)}">לכל האפשרויות ב-KSP</a>'
        files, media = {}, []
        for n, path in enumerate(g["images"], 1):
            data = square_photo(path) if str(path).startswith("http") else (ROOT / path).read_bytes()  # URLs too (Dec 14)
            if not data:
                if str(path).startswith("http"):  # KSP doesn't serve images to GitHub: give Telegram the link, as single KSP picks do
                    media.append({"type": "photo", "media": path})
                else:
                    log(f"KSP category post {g['sid']}: photo {path} didn't load, skipping it")
                continue
            files[f"p{n}"] = (f"p{n}.jpg", data, "image/jpeg")
            media.append({"type": "photo", "media": f"attach://p{n}"})
        if not media:
            return False
        media[0].update(caption=disclose(text), parse_mode="HTML")
        chat = str(CONFIG.get("owner_chat_id")) if test else TG_CHAT
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMediaGroup",
                          data={"chat_id": chat, "media": json.dumps(media), "disable_notification": "false" if test else "true"}, files=files, timeout=120)
        log(f"KSP category post {g['sid']}{' (test to Matt)' if test else ''}: {r.status_code} {r.text[:120]}")
        if r.ok and not test and not OWNER_TEST:
            done.append(g["sid"])
            today = israel_now().date().isoformat()
            state["last_post_at"] = now().isoformat()
            state["day_counts"] = {today: state.get("day_counts", {}).get(today, 0) + 1}
        return r.ok
    return False

def bundle_post(state):
    """Every few days: 3 cheap, top-rated Amazon add-ons in one post (to fill a $49 free-shipping cart)."""
    if CONFIG.get("amazon_paused"):
        return False
    today = israel_now().date()
    last = state.get("last_bundle_day")
    every = CONFIG.get("bundle_every_days", 3)
    if israel_now().hour < CONFIG.get("bundle_hour", 16) or (last and (today - date.fromisoformat(last)).days < every):
        return False
    lo, hi = CONFIG.get("bundle_price_usd", [6, 22])
    cands = []
    for v in pool_fresh(state):
        info = v["info"]
        usd = money(info.get("price"))
        if not (lo <= usd <= hi) or float(info.get("rating") or 0) < 4.3 or not info.get("image"):
            continue
        tl = (info.get("title") or "").lower()
        if blocked(tl) or (CONFIG.get("ali_niche_block") and re.search(CONFIG["ali_niche_block"], tl)) \
                or re.search(r"\b(bands?|straps?|case|cover|screen protector|refills?|compatible|for (apple|iphone|samsung|galaxy|ipad|airpods))\b", tl):
            continue
        cands.append(v)
    cands.sort(key=lambda v: int(re.sub(r"\D", "", v["info"].get("reviews") or "0") or 0), reverse=True)
    picks, themes = [], set()
    for v in cands:
        th = theme_of(v["category"].get("slug"), None, v["info"].get("title"))
        if th in themes:
            continue
        picks.append(v); themes.add(th)
        if len(picks) == 3:
            break
    if len(picks) < 3:
        log(f"Bundle post: only {len(picks)} suitable add-ons in the pool, skipping")
        return False
    total = sum(money(v["info"]["price"]) for v in picks)
    he = ["🛒 <b>מוצרי השלמה למשלוח חינם</b>", "3 רבי מכר זולים שמשתלם להוסיף לעגלה כדי לעבור את ה-$49 ולקבל משלוח חינם לארץ", ""]
    en = ["🛒 <b>Cart fillers for free shipping</b>", "3 cheap best sellers worth adding to reach $49 and get free shipping to Israel", ""]
    for i, v in enumerate(picks, 1):
        info, asin = v["info"], v["it"]["asin"]
        url = esc(product_link(asin))
        t_he = esc(to_hebrew(short(info["title"], 60)))
        t_en = esc(short(info["title"], 60))
        pr = f"{shekels(info['price'])} ({esc(info['price'])})"
        he.append(f'{i}. {t_he}: {pr} ⭐ {info.get("rating")}\n👉 <a href="{url}">לקנייה</a>')
        en.append(f'{i}. {t_en}: {pr}\n👉 <a href="{url}">Buy</a>')
    he.append(f"\nביחד: {shekels(f'${total:.2f}')} (${total:.2f})")
    text = "\n".join(he) + "\n\n〰️〰️〰️〰️〰️\n\n" + "\n".join(en)
    if len(text) > 1000:
        text = "\n".join(he)
    if DRY_RUN:
        log("---- DRY RUN bundle post ----\n" + text)
        return True
    media = [{"type": "photo", "media": v["info"]["image"]} for v in picks]
    media[0].update({"caption": disclose(text), "parse_mode": "HTML"})
    r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMediaGroup",
                      data={"chat_id": TG_CHAT, "media": json.dumps(media), "disable_notification": "true"}, timeout=60)
    log(f"Bundle post: {r.status_code} {r.text[:120]}")
    if r.ok and not OWNER_TEST:
        state["last_bundle_day"] = today.isoformat()
        state["last_post_at"] = now().isoformat()
        for v in picks:
            state["posted"][v["it"]["asin"]] = now().isoformat()
            for f in (v["info"].get("parent_asin"), title_family(v["info"].get("title"))):
                if f:
                    state.setdefault("families", {})[f] = now().isoformat()
    return r.ok


def coupon_post(state, test=False):
    """At most one coupon post a day, only while codes from config 'coupons' are valid. Returns True if posted.
    test=True: send to Matt only, ignore the once-a-day and hour rules. Codes may be in shekels ("cur": "₪")."""
    if CONFIG.get("amazon_paused") and not test:
        return False
    today = israel_now().date().isoformat()
    active = [c for c in CONFIG.get("coupons", []) if c.get("from", "") <= today <= c.get("until", "")]
    if not test and CONFIG.get("coupon_hold"):  # waiting for Matt's OK on the preview
        return False
    if not active or (not test and (state.get("last_coupon_day") == today or israel_now().hour < CONFIG.get("coupon_hour", 11))):
        return False
    by_store = {}
    for c in active:
        by_store.setdefault(c.get("store", "aliexpress"), []).append(c)
    head = next((c for c in active if c.get("title_he")), {})
    he = [f"🎟️ <b>{esc(head.get('title_he', 'קופונים שווים להיום'))}</b>", ""]
    en = [f"🎟️ <b>{esc(head.get('title_en', "Today's coupon codes"))}</b>", ""]
    names = {"aliexpress": ("אליאקספרס", "AliExpress"), "amazon": ("אמזון", "Amazon")}
    for store, cs in by_store.items():
        nh, ne = names.get(store, (store, store))
        he.append(f"<b>{nh}:</b>")
        en.append(f"<b>{ne}:</b>")
        for c in cs:
            cur = c.get("cur", "$")
            he.append(f"• {cur}{c['off']:g} הנחה בקנייה מעל {cur}{c['min']:g}: <code>{esc(c['code'])}</code>")
            en.append(f"• {cur}{c['off']:g} off {cur}{c['min']:g}+: <code>{esc(c['code'])}</code>")
        he.append("")
        en.append("")
    until = min(c["until"] for c in active)
    he += [f"⏰ בתוקף עד {until[8:10]}/{until[5:7]} (או עד שנגמר)", "📋 לחצו על הקוד כדי להעתיק, והדביקו בתשלום"]
    en += [f"⏰ Valid until {until[8:10]}/{until[5:7]} (while codes last)", "📋 Tap a code to copy it, paste at checkout"]
    if any(c.get("link") for c in active):
        url = next(c["link"] for c in active if c.get("link"))
        he.append(f'👉 <a href="{esc(url)}">{esc(head.get("link_he", "לכל המבצעים"))}</a>')
        en.append(f'👉 <a href="{esc(url)}">{esc(head.get("link_en", "See the sale"))}</a>')
    text = disclose("\n".join(he) + "\n\n〰️〰️〰️〰️〰️\n\n" + "\n".join(en))
    if DRY_RUN:
        log("---- DRY RUN coupon post ----\n" + text)
        return True
    r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data={
        "chat_id": str(CONFIG.get("owner_chat_id", "")) if test else TG_CHAT, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true", "disable_notification": "true"}, timeout=30)
    log(f"Coupon post{' (test to Matt)' if test else ''}: {r.status_code} {r.text[:120]}")
    if r.ok and not OWNER_TEST and not test:
        state["last_coupon_day"] = today
        state["last_post_at"] = now().isoformat()
    return r.ok


def israel_now():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Jerusalem"))


PROVEN_SKIP = re.compile(r"dental|dentist|endo |curing lamp|ndfeb|magnet|christmas|xmas|halloween|compatible (for|with)|replacement|spare part", re.I)


def proven_candidates(state, bought):
    cfg = CONFIG.get("proven") or {}
    cut = (now() - timedelta(days=cfg.get("repost_days", 12))).isoformat()
    recent = {str(p.get("asin", "")).replace("ali-", "") for p in load_json(ROOT / "data" / "posts.json", [])
              if (p.get("posted_at") or "") >= cut}
    queued = {str(x.get("id")) for x in state.get("pick_queue", []) + CONFIG.get("scheduled_picks", [])}
    bad = set(state.get("proven_bad", [])) | {str(x) for x in cfg.get("exclude", [])}
    c = [(pid, b) for pid, b in bought.items()
         if pid not in recent and pid not in queued and pid not in bad
         and not PROVEN_SKIP.search(b["title"]) and not ALI_BLOCK.search(b["title"].lower())]
    c.sort(key=lambda x: (x[1]["n"], x[1]["last"]), reverse=True)
    return c


def proven_next(state):
    """A proven repost couldn't be posted (not in the affiliate program any more): queue the next one now."""
    cands = proven_candidates(state, load_json(ROOT / "data" / "ali_bought.json", {}))
    if cands:
        pid, b = cands[0]
        state.setdefault("pick_queue", []).append({
            "store": "aliexpress", "id": pid, "sid": f"proven-{pid}-{israel_now().date().isoformat()}", "over_cap_ok": True,
            "note_he": (CONFIG.get("proven") or {}).get("note_he", "🔥 נקנה ע״י חברי הערוץ"), "not_before": now().isoformat()})
        log(f"proven: replaced with {pid}: {b['title'][:50]}")


def proven_plan(state):
    """Matt, Dec 24: once a day, queue up to 3 AliExpress products our followers already bought (direct or
    indirect), each reposted at most every ~12 days, with a "bought by channel members" line."""
    cfg = CONFIG.get("proven") or {}
    local = israel_now()
    today = local.date().isoformat()
    if cfg.get("reset") and state.get("proven_reset") != cfg["reset"]:  # one-off re-plan (Dec 25 fix)
        state["proven_reset"] = cfg["reset"]
        state.pop("proven_day", None)
    if not cfg.get("on") or state.get("proven_day") == today or local.hour < 6:
        return
    sys.path.insert(0, str(ROOT / "tools"))
    import aliexpress
    bought = {}
    end = datetime.utcnow() + timedelta(hours=8)
    for st in ("Payment Completed", "Buyer Confirmed Receipt", "Completed Settlement"):
        t = end - timedelta(days=cfg.get("lookback_days", 45))
        while t < end:
            t2 = min(t + timedelta(days=7), end)
            try:
                r = aliexpress.call("aliexpress.affiliate.order.list", start_time=t.strftime("%Y-%m-%d %H:%M:%S"),
                                    end_time=t2.strftime("%Y-%m-%d %H:%M:%S"), status=st, page_no=1, page_size=50,
                                    fields="product_id,product_title,paid_time")
                res = (r or {}).get("result") or r or {}
                for o in ((res.get("orders") or {}).get("order")) or []:
                    pid = str(o.get("product_id") or "")
                    if pid:
                        b = bought.setdefault(pid, {"title": o.get("product_title", ""), "n": 0, "last": ""})
                        b["n"] += 1
                        b["last"] = max(b["last"], o.get("paid_time", ""))
            except Exception as e:
                if "empty" not in str(e).lower():
                    log(f"proven: order list failed ({str(e)[:80]})")
            t = t2
            time.sleep(1.2)
    if not bought:
        log("proven: no orders found")
        return
    (ROOT / "data" / "ali_bought.json").write_text(json.dumps(bought, ensure_ascii=False, indent=0))
    cands = proven_candidates(state, bought)
    times = [t for t in cfg.get("times", ["10:30", "15:30", "20:00"])]
    added = 0
    for (pid, b), hm in zip(cands, times):
        h, m = map(int, hm.split(":"))
        at = local.replace(hour=h, minute=m, second=0, microsecond=0)
        if at < local:
            at = local + timedelta(minutes=20 * (added + 1))
        state.setdefault("pick_queue", []).append({
            "store": "aliexpress", "id": pid, "sid": f"proven-{pid}-{today}", "over_cap_ok": True,
            "note_he": cfg.get("note_he", "🔥 נקנה ע״י חברי הערוץ"),
            "not_before": at.astimezone(timezone.utc).isoformat()})
        added += 1
        log(f"proven: queued {pid} ({b['n']}x bought) for {at.strftime('%H:%M')}: {b['title'][:50]}")
    state["proven_day"] = today


def post_due(state):
    """Spread ~posts_per_day posts evenly across the posting window. The trigger fires every 15 minutes."""
    if arg("category") or arg("force") or DRY_RUN or OWNER_TEST:
        return True
    pause = CONFIG.get("pause_until")
    start = CONFIG.get("pause_from")  # optional: the pause begins later (e.g. Shabbat)
    if pause and datetime.fromisoformat(pause) > now() and (not start or datetime.fromisoformat(start) <= now()):
        log(f"Posting paused until {pause} (config pause_until)")
        return False
    local = israel_now()
    start, end = CONFIG.get("post_window", [7, 23])
    if not (start <= local.hour < end):
        log(f"Outside posting hours ({start}:00-{end}:00 Israel), nothing to do")
        return False
    if CONFIG.get("amazon_paused"):  # Matt, Dec 23: while Amazon is paused, ~20 AliExpress posts a day (+ his KSP/Ali picks)
        per_day = CONFIG.get("paused_posts_per_day", 20)
        day0 = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
        n = sum(1 for p in load_json(ROOT / "data" / "posts.json", [])
                if (p.get("posted_at") or "") >= day0 and (p.get("store") or "amazon") != "amazon")
        last = state.get("last_post_at")
        since = (now() - datetime.fromisoformat(last)).total_seconds() / 60 if last else 1e9
        nowi = now().isoformat()
        done = set(state.get("scheduled_picks_done", []))
        mine = [x for x in state.get("pick_queue", []) + [x for x in CONFIG.get("scheduled_picks", []) if x["sid"] not in done]
                if str(x.get("sid", "")).startswith(("pick-", "proven-")) and x.get("store") not in ("amazon", "amazon_focus")
                and x.get("not_before", "") <= nowi]
        if mine and since >= 10:
            log(f"Amazon paused: {len(mine)} of Matt's non-Amazon picks waiting, posting one")
            return True
        if n >= per_day:
            log(f"Amazon paused: {n} non-Amazon posts today, daily number ({per_day}) reached")
            return False
        left = max(1, (end * 60) - (local.hour * 60 + local.minute))
        gap = max(15, left / max(1, per_day - n))  # spread what's left of today's number over the rest of the day
        if since < gap - 7:
            log(f"Amazon paused: {n}/{per_day} today, next in ~{gap - since:.0f} min")
            return False
        return True
    # pace windows: "boosts" list (or the older single "boost"); gap_minutes can be faster or slower than usual
    nowiso = now().isoformat()
    boost = next((b for b in (CONFIG.get("boosts") or []) + [CONFIG.get("boost") or {}]
                  if b and b.get("from", "9") <= nowiso < b.get("until", "0")), {})
    if boost:
        # Matt, Dec 8: busy evening, post every ~`gap_minutes` (an average: the trigger fires every 15 min)
        gap = boost.get("gap_minutes", 19)
        t0 = datetime.fromisoformat(boost["from"])
        n = len({p.get("message_id") or p.get("posted_at") for p in load_json(ROOT / "data" / "posts.json", [])
                 if (p.get("posted_at") or "") >= boost["from"]})  # an album counts once (Jan 1)
        last = state.get("last_post_at")
        since = (now() - datetime.fromisoformat(last)).total_seconds() / 60 if last else 1e9
        expected = (now() - t0).total_seconds() / 60 / gap
        log(f"  boost: {n} posts since {boost['from'][11:16]} UTC, ~{expected:.1f} due, last {since:.0f} min ago")
        return since >= max(boost.get("min_since", 12), gap * 0.75) and n < expected + 1
    per_day = CONFIG.get("posts_per_day", 20)
    nowi0, done0 = now().isoformat(), set(state.get("scheduled_picks_done", []))
    backlog = [x for x in state.get("pick_queue", []) if str(x.get("sid", "")).startswith("pick-") and x.get("not_before", "") <= nowi0] + \
              [x for x in CONFIG.get("scheduled_picks", []) if x["sid"] not in done0 and x.get("not_before", "") <= nowi0]
    if len(backlog) >= CONFIG.get("backlog_min", 4):  # Matt: go up to 45 a day while his picks are backed up (Dec 6)
        per_day = max(per_day, CONFIG.get("posts_per_day_backlog", 45))
        log(f"  {len(backlog)} of Matt's picks waiting: pacing at {per_day} posts a day")
    day_cap = (CONFIG.get("day_posts") or {}).get(local.date().isoformat())  # Matt: a set number for one day (Jan 1: Saturday 28)
    if day_cap:
        per_day = day_cap
    today = local.date().isoformat()
    if day_cap:  # day_counts missed campaign and pick posts: count the channel itself (Jan 2: 25 posted vs 16 counted)
        state.setdefault("day_counts", {})[today] = max(state.get("day_counts", {}).get(today, 0), channel_posts_today())
    if state.get("day_counts", {}).get(today, 0) >= per_day:
        # Matt's own picks still go out after the daily cap (they were silently skipped before)
        nowi = now().isoformat()
        done = set(state.get("scheduled_picks_done", []))
        ready = [x for x in state.get("pick_queue", []) if not x.get("focus") and x.get("not_before", "") <= nowi] + \
                [x for x in CONFIG.get("scheduled_picks", []) if x["sid"] not in done and x.get("not_before", "") <= nowi] + \
                [g for g in CONFIG.get("manual_groups", []) if g["sid"] not in state.get("manual_groups_done", [])
                 and g.get("not_before", "") <= nowi]  # Matt's approved group posts don't wait for tomorrow (Dec 14)
        last = state.get("last_post_at")
        since = (now() - datetime.fromisoformat(last)).total_seconds() / 60 if last else 1e9
        if ready and since >= 10:
            log(f"Daily post limit reached, but {len(ready)} of Matt's picks are waiting: posting one")
            return True
        # Matt, Dec 14: going over the daily number is fine, about +5-7, so scheduled focus slots
        # (brand fashion, kitchen, tech...) still go out instead of waiting for tomorrow
        focus = [x for x in state.get("pick_queue", []) if x.get("focus") and x.get("not_before", "") <= nowi]
        if focus and since >= 12 and state["day_counts"].get(today, 0) < per_day + CONFIG.get("post_overflow", 7):
            log(f"Daily post limit reached, {len(focus)} focus slots waiting: posting one (overflow)")
            return True
        log("Daily post limit reached")
        return False
    # Pace by schedule, not by a fixed gap: the trigger only fires every ~15 minutes, so a fixed gap
    # would round up to 30 minutes and cap the day at ~32 posts whatever posts_per_day says.
    gap = (end - start) * 60 / per_day
    done_today = state.get("day_counts", {}).get(today, 0)
    elapsed = (local.hour - start) * 60 + local.minute
    expected = per_day * elapsed / ((end - start) * 60)
    last = state.get("last_post_at")
    since = (now() - datetime.fromisoformat(last)).total_seconds() / 60 if last else 1e9
    if since < min(12, gap - 4) or (done_today >= expected + 1 and since < gap - 8):
        log(f"On schedule ({done_today} posted, ~{expected:.0f} due by now; last {since:.0f} min ago), waiting")
        return False
    if state.get("blocked_until", "") > now().isoformat():
        log(f"Amazon cooldown until {state['blocked_until'][11:16]} UTC: posting from the reserve instead")
        return "reserve"
    return True


# ---------------------------------------------------------------- paid campaigns (Amazon Creator Connections)

def campaign_product(state, c):
    """Live price, photos and video for a campaign ASIN, plus the page's feature bullets."""
    amz = amazon_israel(state)
    if not amz:
        return None
    info = amz._product(c["asin"])
    try:
        page = amz.get(f"{BASE}/dp/{c['asin']}").text
        soup = BeautifulSoup(page, "html.parser")
        info["bullets"] = [clean(li.get_text(" ")) for li in soup.select("#feature-bullets li, #featurebullets_feature_div li")][:8]
        info["videos"] = product_videos(page)[:6]
        info["gallery"] = list(dict.fromkeys(re.findall(r'"hiRes":"(https://[^"]+?\.jpg)"', page)))[:10]
        m = re.search(r'id="acBadge_feature_div".*?</div>', page, re.S)
        info["badge"] = clean(BeautifulSoup(m.group(0), "html.parser").get_text(" "))[:120] if m else ""
        m = re.search(r'([\d,.]+K?\+? bought in past month)', page)
        info["bought"] = m.group(1) if m else ""
    except Exception as e:
        log(f"campaign: page details failed: {e}")
    return info


def campaign_rating(info):
    """"⭐ 4.4 מתוך 5 · 21 ביקורות" from the live product page (Matt, Dec 29: campaign posts show it like the others)."""
    if not info.get("rating"):
        return ""
    n = str(info.get("reviews") or "").strip()
    return f"⭐ {esc(info['rating'])} מתוך 5" + (f" · {esc(n)} ביקורות" if n and n not in ("0", "1") else "")


def campaign_caption(c, info, n):
    """Matt's hype caption (variants rotate), with the live price filled in."""
    vs = c.get("caption_he") or []
    if not vs:
        return ""
    t = vs[n % len(vs)] if isinstance(vs[0], list) else vs
    price = shekels(info.get("price", "")).replace("~", "") if info.get("price") else ""
    was = shekels(info.get("was", "")).replace("~", "") if info.get("was") else ""
    pl = f"💰 <b>{esc(price)}</b>" + (f" במקום <s>{esc(was)}</s>" if was else "") + (f" · {esc(info['discount'])} הנחה" if info.get("discount") else "")
    out = []
    for line in t:
        if line == "{price}":
            if price:
                out.append(RLM + pl)
            continue
        if line == "{rating}":
            if campaign_rating(info):
                out.append(RLM + campaign_rating(info))
            continue
        if line == "{link}":
            out.append(f'{RLM}👉 <a href="{esc(c["link"])}">{esc(c.get("link_he", "לקנייה באמזון"))}</a>')
            continue
        out.append((RLM + line) if line else "")
    return "\n".join(out)


def campaign_send(c, info, text, chat):
    text = disclose(text)
    api = f"https://api.telegram.org/bot{TG_TOKEN}"
    imgs = c.get("images") or info.get("gallery") or info.get("images") or []
    photos = [ph for ph in (square_photo(u) for u in imgs[:c.get("photos", 2)]) if ph]
    video = None
    for vurl in list(dict.fromkeys([c.get("video")] + (info.get("videos") or []) + [info.get("video")])):
        video = fetch_video(vurl) if vurl else None  # the first one that fits Telegram's upload limit
        if video:
            break
    log(f"campaign {c['sid']}: {len(photos)} photos, video {'yes' if video else 'no'}")
    if not photos:
        return None
    files = {f"p{i}": (f"p{i}.jpg", ph, "image/jpeg") for i, ph in enumerate(photos)}
    media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(len(photos))]
    if video:
        files["v0"] = ("v0.mp4", video, "video/mp4")
        media.insert(1, {"type": "video", "media": "attach://v0", "supports_streaming": True})
    media[0].update(caption=text, parse_mode="HTML")
    r = requests.post(f"{api}/sendMediaGroup", data={"chat_id": chat, "media": json.dumps(media), "disable_notification": "false"},
                      files=files, timeout=180)
    log(f"campaign {c['sid']} -> {chat}: {r.status_code} {r.text[:120]}")
    return [m["message_id"] for m in r.json()["result"]] if r.ok else None


def campaign_set(state, c, n):
    """Multi-item campaign (c["items"], c["sets"]): live data for set n, or None if any item can't ship / has no price."""
    sets = c.get("sets") or [list(range(len(c["items"])))]
    out = []
    for i in sets[n % len(sets)]:
        it = c["items"][i]
        info = campaign_product(state, {"asin": it["asin"]}) or {}
        if not info.get("price") or info.get("shipping") in ("no", "paid") or (over_cap(info) and not c.get("over_cap_ok")):
            log(f"campaign {c['sid']}: skipping {it['asin']} (no price or doesn't ship)")
            continue
        out.append((it, info))
    return out


def campaign_set_caption(c, items, n=0):
    lines = []
    caps = c.get("set_captions")  # Matt, Dec 16: a different caption per set (group post vs single item)
    cap = caps[n % len(caps)] if caps else (c.get("caption_he") or [])
    prices = [float(re.sub(r"[^\d.]", "", info["price"]) or 0) for _, info in items if info.get("price")]
    minp = shekels(f"${min(prices):.2f}").replace("~", "") if prices else ""
    for line in cap:
        line = line.replace("{min_price}", minp)
        if line == "{items}":
            for it, info in items:
                price = shekels(info["price"]).replace("~", "")
                was = shekels(info["was"]).replace("~", "") if info.get("was") else ""
                lines.append(f"{RLM}{it['name_he']}")
                lines.append(f"{RLM}💰 <b>{esc(price)}</b>" + (f" במקום <s>{esc(was)}</s>" if was else "")
                             + f' · <a href="{esc(it["link"])}">לקנייה</a>')
                if campaign_rating(info):
                    lines.append(RLM + campaign_rating(info))
                lines.append("")
            continue
        lines.append((RLM + line) if line else "")
    return "\n".join(lines).strip()


def campaign_remember(c, it, info, ids):
    """Log a paid-campaign post to posts.json so it also shows on the website (Matt, Dec 15)."""
    try:
        img = info.get("image") or (info.get("gallery") or [""])[0]
        title = info.get("title") or ""
        name_he = it.get("name_he") or c.get("name_he") or he_title(short(title))
        remember_post({"asin": it.get("asin") or c.get("asin"), "title": title, "title_he": name_he,
                       "price": info.get("price", ""), "was": info.get("was", ""), "discount": info.get("discount", ""),
                       "rating": info.get("rating", ""), "reviews": info.get("reviews", ""), "source": "campaign",
                       "message_id": (ids or [None])[0], "album_ids": list(ids or [])[1:], "image": img,
                       "store": "amazon", "link": it.get("link") or c.get("link", "")},
                      {"slug": "", "en": "", "he": ""})
    except Exception as e:
        log(f"campaign {c.get('sid')}: couldn't log for the site ({e})")


def campaign_set_send(c, items, text, chat):
    text = disclose(text)
    api = f"https://api.telegram.org/bot{TG_TOKEN}"
    photos = [ph for ph in (square_photo((info.get("gallery") or info.get("images") or [None])[0]) for _, info in items) if ph]
    video = None
    for _, info in items[:2]:
        for v in info.get("videos") or []:
            video = fetch_video(v)
            if video:
                break
        if video:
            break
    log(f"campaign {c['sid']}: {len(items)} items, {len(photos)} photos, video {'yes' if video else 'no'}, {len(text)} chars")
    if not photos:
        return None
    files = {f"p{i}": (f"p{i}.jpg", ph, "image/jpeg") for i, ph in enumerate(photos)}
    media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(len(photos))]
    if video and c.get("video", True):
        files["v0"] = ("v0.mp4", video, "video/mp4")
        media.insert(1, {"type": "video", "media": "attach://v0", "supports_streaming": True})
    media[0].update(caption=text, parse_mode="HTML")  # Telegram counts the visible text (1024), not tags or link targets
    if len(media) == 1:  # single-item set (Matt, Dec 16): a plain photo post
        r = requests.post(f"{api}/sendPhoto", data={"chat_id": chat, "caption": text, "parse_mode": "HTML"},
                          files={"photo": files["p0"]}, timeout=120)
        log(f"campaign {c['sid']} -> {chat}: {r.status_code} {r.text[:120]}")
        return [r.json()["result"]["message_id"]] if r.ok else None
    r = requests.post(f"{api}/sendMediaGroup", data={"chat_id": chat, "media": json.dumps(media)}, files=files, timeout=240)
    log(f"campaign {c['sid']} -> {chat}: {r.status_code} {r.text[:120]}")
    return [m["message_id"] for m in r.json()["result"]] if r.ok else None


def campaign_edit(state):
    """KEYWORD = sid: rewrite the caption of the last post of a single-product campaign with today's wording."""
    c = next((x for x in CONFIG.get("campaigns", []) if x["sid"] == arg("keyword") and not x.get("items")), None)
    mid = c and next((p.get("message_id") for p in reversed(load_json(ROOT / "data" / "posts.json", []))
                      if p.get("asin") == c["asin"] and p.get("source") == "campaign"), None)
    info = campaign_product(state, c) if mid else None
    if not info or not info.get("price"):
        log(f"campaign-edit {arg('keyword')}: nothing to edit (message {mid})")
        return
    text = disclose(campaign_caption(c, info, 0))
    res = tg("editMessageCaption", chat_id=TG_CHAT, message_id=mid, caption=text, parse_mode="HTML")
    log(f"campaign-edit {c['sid']} message {mid}: ok={res.get('ok')} {str(res)[:80] if not res.get('ok') else ''}\n{text}")


def channel_posts_today():
    """Posts in the channel today (Israel date), an album counted once: everything, campaigns and picks included (Jan 2)."""
    today, seen = israel_now().date().isoformat(), set()
    for p in load_json(ROOT / "data" / "posts.json", []):
        t = p.get("posted_at") or ""
        if not t:
            continue
        try:
            d = datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(ZoneInfo("Asia/Jerusalem")).date().isoformat()
        except Exception:
            continue
        if d == today:
            seen.add(tuple(p.get("album_ids") or [p.get("message_id") or t]))
    return len(seen)


def campaign_post(state, mode=None):
    """Paid campaigns (config "campaigns"): post at each of c["hours"] (Israel time) until c["until"].
    mode "info": log product details; "test": preview to Matt."""
    if CONFIG.get("amazon_paused") and mode not in ("info", "test"):  # Associates account under review (Dec 23): no Amazon posts
        return False
    cap = (CONFIG.get("day_posts") or {}).get(israel_now().date().isoformat())
    if cap and not mode and channel_posts_today() >= cap:  # a set day total (Saturday) covers campaigns too (Jan 2)
        return False
    for c in CONFIG.get("campaigns", []):
        if mode in ("info", "test") and arg("keyword") and arg("keyword") not in c["sid"]:
            continue
        if mode == "info":
            info = campaign_product(state, c) or {}
            log("CAMPAIGN INFO " + json.dumps({k: v for k, v in info.items()}, ensure_ascii=False)[:6000])
            continue
        sent = state.setdefault("campaign_sent", {}).setdefault(c["sid"], [])
        local = israel_now()
        slot = None
        if mode != "test":
            pause, pstart = CONFIG.get("pause_until"), CONFIG.get("pause_from")
            if pause and datetime.fromisoformat(pause) > now() and (not pstart or datetime.fromisoformat(pstart) <= now()):
                return False
            if c.get("until", "9") < local.date().isoformat() or c.get("from", "") > now().isoformat():
                continue
            every = c.get("every_days", 1)  # Matt, Dec 14: some campaigns only every 2 days
            if every > 1 and (local.date() - date.fromisoformat(c.get("from", "2026-01-01")[:10])).days % every:
                continue
            for h in c.get("hours", []):
                key = f"{local.date().isoformat()}-{h}"
                if h <= local.hour < 23 and key not in sent:
                    slot = key
            if not slot:
                continue
            last = state.get("campaign_last", {}).get(c["sid"])
            if last and (now() - datetime.fromisoformat(last)).total_seconds() < 3 * 3600:
                continue
        if c.get("items"):
            nsets = len(c.get("sets") or [0])
            for n in (range(nsets) if mode == "test" else [len(sent)]):
                items = campaign_set(state, c, n)
                want = len((c.get("sets") or [c["items"]])[n % nsets])
                if len(items) < min(2, want):
                    log(f"campaign {c['sid']}: set {n} has too few shippable items, skipping")
                    continue
                text = campaign_set_caption(c, items, n)
                if mode == "test":
                    if n == 0:
                        tg("sendMessage", chat_id=str(CONFIG.get("owner_chat_id")), text=f"📝 Campaign PREVIEW ({c['sid']}), not posted:")
                    campaign_set_send(c, items, text, str(CONFIG.get("owner_chat_id")))
                elif (ids := campaign_set_send(c, items, text, TG_CHAT)):
                    for it, inf in items:
                        campaign_remember(c, it, inf, ids)
                    sent.extend(k for k in [f"{slot[:10]}-{h}" for h in c.get("hours", []) if h <= int(slot[11:])] + [slot] if k not in sent)  # earlier missed slots that day count as done
                    state["campaign_sent"][c["sid"]] = sent[-60:]
                    state.setdefault("campaign_last", {})[c["sid"]] = now().isoformat()
                    state["last_post_at"] = now().isoformat()
                    return True
            continue
        if c.get("rotate_asins"):  # alternate colours as the main image (Matt, Dec 23)
            rot = c["rotate_asins"]
            ra = rot[state.get("campaign_rot", {}).get(c["sid"], 0) % len(rot)]
            c = dict(c, asin=ra, link=c["link"].replace(c["asin"], ra), images=None if ra != c["asin"] else c.get("images"))
        info = campaign_product(state, c)
        if not info or not info.get("price"):
            log(f"campaign {c['sid']}: no product data (Amazon unreachable?)")
            continue
        if info.get("shipping") in ("no", "paid"):
            log(f"campaign {c['sid']}: no free shipping to Israel, skipping")
            continue
        if over_cap(info) and not c.get("over_cap_ok"):  # Matt, Dec 19: campaigns follow the $75 cap too
            log(f"campaign {c['sid']}: {info.get('price')} is over the ${CONFIG.get('max_price_usd', 75)} cap, skipping")
            continue
        if c.get("album_asins"):  # one post showing several colours/designs, a different one first each time (Matt, Dec 29)
            al = c["album_asins"]
            k = state.get("campaign_rot", {}).get(c["sid"], 0) % len(al)
            pics = []
            for va in al[k:] + al[:k]:
                vi = info if va == c["asin"] else (campaign_product(state, {"asin": va}) or {})
                if vi.get("price") and vi.get("shipping") not in ("no", "paid") and (vi.get("gallery") or vi.get("image")):
                    pics.append((vi.get("gallery") or [vi["image"]])[0])
            pics = list(dict.fromkeys(pics))
            if len(pics) > 1:
                c = dict(c, images=pics, photos=len(pics))
        text = campaign_caption(c, info, len(sent))
        if mode == "test":
            tg("sendMessage", chat_id=str(CONFIG.get("owner_chat_id")), text=f"📝 Campaign PREVIEW ({c['sid']}), not posted:")
            for n in range(len(c.get("caption_he") or [[]]) if isinstance((c.get("caption_he") or [[]])[0], list) else 1):
                campaign_send(c, info, campaign_caption(c, info, n), str(CONFIG.get("owner_chat_id")))
            continue
        if (ids := campaign_send(c, info, text, TG_CHAT)):
            campaign_remember(c, {"asin": c.get("asin"), "link": c.get("link")}, info, ids)
            if c.get("rotate_asins") or c.get("album_asins"):
                state.setdefault("campaign_rot", {})[c["sid"]] = state.get("campaign_rot", {}).get(c["sid"], 0) + 1
            sent.extend(k for k in [f"{slot[:10]}-{h}" for h in c.get("hours", []) if h <= int(slot[11:])] + [slot] if k not in sent)  # earlier missed slots that day count as done
            state["campaign_sent"][c["sid"]] = sent[-60:]
            state.setdefault("campaign_last", {})[c["sid"]] = now().isoformat()
            state["last_post_at"] = now().isoformat()
            return True
    return False


def main():
    if "--test-telegram" in sys.argv:
        ok = send_telegram({"asin": "B0BSHF7WHW", "rank": 1, "title": "Test post from your deals bot",
                            "price": "$0.00", "image": ""}, {"slug": "test", "en": "Setup", "he": "בדיקה"})
        sys.exit(0 if ok else 1)

    if not DRY_RUN and not (TG_TOKEN and TG_CHAT):
        sys.exit("Missing TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (or set DRY_RUN=1)")

    state = load_state()
    inbox(state)
    giveaway_progress(state)
    if arg("store") == "translate-test":
        for fn in (_translate_google, _translate_google_dict, _translate_google_m, _translate_mymemory):
            try:
                log(f"TRANSLATE {fn.__name__}: {fn(arg('keyword') or 'Men running shoes')!r}")
            except Exception as e:
                log(f"TRANSLATE {fn.__name__}: ERROR {str(e)[:120]}")
        return
    if arg("store") == "wa-preview":  # handled by tools/wa_digest.py in the workflow; post nothing here
        return
    if arg("store") == "gwreminder-test":
        giveaway_reminder(state, test=True)
        return
    if arg("store") == "textpost-test":  # KEYWORD = sid: preview a text post to Matt
        text_posts(state, test=arg("keyword") or "")
        return
    if not arg("store") and not arg("category") and not OWNER_TEST:
        text_posts(state)
    giveaway_reminder(state)
    giveaway_draw(state)
    if arg("store") == "manual-reply":
        manual_reply(state)
        save_state(state)
        return
    if arg("store") == "dm":  # config "manual_dm" = {chat_id, text}: one plain message to a bot user (Matt's request)
        d = CONFIG.get("manual_dm") or {}
        if d.get("chat_id") and d.get("text") and d.get("send") is False:  # draft to Matt first (Dec 18)
            tg_owner(f"📝 Draft to {d.get('name') or d['chat_id']} (chat {d['chat_id']}):\n\n{d['text']}")
        elif d.get("chat_id") and d.get("text"):
            r = tg("sendMessage", chat_id=d["chat_id"], text=d["text"], disable_web_page_preview="true")
            log(f"dm {d['chat_id']}: {r.get('ok')}")
            tg_owner(f"✉️ Sent your message to {d['chat_id']}: {'ok' if r.get('ok') else r}")
        save_state(state)
        return
    if arg("store") == "giveaway-confirm":  # KEYWORD = user id: tell an entrant they're registered
        uid = (arg("keyword") or "").strip()
        e = state.get("giveaway_entries", {}).get(uid)
        if e:
            link, n = ref_link(state, uid), entries_of(state, uid)
            r = tg("sendMessage", chat_id=uid, disable_web_page_preview="true",
                   reply_markup=share_buttons(link) if link else None, text=(
                f"היי {e.get('name') or ''} 👋 רק מאשרים: אתה רשום להגרלה ✅\n"
                f"🎟️ יש לך כרגע {n} {'כרטיס' if n == 1 else 'כרטיסים'}.\n\n"
                f"כל חבר שמצטרף לערוץ דרך הקישור האישי שלך = עוד כרטיס (עד 11) 👇\n{link}\n\n"
                "📊 לבדוק כמה כרטיסים יש לך: שלח כאן \"סטטוס\""))
            log(f"giveaway-confirm {uid}: {r.get('ok')}")
            tg_owner(f"✅ Sent giveaway confirmation to {e.get('name')} (@{e.get('username')}): {'ok' if r.get('ok') else r}")
        save_state(state)
        return
    if arg("store") in ("giveaway-test", "giveaway-launch"):
        giveaway_launch(state, test=arg("store") == "giveaway-test")
        save_state(state)
        return
    if arg("store") == "brandpin-edit":  # update the pinned brands post's caption in place (no new message, no notification)
        mid = state.get("brand_pin_msg")
        r = tg("editMessageCaption", chat_id=TG_CHAT, message_id=mid, caption="\n".join(CONFIG["brand_pin"]["caption_he"]),
               parse_mode="HTML")
        log(f"brand pin edit {mid}: {str(r)[:160]}")
        return
    if arg("store") == "brandpin-media":  # replace the pinned brands post's image + caption in place
        mid, b = state.get("brand_pin_msg"), CONFIG["brand_pin"]
        with open(ROOT / b["image"], "rb") as f:
            r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/editMessageMedia", timeout=60,
                              data={"chat_id": TG_CHAT, "message_id": mid, "media": json.dumps(
                                  {"type": "photo", "media": "attach://p", "caption": "\n".join(b["caption_he"]), "parse_mode": "HTML"})},
                              files={"p": f}).json()
        log(f"brand pin media {mid}: {str(r)[:160]}")
        tg_owner(f"🖼️ Pinned brands post updated: {'ok' if r.get('ok') else r}")
        return
    if arg("store") in ("brandpin-test", "brandpin-post"):  # pinned brands post: preview to Matt / post and pin
        brand_pin(state, test=arg("store") == "brandpin-test")
        save_state(state)
        return
    if arg("store") == "coupon-test":  # preview the coupon post (config "coupons") to Matt
        coupon_post(state, test=True)
        return
    if arg("store") == "kspcat-test":
        ksp_cat_post(state, test=True)
        save_state(state)
        return
    if arg("store") == "plp-find":  # list a results page Matt filtered (keyword = the /s?... part of the URL), Dec 14
        amz = amazon_israel(state)
        path = arg("keyword").split("amazon.com")[-1]
        seen = []
        for pg in (1, 2):
            soup = BeautifulSoup(amz.get(f"{BASE}{path}&page={pg}").text, "html.parser")
            for card in soup.select('div[data-component-type="s-search-result"][data-asin]'):
                a = card.get("data-asin")
                if re.fullmatch(r"[A-Z0-9]{10}", a or "") and a not in seen and \
                        not card.select_one(".puis-sponsored-label-text, .s-sponsored-label-info-icon"):
                    seen.append(a)
        log(f"PLP {len(seen)} items")
        for a in seen[:40]:
            info = amz.product(a)
            log(f"PLP {a} | {info.get('price')} | was {info.get('was')} | {info.get('rating')} ({info.get('reviews')}) | ship={info.get('shipping')} | {(info.get('title') or '')[:100]}")
            time.sleep(1)
        save_state(state)
        return
    if arg("store") == "fashion-find":  # candidates for Matt's group posts: branded, <= $75, free shipping to Israel, 4.3+
        amz = amazon_israel(state)
        qs = [q.strip() for q in (arg("keyword") or "").split("|") if q.strip()]
        seen = set()
        for q in qs:
            brand = q.split(" women")[0].split(" men")[0]
            try:
                res = amz.search_all(q, require_any=[brand.split()[0]], max_usd=75)[:4]
            except Exception as e:
                log(f"FIND {q}: search failed {e}")
                continue
            for asin, _ in res:
                if asin in seen:
                    continue
                seen.add(asin)
                info = amz.product(asin)
                ok = info.get("price") and info.get("shipping") == "free" and money(info["price"]) <= 75 \
                    and float(info.get("rating") or 0) >= 4.3
                if ok:
                    posted = "posted" if asin in state.get("posted", {}) else ""
                    log(f"FIND {asin} | {info['price']} | was {info.get('was')} | {info.get('discount')} | {info.get('rating')} ({info.get('reviews')}) | {posted} | {info['title'][:90]}")
                time.sleep(1)
        save_state(state)
        return
    if arg("store") == "channel-desc":  # add the disclosure line to the channel description (Matt, Dec 23)
        cur = (tg("getChat", chat_id=TG_CHAT) or {}).get("result", {}).get("description", "")
        log("DESC BEFORE: " + cur)
        line = CONFIG.get("disclosure_desc_he") or CONFIG.get("disclosure_he", "")
        if line and line not in cur:
            new = cur.replace("*קישורי שותפים", line) if "*קישורי שותפים" in cur else (cur + "\n\n" + line).strip()
            if len(new) > 255:
                log(f"DESC too long ({len(new)} chars), not changed")
                return
            r = tg("setChatDescription", chat_id=TG_CHAT, description=new)
            log(f"DESC AFTER: {new} -> {r}")
        return
    if arg("store") == "pick-preview":  # KEYWORD = a scheduled pick's sid: send its caption to Matt only (Dec 22)
        pk = next((x for x in CONFIG.get("scheduled_picks", []) if x["sid"] == arg("keyword")), None)
        found = pick_details(pk, lambda: None) if pk else "no pick with that sid"
        if isinstance(found, tuple):
            it, info, category = found
            for k in ("title", "note_he", "note_en", "style_of"):
                if pk.get(k):
                    info[k] = pk[k]
            if pk.get("title_he"):
                info["title_he_fixed"] = pk["title_he"]
            item = dict(it, **info)
            text = disclose(caption(item, category))
            log("PREVIEW\n" + text)
            tg_owner("👀 תצוגה מקדימה (לא פורסם):\n\n" + text)
        else:
            log(f"PREVIEW failed: {found}")
        return
    if arg("store") == "asin-check":  # ship-to-Israel check for a list of ASINs (keyword = comma list)
        for a in [x.strip() for x in arg("keyword").split(",") if x.strip()]:
            if "/" in a:  # short link from Matt (link.amazon/...) -> ASIN (Dec 15)
                p = parse_pick(a if a.startswith("http") else "https://" + a)
                log(f"LINK {a} -> {p}")
                if not p or p[0] != "amazon":
                    continue
                a = p[1]
            info = campaign_product(state, {"asin": a}) or {}
            keep = {k: info.get(k) for k in ("title", "price", "was", "discount", "rating", "reviews", "shipping", "delivery_text", "bought")}
            keep["n_img"], keep["n_vid"] = len(info.get("gallery") or []), len(info.get("videos") or [])
            keep["img0"] = (info.get("gallery") or [info.get("image") or ""])[0]
            keep["color"] = info.get("color") or info.get("variant_name") or ""
            log(f"ASIN {a} " + json.dumps(keep, ensure_ascii=False)[:900])
        save_state(state)
        return
    if arg("store") == "campaign-edit":
        campaign_edit(state)
        save_state(state)
        return
    if arg("store") in ("campaign-info", "campaign-test"):
        campaign_post(state, mode=arg("store").split("-")[1])
        save_state(state)
        return
    if arg("store") == "mgroup-edit":  # KEYWORD = sid: rewrite the caption of a posted AliExpress group
        manual_group_post(state, edit=True)
        save_state(state)
        return
    if arg("store") == "mgroup-test":
        manual_group_post(state, test=True)
        save_state(state)
        return
    if arg("store") in ("group-test", "group-now"):  # grouped post on demand: to Matt only, or to the channel now
        group_post(state, test=arg("store") == "group-test", force=True)
        save_state(state)
        return
    gap_rule = next((g for g in CONFIG.get("min_gap") or [] if g["from"] <= now().isoformat() < g["until"]), None)
    if gap_rule and not OWNER_TEST and not arg("store") and not arg("category"):
        # Matt, Jan 2: one post (his pick, a campaign or ours, an album counts once) at most every N minutes
        last = max((p.get("posted_at") or "" for p in load_json(ROOT / "data" / "posts.json", [])), default="")
        if last:
            mins = (now() - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() / 60
            if mins < gap_rule["minutes"]:
                log(f"min gap: last post {mins:.0f} min ago, waiting for {gap_rule['minutes']}")
                save_state(state)
                return
    if not OWNER_TEST and not arg("category") and campaign_post(state):  # paid campaigns go out at their hours, before the usual pacing
        save_state(state)
        return
    if not OWNER_TEST and not arg("store") and not arg("category"):
        try:
            proven_plan(state)
        except Exception as e:
            log(f"proven: failed ({str(e)[:100]})")
    due = post_due(state)
    if not due and not arg("store") and not arg("category") and \
            any(g["sid"] not in state.get("manual_groups_done", []) and g.get("not_before", "") <= now().isoformat()
                for g in CONFIG.get("manual_groups", [])) and \
            CONFIG.get("post_window", [7, 23])[0] <= israel_now().hour < CONFIG.get("post_window", [7, 23])[1]:
        log("Matt's group post is due: posting it now, whatever the pacing (Dec 15)")
        due = "group"
    if not due:
        save_state(state)
        return
    cats = CONFIG["categories"]
    only = arg("category")              # e.g. --category toys-and-games for a one-off targeted post
    keyword = (arg("keyword") or "").lower()  # e.g. --keyword lego: only items whose title contains it
    targeted = bool(only)
    min_discount = int(arg("min-discount", 0) or 0)
    max_posts = int(arg("max-posts", CONFIG["max_posts_per_run"]))
    budget = int(arg("check", 60 if targeted else CONFIG["checks_per_run"]))
    preferred = min_discount or CONFIG["preferred_discount"]

    if targeted:
        lists = [(c, "bestsellers", 1) for c in cats if c["slug"] == only] or \
                [({"slug": only, "en": only.replace("-", " ").title(), "he": only}, "bestsellers", 1)]
        c0 = lists[0][0]
        lists += [(c0, "bestsellers", 2), (c0, "movers-and-shakers", 1), (c0, "movers-and-shakers", 2)]
    else:
        # weighted random pick of lists; avoid the categories used in the last few runs
        recent = state.get("recent_categories", [])
        groups = state.get("recent_groups", [])[-CONFIG.get("group_gap_posts", 2):]
        pool = [c for c in cats if c["slug"] not in recent and group_of(c["slug"]) not in groups
                and theme_of(c["slug"]) not in recent_themes(state)] or \
            [c for c in cats if c["slug"] not in recent and group_of(c["slug"]) not in groups] or \
            [c for c in cats if c["slug"] not in recent] or cats
        order = []
        while pool and len(order) < CONFIG["max_lists_per_run"]:
            pick = random.choices(pool, weights=[c.get("weight", 1) for c in pool])[0]
            pool.remove(pick)
            order.append(pick)
        # half the time look at what's trending (Movers & Shakers) rather than plain best sellers
        lists = [(c, random.choice(["bestsellers", "bestsellers", "movers-and-shakers"]), 1) for c in order]

    amz = None
    posted_now = 0
    candidates = []
    brands = [b.lower() for b in CONFIG.get("brands", [])]

    today = datetime.now(timezone(timedelta(hours=2))).date().isoformat()
    discount_weight = max([p.get("discount_weight", 1) for p in CONFIG.get("promo_periods", [])
                           if p["from"] <= today <= p["to"]] or [1])

    def score(it, info):
        """Popularity first (best-seller rank, trending), then discount and known brands as bonuses."""
        title = (info.get("title") or it.get("title") or "").lower()
        branded = any(title.startswith(b) or f" {b} " in f" {title[:40]} " for b in brands)
        r = it.get("rank") or 99
        popularity = 40 if r <= 3 else 30 if r <= 10 else 20 if r <= 20 else 10
        trending = 15 if it.get("source") == "movers-and-shakers" else 0
        boost = sum(v for k, v in CONFIG.get("boost_keywords", {}).items() if k in title)
        boost -= max([v for k, v in CONFIG.get("demote_keywords", {}).items() if k in title] or [0])
        pr = money(info.get("price"))
        value = CONFIG.get("higher_value_bonus", 25) if pr >= CONFIG.get("preferred_min_price_usd", 25) else \
            CONFIG.get("higher_value_bonus", 25) // 2 if pr >= 15 else 0
        return popularity + trending + min(discount_pct(info), 50) * discount_weight + (CONFIG.get("brand_bonus", 15) if branded else 0) + boost + value

    def post(it, info, category):
        nonlocal posted_now
        merged = {**it, **{k: v for k, v in info.items() if v}}
        if not merged.get("discount") and discount_pct(info):
            merged["discount"] = f"{discount_pct(info)}%"
        msg_id = send_telegram(merged, category)
        if msg_id:
            if not DRY_RUN and not OWNER_TEST:  # dry/test runs shouldn't stop the item being posted for real later
                state["posted"][it["asin"]] = now().isoformat()
                merged["message_id"] = msg_id
                remember_post(merged, category)
                state["last_post_at"] = now().isoformat()
                pool = load_json(POOL_F, {})
                if pool.pop(it["asin"], None):
                    POOL_F.write_text(json.dumps(pool, ensure_ascii=False))
                for f in (info.get("parent_asin"), title_family(info.get("title"))):
                    if f:
                        state.setdefault("families", {})[f] = now().isoformat()
                today = israel_now().date().isoformat()
                state["day_counts"] = {today: state.get("day_counts", {}).get(today, 0) + 1}
                state["recent_categories"] = (state.get("recent_categories", []) + [category["slug"]])[-4:]
                state["recent_titles"] = (state.get("recent_titles", []) + [merged.get("title") or ""])[-12:]
                th = theme_of(category.get("slug") if not str(category.get("slug", "")).startswith(("aliexpress", "pick")) else None,
                              category.get("en"), merged.get("title"))
                state["recent_themes"] = (state.get("recent_themes", []) + [th or "other"])[-8:]
                if group_of(category.get("slug")):
                    state["recent_groups"] = (state.get("recent_groups", []) + [group_of(category["slug"])])[-6:]
                if it.get("store") != "aliexpress":
                    state["since_ali"] = state.get("since_ali", 0) + 1
            posted_now += 1
            time.sleep(3)

    def post_ali(reason):
        if not ALI_ON:
            return False
        try:
            found = ali_pick(state)
        except Exception as e:
            log(f"  (AliExpress failed: {e})")
            return False
        if not found:
            return False
        it, info, category = found
        log(f"{reason}: posting AliExpress deal {info['price']} sold {info['sold']} {info['title'][:50]}")
        before = posted_now
        post(it, info, category)
        if OWNER_TEST:
            state["posted"][it["asin"]] = now().isoformat()  # in memory only, so the 2nd test is a different item
        if posted_now > before and not DRY_RUN and not OWNER_TEST:
            state["since_ali"] = 0
        return posted_now > before

    def post_reserve(reason):
        v = pool_take(state, lambda v: score(v["it"], v["info"]))
        if v:
            log(f"{reason}: posting reserve deal {v['it']['asin']} {v['info']['title'][:50]}")
            post(v["it"], v["info"], v["category"])
        else:
            log(f"{reason}: reserve is empty")
            return post_ali(f"{reason} (Amazon stock empty)")
        return True

    # picks scheduled in config (e.g. from Matt's screenshots) join the queue once
    done = set(state.get("scheduled_picks_done", []))
    for sp in CONFIG.get("scheduled_picks", []):
        if sp["sid"] not in done:
            state.setdefault("pick_queue", []).append(dict(sp))
            state["scheduled_picks_done"] = sorted(done | {sp["sid"]})
            done.add(sp["sid"])
    # focus brand (config "focus"): a few posts a day at fixed Israel hours, ahead of the normal mix
    today, hr = israel_now().date().isoformat(), israel_now().hour
    fdone = set(state.get("focus_done", []))
    for fc in all_focus():
        tag = "" if fc is CONFIG.get("focus") else re.sub(r"\W+", "-", fc.get("name", "x")).lower() + "-"
        for h in fc["hours"]:
            sid = f"focus-{tag}{today}-{h}"
            if h <= hr < h + 2 and sid not in fdone and not any(x.get("sid") == sid for x in state.get("pick_queue", [])):
                state.setdefault("pick_queue", []).append({"store": "amazon_focus", "id": fc.get("name", "focus"),
                                                              "url": "focus", "over_cap_ok": True, "sid": sid, "focus": True})
                fdone.add(sid)
    for h in CONFIG.get("coupon_deal_hours", []):  # daily coupon deal slot
        sid = f"coupon-deal-{today}-{h}"
        if h <= hr < h + 2 and sid not in fdone and not any(x.get("sid") == sid for x in state.get("pick_queue", [])):
            state.setdefault("pick_queue", []).append({"store": "ali_coupon", "id": "coupon", "url": "coupon",
                                                      "over_cap_ok": True, "sid": sid, "focus": True})
            fdone.add(sid)
    state["focus_done"] = sorted(fdone, key=lambda x: (re.findall(r"\d{4}-\d\d-\d\d", x) or [""])[0])[-90:]  # newest by date (by name, only the men's slots survived and the others opened twice)
    # group posts go out at their hours even when Matt's picks are waiting (only twice a day)
    if due == "group" and not targeted and not OWNER_TEST:
        manual_group_post(state)
        save_state(state)
        return
    if due is True and not targeted and not OWNER_TEST and (manual_group_post(state) or ksp_cat_post(state) or group_post(state)):
        save_state(state)
        return
    # Matt's own picks (links he sent the bot) go first
    pk = None
    if due and not targeted and not OWNER_TEST and state.get("pick_queue"):
        def amz_factory():
            if state.get("blocked_until", "") > now().isoformat():
                return None
            a = Amazon("safari")
            a.load_cookies()
            if COOKIES_F.exists() and a.location_is_israel():
                return a
            for profile in ("safari", "chrome"):
                a = Amazon(profile)
                if a.set_location_israel():
                    a.save_cookies()
                    return a
            return None
        # Matt's own picks (sid "pick-...") go before the automatic focus/coupon slots, and only the
        # newest few automatic slots are kept so they can't pile up (Matt, Dec 6)
        q = state["pick_queue"]
        mine = lambda x: str(x.get("sid", "")).startswith(("pick-", "proven-"))  # proven reposts are kept too (Dec 25)
        auto = [x for x in q if not mine(x)]
        for x in auto[:-CONFIG.get("max_auto_slots", 4)]:
            q.remove(x)
        ready = [x for x in q if x.get("not_before", "") <= now().isoformat()]
        if CONFIG.get("amazon_paused"):  # Amazon picks stay queued until Amazon is back (Dec 23)
            ready = [x for x in ready if x.get("store") not in ("amazon", "amazon_focus")]
        ready = [x for x in ready if mine(x)] + [x for x in ready if not mine(x)]
        # Never more than 6 Amazon posts in a row, even if Matt's picks wait a little (Matt, Dec 6)
        streak = 0
        for x in reversed(load_json(ROOT / "data" / "posts.json", [])):
            if (x.get("store") or "amazon") != "amazon":
                break
            streak += 1
        if streak >= CONFIG.get("max_amazon_streak", 6):
            ready = [x for x in ready if x.get("store") not in ("amazon", "amazon_focus")]
            if not ready:
                state["since_ali"] = CONFIG.get("aliexpress_every", 3)  # force an AliExpress turn instead
            log(f"  {streak} Amazon posts in a row: next post must be AliExpress/KSP")
        # An AliExpress turn beats the automatic Amazon focus slots (brand fashion etc.), so the
        # "aliexpress_every" mix actually holds; Matt's own picks still go first (Matt, Dec 10)
        if ALI_ON and state.get("since_ali", 0) >= CONFIG.get("aliexpress_every", 3) - 1:
            held = [x for x in ready if not mine(x) and x.get("store") == "amazon_focus" and not is_fashion_slot(x)]  # fashion slots keep their turn (Matt, Dec 30)
            if held:
                ready = [x for x in ready if x not in held]
                log(f"  AliExpress turn first: holding {len(held)} Amazon focus slot(s)")
        pk = ready[0] if ready else None
        # Matt, Dec 29-30: never more than N (5) non-fashion posts in a row; several fashion posts in a row are fine. A fashion item goes next, even before an AliExpress turn.
        limit = CONFIG.get("max_non_fashion_streak", 5)
        dry = non_fashion_streak()
        if limit and dry >= limit and not CONFIG.get("amazon_paused") and state.get("blocked_until", "") <= now().isoformat():
            wear = [x for x in q if x.get("not_before", "") <= now().isoformat() and is_fashion_slot(x)]
            if not wear:  # no fashion slot waiting: open one, shoes and clothes in turn (Matt, Dec 30: more shoes)
                turn = ["Women's brand shoes", "Brand fashion", "Men's brand shoes", "Men's brand fashion"]
                last = state.get("fashion_fill")
                name = turn[(turn.index(last) + 1) % 4 if last in turn else 0]
                state["fashion_fill"] = name
                wear = [{"store": "amazon_focus", "id": name, "url": "focus", "over_cap_ok": True, "focus": True,
                         "sid": f"focus-fashion-fill-{now().strftime('%Y-%m-%d-%H%M')}"}]
                q.append(wear[0])
            pk = wear[0]
            log(f"  {dry} posts in a row without fashion: next is {pk.get('sid')}")
        # Matt, Jan 1: shoes/underwear don't count here: real clothing (jeans, shirts, jackets) at least every N posts
        wlimit = CONFIG.get("max_non_wear_streak", 0)
        wdry = non_fashion_streak(is_wear_title)
        if wlimit and wdry >= wlimit and not (pk and pk.get("sid", "").startswith("focus-fashion-fill")) and not (pk and mine(pk)) \
                and not CONFIG.get("amazon_paused") and state.get("blocked_until", "") <= now().isoformat():
            turn = CONFIG.get("wear_turn", ["Brand jeans", "Brand fashion", "Men's brand fashion"])
            last = state.get("wear_fill")
            name = turn[(turn.index(last) + 1) % len(turn) if last in turn else 0]
            state["wear_fill"] = name
            pk = {"store": "amazon_focus", "id": name, "url": "focus", "over_cap_ok": True, "focus": True,
                  "sid": f"focus-wear-fill-{now().strftime('%Y-%m-%d-%H%M')}"}
            q.append(pk)
            log(f"  {wdry} posts in a row without clothing: next is {name}")
    if due and not targeted and not OWNER_TEST and state.get("pick_queue") and pk:
        try:
            found = pick_details(pk, amz_factory)
        except Blocked:
            state["blocked_until"] = (now() + timedelta(minutes=CONFIG.get("block_cooldown_minutes", 60))).isoformat()
            found = None
        except Exception as e:
            found = f"lookup failed ({e})"
            if "ApiCallLimit" in str(e):  # AliExpress 1-second rate limit: try once more (Matt, Dec 18)
                time.sleep(2)
                try:
                    found = pick_details(pk, amz_factory)
                except Exception as e2:
                    found = f"lookup failed ({e2})"
        if isinstance(found, tuple) and state["posted"].get(found[0]["asin"]) and \
                is_recent(state["posted"][found[0]["asin"]], CONFIG["repost_after_days"]) and not pk.get("repost"):
            state["pick_queue"].remove(pk)
            if not pk.get("focus"):
                tg_owner(f"🔁 Skipped your pick ({pk.get('id')}): it was already posted in the last 7 days")
            found = None
        if isinstance(found, tuple):
            it, info, category = found
            if pk.get("title"):  # Matt-approved honest title (e.g. drop "4K"/brand claims the listing can't back up)
                info["title"] = pk["title"]
            if pk.get("title_he"):  # Matt's own Hebrew title
                info["title_he_fixed"] = pk["title_he"]
            if pk.get("style_of"):  # unofficial brand-style item: label it "בסגנון X"
                info["style_of"] = pk["style_of"]
            for k in ("note_he", "note_en"):  # a line Matt wants added (e.g. import charges)
                if pk.get(k):
                    info[k] = pk[k]
            if pk.get("ships_il") or str(pk.get("sid", "")).startswith("pick-ilwh-") or "בישראל" in pk.get("note_he", ""):
                info["ships_il"] = True
            state["pick_queue"].remove(pk)
            before = posted_now
            post(it, info, category)
            if posted_now > before:
                if not pk.get("focus"):
                    tg_owner(f"📢 Posted your pick: {info['title'][:60]}")
                save_state(state)
                return
            log(f"Matt's pick {pk.get('id')}: Telegram send failed")
            if pk.get("tries", 0) < (12 if _he_failed else 2):  # a translation outage shouldn't cost Matt a pick
                state["pick_queue"].insert(0, {**pk, "tries": pk.get("tries", 0) + 1})
            else:
                tg_owner(f"⚠️ Couldn't send your pick to the channel after several tries: {info['title'][:60]}")
        elif isinstance(found, str):
            state["pick_queue"].remove(pk)
            log(f"Matt's pick {pk.get('id')} dropped: {found}")
            if not pk.get("focus"):
                if str(pk.get("sid", "")).startswith("proven-"):  # remember it and queue the next proven item instead
                    state.setdefault("proven_bad", []).append(str(pk.get("id")))
                    proven_next(state)
                if not str(pk.get("sid", "")).startswith("proven-"):  # proven reposts just move on (Dec 25)
                    tg_owner(f"⚠️ Couldn't post your pick ({(pk.get('url') or pk.get('id') or '')[:80]}): {found}")
        else:
            log("Matt's pick (Amazon) waiting: Amazon isn't reachable right now")

    if due is True and not targeted and not OWNER_TEST and (coupon_post(state) or bundle_post(state)):
        save_state(state)
        return

    if OWNER_TEST:
        for i in range(int(arg("max-posts", 2) or 2)):
            post_ali(f"Owner test {i + 1}")
        return

    if CONFIG.get("amazon_paused") and not targeted:  # Amazon paused: every regular post comes from AliExpress, no Amazon fallback
        post_ali("Amazon paused")
        save_state(state)
        return

    # Mix: every Nth post comes from AliExpress (falls back to Amazon if nothing suitable is found)
    every = CONFIG.get("aliexpress_every", 3)
    if not targeted and ALI_ON and (arg("store") == "aliexpress" or state.get("since_ali", 0) >= every - 1):
        if post_ali("AliExpress turn"):
            save_state(state)
            return

    if due == "reserve":
        post_reserve("Amazon cooldown")
        save_state(state)
        return

    # Collect-then-post: check Amazon only every few hours (a bigger batch), post from the stock in between
    harvest = targeted
    if not targeted:
        stock = len(pool_fresh(state))
        last_h = state.get("last_harvest_at", "")
        if stock >= CONFIG.get("reserve_min", 3) and is_recent(last_h, CONFIG.get("harvest_every_hours", 4) / 24):
            log(f"{stock} deals in stock (last Amazon check {last_h[11:16]} UTC): posting from stock")
            post_reserve("Stock")
            save_state(state)
            return
        harvest = True
        budget = int(arg("check", CONFIG.get("harvest_checks", 30)))
        log(f"Stock is {stock}: checking Amazon for new deals (up to {budget} products)")
        lists = lists + [(c, random.choice(["bestsellers", "movers-and-shakers"]), 1)
                         for c in random.choices(cats, weights=[c.get("weight", 1) for c in cats],
                                                 k=CONFIG.get("harvest_extra_lists", 3))]

    try:
        log("Setting delivery location to Israel…")
        amz = Amazon("safari")
        amz.load_cookies()
        reused = COOKIES_F.exists() and amz.location_is_israel()
        for attempt, profile in enumerate([] if reused else ["safari", "chrome", "safari"], 1):
            amz = Amazon(profile)
            if amz.set_location_israel():
                break
            log(f"  attempt {attempt}: location not set to Israel yet")
            time.sleep(5)
        else:
            if not reused:
                log("! Couldn't set delivery to Israel this run")
                post_reserve("No Israel location")
                save_state(state)
                return
        amz.save_cookies()

        for asin in filter(None, (arg("backfill", "") or "").split(",")):
            info = amz.product(asin.strip())
            item = {"asin": asin.strip(), "rank": 0, **{k: v for k, v in info.items() if v}}
            item["title_he"] = he_title(short(item.get("title", "")))
            if not item.get("discount") and discount_pct(info):
                item["discount"] = f"{discount_pct(info)}%"
            remember_post(item, {"slug": "", "en": arg("backfill-category", ""), "he": arg("backfill-category-he", "")})
            log(f"  backfilled {asin}")
        if arg("backfill"):
            return

        checked = 0
        for category, kind, page in lists:
            if posted_now >= max_posts or checked >= budget:
                break
            try:
                items = amz.best_sellers(category["slug"], page, kind)
            except Blocked:
                raise
            except Exception as e:
                log(f"  ({category['slug']} {kind} p{page} failed: {e})")
                continue
            for i in items:
                i["source"] = kind
            log(f"\n[{category['en']} · {kind} p{page}] {len(items)} items")
            for it in items:
                if checked >= budget or posted_now >= max_posts:
                    break
                if keyword and keyword not in (it.get("title") or "").lower():
                    continue
                asin = it["asin"]
                low_t = (it.get("title") or "").lower()
                days = min([d for k, d in CONFIG.get("repost_days_override", {}).items() if k in low_t] or [CONFIG["repost_after_days"]])
                if is_recent(state["posted"].get(asin, ""), days):
                    continue
                if is_recent(state["not_free"].get(asin, ""), CONFIG["recheck_not_free_after_days"]):
                    continue
                checked += 1
                info = amz.product(asin)
                log(f"  #{it['rank']} {asin} shipping={info['shipping']} off={discount_pct(info)}%  {info['title'][:55]}")
                if info["shipping"] != "free":
                    if info["shipping"] in ("paid", "no"):
                        state["not_free"][asin] = now().isoformat()
                    continue
                if not info.get("price"):
                    log("     no price found, skipping")
                    continue
                if blocked(info.get("title")):
                    log("     blocked keyword, skipping")
                    continue
                if is_clothing(info.get("title")) and not branded_clothing(info.get("title")):
                    log("     unbranded clothing, skipping (only branded clothing from Amazon)")
                    continue
                if CONFIG.get("ali_niche_block") and re.search(CONFIG["ali_niche_block"], (info.get("title") or "").lower()):
                    log("     niche part/accessory, skipping")
                    continue
                if over_cap(info):
                    log(f"     {info['price']} is over the ${CONFIG.get('max_price_usd', 75)} cap, skipping")
                    continue
                fams = [f for f in (info.get("parent_asin"), title_family(info.get("title"))) if f]
                low = (info.get("title") or "").lower()
                days = min([d for k, d in CONFIG.get("repost_days_override", {}).items() if k in low] or [CONFIG["repost_after_days"]])
                if any(is_recent(state.get("families", {}).get(f, ""), days) for f in fams):
                    log("     same product (other color/size) was posted recently, skipping")
                    continue
                if discount_pct(info) < min_discount:
                    continue
                if targeted and discount_pct(info) >= preferred:
                    post(it, info, category)          # targeted run: first match wins
                else:
                    candidates.append((score(it, info), it, info, category))
                    pool_add(it, info, category)
                    if len(candidates) >= CONFIG.get("harvest_target", 25):
                        break
            if len(candidates) >= CONFIG.get("harvest_target", 25):
                break
        if not targeted:
            state["last_harvest_at"] = now().isoformat()
            log(f"\nStocked {len(candidates)} deal(s); {len(pool_fresh(state))} in stock")

        # scheduled runs: post the highest-scoring free-shipping item (popularity, trending, discount, brand)
        if posted_now < max_posts and candidates and not targeted:
            candidates.sort(key=lambda c: -c[0])
            for sc, it, info, category in candidates[:3]:
                log(f"  candidate score={sc} #{it['rank']} {it.get('source')} off={discount_pct(info)}% {info['title'][:50]}")
            varied = [c for c in candidates if not clashes(state, c[2].get("title"), c[3].get("slug"))]
            if varied:
                _, it, info, category = varied[0]
                post(it, info, category)
            else:
                log("  every candidate repeats a recent product type/brand; posting from stock instead")
                if not post_reserve("Variety") and posted_now == 0:
                    # nothing else to post: better a repeat type than an empty slot (Matt, Dec 16)
                    _, it, info, category = candidates[0]
                    log(f"  nothing else to post: posting the top candidate anyway {it['asin']}")
                    post(it, info, category)
    except Blocked as e:
        mins = CONFIG.get("block_cooldown_minutes", 60)
        log(f"\n! Amazon showed a robot check ({e}). Pausing Amazon requests for {mins} minutes.")
        state["blocked_until"] = (now() + timedelta(minutes=mins)).isoformat()
        if posted_now == 0 and not targeted:
            post_reserve("Blocked")
        save_state(state)
        return
    finally:
        # forget very old entries so the state file stays small
        for key, days in (("posted", 60), ("not_free", 30), ("families", 30)):
            state[key] = {a: t for a, t in state.get(key, {}).items() if is_recent(t, days)}
        save_state(state)

    if amz:
        amz.save_cookies()
    log(f"\nDone. Posted {posted_now} item(s). {amz.requests_made if amz else 0} Amazon requests"
        f" ({amz.cache_hits if amz else 0} products from cache).")


if __name__ == "__main__":
    main()
