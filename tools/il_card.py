"""IL Deals product card in Matt's reference style (1080x1350, IG feed 4:5).
  python tools/il_card.py <asin> "<short Hebrew/brand name>" [--out out/card_<asin>.png]
Prices come from data/posts.json (the bot's own post); the struck-through price is the store's
pre-sale price, labelled "מחיר מקורי" (we don't claim an Israeli shop price we haven't checked).
"""
import json
import sys
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from promo_styles import T, heb, ils, IMG, OUT

W, H = 1080, 1350
BLUE, NAVY, GOLD, YEL = (0, 74, 205), (16, 28, 58), (214, 170, 84), (255, 196, 35)
BG = (242, 240, 235)


def money(s):
    try:  # '$12.50' / '₪199' -> number

        return float(str(s).replace("$", "").replace("₪", "").replace(",", ""))
    except ValueError:
        return 0.0


def image_path(post):
    for d in (IMG, IMG.parent / "site_img"):
        if (d / f"{post['asin']}.jpg").exists():
            return d / f"{post['asin']}.jpg"
    return None


def bottom_parts(post):
    """Bottom-bar text per store, as (text, colour) pieces read right to left."""
    w, g = (255, 255, 255), GOLD
    store = post.get("store") or "amazon"
    if store == "ksp":
        return [("משלוח בארץ או איסוף מסניף", w), ("  •  ", w), ("אחריות בישראל", g)]
    if post.get("ships_il"):
        return [("נשלח ממחסן בישראל", w), ("  •  ", w), ("פטור ממס", g)]
    if store == "amazon":
        return [("משלוח ", w), ("חינם", g), (" לישראל מעל $49", w), ("  •  ", w), ("פטור ממע\"מ עד $75", g)]
    return [("משלוח לישראל", w), ("  •  ", w), ("פטור ממע\"מ עד $75", g)]


def short_name(post, max_w=940):
    """One-line Hebrew name for the card: the Hebrew title's first chunk, trimmed to fit."""
    import re
    t = re.sub(r"[【】\[\]]", " ", post.get("title_he") or post.get("title") or "")
    t = re.split(r"\s[-|]\s|,|\(|:|\s/\s", t)[0]
    words = t.split()
    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    while len(words) > 2 and d.textlength(" ".join(words), font=heb(800, 40)) > max_w:
        words.pop()
    return " ".join(words[:9])


def cover(items, title=None):
    """First carousel slide: headline + a grid of the products."""
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    header(d, items)
    T(d, (W // 2, 225), title or f"{len(items)} הדילים החמים של היום", heb(900, 76), NAVY)
    stores = []
    for p in items:
        n = {"amazon": "אמזון", "aliexpress": "אליאקספרס", "ksp": "KSP"}.get(p.get("store") or "amazon")
        if n not in stores:
            stores.append(n)
    T(d, (W // 2, 310), "  •  ".join(stores), heb(800, 40), BLUE)
    size, gap = 252, 24
    x0 = (W - 3 * size - 2 * gap) // 2
    for i, p in enumerate(items[:9]):
        x, y = x0 + (i % 3) * (size + gap), 365 + (i // 3) * (size + gap)
        sh = Image.new("RGBA", (size + 60, size + 60), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([30, 38, size + 30, size + 38], 30, fill=(0, 0, 0, 45))
        sh = sh.filter(ImageFilter.GaussianBlur(10))
        im.paste(sh, (x - 30, y - 30), sh)
        tile = Image.new("RGB", (size, size), (255, 255, 255))
        src = image_path(p)
        if src:
            ph = ImageOps.contain(Image.open(src).convert("RGB"), (size - 30, size - 30))
            tile.paste(ph, ((size - ph.width) // 2, (size - ph.height) // 2))
        m = Image.new("L", (size, size), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], 30, fill=255)
        im.paste(tile, (x, y), m)
        off = round(100 * (1 - money(p["price"]) / money(p.get("was")))) if money(p.get("was")) > money(p["price"]) else 0
        if off:
            dd = ImageDraw.Draw(im)
            dd.rounded_rectangle([x + size - 100, y + 10, x + size - 10, y + 54], 16, fill=YEL)
            T(dd, (x + size - 55, y + 32), f"-{off}%", heb(900, 28), NAVY)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 1205, W, 1295], fill=NAVY)
    T(d, (W // 2, 1250), "החליקו לכל הדילים", heb(800, 44), GOLD)
    T(d, (W // 2, 1322), "לינק בביו / \u200e@ilamazondeals\u200e", heb(700, 32), (40, 40, 40))
    return im


def header(d, items):
    stores = {p.get("store") or "amazon" for p in items}
    if stores == {"ksp"}:
        txt = "KSP  •  IL DEALS"
    elif "ksp" in stores:
        txt = "אמזון • אליאקספרס • KSP  •  IL DEALS"
    else:
        txt = "אמזון & אליאקספרס  •  IL DEALS"
    d.rectangle([0, 0, W, 130], fill=BLUE)
    f = heb(900, 56)
    while d.textlength(txt, font=f) > 800:
        f = heb(900, f.size - 2)
    T(d, (W // 2 + 20, 66), txt, f, (255, 255, 255))
    plane(d, W - 70, 62, 30, (255, 255, 255))


def plane(d, cx, cy, s, fill):
    d.polygon([(cx - s, cy), (cx + s, cy - s * .8), (cx + s * .25, cy + s * .8), (cx - .05 * s, cy + .25 * s)], fill=fill)
    d.polygon([(cx - .05 * s, cy + .25 * s), (cx + s, cy - s * .8), (cx + .05 * s, cy + .7 * s)], fill=(200, 215, 240))


def card(post, name="", img=None):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    # top bar
    header(d, [post])
    # thin frame lines behind the product
    for (x0, y0, x1, y1, c) in [(270, 300, 920, 1050, (210, 170, 90)), (160, 410, 805, 935, BLUE), (140, 470, 880, 1040, (210, 170, 90)),
                                (190, 300, 920, 990, BLUE)]:
        d.rectangle([x0, y0, x1, y1], outline=c, width=2)
    # product photo: white background dropped by multiplying onto the card
    src = Path(img) if img else image_path(post)
    ph = Image.open(src).convert("RGB")
    ph = ImageOps.contain(ph, (760, 820))
    x, y = (W - ph.width) // 2, 200 + (900 - ph.height) // 2
    region = im.crop((x, y, x + ph.width, y + ph.height))
    im.paste(ImageChops.multiply(region, ph), (x, y))
    d = ImageDraw.Draw(im)
    # price card
    price, was = money(post["price"]), money(post.get("was"))
    shek = "₪" in str(post["price"])
    cur = (lambda v: f"₪{round(v):,}") if shek else ils
    off = round(100 * (1 - price / was)) if was > price else 0
    cx0, cy0, cx1, cy1 = 470, 900, 1030, 1110
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([cx0 + 6, cy0 + 14, cx1 + 6, cy1 + 14], 34, fill=(0, 0, 0, 70))
    im.paste(sh.filter(ImageFilter.GaussianBlur(16)), (0, 0), sh.filter(ImageFilter.GaussianBlur(16)))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([cx0, cy0, cx1, cy1], 34, fill=(255, 255, 255))
    if was > price:
        wt = f"מחיר מקורי: {cur(was)}"
        T(d, (cx1 - 30, cy0 + 52), wt, heb(700, 38), (150, 150, 150), anchor="rm")
        f = heb(700, 38)
        wv = cur(was)
        wl = d.textlength(wv, font=f)
        lx = cx1 - 30 - d.textlength(wt, font=f)
        d.line([lx, cy0 + 54, lx + wl, cy0 + 54], fill=(150, 150, 150), width=4)
    pill = [cx0 + 25, cy0 + 100, cx1 - (170 if off else 25), cy1 - 22]
    d.rounded_rectangle(pill, 44, fill=BLUE)
    T(d, ((pill[0] + pill[2]) // 2, (pill[1] + pill[3]) // 2), f"אצלנו: {cur(price)}", heb(900, 50), (255, 255, 255))
    if off:
        b = [cx1 - 150, cy0 + 92, cx1 - 22, cy1 - 18]
        d.rounded_rectangle(b, 24, fill=YEL)
        T(d, ((b[0] + b[2]) // 2, b[1] + 38), f"{off}%", heb(900, 44), NAVY)
        T(d, ((b[0] + b[2]) // 2, b[1] + 80), "הנחה!", heb(800, 30), NAVY)
    name = name or short_name(post)
    if name:
        T(d, (W // 2, 1150), name, heb(800, 40), NAVY)
    # bottom bar
    d.rectangle([0, 1205, W, 1295], fill=NAVY)
    parts = bottom_parts(post)
    f = heb(800, 38)
    total = sum(d.textlength(t, font=f) for t, _ in parts if t)
    xr = W // 2 + total / 2
    for t, c in parts:  # right to left
        if not t:
            continue
        T(d, (xr, 1250), t, f, c, anchor="rm")
        xr -= d.textlength(t, font=f)
    T(d, (W // 2, 1322), "לינק בביו / \u200e@ilamazondeals\u200e", heb(700, 32), (40, 40, 40))
    return im


if __name__ == "__main__":
    posts = {p["asin"]: p for p in json.loads((Path(__file__).resolve().parent.parent / "data/posts.json").read_text())}
    asin, name = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
    OUT.mkdir(exist_ok=True)
    out = OUT / f"card_{asin}.png"
    card(posts[asin], name, sys.argv[3] if len(sys.argv) > 3 else None).save(out)
    print(out)
