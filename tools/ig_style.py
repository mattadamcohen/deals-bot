"""TopILDeals Instagram look (Matt's brief, Dec 27): navy #0B1B2E, orange/yellow price tags, confetti, bold Hebrew.
Renders: reel cover + reel video (1080x1920), carousel cover / product slide / Telegram slide (1080x1350),
story (1080x1920). Every asset: category banner, big price, @topildeals, israelideals.com.
Amazon items never show an Amazon price: "למחיר העדכני באמזון" (optionally "זול ב-X% מבארץ").
"""
import math, random, subprocess, tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

REPO = Path(__file__).resolve().parent.parent
FD = REPO / "assets/fonts"
MUSIC = REPO / "assets/music"

NAVY = (11, 27, 46)
NAVY2 = (6, 14, 30)
BLUE = (24, 70, 190)
ORANGE = (255, 122, 0)
ORANGE2 = (255, 88, 0)
YELLOW = (255, 196, 30)
WHITE = (255, 255, 255)
RED = (230, 40, 40)
GREEN = (24, 160, 80)
GREEN_BG = (222, 247, 230)
GREY = (120, 124, 132)
INK = (16, 24, 44)
CONF = [ORANGE, YELLOW, (255, 255, 255), (60, 140, 255), (255, 70, 90)]

CAT_HE = {"fashion": "אופנה", "tech": "טכנולוגיה", "home": "בית", "kitchen": "בית ומטבח", "kids": "ילדים",
          "beauty": "טיפוח", "sport": "ספורט", "car": "רכב", "other": "דילים"}


def font(w, s):
    from PIL import ImageFont
    return ImageFont.truetype(str(FD / f"Heebo-{w}.ttf"), s)


def rtl(s):
    return "rtl" if any("\u0590" <= c <= "\u05ff" for c in s) else None


def tw(d, s, f):
    b = d.textbbox((0, 0), s, font=f, direction=rtl(s))
    return b[2] - b[0], b[3] - b[1]


def text(d, xy, s, f, fill, anchor="mm", **kw):
    d.text(xy, s, font=f, fill=fill, anchor=anchor, direction=rtl(s), **kw)


def fit(d, s, w, max_w, min_s=30, weight=800):
    while w > min_s and tw(d, s, font(weight, w))[0] > max_w:
        w -= 4
    return font(weight, w)


def gradient(w, h, top, bottom):
    g = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        g.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return g.resize((w, h), Image.BICUBIC)


def navy_bg(w, h, glow=(40, 90, 220), seed=1):
    im = gradient(w, h, (16, 36, 78), NAVY2).convert("RGBA")
    lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.ellipse([w * 0.1, h * 0.25, w * 0.9, h * 0.75], fill=glow + (90,))
    im.alpha_composite(lay.filter(ImageFilter.GaussianBlur(160)))
    # orange swooshes
    lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    for i, y in enumerate((h * 0.82, h * 0.86)):
        d.arc([-w * 0.4, y - 260 + i * 30, w * 1.4, y + 260 + i * 30], 195, 345, fill=ORANGE + (200 - i * 80,), width=10 - i * 4)
    im.alpha_composite(lay.filter(ImageFilter.GaussianBlur(2)))
    return im


def confetti(im, n=70, seed=3, region=None, t=None, fall=0.0):
    """Static or falling confetti (t = seconds for animation)."""
    rnd = random.Random(seed)
    w, h = im.size
    x0, y0, x1, y1 = region or (0, 0, w, h)
    lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    for _ in range(n):
        x, y = rnd.uniform(x0, x1), rnd.uniform(y0, y1)
        if t is not None:
            y = (y + fall * t * rnd.uniform(0.6, 1.4)) % h
            x += 14 * math.sin(t * 2 + x)
        c = rnd.choice(CONF)
        s = rnd.uniform(8, 20)
        ang = rnd.uniform(0, math.pi) + (t or 0) * rnd.uniform(-3, 3)
        kind = rnd.random()
        if kind < 0.55:
            pts = [(x + s * math.cos(ang + a), y + s * 0.45 * math.sin(ang + a)) for a in (0, math.pi / 2, math.pi, 3 * math.pi / 2)]
            d.polygon([(x + s * math.cos(ang), y + s * math.sin(ang)), (x + s * 0.4 * math.cos(ang + 1.6), y + s * 0.4 * math.sin(ang + 1.6)),
                       (x - s * math.cos(ang), y - s * math.sin(ang)), (x - s * 0.4 * math.cos(ang + 1.6), y - s * 0.4 * math.sin(ang + 1.6))], fill=c + (235,))
        elif kind < 0.8:
            d.ellipse([x - s / 3, y - s / 3, x + s / 3, y + s / 3], fill=c + (230,))
        else:  # little star
            r = s * 0.7
            pts = []
            for k in range(8):
                rr = r if k % 2 == 0 else r * 0.35
                a = k * math.pi / 4 + ang
                pts.append((x + rr * math.cos(a), y + rr * math.sin(a)))
            d.polygon(pts, fill=YELLOW + (240,))
    im.alpha_composite(lay)


def shadow(im, layer, xy, blur=24, off=(0, 16), alpha=160):
    a = layer.split()[3].point(lambda v: v * alpha // 255)
    sh = Image.new("RGBA", (layer.width + 160, layer.height + 160), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", layer.size, (0, 0, 0, 255)), (80, 80), a)
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)), (xy[0] - 80 + off[0], xy[1] - 80 + off[1]))
    im.alpha_composite(layer, xy)


def pill(w, h, fill, outline=None, ow=4, grad=None):
    p = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius=h // 2, fill=255)
    body = gradient(w, h, *grad).convert("RGBA") if grad else Image.new("RGBA", (w, h), fill + (255,))
    p.paste(body, (0, 0), m)
    if outline:
        ImageDraw.Draw(p).rounded_rectangle([ow // 2, ow // 2, w - 1 - ow // 2, h - 1 - ow // 2], radius=h // 2, outline=outline + (255,), width=ow)
    return p


def text_pill(s, f, fg, fill=None, grad=None, outline=None, padx=44, h=None, icon=None):
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    w, _ = tw(d, s, f)
    h = h or int(f.size * 1.6)
    iw = h - 16 if icon else 0
    p = pill(w + 2 * padx + iw, h, fill or (0, 0, 0), outline=outline, grad=grad)
    dd = ImageDraw.Draw(p)
    text(dd, (padx + (w / 2) + (0 if not icon else 0), h / 2 + 2), s, f, fg)
    if icon:
        icon(p, (w + 2 * padx + iw - padx // 2 - iw // 2 - 4, h // 2), iw // 2)
    return p


# ------------------------------------------------------------------ icons (drawn, no emoji font needed)

def ic_sun(im, c, r):
    d = ImageDraw.Draw(im)
    x, y = c
    d.ellipse([x - r, y - r, x + r, y + r], fill=WHITE)
    for k in range(10):
        a = k * math.pi / 5
        d.line([(x + r * 0.62 * math.cos(a), y + r * 0.62 * math.sin(a)), (x + r * 0.85 * math.cos(a), y + r * 0.85 * math.sin(a))], fill=YELLOW, width=max(3, r // 9))
    d.ellipse([x - r * 0.42, y - r * 0.42, x + r * 0.42, y + r * 0.42], fill=YELLOW, outline=ORANGE, width=max(2, r // 14))


def ic_check(im, c, r):
    d = ImageDraw.Draw(im)
    x, y = c
    d.ellipse([x - r, y - r, x + r, y + r], fill=WHITE)
    d.line([(x - r * 0.45, y), (x - r * 0.1, y + r * 0.38), (x + r * 0.5, y - r * 0.4)], fill=ORANGE2, width=max(4, r // 4), joint="curve")


def ic_sad(im, c, r):
    d = ImageDraw.Draw(im)
    x, y = c
    d.ellipse([x - r, y - r, x + r, y + r], fill=(70, 72, 78))
    d.ellipse([x - r * .45, y - r * .35, x - r * .2, y - r * .1], fill=(30, 30, 34))
    d.ellipse([x + r * .2, y - r * .35, x + r * .45, y - r * .1], fill=(30, 30, 34))
    d.arc([x - r * .5, y + r * .15, x + r * .5, y + r * .85], 200, 340, fill=(30, 30, 34), width=max(3, r // 8))


def ic_truck(d, x, y, r, col):
    s = r / 40
    d.rounded_rectangle([x - 34 * s, y - 20 * s, x + 6 * s, y + 12 * s], radius=4 * s, outline=col, width=int(5 * s))
    d.polygon([(x + 6 * s, y - 10 * s), (x + 24 * s, y - 10 * s), (x + 34 * s, y + 2 * s), (x + 34 * s, y + 12 * s), (x + 6 * s, y + 12 * s)], outline=col, width=int(5 * s))
    for cx in (x - 22 * s, x + 20 * s):
        d.ellipse([cx - 8 * s, y + 8 * s, cx + 8 * s, y + 24 * s], fill=col)


def ic_shield(d, x, y, r, col):
    s = r / 40
    d.polygon([(x, y - 30 * s), (x + 26 * s, y - 20 * s), (x + 22 * s, y + 10 * s), (x, y + 30 * s), (x - 22 * s, y + 10 * s), (x - 26 * s, y - 20 * s)], outline=col, width=int(5 * s))
    text(d, (x, y), "%", font(900, int(30 * s)), col)


def ic_tag(d, x, y, r, col):
    s = r / 40
    d.polygon([(x - 28 * s, y - 4 * s), (x - 4 * s, y - 28 * s), (x + 26 * s, y - 28 * s), (x + 26 * s, y + 2 * s), (x + 2 * s, y + 26 * s)], fill=col)
    d.ellipse([x + 10 * s, y - 18 * s, x + 18 * s, y - 10 * s], fill=WHITE)


def ic_cart(d, x, y, r, col):
    s = r / 40
    d.line([(x - 30 * s, y - 22 * s), (x - 20 * s, y - 22 * s), (x - 10 * s, y + 10 * s), (x + 22 * s, y + 10 * s), (x + 28 * s, y - 12 * s), (x - 16 * s, y - 12 * s)], fill=col, width=int(5 * s), joint="curve")
    for cx in (x - 6 * s, x + 18 * s):
        d.ellipse([cx - 5 * s, y + 16 * s, cx + 5 * s, y + 26 * s], fill=col)


def ic_insta(d, x, y, r):
    g = gradient(int(2 * r), int(2 * r), (255, 200, 60), (200, 40, 160)).convert("RGBA")
    m = Image.new("L", g.size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, g.width - 1, g.height - 1], radius=int(r * 0.55), fill=255)
    return g, m


def ic_globe(d, x, y, r, col):
    w = max(3, int(r / 9))
    d.ellipse([x - r, y - r, x + r, y + r], outline=col, width=w)
    d.ellipse([x - r * .45, y - r, x + r * .45, y + r], outline=col, width=w)
    d.line([(x - r, y), (x + r, y)], fill=col, width=w)


def ic_plane(d, x, y, r):
    d.ellipse([x - r, y - r, x + r, y + r], fill=(40, 160, 230))
    s = r / 40
    d.polygon([(x - 22 * s, y), (x + 22 * s, y - 18 * s), (x + 12 * s, y + 20 * s), (x + 2 * s, y + 8 * s)], fill=WHITE)
    d.polygon([(x + 2 * s, y + 8 * s), (x + 22 * s, y - 18 * s), (x - 2 * s, y + 18 * s)], fill=(200, 225, 245))


# ------------------------------------------------------------------ shared pieces

def product(path, max_w, max_h, grey=False):
    p = Image.open(path).convert("RGB")
    p = ImageOps.exif_transpose(p)
    # drop a white/plain background into transparency when the corners are near-white
    rgba = p.convert("RGBA")
    corners = [p.getpixel((2, 2)), p.getpixel((p.width - 3, 2)), p.getpixel((2, p.height - 3)), p.getpixel((p.width - 3, p.height - 3))]
    if all(min(c) > 232 for c in corners):
        px = rgba.load()
        g = p.convert("L")
        mask = g.point(lambda v: 0 if v > 244 else 255).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.5))
        rgba.putalpha(mask)
        bb = mask.getbbox()
        if bb:
            rgba = rgba.crop(bb)
    s = min(max_w / rgba.width, max_h / rgba.height)
    rgba = rgba.resize((max(1, int(rgba.width * s)), max(1, int(rgba.height * s))), Image.LANCZOS)
    if grey:
        a = rgba.split()[3]
        rgba = ImageOps.grayscale(rgba.convert("RGB")).convert("RGBA")
        rgba.putalpha(a)
    return rgba


def boxed(path, w, h, pad=24, radius=30, bg=WHITE):
    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(c).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=bg + (255,))
    p = product(path, w - 2 * pad, h - 2 * pad)
    if p.mode == "RGBA" and p.split()[3].getextrema()[0] < 255:
        c.alpha_composite(p, ((w - p.width) // 2, (h - p.height) // 2))
    else:
        c.paste(p, ((w - p.width) // 2, (h - p.height) // 2))
    return c


def footer(im, y, w=None, h=96):
    W = im.width
    w = w or W - 120
    f = font(800, 42)
    lay = pill(w, h, NAVY2, outline=ORANGE, ow=4)
    d = ImageDraw.Draw(lay)
    d.line([(w // 2, 22), (w // 2, h - 22)], fill=WHITE, width=3)
    g, m = ic_insta(d, 0, 0, 30)
    lay.paste(g, (40, h // 2 - 30), m)
    ImageDraw.Draw(lay).rounded_rectangle([40 + 14, h // 2 - 16, 40 + 46, h // 2 + 16], radius=9, outline=WHITE, width=4)
    ImageDraw.Draw(lay).ellipse([40 + 22, h // 2 - 8, 40 + 38, h // 2 + 8], outline=WHITE, width=4)
    text(d, (110, h / 2 + 2), "@topildeals", f, WHITE, anchor="lm")
    ic_globe(d, w // 2 + 60, h // 2, 24, WHITE)
    text(d, (w // 2 + 100, h / 2 + 2), "www.israelideals.com", fit(d, "www.israelideals.com", 42, w // 2 - 130), WHITE, anchor="lm")
    shadow(im, lay, ((W - w) // 2, y), blur=14, off=(0, 8), alpha=120)


def cat_chip(im, xy, cat, anchor="l"):
    s = CAT_HE.get(cat, cat)
    p = text_pill(s, font(800, 36), NAVY, fill=WHITE, padx=30, h=62)
    x, y = xy
    if anchor == "r":
        x -= p.width
    shadow(im, p, (int(x), int(y)), blur=10, off=(0, 6), alpha=110)


def starburst(w, h, n=26, inner=0.84, grad=(YELLOW, ORANGE2), outline=(255, 238, 150)):
    lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    m = Image.new("L", (w, h), 0)
    cx, cy = w / 2, h / 2
    pts = []
    for k in range(2 * n):
        r = 1 if k % 2 == 0 else inner
        a = k * math.pi / n
        pts.append((cx + (w / 2 - 6) * r * math.cos(a), cy + (h / 2 - 6) * r * math.sin(a)))
    ImageDraw.Draw(m).polygon(pts, fill=255)
    lay.paste(gradient(w, h, *grad).convert("RGBA"), (0, 0), m)
    ImageDraw.Draw(lay).polygon(pts, outline=outline + (255,), width=6)
    return lay


def grey_tag(w, h, lines, strike=True):
    lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=18, fill=(236, 236, 238, 255), outline=(200, 200, 204, 255), width=4)
    rnd = random.Random(7)
    for _ in range(140):  # worn paper texture
        x, y = rnd.uniform(0, w), rnd.uniform(0, h)
        d.point((x, y), fill=(190, 190, 196, 255))
    y = h * 0.3
    text(d, (w / 2, y), lines[0], font(800, int(h * 0.2)), (40, 44, 70))
    f = fit(d, lines[1], int(h * 0.42), w - 50, weight=900)
    text(d, (w / 2, h * 0.67), lines[1], f, (60, 62, 70))
    if strike:
        bw, _ = tw(d, lines[1], f)
        d.line([(w / 2 - bw / 2 - 16, h * 0.78), (w / 2 + bw / 2 + 16, h * 0.56)], fill=RED, width=10)
    return lay.rotate(5, expand=True, resample=Image.BICUBIC)


def mall(w, h, seed=2):
    """Grey shopping-mall corridor (drawn): floor in perspective, shopfronts, ceiling lights. Desaturated, slightly dim."""
    im = gradient(w, h, (150, 152, 156), (88, 90, 94)).convert("RGBA")
    d = ImageDraw.Draw(im)
    vx, vy = w * 0.45, h * 0.42
    # floor
    d.polygon([(0, h), (w, h), (vx + 60, vy + 40), (vx - 60, vy + 40)], fill=(170, 172, 176, 255))
    for k in range(-8, 9):
        d.line([(vx + k * 8, vy + 40), (w / 2 + k * 160, h)], fill=(150, 152, 156, 255), width=2)
    for i in range(12):
        t = (i / 12) ** 2
        y = vy + 40 + (h - vy - 40) * t
        d.line([(0, y), (w, y)], fill=(156, 158, 162, 255), width=2)
    # ceiling
    d.polygon([(0, 0), (w, 0), (vx + 60, vy - 60), (vx - 60, vy - 60)], fill=(120, 122, 126, 255))
    for i in range(1, 7):
        t = 1 - (i / 7) ** 1.6
        y = (vy - 60) * (1 - t)
        lw = 40 * t + 6
        d.rectangle([vx - lw, y, vx + lw, y + 6 * t + 2], fill=(230, 230, 232, 255))
    # shopfronts both sides
    rnd = random.Random(seed)
    for side in (-1, 1):
        for i in range(6):
            t0, t1 = (i / 6) ** 1.7, ((i + 1) / 6) ** 1.7
            def P(t, yy):
                x = (0 if side < 0 else w) + ((vx - 60 * side * -1) - (0 if side < 0 else w)) * (1 - t)
                return x
            xa, xb = (0 if side < 0 else w) * 1.0, 0
            x_out = (0 if side < 0 else w)
            xa = x_out + ((vx + 60 * side) - x_out) * (1 - t1)
            xb = x_out + ((vx + 60 * side) - x_out) * (1 - t0)
            ya_top = (vy - 60) * t1 * 0 + (vy - 60) * (1 - t1) * 0.15 + 0
            top_a, bot_a = (vy - 60) * (1 - t1) * 0.2 + 30 * t1, vy + 40 + (h - vy - 40) * t1
            top_b, bot_b = (vy - 60) * (1 - t0) * 0.2 + 30 * t0, vy + 40 + (h - vy - 40) * t0
            top_a, top_b = vy - (vy - 60) * t1 - 40, vy - (vy - 60) * t0 - 40
            bot_a, bot_b = vy + 40 + (h - vy - 40) * t1 * 0.8, vy + 40 + (h - vy - 40) * t0 * 0.8
            shade = rnd.randint(70, 115)
            d.polygon([(xa, top_a), (xb, top_b), (xb, bot_b), (xa, bot_a)], fill=(shade, shade + 2, shade + 4, 255), outline=(60, 62, 66, 255))
            # shutter lines
            for k in range(1, 8):
                ty = k / 8
                d.line([(xa, top_a + (bot_a - top_a) * ty), (xb, top_b + (bot_b - top_b) * ty)], fill=(shade - 18,) * 3 + (255,), width=1)
            # sign
            d.polygon([(xa, top_a), (xb, top_b), (xb, top_b + (bot_b - top_b) * 0.12), (xa, top_a + (bot_a - top_a) * 0.12)], fill=(200, 200, 204, 255))
    im = im.filter(ImageFilter.GaussianBlur(2.2))
    return im


def strike_text(d, xy, s, f, fill, line=ORANGE2, anchor="mm"):
    text(d, xy, s, f, fill, anchor=anchor)
    w, h = tw(d, s, f)
    x, y = xy
    if anchor == "lm":
        x += w / 2
    elif anchor == "rm":
        x -= w / 2
    d.line([(x - w / 2 - 6, y + h * 0.25), (x + w / 2 + 6, y - h * 0.15)], fill=line, width=max(4, f.size // 9))


def ils(usd, rate):
    return round(usd * rate)


# ------------------------------------------------------------------ REEL cover (also the animation's last state)

def reel_layers(it, rate):
    """Background + static parts + the movable pieces, so the video can animate them."""
    W, H = 1080, 1920
    bg = navy_bg(W, H)
    d = ImageDraw.Draw(bg)
    # top banner
    ban = text_pill("הדיל של הבוקר" if it.get("slot") != "evening" else "שווה או לא שווה?", font(900, 82), NAVY, grad=(YELLOW, ORANGE), padx=70, h=134)
    sun = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
    ImageDraw.Draw(sun).ellipse([0, 0, 149, 149], fill=WHITE)
    ic_sun(sun, (75, 75), 52)
    banner = Image.new("RGBA", (ban.width + 120, 160), (0, 0, 0, 0))
    banner.alpha_composite(ban, (0, 13))
    banner.alpha_composite(sun, (ban.width - 60, 5))
    # headline
    head = Image.new("RGBA", (W, 430), (0, 0, 0, 0))
    hd = ImageDraw.Draw(head)
    text(hd, (W / 2 + 6, 112), "למה לשלם", font(900, 200), (0, 0, 0, 160))
    text(hd, (W / 2, 104), "למה לשלם", font(900, 200), WHITE, stroke_width=4, stroke_fill=(30, 60, 140))
    big = Image.new("RGBA", (W, 260), (0, 0, 0, 0))
    m = Image.new("L", (W, 260), 0)
    text(ImageDraw.Draw(m), (W / 2, 130), "כפול!?", font(900, 250), 255)
    big.paste(gradient(W, 260, (255, 226, 70), ORANGE2).convert("RGBA"), (0, 0), m)
    hd2 = ImageDraw.Draw(head)
    text(hd2, (W / 2 + 8, 312), "כפול!?", font(900, 250), (120, 40, 0), stroke_width=10, stroke_fill=(120, 40, 0))
    head.alpha_composite(big, (0, 182))
    hd2.line([(W * 0.22, 420), (W * 0.82, 405)], fill=ORANGE, width=8)

    # split panel
    top, bot = 680, 1430
    ph = bot - top
    left = mall(W // 2 + 80, ph).convert("RGBA")
    right = gradient(W // 2 + 80, ph, (40, 100, 240), (14, 30, 110)).convert("RGBA")
    rd = ImageDraw.Draw(right)
    cx, cy = right.width / 2, ph * 0.5
    for k in range(28):  # light rays
        a = k * math.pi / 14
        rd.polygon([(cx, cy), (cx + 1400 * math.cos(a), cy + 1400 * math.sin(a)), (cx + 1400 * math.cos(a + 0.08), cy + 1400 * math.sin(a + 0.08))],
                   fill=(255, 170, 60, 50) if k % 2 else (120, 180, 255, 40))
    right = right.filter(ImageFilter.GaussianBlur(1))
    confetti(right, 40, seed=11)
    panel = Image.new("RGBA", (W, ph), (0, 0, 0, 0))
    mask_l = Image.new("L", (W, ph), 0)
    ImageDraw.Draw(mask_l).polygon([(0, 0), (W / 2 + 60, 0), (W / 2 - 60, ph), (0, ph)], fill=255)
    lfull = Image.new("RGBA", (W, ph)); lfull.paste(left, (0, 0))
    rfull = Image.new("RGBA", (W, ph)); rfull.paste(right, (W - right.width, 0))
    panel.paste(rfull, (0, 0))
    panel.paste(lfull, (0, 0), mask_l)
    pd = ImageDraw.Draw(panel)
    pd.line([(W / 2 + 60, 0), (W / 2 - 60, ph)], fill=WHITE, width=8)
    glow = Image.new("RGBA", (W, ph), (0, 0, 0, 0))
    ImageDraw.Draw(glow).line([(W / 2 + 60, 0), (W / 2 - 60, ph)], fill=ORANGE + (255,), width=30)
    panel = Image.alpha_composite(panel, glow.filter(ImageFilter.GaussianBlur(18)))
    ImageDraw.Draw(panel).line([(W / 2 + 60, 0), (W / 2 - 60, ph)], fill=WHITE, width=6)
    # labels
    lab_l = text_pill("ככה זה בארץ...", font(800, 44), WHITE, fill=(50, 52, 58), padx=34, h=84,
                      icon=lambda im, c, r: ic_sad(im, c, r))
    lab_r = text_pill("ככה זה אצלנו!", font(900, 48), NAVY, grad=(YELLOW, ORANGE), padx=34, h=90,
                      icon=lambda im, c, r: ic_check(im, c, r))
    # product, both sides
    p_l = product(it["img_path"], 400, 400, grey=True)
    p_r = product(it["img_path"], 440, 430)
    # price tags
    il = it.get("il_price")
    if it["store"] == "amazon" and it.get("amz_live"):
        right_lines = ("באמזון", f"₪{ils(it['usd'], rate)}", "")
    elif it["store"] == "amazon":
        pct = it.get("il_pct")
        right_lines = ("באמזון", f"זול ב-{pct}%" if pct else "למחיר", "מבארץ" if pct else "העדכני")
    else:
        right_lines = ("אצלנו", f"₪{ils(it['usd'], rate)}", "")
    tag_l = grey_tag(320, 200, ("בארץ", f"₪{il}")) if il else None
    burst = starburst(470, 400)
    bd = ImageDraw.Draw(burst)
    three = bool(right_lines[2])
    text(bd, (235, 120 if three else 140), right_lines[0], font(900, 62), NAVY)
    f2 = fit(bd, right_lines[1], 140 if (it["store"] != "amazon" or it.get("amz_live")) else 84, 330, weight=900)
    text(bd, (235, 205 if three else 245), right_lines[1], f2, NAVY)
    if three:
        text(bd, (235, 290), right_lines[2], font(900, 56), NAVY)
    # icons row
    icons = Image.new("RGBA", (W, 230), (0, 0, 0, 0))
    idr = ImageDraw.Draw(icons)
    labels = [(("משלוח חינם", "מעל $49") if it["store"] == "amazon" else ("משלוח", "לישראל")) + (ic_truck,), ("פטור", "ממע״מ עד $75", ic_shield), ("מחירים", "שלא ראיתם", ic_tag)]
    for i, (a, b, fn) in enumerate(labels):
        x = W * (0.82 - i * 0.32)
        idr.ellipse([x - 54, 10, x + 54, 118], fill=WHITE)
        fn(idr, x, 64, 34, NAVY)
        text(idr, (x, 152), a, font(800, 40), WHITE)
        text(idr, (x, 198), b, font(800, 36), WHITE)
        if i < 2:
            for yy in range(30, 200, 14):
                idr.line([(x - 0.16 * W, yy), (x - 0.16 * W, yy + 6)], fill=(140, 150, 180), width=2)
    return dict(W=W, H=H, bg=bg, banner=banner, head=head, panel=panel, top=top, ph=ph, lab_l=lab_l, lab_r=lab_r,
                p_l=p_l, p_r=p_r, tag_l=tag_l, burst=burst, icons=icons)


def ease_back(t):
    t = max(0.0, min(1.0, t))
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


def place(im, layer, cx, cy, s=1.0, rot=0, sh=True):
    if s <= 0.02:
        return
    l = layer if s == 1 else layer.resize((max(1, int(layer.width * s)), max(1, int(layer.height * s))), Image.BICUBIC)
    if rot:
        l = l.rotate(rot, expand=True, resample=Image.BICUBIC)
    xy = (int(cx - l.width / 2), int(cy - l.height / 2))
    if sh:
        shadow(im, l, xy, blur=18, off=(0, 12), alpha=140)
    else:
        im.alpha_composite(l, xy)


def reel_frame(L, t=None):
    """t=None -> final poster. Else seconds into the animation."""
    W, top, ph = L["W"], L["top"], L["ph"]
    k = (lambda a, b: 1.0) if t is None else (lambda a, b: ease_back((t - a) / (b - a)))
    im = L["bg"].copy()
    if t is not None:
        confetti(im, 50, seed=5, t=t, fall=260)
    else:
        confetti(im, 60, seed=5)
    # panel slides in
    s = k(0.0, 0.35)
    im.alpha_composite(L["panel"], (0, top))
    place(im, L["banner"], W / 2 + 40, 110, k(0.05, 0.4))
    hs = k(0.1, 0.5)
    if hs > 0.02:
        h = L["head"].resize((max(1, int(W * hs)), max(1, int(430 * hs))), Image.BICUBIC)
        im.alpha_composite(h, (int(W / 2 - h.width / 2), int(420 - h.height / 2)))
    # labels
    place(im, L["lab_l"], 240, top + 70, k(0.4, 0.7))
    place(im, L["lab_r"], W - 250, top + 70, k(0.6, 0.9))
    # products
    pulse = 1.0 if t is None else 1 + 0.025 * math.sin(max(0, t - 1.6) * 3.2)
    place(im, L["p_l"], 250, top + 330, k(0.2, 0.6))
    place(im, L["p_r"], W - 270, top + 320, k(0.35, 0.75) * pulse)
    # tags: Israel price first, then ours
    if L["tag_l"] is not None:
        place(im, L["tag_l"], 230, top + ph - 120, k(0.7, 1.0))
    place(im, L["burst"], W - 280, top + ph - 150, k(1.05, 1.4) * (1 if t is None or t < 1.6 else 1 + 0.03 * math.sin((t - 1.6) * 4)))
    if t is not None and 1.05 < t < 2.6:  # confetti burst when our price lands
        burst = Image.new("RGBA", im.size, (0, 0, 0, 0))
        rnd = random.Random(9)
        d = ImageDraw.Draw(burst)
        for _ in range(90):
            a = rnd.uniform(0, 2 * math.pi)
            v = rnd.uniform(300, 900)
            dt = t - 1.05
            x = W - 280 + math.cos(a) * v * dt
            y = top + ph - 150 + math.sin(a) * v * dt + 500 * dt * dt
            c = rnd.choice(CONF)
            r = rnd.uniform(6, 13)
            d.rectangle([x - r, y - r / 2, x + r, y + r / 2], fill=c + (int(255 * max(0, 1 - dt / 1.6)),))
        im.alpha_composite(burst)
    ic = k(1.5, 1.9)
    if ic > 0.02:
        im.alpha_composite(L["icons"], (0, 1455))
        footer(im, 1790)
    return im.convert("RGB")


def reel_cover(it, rate):
    return reel_frame(reel_layers(it, rate))


def reel_video(it, rate, out, seconds=8.0, fps=30, music=None):
    L = reel_layers(it, rate)
    tmp = Path(tempfile.mkdtemp())
    n = int(seconds * fps)
    for i in range(n):
        t = i / fps
        reel_frame(L, t if t < 2.2 or i % 1 == 0 else None).save(tmp / f"f{i:04d}.jpg", quality=88)
    music = music or sorted(MUSIC.glob("*.m4a"))[0]
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(tmp / "f%04d.jpg"),
           "-i", str(music), "-t", f"{seconds}", "-map", "0:v", "-map", "1:a",
           "-af", f"afade=t=in:d=0.3,afade=t=out:st={seconds - 0.8}:d=0.8",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
           "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return out


# ------------------------------------------------------------------ CAROUSEL 1080x1350

def logo(w=440):
    h = int(w * 0.3)
    sq = h
    f = font(900, int(h * 0.5))
    dd = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    tw_ = sum(dd.textlength(p, font=f) + 2 for p in ("Top", "IL", "Deals"))
    W_ = int(sq + 18 + tw_ + 10)
    lay = Image.new("RGBA", (W_, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    m = Image.new("L", (sq, sq), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, sq - 1, sq - 1], radius=sq // 4, fill=255)
    lay.paste(gradient(sq, sq, YELLOW, ORANGE2).convert("RGBA"), (0, 0), m)
    ic_cart(d, sq / 2, sq / 2 - 4, sq * 0.42, WHITE)
    x = sq + 18
    for part, col in (("Top", WHITE), ("IL", ORANGE), ("Deals", WHITE)):
        d.text((x, h * 0.4), part, font=f, fill=col, anchor="lm")
        x += d.textlength(part, font=f) + 2
    sub = "הדילים הכי שווים לישראל"
    text(d, (sq + 18 + tw_ / 2, h * 0.86), sub, fit(d, sub, int(h * 0.2), tw_, weight=700), (200, 210, 230))
    return lay


def price_block(d, cx, y, usd, was, rate, big=92):
    now = f"₪{ils(usd, rate)}"
    f = font(900, big)
    text(d, (cx + 40, y), now, f, ORANGE2)
    if was and was > usd:
        w, _ = tw(d, now, f)
        strike_text(d, (cx + 40 - w / 2 - 70, y + big * 0.14), f"₪{ils(was, rate)}", font(700, int(big * 0.42)), GREY)


def product_card(it, w, h, rate, date_txt=None):
    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(c)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=28, fill=WHITE + (255,))
    ph = 250
    c.alpha_composite(boxed(it["img_path"], w - 24, ph, pad=14, radius=22, bg=(244, 245, 248)), (12, 12))
    name = it["name"]
    text(d, (w / 2, ph + 50), name, fit(d, name, 40, w - 30, min_s=20, weight=900), INK)
    if it.get("sub"):
        text(d, (w / 2, ph + 94), it["sub"], fit(d, it["sub"], 27, w - 28, min_s=14, weight=700), (90, 96, 110))
    yp = ph + 176
    if it["store"] == "amazon" and not it.get("amz_live"):
        text(d, (w / 2, yp - 20), "למחיר העדכני", font(900, 38), ORANGE2)
        text(d, (w / 2, yp + 22), "באמזון", font(900, 38), ORANGE2)
    else:
        now, f = f"₪{ils(it['usd'], rate)}", font(900, 84)
        nw, _ = tw(d, now, f)
        has_was = it.get("was") and it["was"] > it["usd"]
        old = f"₪{ils(it['was'], rate)}" if has_was else ""
        of = font(700, 32)
        ow = tw(d, old, of)[0] if old else 0
        total = nw + (16 + ow if old else 0)
        x_now = w / 2 + total / 2 - nw / 2
        text(d, (x_now, yp), now, f, ORANGE2)
        if old:
            strike_text(d, (w / 2 - total / 2 + ow / 2, yp + 14), old, of, GREY)
    g = text_pill("משלוח חינם מעל $49" if it["store"] == "amazon" else "משלוח לישראל", font(800, 30), GREEN, fill=GREEN_BG, padx=30, h=60)
    c.alpha_composite(g, (int(w / 2 - g.width / 2), h - 76))
    c._badge = None
    if it.get("pct"):
        b = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
        bd = ImageDraw.Draw(b)
        bd.ellipse([0, 0, 149, 149], fill=(240, 50, 40), outline=(255, 120, 90), width=5)
        text(bd, (75, 77), f"-{it['pct']}%", font(900, 44), WHITE)
        c._badge = b
    return c


def carousel_cover(items, rate, title=("3 מציאות", "מתחת ל־₪100"), sub="שלושה מוצרים שווים במיוחד, במחיר שלא כדאי לפספס!", cat=None):
    W, H = 1080, 1350
    im = navy_bg(W, H, glow=(30, 70, 200))
    confetti(im, 34, seed=21, region=(0, 0, W, 560))
    d = ImageDraw.Draw(im)
    im.alpha_composite(logo(360), (36, 40))
    tp = text_pill("דילים נבחרים • משלוח לישראל", font(800, 32), WHITE, fill=NAVY2, outline=WHITE, padx=30, h=68)
    im.alpha_composite(tp, (W - tp.width - 36, 44))
    # headline: number orange, rest white
    t1, t2 = title
    num = t1.split()[0] if t1.split()[0].isdigit() else ""
    rest = t1[len(num):].strip()
    f = font(900, 150)
    rw, _ = tw(d, rest, f)
    nf = font(900, 200)
    nw = d.textlength(num, font=nf) if num else 0
    total = rw + nw + 30
    x_r = W / 2 + total / 2
    text(d, (x_r - rw / 2 + 4, 286), rest, f, (0, 0, 0))
    text(d, (x_r - rw / 2, 280), rest, f, WHITE)
    if num:
        lay = Image.new("RGBA", (W, 300), (0, 0, 0, 0))
        m = Image.new("L", (W, 300), 0)
        ImageDraw.Draw(m).text((x_r - rw - 30 - nw, 150), num, font=nf, fill=255, anchor="lm")
        lay.paste(gradient(W, 300, (255, 220, 80), ORANGE2).convert("RGBA"), (0, 0), m)
        ImageDraw.Draw(im).text((x_r - rw - 30 - nw + 6, 286), num, font=nf, fill=(120, 40, 0), anchor="lm")
        im.alpha_composite(lay, (0, 280 - 150))
    # line 2: "מתחת ל־" white + "₪100" orange
    if "₪" in t2:
        a, b = t2.split("₪", 1)
        b = "₪" + b
    else:
        a, b = t2, ""
    sz = 140
    while True:
        f2 = font(900, sz)
        aw, _ = tw(d, a, f2)
        bf = font(900, int(sz * 1.07))
        bw = d.textlength(b, font=bf)
        total = aw + bw + 20
        if total <= W - 70 or sz <= 70:
            break
        sz -= 6
    xr = W / 2 + total / 2
    text(d, (xr - aw / 2 + 4, 446), a, f2, (0, 0, 0))
    text(d, (xr - aw / 2, 440), a, f2, WHITE)
    if b:
        lay = Image.new("RGBA", (W, 240), (0, 0, 0, 0))
        m = Image.new("L", (W, 240), 0)
        ImageDraw.Draw(m).text((xr - aw - 20 - bw, 120), b, font=bf, fill=255, anchor="lm")
        lay.paste(gradient(W, 240, (255, 220, 80), ORANGE2).convert("RGBA"), (0, 0), m)
        im.alpha_composite(lay, (0, 440 - 120))
    d = ImageDraw.Draw(im)
    d.line([(W * 0.14, 548), (W * 0.9, 532)], fill=WHITE, width=6)
    d.line([(W * 0.4, 556), (W * 0.62, 552)], fill=ORANGE, width=6)
    text(d, (W / 2, 604), sub, fit(d, sub, 42, W - 120, weight=800), WHITE)
    # 3 cards
    cw, ch, gap = 320, 540, 24
    x0 = (W - 3 * cw - 2 * gap) // 2
    for i, it in enumerate(items[:3]):
        c = product_card(it, cw, ch, rate)
        x = W - x0 - (i + 1) * cw - i * gap  # RTL: first item on the right
        shadow(im, c, (x, 656), blur=16, off=(0, 10), alpha=130)
        if getattr(c, "_badge", None):
            b = c._badge.resize((112, 112), Image.LANCZOS)
            im.alpha_composite(b, (x - 14, 640))
    # footer
    d = ImageDraw.Draw(im)
    for i, (s, ic) in enumerate((("@topildeals", "ig"), ("israelideals.com", "globe"))):
        pw = int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(s, font=font(800, 32))) + 110
        q = pill(pw, 80, NAVY2, outline=(90, 110, 160), ow=3)
        q.alpha_composite(p.crop((0, 0, p.width, 80)), (60, 0)) if False else None
        qd = ImageDraw.Draw(q)
        if ic == "ig":
            g, m = ic_insta(qd, 0, 0, 24)
            q.paste(g, (22, 16), m)
            ImageDraw.Draw(q).rounded_rectangle([22 + 11, 16 + 13, 22 + 37, 16 + 35], radius=7, outline=WHITE, width=3)
        else:
            ic_globe(qd, 46, 40, 20, WHITE)
        text(qd, (78, 41), s, font(800, 32), WHITE, anchor="lm")
        im.alpha_composite(q, (30 + i * 300, H - 112))
    sw = text_pill("החליקו", font(900, 46), WHITE, grad=(YELLOW, ORANGE2), padx=40, h=86)
    arrow = Image.new("RGBA", (sw.width + 80, 96), (0, 0, 0, 0))
    arrow.alpha_composite(sw, (80, 5))
    ad = ImageDraw.Draw(arrow)
    ad.ellipse([0, 0, 95, 95], fill=ORANGE2 + (255,), outline=WHITE + (255,), width=5)
    text(ad, (48, 44), "«", font(900, 70), WHITE)
    shadow(im, arrow, (W - arrow.width - 30, H - 118), blur=12, off=(0, 8), alpha=120)
    return im.convert("RGB")


def carousel_slide(it, rate, n, date_txt):
    W, H = 1080, 1350
    im = navy_bg(W, H, glow=(30, 70, 200), seed=n)
    confetti(im, 26, seed=30 + n, region=(0, 0, W, 300))
    d = ImageDraw.Draw(im)
    cat_chip(im, (W - 40, 48), it.get("theme", "other"), anchor="r")
    b = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    ImageDraw.Draw(b).ellipse([0, 0, 119, 119], fill=ORANGE2)
    text(ImageDraw.Draw(b), (60, 62), str(n), font(900, 70), WHITE)
    im.alpha_composite(b, (40, 36))
    card = boxed(it["img_path"], 860, 700, pad=30, radius=36, bg=WHITE)
    shadow(im, card, ((W - 860) // 2, 180), blur=20, off=(0, 12), alpha=140)
    if it.get("pct"):
        bb = Image.new("RGBA", (190, 190), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bb)
        bd.ellipse([0, 0, 189, 189], fill=(240, 50, 40), outline=(255, 140, 110), width=6)
        text(bd, (95, 97), f"-{it['pct']}%", font(900, 58), WHITE)
        im.alpha_composite(bb, (60, 140))
    d = ImageDraw.Draw(im)
    text(d, (W / 2, 948), it["name"], fit(d, it["name"], 72, W - 100, weight=900), WHITE)
    if it.get("sub"):
        text(d, (W / 2, 1018), it["sub"], fit(d, it["sub"], 40, W - 120, weight=700), (190, 200, 225))
    if it["store"] == "amazon" and not it.get("amz_live"):
        text(d, (W / 2, 1110), "למחיר העדכני באמזון", font(900, 74), ORANGE)
    else:
        now = f"₪{ils(it['usd'], rate)}"
        f = font(900, 140)
        nw, _ = tw(d, now, f)
        has_was = it.get("was") and it["was"] > it["usd"]
        x_now = W / 2 + (80 if has_was else 0)
        text(d, (x_now, 1108), now, f, ORANGE)
        if has_was:
            strike_text(d, (x_now - nw / 2 - 110, 1128), f"₪{ils(it['was'], rate)}", font(700, 56), (170, 178, 200))
        text(d, (W / 2, 1200), f"המחיר נבדק ב-{date_txt}, עשוי להשתנות", font(700, 32), (160, 170, 200))
    g = text_pill("משלוח חינם מעל $49" if it["store"] == "amazon" else "משלוח לישראל", font(800, 36), GREEN, fill=GREEN_BG, padx=34, h=66)
    im.alpha_composite(g, (W - g.width - 40, H - 110))
    lk = text_pill("הקישור בביו ובסטורי", font(800, 36), NAVY, grad=(YELLOW, ORANGE), padx=34, h=66)
    im.alpha_composite(lk, (40, H - 110))
    return im.convert("RGB")


def telegram_slide(subs=700):
    W, H = 1080, 1350
    im = navy_bg(W, H, glow=(30, 110, 230), seed=9)
    confetti(im, 60, seed=41)
    d = ImageDraw.Draw(im)
    im.alpha_composite(logo(430), (W // 2 - 215, 70))
    ic_plane(d, W / 2, 420, 120)
    text(d, (W / 2, 640), "רוצים את כל הדילים?", font(900, 92), WHITE)
    text(d, (W / 2, 750), "עשרות דילים חדשים כל יום", font(800, 56), (200, 212, 240))
    text(d, (W / 2, 820), "בערוץ הטלגרם שלנו", font(800, 56), (200, 212, 240))
    j = text_pill("הצטרפו: t.me/topildeals", font(900, 64), NAVY, grad=(YELLOW, ORANGE2), padx=60, h=130)
    shadow(im, j, (W // 2 - j.width // 2, 900), blur=14, off=(0, 10), alpha=140)
    text(d, (W / 2, 1110), f"כבר {subs}+ חברים בערוץ", font(800, 46), WHITE)
    footer(im, H - 140, w=W - 140, h=90)
    return im.convert("RGB")


def story(it, rate, date_txt, num=None):
    W, H = 1080, 1920
    im = navy_bg(W, H, seed=4)
    confetti(im, 50, seed=51, region=(0, 0, W, 520))
    d = ImageDraw.Draw(im)
    im.alpha_composite(logo(420), (W // 2 - 210, 90))
    cat_chip(im, (W / 2 - 110, 260), it.get("theme", "other"))
    card = boxed(it["img_path"], 900, 860, pad=30, radius=40)
    shadow(im, card, ((W - 900) // 2, 370), blur=22, off=(0, 14), alpha=150)
    if it.get("pct"):
        bb = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bb)
        bd.ellipse([0, 0, 199, 199], fill=(240, 50, 40), outline=(255, 140, 110), width=6)
        text(bd, (100, 102), f"-{it['pct']}%", font(900, 62), WHITE)
        im.alpha_composite(bb, (50, 320))
    d = ImageDraw.Draw(im)
    text(d, (W / 2, 1320), it["name"], fit(d, it["name"], 80, W - 100, weight=900), WHITE)
    if it["store"] == "amazon" and not it.get("amz_live"):
        text(d, (W / 2, 1450), "למחיר העדכני באמזון", font(900, 84), ORANGE)
    else:
        now = f"₪{ils(it['usd'], rate)}"
        f = font(900, 170)
        nw, _ = tw(d, now, f)
        has_was = it.get("was") and it["was"] > it["usd"]
        x_now = W / 2 + (90 if has_was else 0)
        text(d, (x_now, 1450), now, f, ORANGE)
        if has_was:
            strike_text(d, (x_now - nw / 2 - 120, 1475), f"₪{ils(it['was'], rate)}", font(700, 62), (170, 178, 200))
        text(d, (W / 2, 1560), f"המחיר נבדק ב-{date_txt}, עשוי להשתנות", font(700, 34), (160, 170, 200))
    if num:
        s = text_pill(f"דיל #{num} · הקישור בביו", font(900, 60), NAVY, grad=(YELLOW, ORANGE2), padx=50, h=118)
        shadow(im, s, (W // 2 - s.width // 2, 1630), blur=12, off=(0, 8), alpha=130)
        text(d, (W / 2, 1800), "israelideals.com/today", font(800, 44), WHITE)
        text(d, (W / 2, 1862), "@topildeals", font(800, 40), (200, 212, 240))
        b = Image.new("RGBA", (190, 190), (0, 0, 0, 0))
        bd = ImageDraw.Draw(b)
        bd.ellipse([0, 0, 189, 189], fill=ORANGE2, outline=WHITE, width=6)
        text(bd, (95, 97), f"#{num}", font(900, 84), WHITE)
        shadow(im, b, (W - 250, 300), blur=10, off=(0, 6), alpha=120)
    else:
        s = text_pill("לקישור: israelideals.com", font(900, 58), NAVY, grad=(YELLOW, ORANGE2), padx=50, h=116)
        shadow(im, s, (W // 2 - s.width // 2, 1630), blur=12, off=(0, 8), alpha=130)
        text(d, (W / 2, 1830), "@topildeals", font(800, 48), (200, 212, 240))
    return im.convert("RGB")
