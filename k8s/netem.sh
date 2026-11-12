#!/usr/bin/env bash
# Inter-node extra latency for the co-location experiments.
# Usage:
#   k8s/netem.sh <0|5|10> [cmd ...]   apply extra RTT (ms), verify by ping, then
#                                      run cmd (if given) or hold until Ctrl-C; ALWAYS cleared on exit
#   k8s/netem.sh clear                 remove our qdisc from all workers
#   k8s/netem.sh status                show eth0 qdisc/filters on all workers (read-only)
# Definition: extra RTT = X ms; each worker's eth0 EGRESS gets X/2 ms netem delay, but only for
# packets whose destination is ANOTHER worker's podCIDR (u32 filter). Same-node pod traffic uses
# veth (never eth0), and traffic to the control-plane (API server, CoreDNS, locust control via
# node IP) is not delayed. So: cross-node pod<->pod RTT += X, same-node RTT += 0.
set -euo pipefail

CTX_WANT=kind-colocation
NS=boutique
WORKERS=(colocation-worker colocation-worker2 colocation-worker3)
TOL_MS=${TOL_MS:-1.0}     # allowed deviation of measured extra RTT from X (ms)
PING_COUNT=${PING_COUNT:-5}   # pings per path (batch runs use the default 5)

[ "$(kubectl config current-context)" = "$CTX_WANT" ] || { echo "context is not $CTX_WANT" >&2; exit 1; }

log() { echo "[$(date -u +%H:%M:%SZ)] netem: $*"; }

# podCIDR of every worker, read from the API (never hard-coded).
declare -A CIDR
for n in "${WORKERS[@]}"; do
  CIDR[$n]=$(kubectl get node "$n" -o jsonpath='{.spec.podCIDR}')
  [[ "${CIDR[$n]}" =~ ^[0-9.]+/[0-9]+$ ]] || { echo "no podCIDR for $n" >&2; exit 1; }
done
APPLIED=0
OUT=""

# netem counters on every worker (record BEFORE clearing; ping only covers locust's node paths).
stats_all() {
  local n
  for n in "${WORKERS[@]}"; do
    echo "== $n"; docker exec "$n" tc -s qdisc show dev eth0
  done
}

clear_all() {
  local n
  if [ "$APPLIED" = 1 ] && [ -n "$OUT" ]; then
    stats_all > "$OUT/tc-stats-before-clear.txt" 2>&1 || true
    log "netem counters before clear -> $OUT/tc-stats-before-clear.txt"
    awk '/^== /{n=$2} /qdisc netem/{q=1;next} q&&/Sent/{print "  " n ": netem Sent " $2 " bytes " $4 " pkt"; q=0}' \
      "$OUT/tc-stats-before-clear.txt"
  fi
  for n in "${WORKERS[@]}"; do
    docker exec "$n" tc qdisc del dev eth0 root 2>/dev/null || true
  done
  for n in "${WORKERS[@]}"; do
    if docker exec "$n" tc qdisc show dev eth0 | grep -qE 'netem|prio'; then
      log "ERROR: qdisc still present on $n"; docker exec "$n" tc qdisc show dev eth0; return 1
    fi
  done
  log "cleared on ${WORKERS[*]}"
}

status_all() {
  local n
  for n in "${WORKERS[@]}"; do
    echo "== $n"; docker exec "$n" tc qdisc show dev eth0; docker exec "$n" tc filter show dev eth0
  done
}

apply_all() {   # $1 = half delay in ms (may be fractional, e.g. 2.5)
  local half=$1 n m
  APPLIED=1   # set before the first tc command so the EXIT trap records counters + clears
  for n in "${WORKERS[@]}"; do
    docker exec "$n" tc qdisc add dev eth0 root handle 1: prio bands 4 \
      priomap 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
    docker exec "$n" tc qdisc add dev eth0 parent 1:4 handle 40: netem delay "${half}ms"
    for m in "${WORKERS[@]}"; do
      [ "$m" = "$n" ] && continue          # skip own podCIDR
      docker exec "$n" tc filter add dev eth0 parent 1: protocol ip prio 1 u32 \
        match ip dst "${CIDR[$m]}" flowid 1:4
    done
  done
  log "applied ${half}ms egress delay (cross-worker podCIDRs only) on ${WORKERS[*]}"
}

# Each worker must have exactly 2 u32 rules -> flowid 1:4, matching the OTHER two podCIDRs.
# u32 prints the match as hex, e.g. "match 0af40100/ffffff00 at 16" for 10.244.1.0/24;
# expected CIDRs are converted the same way.
check_filters() {   # writes $OUT/tc-filters.txt, returns non-zero on mismatch
  local n m want got bad=0 hex
  : > "$OUT/tc-filters.txt"
  for n in "${WORKERS[@]}"; do
    echo "== $n (own podCIDR ${CIDR[$n]})" >> "$OUT/tc-filters.txt"
    docker exec "$n" tc filter show dev eth0 >> "$OUT/tc-filters.txt"
    got=$(docker exec "$n" tc filter show dev eth0 | grep -oE 'match [0-9a-f]{8}/[0-9a-f]{8} at 16' | awk '{print $2}' | sort)
    want=""
    for m in "${WORKERS[@]}"; do
      [ "$m" = "$n" ] && continue
      hex=$(awk -v c="${CIDR[$m]}" 'BEGIN{split(c,a,"/");split(a[1],o,".");p=a[2];
            m=0; for(i=0;i<32;i++){m=m*2+(i<p?1:0)}
            printf "%02x%02x%02x%02x/%08x\n",o[1],o[2],o[3],o[4],m}')
      want+="$hex ($m ${CIDR[$m]})"$'\n'
    done
    if [ "$(echo "$got" | wc -l)" -eq 2 ] && \
       [ "$got" = "$(echo -n "$want" | awk '{print $1}' | sort)" ] && \
       [ "$(docker exec "$n" tc filter show dev eth0 | grep -c 'flowid 1:4')" -eq 2 ]; then
      log "filters OK on $n: $(echo -n "$want" | tr '\n' ';')"
    else
      log "filters MISMATCH on $n: got [$(echo $got)] want [$(echo -n "$want" | tr '\n' ';')]"; bad=1
    fi
  done
  return $bad
}

# Ping from the locust pod (image has /bin/ping; locust is always on frontend's node).
# same-node target = frontend pod; cross-node targets = every boutique pod on another node.
# Prints lines "same|cross <target> <node> <avg_ms>".
# Live pods only: Running and NOT being deleted (a Terminating pod is still phase=Running
# and may already be unreachable -> ping fails). Same filter as verify-placement.sh.
# Output: "<name> <podIP> <node>" per line.
live_pods() {   # $1 = optional label selector
  kubectl -n "$NS" get pods ${1:+-l "$1"} -o go-template='{{range .items}}{{if not .metadata.deletionTimestamp}}{{if eq .status.phase "Running"}}{{.metadata.name}} {{.status.podIP}} {{.spec.nodeName}}{{"\n"}}{{end}}{{end}}{{end}}'
}

ping_avg() {   # $1 = locust pod, $2 = target IP; prints avg RTT or fails loudly
  local out avg
  out=$(kubectl -n "$NS" exec -c locust "$1" -- ping -c "$PING_COUNT" -i 0.2 -W 2 -q "$2" </dev/null 2>&1) || true
  avg=$(echo "$out" | awk -F/ '/min\/avg/{print $4}')
  [ -n "$avg" ] || { log "ERROR: ping $2 gave no RTT: $(echo "$out" | tail -2 | tr '\n' ' ')" >&2; return 1; }
  echo "$avg"
}

ping_matrix() {
  local lpod lnode fe_ip name ip node avg n
  n=$(live_pods app=locust | grep -c .) || true
  [ "$n" = 1 ] || { log "ERROR: expected 1 live locust pod, got $n" >&2; return 1; }
  read -r lpod _ lnode < <(live_pods app=locust)
  n=$(live_pods app=frontend | grep -c .) || true
  [ "$n" = 1 ] || { log "ERROR: expected 1 live frontend pod, got $n" >&2; return 1; }
  read -r _ fe_ip _ < <(live_pods app=frontend)
  avg=$(ping_avg "$lpod" "$fe_ip") || return 1
  echo "same frontend $lnode $avg"
  while read -r name ip node; do
    [ "$node" = "$lnode" ] && continue
    avg=$(ping_avg "$lpod" "$ip") || return 1
    echo "cross ${name%-*-*} $node $avg"
  done < <(live_pods)
}

# Compare a matrix with the baseline matrix: same-node extra must be ~0, cross-node extra ~X.
check_matrix() {   # $1 baseline file  $2 current file  $3 X
  awk -v X="$3" -v T="$TOL_MS" '
    NR==FNR { base[$1" "$2]=$4; next }
    { k=$1" "$2; want=($1=="same")?0:X; d=$4-base[k]; ok=(d>=want-T && d<=want+T)
      printf "%-5s %-24s %-20s base=%.3f now=%.3f extra=%.3f want=%g %s\n",$1,$2,$3,base[k],$4,d,want,ok?"OK":"FAIL"
      if(!ok) bad=1; if($1=="cross") nc++ }
    END { if(nc==0){print "FAIL: no cross-node target"; exit 1} exit bad }' "$1" "$2"
}

case "${1:-}" in
  clear)  clear_all; exit $? ;;
  status) status_all; exit 0 ;;
  0|5|10) X=$1; shift ;;
  *) echo "usage: $0 <0|5|10> [cmd ...] | clear | status" >&2; exit 2 ;;
esac

OUT=${NETEM_OUT:-$(mktemp -d /tmp/netem.XXXXXX)}
mkdir -p "$OUT"

# Refuse to start on top of leftovers (could be someone else's rules).
for n in "${WORKERS[@]}"; do
  if docker exec "$n" tc qdisc show dev eth0 | grep -qE 'netem|prio'; then
    log "ABORT: $n already has a prio/netem qdisc; run '$0 clear' after checking"; exit 3
  fi
done

on_exit() {
  local rc=$?
  if [ "$APPLIED" = 1 ]; then
    clear_all || rc=1
  else
    log "no tc rules were applied in this invocation (X=${X:-?}); no tc command issued on exit"
  fi
  log "exit rc=$rc"; exit $rc
}
trap on_exit EXIT
trap 'exit 130' INT TERM

log "baseline ping (no netem) -> $OUT/ping-base.txt"
ping_matrix > "$OUT/ping-base.txt" || { cat "$OUT/ping-base.txt"; log "ABORT: baseline ping failed"; exit 6; }
cat "$OUT/ping-base.txt"

if [ "$X" != 0 ]; then
  apply_all "$(awk -v x="$X" 'BEGIN{print x/2}')"
  status_all > "$OUT/tc-status.txt"
  check_filters || { log "ABORT: filter check failed (see $OUT/tc-filters.txt)"; exit 5; }
  cat "$OUT/tc-filters.txt"
else
  # 0 ms: install NOTHING (no prio, no netem, no filter); eth0 stays as found (noqueue).
  log "X=0: no tc rules installed (eth0 left untouched)"
  status_all > "$OUT/tc-status.txt"
fi
log "ping with X=${X}ms -> $OUT/ping-netem.txt"
ping_matrix > "$OUT/ping-netem.txt" || { cat "$OUT/ping-netem.txt"; log "ABORT: ping with netem failed"; exit 6; }
cat "$OUT/ping-netem.txt"
check_matrix "$OUT/ping-base.txt" "$OUT/ping-netem.txt" "$X" | tee "$OUT/ping-check.txt"
[ "${PIPESTATUS[0]}" -eq 0 ] || { log "ABORT: RTT check failed (see $OUT/ping-check.txt)"; exit 4; }
log "RTT check OK (extra=${X}ms cross-node, 0 same-node)"

if [ $# -gt 0 ]; then
  log "running: $*"; "$@"
else
  log "holding netem; press Ctrl-C to clear"; while sleep 3600; do :; done
fi
