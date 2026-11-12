#!/usr/bin/env bash
# One full repetition of the formal experiment (36 runs):
#   4 placements (random order) x [3 classes x 3 delays] (random order within each placement).
# Usage: k8s/run-batch.sh <rep>      e.g. k8s/run-batch.sh 1
# Env:   SEED (default: random, recorded), WARMUP/DURATION passed to run-experiment.sh,
#        GAP_S (10) pause between runs, PLACEMENTS / CLASSES / DELAYS to override the grid.
# Any failure stops the whole batch immediately (no retry). netem.sh clears tc on its own exit.
set -euo pipefail

REP=${1:?usage: $0 <rep>}
[[ "$REP" =~ ^[0-9]+$ ]] || { echo "rep must be an integer" >&2; exit 2; }
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
PLACEMENTS=(${PLACEMENTS:-default default-b colocate spread})
CLASSES=(${CLASSES:-BrowseProductUser ViewCartUser CheckoutUser})
DELAYS=(${DELAYS:-0 5 10})
GAP_S=${GAP_S:-10}
SEED=${SEED:-$(od -An -N4 -tu4 /dev/urandom | tr -d ' ')}
WORKERS=(colocation-worker colocation-worker2 colocation-worker3)

TS=$(date -u +%Y%m%dT%H%M%SZ)
BDIR="$ROOT/results/batches/rep${REP}_${TS}"
mkdir -p "$BDIR"
SUMMARY_ALL="$ROOT/results/summary-all.csv"
blog() { echo "[$(date -u +%H:%M:%SZ)] batch rep$REP: $*" | tee -a "$BDIR/batch.log"; }
trap 'rc=$?; [ $rc -ne 0 ] && blog "STOPPED rc=$rc (no retry)"; exit $rc' EXIT
trap 'exit 130' INT TERM

[ "$(kubectl config current-context)" = kind-colocation ] || { echo "context is not kind-colocation" >&2; exit 1; }

# --- 0. no leftover tc rules on any worker ---
./k8s/netem.sh status > "$BDIR/netem-status-start.txt"
cat "$BDIR/netem-status-start.txt"
if grep -qE 'netem|prio|filter' "$BDIR/netem-status-start.txt"; then
  blog "ABORT: leftover tc rules (see $BDIR/netem-status-start.txt)"; exit 3
fi

# --- 1. random order (Python's Mersenne Twister, seeded; written to results/) ---
python3 "$ROOT/k8s/batch-order.py" "$SEED" "${PLACEMENTS[*]}" "${CLASSES[*]}" "${DELAYS[*]}" > "$BDIR/order.txt"
{ echo "rep=$REP"; echo "seed=$SEED"; echo "start_utc=$TS"; echo "warmup=${WARMUP:-60} duration=${DURATION:-300} gap=$GAP_S"; } > "$BDIR/seed.txt"
blog "seed=$SEED, $(wc -l < "$BDIR/order.txt") runs, order -> $BDIR/order.txt"

# --- summary-all.csv header (created once) ---
HDR="placement,class,delay_ms,rep,N,fail,avg_ms,min_ms,p95_raw_ms"
for n in "${WORKERS[@]}"; do HDR+=",${n}_netem_bytes,${n}_netem_pkts"; done
HDR+=",si_kb_window,kp_restart_delta,run_dir"
[ -f "$SUMMARY_ALL" ] || echo "$HDR" > "$SUMMARY_ALL"
[ "$(head -1 "$SUMMARY_ALL")" = "$HDR" ] || { blog "ABORT: $SUMMARY_ALL header differs"; exit 3; }

smoke() {
  local fip p code
  fip=$(kubectl -n boutique get svc frontend -o jsonpath='{.spec.clusterIP}')
  for p in / /product/OLJCESPC7Z /cart; do
    code=$(docker exec colocation-worker curl -s -o /dev/null -w '%{http_code}' --max-time 15 "http://$fip$p")
    echo "$p $code"
    [ "$code" = 200 ] || return 1
  done
}

# After a rollout, old pods may still be Terminating (rollout status does not wait for them).
# Wait until no boutique pod has a deletionTimestamp, so every run starts from a clean state.
wait_no_terminating() {   # $1 = timeout seconds
  local t=0 left
  while :; do
    left=$(kubectl -n boutique get pods -o go-template='{{range .items}}{{if .metadata.deletionTimestamp}}{{.metadata.name}} {{end}}{{end}}')
    [ -z "$left" ] && return 0
    [ "$t" -ge "$1" ] && { echo "still terminating after ${1}s: $left"; return 1; }
    sleep 2; t=$((t+2))
  done
}

cur=""
i=0
while read -r P CLASS DELAY; do
  i=$((i+1))
  # --- placement switch: apply -> verify (incl. locust) -> smoke -> free ---
  if [ "$P" != "$cur" ]; then
    blog "placement -> $P"
    ./k8s/apply-placement.sh "placements/$P.yaml" > "$BDIR/apply-$P.log" 2>&1 || { blog "ABORT: apply $P"; exit 4; }
    wait_no_terminating 120 >> "$BDIR/apply-$P.log" 2>&1 || { blog "ABORT: old pods still terminating after apply $P"; exit 4; }
    kubectl -n boutique get pods -o wide > "$BDIR/pods-$P.txt"
    ./k8s/verify-placement.sh "placements/$P.yaml" > "$BDIR/verify-$P.txt" 2>&1 || { blog "ABORT: verify $P"; exit 4; }
    grep -q '^locust .* OK$' "$BDIR/verify-$P.txt" || { blog "ABORT: locust not verified for $P"; exit 4; }
    smoke > "$BDIR/smoke-$P.txt" 2>&1 || { blog "ABORT: smoke $P ($(tr '\n' ' ' < "$BDIR/smoke-$P.txt"))"; exit 4; }
    free -h > "$BDIR/free-$P.txt"
    cur=$P
  fi

  RUN="$ROOT/results/runs/$(date -u +%Y%m%dT%H%M%SZ)_${P}_${CLASS}_d${DELAY}_rep${REP}"
  mkdir -p "$RUN"
  blog "run $i: $P $CLASS +${DELAY}ms -> $RUN"
  RUN_OUT="$RUN" NETEM_OUT="$RUN/netem" \
    ./k8s/netem.sh "$DELAY" ./k8s/run-experiment.sh "placements/$P.yaml" "$CLASS" "d${DELAY}_rep${REP}" \
    > "$RUN/batch-run.log" 2>&1 || { blog "ABORT: run $i failed (see $RUN/batch-run.log)"; exit 5; }

  ./k8s/netem.sh status > "$RUN/netem-status-after.txt"
  if grep -qE 'netem|prio|filter' "$RUN/netem-status-after.txt"; then blog "ABORT: tc left after run $i"; exit 5; fi

  python3 "$ROOT/k8s/collect-run.py" "$RUN" "$P" "$CLASS" "$DELAY" "$REP" >> "$SUMMARY_ALL" \
    || { blog "ABORT: collect-run failed for $RUN"; exit 6; }
  blog "done $i: $(tail -1 "$SUMMARY_ALL" | cut -d, -f1-9)"
  sleep "$GAP_S"
done < "$BDIR/order.txt"

./k8s/netem.sh status > "$BDIR/netem-status-end.txt"
blog "FINISHED rep$REP ($i runs)"
