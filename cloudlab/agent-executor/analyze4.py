"""Summarise the C-stage measurement: placement assertions, outlier rule, Welch t-test."""
import glob
import json
import math
import statistics
import sys

PATTERN = sys.argv[1] if len(sys.argv) > 1 else "/tmp/coloc3/*.json"
OUTLIER = 0.70  # a run below 70% of its layout median means the shaping did not take effect


def welch(a, b):
    ma, mb = statistics.mean(a), statistics.mean(b)
    va = statistics.variance(a) / len(a) if len(a) > 1 else 0.0
    vb = statistics.variance(b) / len(b) if len(b) > 1 else 0.0
    se = math.sqrt(va + vb)
    if se == 0:
        return 0.0, 1.0
    t = (ma - mb) / se
    df = (va + vb) ** 2 / ((va ** 2) / max(len(a) - 1, 1) + (vb ** 2) / max(len(b) - 1, 1))
    # two-sided p from Student t via incomplete beta approximation
    x = df / (df + t * t)
    p = betainc(df / 2.0, 0.5, x)
    return t, p


def betainc(a, b, x):
    """Regularised incomplete beta via continued fraction (Numerical Recipes)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbeta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
    front = math.exp(math.log(x) * a + math.log(1 - x) * b - lbeta) / a
    f, c, d = 1.0, 1.0, 0.0
    for i in range(0, 200):
        m = i // 2
        if i == 0:
            num = 1.0
        elif i % 2 == 0:
            num = (m * (b - m) * x) / ((a + 2 * m - 1) * (a + 2 * m))
        else:
            num = -((a + m) * (a + b + m) * x) / ((a + 2 * m) * (a + 2 * m + 1))
        d = 1.0 + num * d
        if abs(d) < 1e-30:
            d = 1e-30
        d = 1.0 / d
        c = 1.0 + num / c
        if abs(c) < 1e-30:
            c = 1e-30
        f *= c * d
    return front * (f - 1.0)


def main():
    rows = [json.load(open(p)) for p in sorted(glob.glob(PATTERN))]
    if not rows:
        print("no data")
        return 1

    print("runs: %d" % len(rows))
    print("%-6s %-6s %10s %9s %-5s %s" % ("#", "layout", "wall_ms", "ms/round", "valid", "placement"))
    for i, r in enumerate(rows, 1):
        place = r.get("placement") or {}
        desc = ",".join("%s=%s" % (k, v.get("node")) for k, v in sorted(place.items()))
        print("%-6d %-6s %10.1f %9.1f %-5s %s" % (
            i, r["layout"], r["wall_ms"], r["wall_ms"] / r["rounds"], str(r.get("valid")), desc))

    per = {}
    for r in rows:
        per.setdefault(r["layout"], []).append(r)

    kept, dropped = {}, []
    print()
    for layout, rs in per.items():
        med = statistics.median(x["wall_ms"] for x in rs)
        good = [x for x in rs if x["wall_ms"] >= OUTLIER * med]
        bad = [x for x in rs if x["wall_ms"] < OUTLIER * med]
        for x in bad:
            dropped.append((layout, x["wall_ms"], med))
        kept[layout] = good

    for layout in ("local", "split"):
        vals = [x["wall_ms"] for x in kept.get(layout, []) if x.get("valid", True)]
        if not vals:
            continue
        print("%-6s n=%d mean=%.1f sd=%.1f min=%.1f max=%.1f  %.1f ms/round" % (
            layout, len(vals), statistics.mean(vals), statistics.stdev(vals),
            min(vals), max(vals), statistics.mean(vals) / rows[0]["rounds"]))

    if dropped:
        print()
        print("excluded (shaping did not take effect, < %.0f%% of layout median):" % (OUTLIER * 100))
        for layout, w, med in dropped:
            print("  %s %.1f ms (median %.1f)" % (layout, w, med))

    lo = [x["wall_ms"] for x in kept.get("local", [])]
    sp = [x["wall_ms"] for x in kept.get("split", [])]
    if len(lo) > 1 and len(sp) > 1:
        t, p = welch(sp, lo)
        diff = statistics.mean(sp) - statistics.mean(lo)
        print()
        print("split - local = %+.1f ms (%+.2f%%)" % (diff, 100.0 * diff / statistics.mean(lo)))
        print("Welch t = %.2f, df approx, two-sided p = %.4f" % (t, p))
        overlap = not (min(sp) > max(lo) or min(lo) > max(sp))
        print("ranges overlap: %s" % ("YES" if overlap else "NO"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
