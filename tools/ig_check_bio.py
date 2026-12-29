"""Print the Instagram account's current bio (read only; the API can't edit it)."""
import sys, json
sys.path.insert(0, "tools")
import instagram as ig
print("BIO", json.dumps(ig.get(f"https://graph.facebook.com/{ig.V}/{ig.ig_id()}", fields="username,name,biography,website"), ensure_ascii=False))
