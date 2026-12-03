#!/bin/bash
# E stage: real-LLM smoke comparison, 2 layouts x 3 repeats, 3 rounds each.
set -u
cd /tmp/agentx
OUT=/tmp/real3
mkdir -p $OUT
for round in 1 2 3; do
  for layout in local split; do
    echo "=== $layout rep$round $(date +%H:%M:%S)"
    LAYOUT=$layout timeout 900 python3 real_run.py 3 > "$OUT/$layout-$round.log" 2>&1
    grep -E '^\[done\]|^\[timing\]|usage' "$OUT/$layout-$round.log" | tail -3
  done
done
echo DONE $(date +%H:%M:%S)
