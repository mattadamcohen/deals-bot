"""Find the product video URL on an AliExpress item page (the affiliate API often has none).
Usage: python tools/ali_video.py <product id> [...]"""
import re, sys, requests
UAS = ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
       "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"]
PAT = re.compile(r'https?:(?:\\/|/){2}[^"\'\s<>]+?\.mp4[^"\'\s<>]*|https?:(?:\\/|/){2}video\.aliexpress-media\.com[^"\'\s<>]+')
for pid in sys.argv[1:]:
    found = []
    for host in ("www.aliexpress.com", "he.aliexpress.com", "m.aliexpress.com"):
        for ua in UAS:
            try:
                r = requests.get(f"https://{host}/item/{pid}.html", headers={"User-Agent": ua, "Accept-Language": "en-US,en;q=0.9"}, timeout=25)
            except Exception as e:
                print(f"  {host}: ERR {e}")
                continue
            hits = [h.replace("\\/", "/").replace("\\u002F", "/") for h in PAT.findall(r.text)]
            vid = re.findall(r'"videoId"\s*:\s*"?(\d+)', r.text)
            print(f"  {host} {r.status_code} {len(r.text)}b mp4={len(hits)} videoId={vid[:2]}")
            found += hits
        if found:
            break
    for u in dict.fromkeys(found):
        print(f"VIDEO {pid} {u}")
    if not found:
        print(f"NOVIDEO {pid}")
