"""KSP (Israel) affiliate helper. Product data comes from KSP's public item API; links use Matt's affiliate code."""
import re, sys, requests

AFF = "22544"  # Matt's KSP affiliate code (public, appears in every link)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131 Safari/537.36", "Accept": "application/json"}


def item_id(url):
    m = re.search(r"/(?:item|uin)/(\d+)", url) or re.search(r"\b(\d{4,7})\b", url)
    return m.group(1) if m else None


def link(uin):
    return f"https://ksp.co.il/appkey/{AFF}/item/{uin}"


def item(uin):
    r = requests.get(f"https://ksp.co.il/m_action/api/item/{uin}", headers=UA, timeout=30)
    r.raise_for_status()
    res = r.json().get("result") or {}
    d = res.get("data") or {}
    imgs = [i.get("src") if isinstance(i, dict) else i for i in (res.get("images") or [])]
    imgs = [("https://ksp.co.il" + u if u and u.startswith("/") else u) for u in imgs if u]
    price = float(d.get("price") or 0)
    was = float(d.get("min_price") or 0) if d.get("min_price") else 0
    return {"uin": str(uin), "name": d.get("name") or "", "price": price, "was": was if was > price else 0,
            "brand": d.get("brandName") or "", "images": imgs, "link": link(uin),
            "in_stock": bool((res.get("stock") or {})) , "raw_keys": list(d.keys())}


if __name__ == "__main__":
    for u in sys.argv[1:] or ["310647"]:
        try:
            it = item(item_id(u) or u)
            print("KSP", it["uin"], it["price"], it["was"], it["brand"], len(it["images"]), it["name"][:70], it["link"])
            print("KEYS", it["raw_keys"][:60])
        except Exception as e:
            print("KSP ERR", u, e)
