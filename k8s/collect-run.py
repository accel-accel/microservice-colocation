#!/usr/bin/env python3
"""Build ONE summary-all.csv row for a finished run directory.
Usage: collect-run.py <run_dir> <placement> <class> <delay_ms> <rep>
Main request name per class: BrowseProduct / ViewCart / Checkout:total.
- N, fail, avg, min    : Locust requests.csv row of that name (Aggregated row never used)
- p95_raw              : nearest-rank P95 of the first N raw.csv samples of that name
- netem bytes/pkts     : netem qdisc 'Sent' counters per worker from netem/tc-stats-before-clear.txt
                         (delay 0 -> no rules were installed -> 0/0)
- si_kb_window         : sum of vmstat 'si' over lines vmstat_line_start+1 .. vmstat_line_end
                         (the timed window; recorded in meta.txt)
- kp_restart_delta     : sum over kube-proxy pods of (after - before) RESTARTS
Exits non-zero if anything is missing or inconsistent (batch stops)."""
import csv
import math
import re
import sys

WORKERS = ["colocation-worker", "colocation-worker2", "colocation-worker3"]
MAIN = {"BrowseProductUser": "BrowseProduct", "ViewCartUser": "ViewCart",
        "CheckoutUser": "Checkout:total"}

run, placement, cls, delay, rep = sys.argv[1:6]
name = MAIN[cls]

rows = {r["Name"]: r for r in csv.DictReader(open(f"{run}/requests.csv"))}
r = rows[name]
n = int(r["Request Count"])

raw = [float(x["response_time_ms"]) for x in csv.DictReader(open(f"{run}/raw.csv"))
       if x["name"] == name][:n]
if len(raw) < n:
    sys.exit(f"raw.csv has {len(raw)} samples of {name} < N={n}")
s = sorted(raw)
p95 = s[max(0, math.ceil(0.95 * n) - 1)] if n else float("nan")

netem = {w: (0, 0) for w in WORKERS}
if delay != "0":
    cur = None
    in_netem = False
    for line in open(f"{run}/netem/tc-stats-before-clear.txt"):
        m = re.match(r"== (\S+)", line)
        if m:
            cur = m.group(1); in_netem = False; continue
        if line.startswith("qdisc netem"):
            in_netem = True; continue
        m = re.match(r"\s*Sent (\d+) bytes (\d+) pkt", line)
        if in_netem and m:
            netem[cur] = (int(m.group(1)), int(m.group(2))); in_netem = False
    if not any(b for b, _ in netem.values()):
        sys.exit("delay > 0 but no netem counters found")

meta = dict(l.strip().split("=", 1) for l in open(f"{run}/meta.txt") if "=" in l)
a, b = int(meta["vmstat_line_start"]), int(meta["vmstat_line_end"])
si = 0
for line in open(f"{run}/vmstat.txt").read().splitlines()[a:b]:
    f = line.split()
    if f and f[0].isdigit():
        si += int(f[6])

def kp(path):
    return {l.split()[0]: int(l.split()[2]) for l in open(path) if l.strip()}
before, after = kp(f"{run}/kube-proxy-before.txt"), kp(f"{run}/kube-proxy-after.txt")
if before.keys() != after.keys():
    sys.exit("kube-proxy pod set changed during the run")
kpd = sum(after[k] - before[k] for k in before)

out = [placement, cls, delay, rep, n, r["Failure Count"],
       f'{float(r["Average Response Time"]):.3f}', f'{float(r["Min Response Time"]):.3f}', f"{p95:.3f}"]
for w in WORKERS:
    out += list(netem[w])
out += [si, kpd, run.rstrip("/").split("/")[-1]]
print(",".join(str(x) for x in out))
