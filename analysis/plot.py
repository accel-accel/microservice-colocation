#!/usr/bin/env python3
"""Figures and reduction table for the co-location experiment (style of the paper's Fig. 4).

Input : results/summary-all.csv (108 rows = 4 placements x 3 behaviours x 3 delays x 3 reps)
Output: results/figures/
  latency_<Behaviour>.png      grouped bars: x = extra RTT 0/5/10 ms, one bar per placement
                               bar = mean of the 3 per-run Locust averages
                               error bar: lower end = mean of the 3 per-run min,
                                          upper end = mean of the 3 per-run p95_raw
  crossnode_vs_increase.png    x = cross-node RPCs per request (scg.md count, crossnode.py),
                               y = mean latency increase over the 0 ms case, for +5 and +10 ms;
                               least-squares line through the origin per delay (slope ~ RTT)
                               plus an ordinary least-squares line for reference
  reduction_table.csv / .md    colocate vs default and vs default-b:
                               reduction = (base - colocate) / base * 100 %  (mean of avg_ms)
Requires: matplotlib, numpy (installed in a venv; see notes/task3-4-log.md).
Usage   : analysis/.venv/bin/python analysis/plot.py [summary-all.csv]
"""
import csv
import os
import sys
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")          # no display needed
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crossnode               # noqa: E402  (same directory; scg.md edge counts)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results", "figures")
PLACEMENTS = ["default", "default-b", "colocate", "spread"]
DELAYS = [0, 5, 10]
BEHAVIOURS = [("BrowseProductUser", "BrowseProduct"),
              ("ViewCartUser", "ViewCart (k=0)"),
              ("CheckoutUser", "Checkout (k=1, 3 steps total)")]
COLORS = {"default": "#7f7f7f", "default-b": "#bcbd22", "colocate": "#2ca02c", "spread": "#d62728"}


def load(path):
    cells = defaultdict(list)
    for r in csv.DictReader(open(path)):
        cells[(r["placement"], r["class"], int(r["delay_ms"]))].append(r)
    for k, v in cells.items():
        if len(v) != 3:
            sys.exit(f"cell {k} has {len(v)} runs, expected 3")
        if any(int(x["fail"]) for x in v):
            print(f"WARNING: cell {k} has failed requests", file=sys.stderr)
    col = {"avg": "avg_ms", "min": "min_ms", "p95": "p95_raw_ms"}
    return {k: {m: float(np.mean([float(x[c]) for x in v])) for m, c in col.items()}
            for k, v in cells.items()}


def bar_charts(stat):
    width = 0.2
    x = np.arange(len(DELAYS))
    for cls, title in BEHAVIOURS:
        fig, ax = plt.subplots(figsize=(6.4, 4.2))
        for i, p in enumerate(PLACEMENTS):
            avg = np.array([stat[(p, cls, d)]["avg"] for d in DELAYS])
            lo = avg - np.array([stat[(p, cls, d)]["min"] for d in DELAYS])
            hi = np.array([stat[(p, cls, d)]["p95"] for d in DELAYS]) - avg
            bars = ax.bar(x + (i - 1.5) * width, avg, width, label=p, color=COLORS[p],
                          yerr=[lo, hi], capsize=3, error_kw={"elinewidth": 1})
            ax.bar_label(bars, fmt="%.1f", fontsize=6, padding=3)   # value = bar height (mean avg)
        ax.set_xticks(x, [f"+{d} ms" for d in DELAYS])
        ax.set_xlabel("extra inter-node RTT")
        ax.set_ylabel("response time (ms)")
        ax.set_title(f"{title}\nbar = mean of 3 run averages; error bar = mean min .. mean p95 (raw)",
                     fontsize=9)
        ax.legend(fontsize=8)
        ax.grid(axis="y", alpha=0.3)
        fig.tight_layout()
        f = os.path.join(OUT, f"latency_{cls.replace('User', '')}.png")
        fig.savefig(f, dpi=150)
        plt.close(fig)
        print("wrote", f)


def scatter(stat):
    fig, ax = plt.subplots(figsize=(6.4, 4.6))
    markers = {"BrowseProductUser": "o", "ViewCartUser": "s", "CheckoutUser": "^"}
    fits = []
    for d, col in ((5, "#1f77b4"), (10, "#ff7f0e")):
        xs, ys = [], []
        for cls, _ in BEHAVIOURS:
            for p in PLACEMENTS:
                c, _, _ = crossnode.cross_count(crossnode.load_placement(p), crossnode.BEHAVIOURS[cls])
                inc = stat[(p, cls, d)]["avg"] - stat[(p, cls, 0)]["avg"]
                xs.append(c)
                ys.append(inc)
                ax.scatter(c, inc, marker=markers[cls], color=col, edgecolor="k",
                           linewidth=0.5, zorder=3)
        xs, ys = np.array(xs, float), np.array(ys, float)
        k0 = float(xs @ ys / (xs @ xs))                       # least squares through origin
        a, b = np.polyfit(xs, ys, 1)                          # ordinary least squares
        r2 = 1 - np.sum((ys - (a * xs + b)) ** 2) / np.sum((ys - ys.mean()) ** 2)
        xx = np.linspace(0, xs.max() * 1.05, 50)
        ax.plot(xx, k0 * xx, color=col, lw=1.5, label=f"+{d} ms: y = {k0:.3f}x (through origin)")
        ax.plot(xx, a * xx + b, color=col, lw=0.8, ls="--",
                label=f"+{d} ms: y = {a:.3f}x {b:+.2f}, R² = {r2:.4f}")
        fits.append((d, k0, a, b, r2, len(xs)))
    for cls, title in BEHAVIOURS:
        ax.scatter([], [], marker=markers[cls], color="w", edgecolor="k", label=title.split(" (")[0])
    ax.set_xlabel("cross-node RPCs per request (scg.md count)")
    ax.set_ylabel("mean latency increase vs +0 ms (ms)")
    ax.set_title("Cross-node RPC count vs latency increase (12 points per delay)", fontsize=9)
    ax.legend(fontsize=7)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    f = os.path.join(OUT, "crossnode_vs_increase.png")
    fig.savefig(f, dpi=150)
    plt.close(fig)
    print("wrote", f)
    for d, k0, a, b, r2, n in fits:
        print(f"fit +{d}ms (n={n}): through-origin slope={k0:.4f} ms/RPC; "
              f"OLS slope={a:.4f} intercept={b:+.3f} R2={r2:.5f}")


def reduction(stat):
    rows = []
    for cls, _ in BEHAVIOURS:
        for d in DELAYS:
            co = stat[("colocate", cls, d)]["avg"]
            row = {"behaviour": cls, "delay_ms": d, "colocate_avg_ms": round(co, 3)}
            for base in ("default", "default-b"):
                b = stat[(base, cls, d)]["avg"]
                row[f"{base}_avg_ms"] = round(b, 3)
                row[f"reduction_vs_{base}_pct"] = round((b - co) / b * 100, 1)
            rows.append(row)
    keys = list(rows[0].keys())
    with open(os.path.join(OUT, "reduction_table.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    md = os.path.join(OUT, "reduction_table.md")
    with open(md, "w") as f:
        f.write("| " + " | ".join(keys) + " |\n|" + "---|" * len(keys) + "\n")
        for r in rows:
            f.write("| " + " | ".join(str(r[k]) for k in keys) + " |\n")
    print(open(md).read())


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "results", "summary-all.csv")
    os.makedirs(OUT, exist_ok=True)
    stat = load(path)
    bar_charts(stat)
    scatter(stat)
    reduction(stat)


if __name__ == "__main__":
    main()
