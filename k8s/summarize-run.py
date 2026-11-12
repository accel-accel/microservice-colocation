#!/usr/bin/env python3
"""Per-name summary of a Locust requests.csv. The 'Aggregated' row is excluded on purpose:
analysis is always done per request name (BrowseProduct, ViewCart, Checkout:*).
Primary metric = avg_ms (exact mean). Locust percentiles are bucket-rounded
approximations, so p50/p90/p95/p99 are reported for reference only. All values in ms."""
import csv
import math
import sys
from collections import defaultdict

rows = [r for r in csv.DictReader(open(sys.argv[1])) if r["Name"] != "Aggregated"]

# Optional 2nd arg: raw.csv (name,response_time_ms,ok) recorded in the timed window.
# p95_raw = nearest-rank P95 over ALL raw samples of that name (successes and failures).
raw = defaultdict(list)
if len(sys.argv) > 2:
    for r in csv.DictReader(open(sys.argv[2])):
        raw[r["name"]].append(float(r["response_time_ms"]))


def p95(v):
    if not v:
        return float("nan")
    s = sorted(v)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


print(f'{"Type":5} {"Name":20} {"N":>6} {"Fail":>5} {"avg_ms*":>9} {"min":>6} '
      f'{"p50":>6} {"p90":>6} {"p95":>6} {"p99":>6} {"N_raw":>6} {"p95_raw":>8}')
for r in rows:
    # raw.csv is written in the same event order in which Locust's stats count requests,
    # and requests.csv is downloaded BEFORE /stop. A few requests can finish between the
    # CSV download and /stop; they are in raw.csv but not in requests.csv. Keep only the
    # first N raw rows of this name so p95_raw covers exactly the same requests as N.
    n = int(r["Request Count"])
    extra = len(raw.get(r["Name"], [])) - n
    v = raw.get(r["Name"], [])[:n]
    if extra < 0:
        print(f'WARNING: {r["Name"]}: raw.csv has {len(v)} rows < N={n}', file=sys.stderr)
    print(f'{r["Type"]:5} {r["Name"]:20} {r["Request Count"]:>6} {r["Failure Count"]:>5} '
          f'{float(r["Average Response Time"]):9.1f} {float(r["Min Response Time"]):6.1f} '
          f'{r["50%"]:>6} {r["90%"]:>6} {r["95%"]:>6} {r["99%"]:>6} {len(v):>6} {p95(v):8.1f}')
print("* avg_ms is the primary metric; p50..p99 are Locust bucket approximations;")
print("  p95_raw = nearest-rank P95 from raw.csv (exact, timed window only); N_raw should equal N.")
