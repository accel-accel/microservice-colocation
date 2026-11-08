#!/usr/bin/env bash
# Check that every Pod of each Deployment runs on the node labelled exp-node=<value>.
# Usage: ./verify-placement.sh <placement.yaml> [NAMESPACE]   (default: boutique)
# Exit code: 0 = all match, 1 = mismatch or error. Missing Deployments print SKIP.
# Read-only: uses only kubectl get.
set -euo pipefail
FILE="${1:?usage: $0 <placement.yaml> [NAMESPACE]}"
NS="${2:-boutique}"
[ -f "$FILE" ] || { echo "ERROR: file not found: $FILE" >&2; exit 1; }

entries="$(awk -F: '/^[[:space:]]*#/ || NF<2 {next} {gsub(/[[:space:]]/,"",$1); gsub(/[[:space:]]/,"",$2); if ($1!="" && $2!="") print $1, $2}' "$FILE")"
[ -n "$entries" ] || { echo "ERROR: no entries in $FILE" >&2; exit 1; }

echo "context: $(kubectl config current-context)  namespace: $NS  placement: $FILE"
fail=0
printf '%-24s %-6s %-22s %-22s %s\n' DEPLOYMENT WANT EXPECTED_NODE ACTUAL_NODE RESULT
while read -r dep want; do
  if ! kubectl -n "$NS" get deploy "$dep" >/dev/null 2>&1; then
    printf '%-24s %-6s %-22s %-22s %s\n' "$dep" "$want" - - SKIP
    continue
  fi
  expected="$(kubectl get nodes -l "exp-node=$want" -o jsonpath='{.items[*].metadata.name}')"
  if [ -z "$expected" ]; then
    printf '%-24s %-6s %-22s %-22s %s\n' "$dep" "$want" "(none)" - FAIL
    fail=1; continue
  fi
  # Pods selected by the Deployment's matchLabels, excluding terminating ones.
  sel="$(kubectl -n "$NS" get deploy "$dep" -o go-template='{{range $k,$v := .spec.selector.matchLabels}}{{$k}}={{$v}},{{end}}')"
  sel="${sel%,}"
  pods="$(kubectl -n "$NS" get pods -l "$sel" -o go-template='{{range .items}}{{if not .metadata.deletionTimestamp}}{{.metadata.name}} {{.spec.nodeName}} {{.status.phase}}{{"\n"}}{{end}}{{end}}')"
  if [ -z "$pods" ]; then
    printf '%-24s %-6s %-22s %-22s %s\n' "$dep" "$want" "$expected" "(no pod)" FAIL
    fail=1; continue
  fi
  while read -r pod node phase; do
    if [ "$phase" = "Running" ] && [[ " $expected " == *" $node "* ]]; then
      result=OK
    else
      result="FAIL($phase)"; fail=1
    fi
    printf '%-24s %-6s %-22s %-22s %s\n' "$dep" "$want" "$expected" "${node:-<unscheduled>}" "$result"
  done <<< "$pods"
done <<< "$entries"

if [ "$fail" -ne 0 ]; then
  echo "VERIFY FAILED" >&2
  exit 1
fi
echo "VERIFY OK"
