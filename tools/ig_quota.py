"""Daily cap on Instagram feed posts and reels across all IG tools (Matt, Dec 25: max 2-3 a day)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

F = Path(__file__).resolve().parent.parent / "data" / "ig_daily.json"


def _today():
    return (datetime.now(timezone.utc) + timedelta(hours=2)).date().isoformat()  # Israel day


def _load():
    try:
        return json.loads(F.read_text())
    except Exception:
        return {}


def allowed(cfg):
    cap = int(cfg.get("ig_max_per_day", 3) or 0)
    used = _load().get(_today(), 0)
    if used >= cap:
        print(f"Instagram: daily cap reached ({used}/{cap}), not posting")
        return False
    return True


def used():
    d = _load()
    t = _today()
    d = {k: v for k, v in d.items() if k >= (datetime.fromisoformat(t) - timedelta(days=14)).date().isoformat()}
    d[t] = d.get(t, 0) + 1
    F.write_text(json.dumps(d))
