"""Three pinned 'front' posts for the Instagram profile in the IL card style (Matt, Dec 4).
One 3240x1350 banner cut into three 1080x1350 posts. Hebrew reads right to left, so tile 3 (right) opens.
  python tools/il_front.py  ->  out/front_1.png (left) .. out/front_3.png (right)
"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from promo_styles import T, heb, anton, OUT, REPO
from il_card import BLUE, NAVY, GOLD, YEL, BG, plane, image_path

W, H = 3240, 1350
WHITE = (255, 255, 255)


def shadow_card(im, box, r=34, fill=WHITE, blur=16, alpha=60):
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([box[0] + 6, box[1] + 14, box[2] + 6, box[3] + 14], r, fill=(0, 0, 0, alpha))
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    im.paste(sh, (0, 0), sh)
    ImageDraw.Draw(im).rounded_rectangle(box, r, fill=fill)


def photo_tile(im, path, box):
    shadow_card(im, box, 30)
    x0, y0, x1, y1 = box
    ph = ImageOps.contain(Image.open(path).convert("RGB"), (x1 - x0 - 30, y1 - y0 - 30))
    im.paste(ph, (x0 + (x1 - x0 - ph.width) // 2, y0 + (y1 - y0 - ph.height) // 2))


def build():
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    # long frame lines running behind all three tiles
    for (x0, y0, x1, y1, c) in [(120, 365, 3120, 1120, BLUE), (60, 420, 3180, 1060, GOLD), (180, 375, 3060, 1170, GOLD)]:
        d.rectangle([x0, y0, x1, y1], outline=c, width=3)
    # top bar
    d.rectangle([0, 0, W, 130], fill=BLUE)
    for i in range(3):
        cx = i * 1080 + 540
        T(d, (cx + 20, 66), "אמזון • אליאקספרס • KSP", heb(900, 52), WHITE)
        plane(d, i * 1080 + 1010, 62, 30, WHITE)

    # ---- right tile (3): welcome
    ox = 2160
    logo = Image.open(REPO / "assets/ilamazondeals-logo.png").convert("RGB").resize((380, 380))
    m = Image.new("L", logo.size, 0)
    ImageDraw.Draw(m).ellipse([0, 0, 379, 379], fill=255)
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse([ox + 350, 235, ox + 730, 615], fill=(0, 0, 0, 70))
    shadow = shadow.filter(ImageFilter.GaussianBlur(18))
    im.paste(shadow, (0, 0), shadow)
    im.paste(logo, (ox + 350, 220), m)
    d = ImageDraw.Draw(im)
    T(d, (ox + 540, 690), "ברוכים הבאים ל", heb(800, 60), NAVY)
    T(d, (ox + 540, 820), "IL DEALS", anton(170), BLUE)
    shadow_card(im, (ox + 150, 940, ox + 930, 1110), 40, fill=BLUE)
    d = ImageDraw.Draw(im)
    T(d, (ox + 540, 1000), "ערוץ הדילים של ישראל", heb(900, 62), WHITE)
    T(d, (ox + 540, 1068), "מוצרים שווים במחירים של דיל", heb(700, 40), (205, 220, 255))

    # ---- middle tile (2): what you get
    ox = 1080
    T(d, (ox + 540, 225), "הדילים הכי שווים", heb(900, 84), NAVY)
    T(d, (ox + 540, 315), "מאמזון, אליאקספרס ו-KSP", heb(800, 44), BLUE)
    ad = REPO / "data/ad"
    picks = [ad / "shoes.jpg", REPO / "data/images/B0F1ZGHVY9.jpg",  # New Balance 574, Nautica men's jacket
             ad / "lego.jpg", ad / "cam2.jpg", ad / "p47.jpg"]  # LEGO, Xiaomi cam, P47
    boxes = [(ox + 150, 390, ox + 525, 730), (ox + 555, 390, ox + 930, 730),
             (ox + 150, 820, ox + 400, 1110), (ox + 415, 820, ox + 665, 1110), (ox + 680, 820, ox + 930, 1110)]
    for path, b in zip(picks, boxes):
        if path.exists():
            photo_tile(im, path, b)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([ox + 365, 735, ox + 715, 805], 36, fill=YEL)
    T(d, (ox + 540, 770), "חדשים כל יום", heb(900, 44), NAVY)

    # ---- left tile (1): how it works
    ox = 0
    T(d, (ox + 540, 225), "איך זה עובד?", heb(900, 84), NAVY)
    steps = [("1", "מצטרפים לערוץ בטלגרם", "הלינק בביו"),
             ("2", "מקבלים דילים חדשים כל יום", "אמזון, אליאקספרס ו-KSP"),
             ("3", "מחפשים משהו מסוים?", "כתבו לבוט שלנו ונמצא לכם")]
    for i, (n, a, b) in enumerate(steps):
        y = 340 + i * 260
        shadow_card(im, (ox + 130, y, ox + 950, y + 210), 34)
        d = ImageDraw.Draw(im)
        d.ellipse([ox + 800, y + 45, ox + 920, y + 165], fill=BLUE)
        T(d, (ox + 860, y + 103), n, heb(900, 70), WHITE)
        T(d, (ox + 770, y + 80), a, heb(900, 46), NAVY, anchor="rm")
        T(d, (ox + 770, y + 145), b, heb(700, 38), (110, 110, 120), anchor="rm")

    # bottom bar
    d.rectangle([0, 1205, W, 1295], fill=NAVY)
    T(d, (540, 1250), "‎t.me/ilamazondeals‎", heb(800, 42), GOLD)
    T(d, (1620, 1250), "משלוח לישראל  •  מחירים בשקלים", heb(800, 42), WHITE)
    T(d, (2700, 1250), "הדילים בטלגרם, הלינק בביו", heb(800, 42), GOLD)
    for i in range(3):
        T(d, (i * 1080 + 540, 1322), "‎@ilamazondeals‎  •  israelideals.com", heb(700, 32), (40, 40, 40))
    return im


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    im = build()
    im.save(OUT / "front_all.png")
    for i in range(3):
        im.crop((i * 1080, 0, i * 1080 + 1080, H)).save(OUT / f"front_{i + 1}.png")
    print("ok")
