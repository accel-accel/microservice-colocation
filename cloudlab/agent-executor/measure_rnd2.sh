#!/bin/bash
# C stage: netem 10ms already applied from the control host (node1/node2).
# 6 local + 6 split in RANDOM order, 20 rounds each, placement asserted per round.
set -u
cd /tmp/agentx
OUT=/tmp/coloc3
mkdir -p "$OUT"

echo "=== deploy $(date +%H:%M:%S)"
sudo -n python3 run_ax.py --layout local --rounds 2 --outdir /tmp/warm >/dev/null 2>&1
echo "=== start $(date +%H:%M:%S)"

ORDER=$(python3 -c "import random; xs=['local']*6+['split']*6; random.Random(1203).shuffle(xs); print(' '.join(xs))")
echo "ORDER $ORDER"

for L in $ORDER; do
  echo "=== $L $(date +%H:%M:%S)"
  sudo -n timeout 600 python3 run_ax.py --layout "$L" --rounds 20 --outdir "$OUT" --skip-deploy 2>&1 | tail -3
done

echo DONE $(date +%H:%M:%S)
