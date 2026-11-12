#!/usr/bin/env bash
# One experiment run: swarm -> warm-up -> /stats/reset -> timed window -> download CSV -> stop.
# Usage: k8s/run-experiment.sh <placement.yaml> <UserClass> [label]
#   UserClass: BrowseProductUser | ViewCartUser | CheckoutUser
# Env: USERS (5), SPAWN_RATE (5), WARMUP (60 s), DURATION (300 s), MIN_AVAIL_MB (2048)
# Does NOT change placement and does NOT touch tc. It refuses to run unless the
# cluster already matches <placement.yaml> (verify-placement.sh, locust included).
# Locust is driven via its Service from the control-plane node container, so the
# control requests do not run on the experiment workers.
set -euo pipefail

NS=boutique
CTX_WANT=kind-colocation
CTRL=colocation-control-plane
USERS=${USERS:-5}
SPAWN_RATE=${SPAWN_RATE:-5}
WARMUP=${WARMUP:-60}
DURATION=${DURATION:-300}
MIN_AVAIL_MB=${MIN_AVAIL_MB:-2048}

PLACEMENT=${1:?usage: $0 <placement.yaml> <UserClass> [label]}
CLASS=${2:?usage: $0 <placement.yaml> <UserClass> [label]}
LABEL=${3:-run}
case "$CLASS" in BrowseProductUser|ViewCartUser|CheckoutUser) ;; *) echo "bad UserClass: $CLASS" >&2; exit 2;; esac

ROOT=$(cd "$(dirname "$0")/.." && pwd)
PNAME=$(basename "$PLACEMENT" .yaml)
TS=$(date -u +%Y%m%dT%H%M%SZ)
OUT=${RUN_OUT:-"$ROOT/results/runs/${TS}_${PNAME}_${CLASS}_${LABEL}"}   # run-batch.sh sets RUN_OUT
mkdir -p "$OUT"
log() { echo "[$(date -u +%H:%M:%SZ)] $*" | tee -a "$OUT/run.log"; }

[ "$(kubectl config current-context)" = "$CTX_WANT" ] || { echo "context is not $CTX_WANT" >&2; exit 1; }

# --- memory gate (rule 6) ---
free -h > "$OUT/free-before.txt"
avail_mb=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
if [ "$avail_mb" -lt "$MIN_AVAIL_MB" ]; then
  log "ABORT: MemAvailable ${avail_mb}MB < ${MIN_AVAIL_MB}MB"; exit 3
fi

# --- placement must already match ---
"$ROOT/k8s/verify-placement.sh" "$PLACEMENT" > "$OUT/verify.txt" 2>&1 || { log "ABORT: placement mismatch, see $OUT/verify.txt"; exit 4; }
grep -q '^locust .* OK$' "$OUT/verify.txt" || { log "ABORT: locust not verified on its node"; exit 4; }
kubectl -n "$NS" get pods -o wide > "$OUT/pods.txt"

LIP=$(kubectl -n "$NS" get svc locust -o jsonpath='{.spec.clusterIP}')
# exactly one Running, non-terminating locust pod (a terminating pod is still phase=Running)
LPOD=$(kubectl -n "$NS" get pod -l app=locust --field-selector=status.phase=Running \
        -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.deletionTimestamp}{"\n"}{end}' | awk 'NF==1{print $1}')
[ "$(echo "$LPOD" | grep -c .)" = 1 ] || { log "ABORT: expected 1 live locust pod, got: $(echo $LPOD)"; exit 4; }
echo "locust_pod=$LPOD" > "$OUT/locust-pod.txt"
# drop a stale raw.csv from an earlier run so we can never copy old samples
kubectl -n "$NS" exec -c locust "$LPOD" -- rm -f /tmp/raw.csv
L="http://$LIP:8089"
lc() { docker exec "$CTRL" curl -sS --max-time 20 "$@"; }

KP() { kubectl -n kube-system get pods -l k8s-app=kube-proxy \
         -o custom-columns=NAME:.metadata.name,NODE:.spec.nodeName,RESTARTS:.status.containerStatuses[0].restartCount --no-headers; }

VMSTAT_PID=""
cleanup() {
  rc=$?
  lc "$L/stop" > /dev/null 2>&1 || true
  [ -n "$VMSTAT_PID" ] && kill "$VMSTAT_PID" 2>/dev/null || true
  KP > "$OUT/kube-proxy-after.txt" 2>&1 || true
  free -h > "$OUT/free-after.txt" 2>&1 || true
  log "exit rc=$rc (locust stopped, vmstat stopped)"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# --- locust must be idle before we start ---
state=$(lc "$L/stats/requests" | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["state"],d["user_count"])')
log "locust before start: $state"
case "$state" in "ready 0"|"stopped 0") ;; *) log "ABORT: locust not idle"; exit 5;; esac

KP > "$OUT/kube-proxy-before.txt"
vmstat -t 1 > "$OUT/vmstat.txt" & VMSTAT_PID=$!

MW=$(kubectl -n "$NS" get deploy locust -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="MEAN_WAIT")].value}')
MW=${MW:-"default(1.0)"}
printf '%s\n' "placement=$PLACEMENT" "class=$CLASS" "label=$LABEL" \
  "users=$USERS spawn_rate=$SPAWN_RATE warmup_s=$WARMUP duration_s=$DURATION" \
  "mean_wait_s=$MW" "start_utc=$TS" > "$OUT/meta.txt"

# --- swarm ---
log "swarm $CLASS users=$USERS"
lc -X POST "$L/swarm" -d "user_count=$USERS" -d "spawn_rate=$SPAWN_RATE" \
   -d "host=http://frontend:80" -d "user_classes=$CLASS" | tee -a "$OUT/run.log"; echo >> "$OUT/run.log"

for _ in $(seq 1 30); do
  uc=$(lc "$L/stats/requests" | python3 -c 'import json,sys;print(json.load(sys.stdin)["user_count"])')
  [ "$uc" = "$USERS" ] && break; sleep 1
done
[ "$uc" = "$USERS" ] || { log "ABORT: user_count=$uc after 30 s"; exit 6; }

log "warm-up ${WARMUP}s"; sleep "$WARMUP"
echo "vmstat_line_start=$(wc -l < "$OUT/vmstat.txt")" >> "$OUT/meta.txt"
lc "$L/stats/reset" > /dev/null
log "stats reset; timed window ${DURATION}s starts"; echo "measure_start_utc=$(date -u +%FT%TZ)" >> "$OUT/meta.txt"
sleep "$DURATION"
echo "measure_end_utc=$(date -u +%FT%TZ)" >> "$OUT/meta.txt"

# --- download before stop ---
lc "$L/stats/requests/csv" > "$OUT/requests.csv"
lc "$L/stats/failures/csv" > "$OUT/failures.csv"
lc "$L/stats/requests"     > "$OUT/stats.json"
lc "$L/stop" > /dev/null
echo "vmstat_line_end=$(wc -l < "$OUT/vmstat.txt")" >> "$OUT/meta.txt"
log "stopped; CSV saved to $OUT"

# --- raw per-request samples of the timed window (written by the locustfile) ---
sleep 1   # let test_stop close/flush /tmp/raw.csv
kubectl -n "$NS" cp -c locust "$LPOD:/tmp/raw.csv" "$OUT/raw.csv" > /dev/null
[ -s "$OUT/raw.csv" ] || { log "ABORT: raw.csv missing/empty"; exit 7; }
log "raw.csv: $(($(wc -l < "$OUT/raw.csv") - 1)) samples"

# --- per-name summary (Aggregated row excluded; p95_raw from raw.csv) ---
python3 "$ROOT/k8s/summarize-run.py" "$OUT/requests.csv" "$OUT/raw.csv" | tee "$OUT/summary.txt"
