"""Summarize AliExpress affiliate orders (no personal data printed)."""
import sys, time, datetime as dt
sys.path.insert(0, "tools")
import aliexpress as a

start = dt.datetime(2026, 11, 10)
end = dt.datetime.utcnow() + dt.timedelta(hours=8)
rows = {}
for st in ("Payment Completed", "Buyer Confirmed Receipt", "Completed Settlement", "Invalid"):
    t = start
    while t < end:
        t2 = min(t + dt.timedelta(days=7), end)
        page = 1
        while True:
            try:
                r = a.call("aliexpress.affiliate.order.list", start_time=t.strftime("%Y-%m-%d %H:%M:%S"),
                           end_time=t2.strftime("%Y-%m-%d %H:%M:%S"), status=st, page_no=page, page_size=50,
                           fields="order_id,parent_order_number,paid_time,paid_amount,estimated_paid_commission,commission_rate,product_title,order_status")
            except Exception as e:
                print("ERR", st, t.date(), str(e)[:100]); break
            res = (r or {}).get("result") or r or {}
            orders = ((res.get("orders") or {}).get("order")) or []
            for o in orders:
                rows[o.get("order_id")] = o
            if len(orders) < 50: break
            page += 1
            time.sleep(1.2)
        t = t2
        time.sleep(1.2)
def f(x):
    try: return float(str(x).replace("$", "").replace("USD", ""))
    except: return 0.0
by = {}
for o in rows.values():
    s = o.get("order_status", "?"); b = by.setdefault(s, [0, 0.0, 0.0]); b[0] += 1; b[1] += f(o.get("paid_amount")); b[2] += f(o.get("estimated_paid_commission"))
print("ITEMS", len(rows), "PARENT_ORDERS", len({o.get("parent_order_number") for o in rows.values()}))
for s, b in by.items(): print(f"STATUS {s}: {b[0]} items, sales ${b[1]:.2f}, commission ${b[2]:.2f}")
print("TOTAL sales $%.2f commission $%.2f" % (sum(b[1] for b in by.values()), sum(b[2] for b in by.values())))
for o in sorted(rows.values(), key=lambda o: o.get("paid_time", "")):
    print("ROW", o.get("paid_time", "")[:10], o.get("order_status"), o.get("paid_amount"), o.get("estimated_paid_commission"), (o.get("product_title") or "")[:50])
if rows:
    print("KEYS", sorted(next(iter(rows.values())).keys()))
for o in sorted(rows.values(), key=lambda o: o.get("paid_time", "")):
    print("PID", o.get("paid_time", "")[:10], o.get("product_id"), o.get("order_status"), o.get("paid_amount"), o.get("estimated_paid_commission"), (o.get("product_title") or "")[:60])
