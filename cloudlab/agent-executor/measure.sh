#!/bin/bash
set -u
cd /tmp/agentx
python3 run_ax.py --layout local --rounds 50 --outdir /tmp/coloc >/dev/null 2>&1
for i in 1 2 3; do
  for L in local split; do
    echo "=== rep $i $L $(date +%H:%M:%S) ==="
    python3 run_ax.py --layout "$L" --rounds 50 --outdir /tmp/coloc --skip-deploy
  done
done
echo "=== done $(date +%H:%M:%S) ==="
