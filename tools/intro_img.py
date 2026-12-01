"""Channel intro image ('what this channel is'): python tools/intro_img.py -> out/intro_banner.png"""
import random, sys
from pathlib import Path
from PIL import Image, ImageDraw
sys.path.insert(0, str(Path(__file__).resolve().parent))
from promo_styles import T, heb, anton, brush, pill, shadow_paste, card, OUT
from ig_promo import PALETTES

W, H = 1080, 1350
IMG = Path(__file__).resolve().parent.parent / "data" / "images"
ITEMS = [("B093QMCXMM", "אופנה ממותגת"), ("ali-1005010152716801", "גאדג'טים וטק"),
         ("ali-1005013457537419", "למטבח ולבית"), ("ali-1005013443338171", "נשלח מישראל")]

pal = PALETTES[0]
DK, HOT, GOLD = pal["dark"], pal["hot"], pal["gold"]
im = Image.new("RGBA", (W, H))
g = ImageDraw.Draw(im)
for y in range(H):
    k = y / H
    g.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * k) for a, b in zip(pal["bg1"], pal["bg2"])) + (255,))
rnd = random.Random(5)
for _ in range(26):
    c = Image.new("RGBA", (36, 20), (0, 0, 0, 0))
    ImageDraw.Draw(c).rectangle([0, 0, 35, 19], fill=rnd.choice([HOT, GOLD, (255, 255, 255)]) + (255,))
    im.alpha_composite(c.rotate(rnd.randint(0, 180), expand=True), (rnd.randint(0, W - 40), rnd.randint(0, H - 40)))
# title
bh = 230
b = brush(960, bh, GOLD, 2)
lay = Image.new("RGBA", b.size, (0, 0, 0, 0))
ImageDraw.Draw(lay).text((480, bh * .5), "IL DEALS", font=anton(170), fill=DK, anchor="mm")
lay = lay.transform(lay.size, Image.AFFINE, (1, 0.2, -24, 0, 1, 0), resample=Image.BICUBIC)
b.alpha_composite(lay)
shadow_paste(im, b.rotate(-2, expand=True, resample=Image.BICUBIC), (50, 20), alpha=140)
r = brush(1000, 130, HOT, 3, jag=16)
T(ImageDraw.Draw(r), (500, 65), "הדילים הכי שווים מאמזון ואליאקספרס", heb(900, 54), (255, 255, 255))
shadow_paste(im, r.rotate(1.2, expand=True, resample=Image.BICUBIC), (30, 255), alpha=140)
# 2x2 product grid with category labels
cw, ch = 440, 310
for i, (pid, lab) in enumerate(ITEMS):
    x, y = 70 + (i % 2) * 500, 425 + (i // 2) * 375
    c = card(IMG / f"{pid}.jpg", cw, ch, fit="contain")
    shadow_paste(im, c.rotate((-2, 2, 2, -2)[i], expand=True, resample=Image.BICUBIC), (x, y), alpha=130)
    pill(im, x + cw / 2 + 8, y + ch + 8, lab, heb(800, 44), (255, 255, 255) if i != 3 else DK,
         DK if i != 3 else GOLD, padx=34, outline=(255, 255, 255))
bar = brush(1010, 150, GOLD, 11, jag=14)
bd = ImageDraw.Draw(bar)
T(bd, (505, 52), "מבצעים כל יום · משלוח לישראל", heb(900, 50), DK)
T(bd, (505, 110), "@ilamazondeals  ·  israelideals.com", heb(800, 38), HOT)
shadow_paste(im, bar, (35, 1180), alpha=140)
OUT.mkdir(exist_ok=True)
im.convert("RGB").save(OUT / "intro_banner.png")
print(OUT / "intro_banner.png")
