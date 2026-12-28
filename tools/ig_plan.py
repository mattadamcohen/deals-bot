"""TopILDeals Instagram plan (Matt's brief, Dec 27): "למה לשלם כפול? 3 דילים ביום".

Feed: 08:30 Reel (one hero product, split screen), 13:00 carousel (3 deals + Telegram slide), optional 20:30.
Weekly rhythm: Sun fashion, Mon home/kitchen, Tue tech, Wed kids, Thu AliExpress under ₪50, Fri best of week,
Sat no feed. Hero alternates Amazon / AliExpress by day.
Nothing goes to the feed without Matt's tap: drafts go to his bot chat with Approve / Skip buttons
(bot.py's inbox records the tap in data/ig_plan.json). Stories post on their own (Matt, Dec 27), up to
config ig_plan.stories_per_day, from the day's Telegram deals, with the site address instead of a link sticker.
Amazon: the live Amazon price at draft time, re-checked before posting (Matt, Dec 27).

  python tools/ig_plan.py tick              # every bot run: make due drafts, publish approved posts, stories
  python tools/ig_plan.py draft 2026-12-28  # make (and send) the drafts for one day now
  python tools/ig_plan.py plan 2026-12-28   # print what would be picked, render nothing
"""
import csv, io, json, os, re, sys, time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ig_style as S

REPO = Path(__file__).resolve().parent.parent
CONFIG = json.loads((REPO / "config.json").read_text())
P = CONFIG.get("ig_plan", {})
STATE = REPO / "data" / "ig_plan.json"
LOG = REPO / "data" / "ig_log.csv"
TODAY_FILE = REPO / "data" / "ig_today.json"
OUT = REPO / "data" / "ig_drafts"
CACHE = REPO / ".cache" / "promo_img"
TZ = ZoneInfo("Asia/Jerusalem")
RATE = json.loads((REPO / "data/fx.json").read_text()).get("rate", 3.3)
API = "https://graph.facebook.com/v23.0"
RAW = "https://raw.githubusercontent.com/mattadamcohen/deals-bot/main/data/ig_drafts/{}"
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
OWNER = str(CONFIG.get("owner_chat_id", ""))
DISCLOSURE = P.get("disclosure", "קישור שותף, אם תקנו דרכו אקבל עמלה קטנה, בלי תוספת מחיר עבורכם 🙏")
TAGS = "#דילים #אמזון #אליאקספרס #קניותאונליין #ישראל #מבצעים"
CAT_TAG = {"fashion": "#אופנה", "tech": "#טכנולוגיה", "home": "#לבית", "kitchen": "#למטבח", "kids": "#לילדים",
           "beauty": "#טיפוח", "sport": "#ספורט", "car": "#לרכב"}
# weekday() Mon=0 .. Sun=6
DAY = {6: ("fashion", ["fashion"]), 0: ("home", ["home", "kitchen"]), 1: ("tech", ["tech"]), 2: ("kids", ["kids"]),
       3: ("under50", None), 4: ("best", None), 5: (None, None)}
CAROUSEL_TITLE = {"fashion": ("3 מותגים", "אופנה מאמזון"), "home": ("3 מציאות", "לבית מתחת ל־₪100"),
                  "tech": ("3 גאדג׳טים", "מתחת ל־₪100"), "kids": ("3 מציאות", "לילדים מתחת ל־₪100"),
                  "under50": ("3 מציאות", "מתחת ל־₪50"), "best": ("3 הדילים", "הכי חמים השבוע")}


def now():
    return datetime.now(TZ)


def load():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {"drafts": {}, "feed": [], "stories": {}}


def save(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1))


def usd(v):
    try:
        return float(re.sub(r"[^\d.]", "", v or "") or 0)
    except ValueError:
        return 0.0


def pool(days=21):
    s = json.loads((REPO / "data" / "site_deals.json").read_text())
    s = s if isinstance(s, list) else list(s.values())
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    parked = set()
    try:
        for c in json.loads((REPO / "data/creator_connections_parked.json").read_text())["campaigns"]:
            parked |= {i["asin"] for i in c.get("items", [])} | {c.get("asin")}
    except Exception:
        pass
    out = []
    for p in s:
        if not p.get("img") or p.get("posted_at", "") < since or p["id"] in parked:
            continue
        out.append(p)
    return out


def short_name(p):
    cur = (CONFIG.get("ig_names") or {}).get(p["id"])
    if cur:
        return cur.get("name"), cur.get("sub", "")
    if p["store"] == "amazon":
        t = re.split(r"[,\-|(]", p.get("title_en") or "")[0]
        return " ".join(t.split()[:4]), ""
    t = re.sub(r"\s+", " ", p.get("title_he") or p.get("title_en") or "")
    return " ".join(t.split()[:4]), ""


def item(p, date_txt=""):
    name, sub = short_name(p)
    pct = int(re.sub(r"[^\d]", "", p.get("discount") or "") or 0)
    il = (CONFIG.get("il_prices") or {}).get(p["id"]) or {}
    it = dict(id=p["id"], store=p["store"], theme=p.get("theme") or "other", name=name, sub=sub,
              usd=usd(p.get("price")), was=usd(p.get("was")), pct=pct if p["store"] != "amazon" else 0,
              free_ship=p["store"] == "amazon", link=p.get("link"), img=p.get("img"), il_price=il.get("il"), il_src=il.get("src"))
    if p["store"] == "amazon" and il.get("il") and it["usd"]:
        it["il_pct"] = max(0, round(100 * (1 - it["usd"] * RATE / il["il"])))
        if it["il_pct"] < 10:
            it["il_pct"] = 0
    return it


_AMZ = {}


def refresh_amazon(it):
    """Current Amazon price shipped to Israel (Matt, Dec 27: show the Amazon price). Keeps the post without a
    price when Amazon can't be read."""
    try:
        sys.path.insert(0, str(REPO))
        import bot
        if "s" not in _AMZ:
            _AMZ["s"] = bot.amazon_israel(bot.load_state())
        amz = _AMZ["s"]
        info = amz._product(it["id"]) if amz else None
    except Exception as e:
        print("amazon price check failed", it["id"], e)
        info = None
    if info and info.get("price"):
        it["usd"] = usd(info["price"])
        it["was"] = usd(info.get("was") or "")
        it["amz_live"] = bool(it["usd"])
        it["pct"] = round(100 * (1 - it["usd"] / it["was"])) if it["was"] > it["usd"] > 0 else 0
        if it.get("il_price") and it["usd"]:
            it["il_pct"] = max(0, round(100 * (1 - it["usd"] * RATE / it["il_price"])))
        print("amazon price", it["id"], it["usd"], it["was"])
    else:
        it["amz_live"] = False
        print("amazon price unknown", it["id"])
    return True


def refresh(it):
    """Live AliExpress price for an item (never post a stale deal). Returns False if the product is gone."""
    if it["store"] == "amazon":
        return refresh_amazon(it)
    if it["store"] != "aliexpress":
        return True
    try:
        import aliexpress
        pid = it["id"].split("-", 1)[1]
        time.sleep(1.5)
        res = aliexpress.call("aliexpress.affiliate.productdetail.get", product_ids=pid, target_currency="USD",
                              target_language="EN", country="IL", tracking_id=aliexpress.TRACKING_ID)
        prods = aliexpress._products(res)
    except Exception as e:
        print("price check failed", it["id"], e)
        return not os.getenv("ALIEXPRESS_APP_KEY")  # offline previews keep the stored price
    if not prods:
        print("product gone", it["id"])
        return False
    q = prods[0]
    try:
        time.sleep(1.2)
        short = aliexpress.link(f"https://www.aliexpress.com/item/{pid}.html")
        if short and short.startswith("http"):
            it["link"] = short
    except Exception as e:
        print("short link failed", it["id"], e)
    now_ = usd(str(q.get("target_sale_price") or q.get("sale_price") or ""))
    was = usd(str(q.get("target_original_price") or q.get("original_price") or ""))
    if now_:
        it["usd"], it["was"] = now_, was if was > now_ else 0
        it["pct"] = round(100 * (1 - now_ / was)) if was > now_ else 0
    print("price", it["id"], it["usd"], it["was"], it["pct"])
    return True


def fetch_img(it):
    CACHE.mkdir(parents=True, exist_ok=True)
    local = REPO / "data/images" / f"{it['id']}.jpg"
    if local.exists():
        return str(local)
    f = CACHE / f"{it['id']}.jpg"
    if not f.exists():
        try:
            r = requests.get(it["img"], headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            Image.open(io.BytesIO(r.content)).convert("RGB").save(f, quality=92)
        except Exception as e:
            print("image failed", it["id"], e)
            return None
    return str(f)


def score(p):
    off = int(re.sub(r"[^\d]", "", p.get("discount") or "") or 0)
    pop = (p.get("pop") or 0) ** 0.33
    brand = 15 if re.search(CONFIG.get("ig_brand_re", r"(?i)nike|adidas|columbia|new balance|puma|skechers|under armour|levi|tommy|calvin|"
                                                    r"xiaomi|baseus|ugreen|anker|soundcore|jbl|lenovo|logitech|lego|ugg|crocs|stanley|owala|ray-ban|oakley"),
                            p.get("title_en") or "") else 0
    return off + min(40, pop) + brand


def recent_feed(st, days=7, day=None):
    cut = (now() - timedelta(days=days)).isoformat()
    tag = day.strftime("%m%d") if day else None
    return {i for f in st.get("feed", []) if f.get("at", "") >= cut for i in f.get("items", [])} | \
           {i for d in st["drafts"].values() if d.get("status") != "skipped" and d.get("slot", "") >= cut
            and not (tag and d["id"].endswith(tag)) for i in d.get("items", [])}  # a re-draft may reuse its own day's items


def pick_day(day, st):
    kind, themes = DAY[day.weekday()]
    if not kind:
        return None, None
    used = recent_feed(st, day=day)
    ps = [p for p in pool() if p["id"] not in used and not re.search(r"(?i)-style|style ", p.get("title_en") or "")]
    if themes:
        ps_t = [p for p in ps if p.get("theme") in themes]
    elif kind == "best":
        cut = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        ps_t = [p for p in ps if p.get("posted_at", "") >= cut]
    else:
        ps_t = ps
    ps_t.sort(key=score, reverse=True)
    # hero: alternate Amazon / AliExpress by date; branded first
    hero_store = "amazon" if day.toordinal() % 2 == 0 or kind == "fashion" else "aliexpress"  # no AliExpress clothing (Matt, Nov 28)
    forced = (CONFIG.get("ig_heroes") or {}).get(day.isoformat())
    big = lambda p: p["store"] == hero_store and (p["store"] == "amazon" or usd(p.get("price")) >= 15)
    heroes = [p for p in ps if p["id"] == forced] or [p for p in ps_t if big(p)] or [p for p in ps if big(p)]
    heroes.sort(key=lambda p: (p["id"] == forced, p["id"] in (CONFIG.get("il_prices") or {}), score(p) >= 15 and score(p) % 1 == 0, score(p)), reverse=True)
    hero = heroes[0] if heroes else None
    cap = 50 if kind == "under50" else 100
    low = 12 if kind == "under50" else 25  # real finds, not ₪7 trinkets
    forced_car = (CONFIG.get("ig_carousels") or {}).get(day.isoformat())
    if forced_car:
        byid = {p["id"]: p for p in pool(45)}
        return hero, [byid[i] for i in forced_car if i in byid]
    if kind == "fashion":  # branded fashion from Amazon only; no Amazon prices shown
        car = [p for p in ps_t if p["store"] == "amazon" and p is not hero]
    else:
        car = [p for p in ps_t if p["store"] == "aliexpress" and p is not hero and low <= usd(p.get("price")) * RATE < cap]
    kinds, picks = set(), []
    for p in car:  # never two of the same kind
        k = re.sub(r"[^a-z]", "", (p.get("title_en") or "").lower().split(" ")[-1])[:6]
        if (p.get("theme"), k) in kinds:
            continue
        kinds.add((p.get("theme"), k))
        picks.append(p)
        if len(picks) == 3:
            break
    return hero, picks


def ddmm(d):
    return d.strftime("%d/%m")


def reel_caption(it, d):
    lines = [DISCLOSURE, f"🔥 הדיל של הבוקר: {it['name']}"]
    if it["store"] == "amazon" and it.get("amz_live"):
        p = f"₪{S.ils(it['usd'], RATE)}"
        lines.append((f"בארץ ₪{it['il_price']}, באמזון {p}" if it.get("il_price") else f"באמזון {p}") +
                     f" (המחיר נבדק {ddmm(d)}, עשוי להשתנות)")
    elif it["store"] == "amazon":
        lines.append("למחיר העדכני באמזון 👆")
    elif it.get("il_price"):
        lines.append(f"בארץ ₪{it['il_price']}, אצלנו ₪{S.ils(it['usd'], RATE)} (נבדק {ddmm(d)})")
    else:
        lines.append(f"אצלנו ₪{S.ils(it['usd'], RATE)} (המחיר נבדק בתאריך {ddmm(d)}, עשוי להשתנות)")
    lines += ["משלוח חינם מעל $49 באמזון על פריטים נבחרים 🇮🇱" if it["store"] == "amazon" else "משלוח לישראל 🇮🇱", "קישור בביו ובסטורי 👆", "כל הדילים בטלגרם @topildeals", "",
              f"{TAGS} {CAT_TAG.get(it['theme'], '')}".strip()]
    return "\n".join(lines)


def carousel_caption(items, title, d, theme):
    lines = [DISCLOSURE, f"{title[0]} {title[1]} 👇"]
    for i, it in enumerate(items, 1):
        if it["store"] == "amazon" and not it.get("amz_live"):
            lines.append(f"{i}) {it['name']}: למחיר העדכני באמזון")
        else:
            was = f" במקום ₪{S.ils(it['was'], RATE)}" if it.get("was") and it["was"] > it["usd"] else ""
            lines.append(f"{i}) {it['name']} ₪{S.ils(it['usd'], RATE)}{was}")
    lines += ["החליקו לפרטים, קישורים בביו ובסטורי", f"המחירים נבדקו {ddmm(d)} ועשויים להשתנות.", "",
              f"{TAGS} {CAT_TAG.get(theme, '')}".strip()]
    return "\n".join(lines)


def git(*a):
    import subprocess
    return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True)


def host(files):
    git("config", "user.name", "deals-bot")
    git("config", "user.email", "deals-bot@users.noreply.github.com")
    git("add", "data/ig_drafts", "data/ig_plan.json")
    git("commit", "-m", "Instagram drafts")
    for _ in range(3):
        if git("push").returncode == 0:
            break
        git("pull", "--rebase", "-X", "theirs")
    urls = [RAW.format(Path(f).name) for f in files]
    for u in urls:
        for _ in range(12):
            try:
                if requests.head(u, timeout=15).status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(5)
    return urls


def tg(method, files=None, **data):
    if not TOKEN:
        print("no TELEGRAM_BOT_TOKEN:", method)
        return {}
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}", data=data, files=files, timeout=120)
    print("tg", method, r.status_code, r.text[:150])
    return r.json() if r.ok else {}


def buttons(did):
    return json.dumps({"inline_keyboard": [[{"text": "✅ לאשר", "callback_data": f"igp:ok:{did}"},
                                            {"text": "⏭️ לדלג", "callback_data": f"igp:no:{did}"}]]})


def send_draft(d):
    when = datetime.fromisoformat(d["slot"]).strftime("%a %d/%m %H:%M")
    head = f"📝 טיוטה לאינסטגרם ({'Reel' if d['kind'] == 'reel' else 'קרוסלה'}) ל-{when}\n"
    if d.get("il"):
        head += f"מחיר בארץ: {d['il']}\n"
    head += "\n"
    if d["kind"] == "reel":
        with open(REPO / d["files"][0], "rb") as v:
            tg("sendVideo", files={"video": v}, chat_id=OWNER, caption=(head + d["caption"])[:1024], supports_streaming="true")
        with open(REPO / d["files"][1], "rb") as c:
            tg("sendPhoto", files={"photo": c}, chat_id=OWNER, caption="תמונת השער", reply_markup=buttons(d["id"]))
    else:
        media, files = [], {}
        for i, f in enumerate(d["files"]):
            files[f"f{i}"] = open(REPO / f, "rb")
            media.append({"type": "photo", "media": f"attach://f{i}"})
        tg("sendMediaGroup", files=files, chat_id=OWNER, media=json.dumps(media))
        tg("sendMessage", chat_id=OWNER, text=(head + d["caption"])[:4000], reply_markup=buttons(d["id"]))


def slot(day, kind, h, m):
    o = ((CONFIG.get("ig_slots") or {}).get(day.isoformat()) or {}).get(kind)
    if o:
        h, m = map(int, o.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ).isoformat()


def make_drafts(day, st, send=True):
    hero, car = pick_day(day, st)
    kind, _ = DAY[day.weekday()]
    if not kind:
        print(day, "Saturday: no feed post")
        return []
    OUT.mkdir(parents=True, exist_ok=True)
    made = []
    tag = day.strftime("%m%d")
    only = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--only=")]
    prev = dict(st["drafts"])
    if hero and (not only or "reel" in only):
        it = item(hero)
        it["img_path"] = fetch_img(it) if refresh(it) else None
        if it["img_path"]:
            v = OUT / f"reel-{tag}-{it['id']}.mp4"
            c = OUT / f"reel-{tag}-{it['id']}.jpg"
            S.reel_video(it, RATE, v, music=sorted(S.MUSIC.glob("*.m4a"))[day.toordinal() % 6])
            S.reel_cover(it, RATE).save(c, quality=90)
            did = f"reel-{tag}"
            st["drafts"][did] = dict(id=did, kind="reel", slot=slot(day, "reel", 8, 30),
                                     items=[it["id"]], files=[str(v.relative_to(REPO)), str(c.relative_to(REPO))],
                                     caption=reel_caption(it, day), status="pending", link=it["link"], theme=it["theme"],
                                     names=[it["name"]], il=it.get("il_src"), prices={it["id"]: it["usd"] if it.get("amz_live") or it["store"] != "amazon" else 0})
            made.append(did)
    if len(car) == 3 and (not only or "carousel" in only):
        its = [item(p) for p in car]
        for it in its:
            it["img_path"] = fetch_img(it) if refresh(it) else None
        if all(i["img_path"] for i in its):
            title = CAROUSEL_TITLE[kind]
            files = [OUT / f"car-{tag}-{i}.jpg" for i in range(5)]
            S.carousel_cover(its, RATE, title=title, cat=kind).save(files[0], quality=90)
            for n, it in enumerate(its, 1):
                S.carousel_slide(it, RATE, n, ddmm(day)).save(files[n], quality=90)
            S.telegram_slide(P.get("subs_label", 700)).save(files[4], quality=90)
            did = f"car-{tag}"
            st["drafts"][did] = dict(id=did, kind="carousel", slot=slot(day, "carousel", 13, 0),
                                     items=[i["id"] for i in its], files=[str(f.relative_to(REPO)) for f in files],
                                     caption=carousel_caption(its, title, day, its[0]["theme"]), status="pending",
                                     links=[i["link"] for i in its], names=[i["name"] for i in its], theme=kind,
                                     prices={i["id"]: i["usd"] if i.get("amz_live") or i["store"] != "amazon" else 0 for i in its})
            made.append(did)
    if "--keep-status" in sys.argv:  # re-render keeps Matt's earlier approval
        for did in made:
            if prev.get(did, {}).get("status") in ("approved", "skipped"):
                st["drafts"][did]["status"] = prev[did]["status"]
    save(st)
    if send:
        for did in made:
            send_draft(st["drafts"][did])
            st["drafts"][did]["sent"] = now().isoformat()
        save(st)
    return made


# ------------------------------------------------------------------ publishing

def ig_token():
    return os.getenv("IG_ACCESS_TOKEN", "").strip()


def wait_ready(cid, n=40, pause=6):
    for _ in range(n):
        s = requests.get(f"{API}/{cid}", params={"fields": "status_code", "access_token": ig_token()}, timeout=30).json()
        if s.get("status_code") in ("FINISHED", None):
            return True
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            print("IG processing failed", s)
            return False
        time.sleep(pause)
    return False


def publish_container(cid):
    r = requests.post(f"{API}/{CONFIG['ig_user_id']}/media_publish", data={"creation_id": cid, "access_token": ig_token()}, timeout=60)
    print("IG publish", r.status_code, r.text[:200])
    return r.json().get("id") if r.ok else None


def publish_reel(d):
    ig = CONFIG["ig_user_id"]
    r = requests.post(f"{API}/{ig}/media", data={"media_type": "REELS", "upload_type": "resumable", "caption": d["caption"],
                                               "share_to_feed": "true", "thumb_offset": "3000", "access_token": ig_token()}, timeout=60)
    print("IG reel container", r.status_code, r.text[:200])
    if not r.ok:
        return None
    cid = r.json()["id"]
    f = REPO / d["files"][0]
    with open(f, "rb") as fh:
        up = requests.post(f"https://rupload.facebook.com/ig-api-upload/v23.0/{cid}",
                           headers={"Authorization": f"OAuth {ig_token()}", "offset": "0", "file_size": str(f.stat().st_size)},
                           data=fh, timeout=300)
    print("IG upload", up.status_code, up.text[:200])
    if not up.ok or not wait_ready(cid, 50, 8):
        return None
    return publish_container(cid)


def publish_carousel(d):
    ig = CONFIG["ig_user_id"]
    urls = [RAW.format(Path(f).name) for f in d["files"]]
    kids = []
    for u in urls:
        c = requests.post(f"{API}/{ig}/media", data={"image_url": u, "is_carousel_item": "true", "access_token": ig_token()}, timeout=60)
        print("IG item", c.status_code, c.text[:120])
        if not c.ok:
            return None
        kids.append(c.json()["id"])
    for k in kids:
        wait_ready(k, 20, 4)
    r = requests.post(f"{API}/{ig}/media", data={"media_type": "CAROUSEL", "children": ",".join(kids), "caption": d["caption"],
                                               "access_token": ig_token()}, timeout=60)
    print("IG carousel container", r.status_code, r.text[:200])
    if not r.ok or not wait_ready(r.json()["id"], 20, 4):
        return None
    return publish_container(r.json()["id"])


def publish_story(url):
    r = requests.post(f"{API}/{CONFIG['ig_user_id']}/media", data={"image_url": url, "media_type": "STORIES",
                                                                    "access_token": ig_token()}, timeout=60)
    print("IG story container", r.status_code, r.text[:200])
    if not r.ok or not wait_ready(r.json()["id"], 20, 4):
        return None
    return publish_container(r.json()["id"])


def log_row(kind, d, ids, names, links, media):
    new = not LOG.exists()
    with LOG.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["date", "time", "type", "product_ids", "products", "links", "caption_first_line", "ig_media_id"])
        t = now()
        w.writerow([t.date().isoformat(), t.strftime("%H:%M"), kind, " ".join(ids), " | ".join(names), " ".join(links or []),
                    (d.get("caption") or "").split("\n")[1] if d.get("caption") else "", media or ""])


def update_today(st):
    """Items featured on Instagram today and yesterday, for the israelideals.com/today link-in-bio page."""
    cut = (now() - timedelta(hours=36)).isoformat()
    ids = []
    for f in sorted(st.get("feed", []), key=lambda f: f["at"], reverse=True):
        if f["at"] >= cut:
            ids += [i for i in f["items"] if i not in ids]
    day = now().date().isoformat()
    TODAY_FILE.write_text(json.dumps({"updated": now().isoformat(), "ids": ids, "links": st.get("links", {}),
                                      "stories": st.get("story_nums", {}).get(day, [])}, ensure_ascii=False))


def publish_due(st):
    t = now()
    for d in sorted(st["drafts"].values(), key=lambda d: d["slot"]):
        if d.get("status") != "approved" or d.get("posted"):
            continue
        slot = datetime.fromisoformat(d["slot"])
        if t < slot or t > slot + timedelta(hours=6):
            continue
        gone = []
        for i in d["items"]:
            chk = {"id": i, "store": "aliexpress" if i.startswith("ali-") else "amazon", "usd": 0, "was": 0}
            if not refresh(chk):
                gone.append(i)
            elif (d.get("prices") or {}).get(i) and chk["usd"] > d["prices"][i] * 1.05:
                gone.append(f"{i} (המחיר עלה ל-${chk['usd']:g})")
        if gone:
            d["status"] = "skipped"
            save(st)
            tg("sendMessage", chat_id=OWNER, text=f"⚠️ לא פרסמתי את {d['id']}: מוצר לא זמין או שהמחיר עלה ({', '.join(gone)}).")
            continue
        mid = publish_reel(d) if d["kind"] == "reel" else publish_carousel(d)
        if mid:
            d["posted"], d["status"], d["media"] = t.isoformat(), "posted", mid
            st.setdefault("feed", []).append({"at": t.isoformat(), "items": d["items"], "kind": d["kind"], "media": mid})
            log_row(d["kind"], d, d["items"], d.get("names", []), d.get("links") or [d.get("link")], mid)
            update_today(st)
            save(st)
            tg("sendMessage", chat_id=OWNER, text=f"✅ פורסם באינסטגרם: {d['kind']} ({', '.join(d.get('names', []))})")
        else:
            d["fail"] = d.get("fail", 0) + 1
            if d["fail"] == 1:
                tg("sendMessage", chat_id=OWNER, text=f"⚠️ פרסום {d['id']} באינסטגרם נכשל, אנסה שוב בהרצה הבאה.")
            save(st)
        return  # one feed post per run


def stories_due(st):
    t = now()
    if not (8 <= t.hour < 22):
        return
    day = t.date().isoformat()
    done = st.setdefault("stories", {}).setdefault(day, [])
    cap = int(P.get("stories_per_day", 8))
    if len(done) >= cap:
        return
    # spread over 09:00-21:00
    every = 12 * 60 / cap
    if done and (t - datetime.fromisoformat(st.get("last_story", "2000-01-01T00:00:00+02:00"))).total_seconds() < every * 60:
        return
    posts = json.loads((REPO / "data/posts.json").read_text())
    site = {p["id"]: p for p in pool(3)}
    cands = []
    recent = {i for k, v in st.get("stories", {}).items() if k >= (t - timedelta(days=3)).date().isoformat() for i in v}
    for p in posts:
        pid = p.get("asin")
        if pid in done or pid in recent or pid not in site or re.search(r"(?i)-style|style ", site[pid].get("title_en") or "") or (p.get("posted_at", "") < (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()):
            continue
        cands.append(site[pid])
    cands.sort(key=score, reverse=True)
    for p in cands[:3]:
        it = item(p)
        if not refresh(it):  # live price; skip items that are gone
            done.append(it["id"])
            continue
        it["img_path"] = fetch_img(it)
        if not it["img_path"]:
            continue
        OUT.mkdir(parents=True, exist_ok=True)
        numbered = st.setdefault("story_nums", {}).setdefault(day, [])
        st.setdefault("links", {})[it["id"]] = it["link"]
        num = len(numbered) + 1
        f = OUT / f"story-{t.strftime('%m%d')}-{it['id']}.jpg"
        S.story(it, RATE, ddmm(t), num=num).save(f, quality=90)
        manual = st.setdefault("manual_stories", {}).setdefault(day, [])
        hour_ok = t.hour >= int(P.get("manual_story_from", 11))
        if len(manual) < int(P.get("manual_stories_per_day", 2)) and hour_ok and score(p) >= P.get("manual_story_min_score", 60):
            # best deals: Matt posts these himself so he can add the link sticker (the API can't)
            numbered.append(it["id"])
            manual.append(it["id"])
            done.append(it["id"])
            st["last_story"] = t.isoformat()
            update_today(st)
            save(st)
            with open(f, "rb") as fh:
                tg("sendPhoto", files={"photo": fh}, chat_id=OWNER,
                   caption=(f"📲 סטורי #{num} לפרסום ידני עם סטיקר קישור\n\n1. שמרו את התמונה ופרסמו כסטורי באינסטגרם\n"
                            f"2. הוסיפו סטיקר קישור עם הלינק הזה:\n{it['link']}")[:1024])
            log_row("story-manual", {}, [it["id"]], [it["name"]], [it["link"]], "")
            return
        url = host([f])[0]
        mid = publish_story(url)
        done.append(it["id"])
        st["last_story"] = t.isoformat()
        if mid:
            numbered.append(it["id"])
            log_row("story", {}, [it["id"]], [it["name"]], [it["link"]], mid)
            update_today(st)
        save(st)
        return


def cleanup(st):
    keep = {f for d in st["drafts"].values() if d.get("slot", "") >= (now() - timedelta(days=3)).isoformat() for f in d["files"]}
    for f in OUT.glob("*"):
        rel = str(f.relative_to(REPO))
        if rel not in keep and f.stat().st_mtime < time.time() - 3 * 86400:
            f.unlink()
    st["drafts"] = {k: v for k, v in st["drafts"].items() if v.get("slot", "") >= (now() - timedelta(days=14)).isoformat()}
    for key in ("stories", "story_nums", "manual_stories"):
        st[key] = {k: v for k, v in st.get(key, {}).items() if k >= (now() - timedelta(days=7)).date().isoformat()}


def tick():
    if not P.get("on"):
        print("ig_plan off")
        return
    st = load()
    t = now()
    # tomorrow's drafts go to Matt at draft_hour (default 19:00)
    tomorrow = t.date() + timedelta(days=1)
    tag = tomorrow.strftime("%m%d")
    if t.hour >= int(P.get("draft_hour", 19)) and not any(k.endswith(tag) for k in st["drafts"]) and DAY[tomorrow.weekday()][0]:
        make_drafts(tomorrow, st)
        host([REPO / f for d in st["drafts"].values() if d["id"].endswith(tag) for f in d["files"]])
    publish_due(st)
    stories_due(st)
    cleanup(st)
    save(st)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tick"
    if cmd == "tick":
        tick()
    elif cmd in ("draft", "plan"):
        st = load()
        days = [date.fromisoformat(x) for x in sys.argv[2:] if not x.startswith("--")] or [now().date() + timedelta(days=1)]
        for day in days:
            if cmd == "plan":
                hero, car = pick_day(day, st)
                print(day, DAY[day.weekday()][0], "HERO", hero and (hero["id"], hero["store"], hero.get("price"), hero.get("title_en", "")[:60]))
                for p in car or []:
                    print("   CAR", p["id"], p.get("price"), p.get("was"), p.get("discount"), p.get("theme"), p.get("title_en", "")[:60])
                # reserve these so the next day doesn't pick the same
                for i in ([hero["id"]] if hero else []) + [p["id"] for p in car or []]:
                    st.setdefault("feed", []).append({"at": now().isoformat(), "items": [i], "kind": "plan"})
            else:
                made = make_drafts(day, st, send=False)
                host([REPO / f for did in made for f in st["drafts"][did]["files"]])
                for did in made:
                    send_draft(st["drafts"][did])
                save(st)
