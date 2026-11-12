#!/usr/bin/env python3
"""Randomised run order for one repetition.
Usage: batch-order.py <seed> "<placements>" "<classes>" "<delays>"
Shuffles the placements, then (per placement) shuffles all class x delay combos.
Output: one line per run: "<placement> <class> <delay_ms>". Same seed -> same order."""
import random
import sys

seed = int(sys.argv[1])
P, C, D = sys.argv[2].split(), sys.argv[3].split(), sys.argv[4].split()
rng = random.Random(seed)
rng.shuffle(P)
for p in P:
    combos = [(c, d) for c in C for d in D]
    rng.shuffle(combos)
    for c, d in combos:
        print(p, c, d)
