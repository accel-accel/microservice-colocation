#!/usr/bin/env python3
"""Cross-node RPC count per (placement, behaviour) from notes/scg.md, compared with the
count inferred from measured latency.  Standard library only.

Model (notes/scg.md sections 1 and 2): every frontend handler issues its downstream calls
sequentially, so each cross-node call adds exactly one extra RTT. With extra RTT X ms on
every cross-worker path, mean latency grows by X * C, where C = cross-node calls per
request. Inferred counts:
    C_10_5 = (avg(+10) - avg(+5)) / 5     (the one requested)
    C_5_0  = (avg(+5)  - avg(0))  / 5
    C_10_0 = (avg(+10) - avg(0))  / 10
avg = mean over the 3 repetitions of the per-run Locust average (summary-all.csv).

Usage: analysis/crossnode.py [summary-all.csv]     (default results/summary-all.csv)
"""
import csv
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FE, PC, CUR, CART, REDIS, REC, AD, SHIP, CO, PAY, EMAIL = (
    "frontend", "productcatalogservice", "currencyservice", "cartservice", "redis-cart",
    "recommendationservice", "adservice", "shippingservice", "checkoutservice",
    "paymentservice", "emailservice")

# Per-request call counts (caller, callee, count) -- notes/scg.md section 1 / 2.x.
GET_PRODUCT = [(FE, PC, 6), (FE, CUR, 2), (FE, CART, 1), (CART, REDIS, 1),
               (FE, REC, 1), (REC, PC, 1), (FE, AD, 1)]                       # 13
GET_CART_K0 = [(FE, PC, 5), (FE, CUR, 2), (FE, CART, 1), (CART, REDIS, 1),
               (FE, REC, 1), (REC, PC, 1), (FE, SHIP, 1)]                     # 12 (k=0)
POST_CART = [(FE, PC, 1), (FE, CART, 1), (CART, REDIS, 2)]                    # 4
POST_CHECKOUT_K1 = [(FE, CO, 1), (CO, CART, 2), (CART, REDIS, 2),             # GetCart+EmptyCart
                    (CO, PC, 1), (CO, CUR, 2), (CO, SHIP, 2), (CO, PAY, 1), (CO, EMAIL, 1),
                    (FE, REC, 1), (REC, PC, 1), (FE, PC, 5), (FE, CUR, 1)]    # 20 (k=1)

# Behaviour -> (main request name in summary-all, list of edge lists that are summed)
BEHAVIOURS = {
    "BrowseProductUser": [GET_PRODUCT],
    "ViewCartUser": [GET_CART_K0],
    "CheckoutUser": [GET_PRODUCT, POST_CART, POST_CHECKOUT_K1],   # Checkout:total
}
PLACEMENTS = ["default", "default-b", "colocate", "spread"]


def load_placement(name):
    m = {}
    for line in open(os.path.join(ROOT, "placements", f"{name}.yaml")):
        line = line.split("#", 1)[0].strip()
        if ":" in line:
            k, v = (s.strip() for s in line.split(":", 1))
            if k and v:
                m[k] = v
    return m


def cross_count(place, edge_lists):
    total = cross = 0
    detail = defaultdict(int)
    for edges in edge_lists:
        for a, b, n in edges:
            total += n
            if place[a] != place[b]:
                cross += n
                detail[f"{a.replace('service', '')}->{b.replace('service', '')}"] += n
    return cross, total, dict(detail)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "results", "summary-all.csv")
    runs = defaultdict(list)
    for r in csv.DictReader(open(path)):
        runs[(r["placement"], r["class"], int(r["delay_ms"]))].append(float(r["avg_ms"]))
    avg = {k: sum(v) / len(v) for k, v in runs.items()}
    nrep = {k: len(v) for k, v in runs.items()}

    print("placement  behaviour          C_scg/total  C_10_5   C_5_0   C_10_0  diff(10_5-scg)  reps")
    for cls, edge_lists in BEHAVIOURS.items():
        for p in PLACEMENTS:
            place = load_placement(p)
            c, t, _ = cross_count(place, edge_lists)
            a0, a5, a10 = (avg[(p, cls, d)] for d in (0, 5, 10))
            c105, c50, c100 = (a10 - a5) / 5, (a5 - a0) / 5, (a10 - a0) / 10
            reps = "/".join(str(nrep[(p, cls, d)]) for d in (0, 5, 10))
            print(f"{p:10} {cls:18} {c:>4}/{t:<6} {c105:7.2f} {c50:7.2f} {c100:7.2f} "
                  f"{c105 - c:+14.2f}  {reps}")
    print()
    print("cross-node edges per placement and behaviour (scg.md counts):")
    for cls, edge_lists in BEHAVIOURS.items():
        for p in PLACEMENTS:
            c, _, d = cross_count(load_placement(p), edge_lists)
            print(f"  {p:10} {cls:18} {c:>3}: " + ", ".join(f"{k} {v}" for k, v in sorted(d.items())))


if __name__ == "__main__":
    main()
