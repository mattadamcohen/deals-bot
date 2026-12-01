"""3-post DEAL CITY grid row: one product per post, one continuous sunset scene across the profile grid.
  python tools/grid_dealcity.py -> out/gridcity_1.jpg (left) .. gridcity_3.jpg (right), out/gridcity_preview.png
Posts are 4:5 (1080x1350); the profile grid shows the centre 1012px of each, so tiles overlap by 34px each side.
"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter
sys.path.insert(0, str(Path(__file__).parent))
import promo2 as p2
from ad import F, text_c, size
import dealcity as D

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "out"
VIS, PAD, PH = 1012, 34, 1350
W = 3 * VIS + 2 * PAD

SEAM1, SEAM2 = PAD + VIS, PAD + 2 * VIS  # where the grid splits the picture
ITEMS = [  # (image, Hebrew name, usd, centre x, tilt): each panel straddles a seam, so one post alone shows half
    ("data/images/B0H87K51V4.jpg", "שממית מטפסת על קירות", 23.93, SEAM1, 4),
    ("data/images/ali-1005010088982420.jpg", "מכונת מנופים לבובות", 46.77, SEAM2, -4),
]


def background():
    im = p2.gradient(W, PH, D.SUNSET).convert("RGB")
    d = ImageDraw.Draw(im)
    sx, sy, r = W / 2, PH * .62, 470
    sun = Image.new("L", im.size, 0)
    sd = ImageDraw.Draw(sun)
    sd.ellipse([sx - r, sy - r, sx + r, sy + r], fill=255)
    for i in range(8):
        yy = sy + r * (.05 + i * .12)
        sd.rectangle([0, yy, W, yy + 6 + i * 4], fill=0)
    im.paste(p2.gradient(W, PH, [(255, 245, 160), (255, 130, 90), (255, 60, 150)]).convert("RGB"), (0, 0), sun)
    horizon = int(PH * .80)
    D.skyline(d, horizon, W, (60, 10, 70), seed=5)
    d.rectangle([0, horizon, W, PH], fill=(28, 4, 40))
    for i in range(1, 8):
        yy = horizon + i * 13
        half = r * (1 - i * .11)
        d.line([(sx - half, yy), (sx + half, yy)], fill=(255, 120, 140), width=4)
    for x, h, lean in ((70, 1180, 1), (260, 820, .6), (W - 80, 1220, -1), (W - 280, 840, -.6)):
        D.palm(d, x, PH, h, lean, (18, 0, 28))
    p2.confetti(im, 90, 7, [D.PINK, D.ORANGE, D.TEAL, D.WHITE], area=(0, 0, W, int(PH * .35)))
    return im


def tilted_panel(im, item):
    path, he, usd, cx, tilt = item
    bw, bh = 760, 560
    D.AD = (REPO / path).parent
    shot = D.photo_contain(Path(path).stem, (0, 0, bw, bh))
    card = Image.new("RGBA", (bw + 40, bh + 40), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rectangle([0, 0, bw + 39, bh + 39], fill=D.BLACK + (255,))
    card.paste(shot, (20, 20))
    tmp = Image.new("RGB", card.size)
    tmp.paste(card.convert("RGB"))
    D.name_tag(tmp, 34, bh + 6, he, bw - 40)
    card.paste(tmp.crop((0, 0) + card.size), (0, 0), card)
    card = card.rotate(tilt, expand=True, resample=Image.BICUBIC)
    y = 500
    sh = Image.new("RGBA", card.size, (0, 0, 0, 0))
    sh.paste((0, 0, 0, 140), (0, 0), card)
    im.paste(sh.filter(ImageFilter.GaussianBlur(18)), (int(cx - card.width / 2) + 22, y + 26), sh.filter(ImageFilter.GaussianBlur(18)))
    im.paste(card, (int(cx - card.width / 2), y), card)
    D.price_sticker(im, cx + bw / 2 + 40, y - 30, D.ils(usd), angle=-8 if tilt > 0 else 8)


def headline(im):
    d = ImageDraw.Draw(im)
    text_c(d, W / 2, 40, "WELCOME TO", D.BEBAS(130), D.WHITE, stroke=7, sfill=D.BLACK)
    D.gradient_text(im, W / 2, 300, "DEAL CITY", D.ANTON(330), [(255, 250, 190), (255, 160, 60), (255, 50, 140)], ow=14, shadow=(16, 16))


def footer(im):
    d = ImageDraw.Draw(im)
    y = PH - 150
    d.rectangle([0, y, W, y + 8], fill=D.PINK)
    d.rectangle([0, y + 8, W, PH], fill=(20, 5, 35))
    line = "JOIN THE CREW  ·  t.me/ilamazondeals  ·  israelideals.com"
    text_c(d, W / 2 + 60, y + 34, line, D.ANTON(84), D.ORANGE)


def main():
    OUT.mkdir(exist_ok=True)
    im = background()
    headline(im)
    for item in ITEMS:
        tilted_panel(im, item)
    footer(im)
    p2.logo(im, PAD + 105, PH - 75, 120, D.ORANGE)
    im.save(OUT / "gridcity_full.png")
    pv = Image.new("RGB", (3 * VIS + 12, PH), (255, 255, 255))
    for i in range(3):
        tile = im.crop((i * VIS, 0, i * VIS + 1080, PH))
        tile.save(OUT / f"gridcity_{i + 1}.jpg", quality=95)
        pv.paste(tile.crop((PAD, 0, PAD + VIS, PH)), (i * (VIS + 6), 0))
    pv.resize((1029, 451)).save(OUT / "gridcity_preview.png")
    print("ok")


if __name__ == "__main__":
    main()
