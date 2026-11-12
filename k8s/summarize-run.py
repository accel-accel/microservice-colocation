#!/usr/bin/env python3
"""Per-name summary of a Locust requests.csv. The 'Aggregated' row is excluded on purpose:
analysis is always done per request name (BrowseProduct, ViewCart, Checkout:*).
Primary metric = avg_ms (exact mean). Locust percentiles are bucket-rounded
approximations, so p50/p90/p95/p99 are reported for reference only. All values in ms."""
import csv
import sys

rows = [r for r in csv.DictReader(open(sys.argv[1])) if r["Name"] != "Aggregated"]
print(f'{"Type":5} {"Name":20} {"N":>6} {"Fail":>5} {"avg_ms*":>9} {"min":>6} '
      f'{"p50":>6} {"p90":>6} {"p95":>6} {"p99":>6}')
for r in rows:
    print(f'{r["Type"]:5} {r["Name"]:20} {r["Request Count"]:>6} {r["Failure Count"]:>5} '
          f'{float(r["Average Response Time"]):9.1f} {float(r["Min Response Time"]):6.1f} '
          f'{r["50%"]:>6} {r["90%"]:>6} {r["95%"]:>6} {r["99%"]:>6}')
print("* avg_ms is the primary metric; percentiles are Locust bucket approximations.")
