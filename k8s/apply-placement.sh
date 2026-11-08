#!/usr/bin/env bash
# Pin each Deployment to a node via required nodeAffinity on label exp-node.
# Usage: ./apply-placement.sh <placement.yaml> [NAMESPACE]   (default: boutique)
# Placement file format (one per line): <deployment>: <exp-node value>
# Deployments that do not exist (e.g. locust before phase 3) are printed as SKIP.
set -euo pipefail
FILE="${1:?usage: $0 <placement.yaml> [NAMESPACE]}"
NS="${2:-boutique}"
EXPECTED_CTX="kind-colocation"
TIMEOUT="${ROLLOUT_TIMEOUT:-300s}"

ctx="$(kubectl config current-context)"
if [ "$ctx" != "$EXPECTED_CTX" ]; then
  echo "ERROR: current context is '$ctx', expected '$EXPECTED_CTX'" >&2
  exit 1
fi
[ -f "$FILE" ] || { echo "ERROR: file not found: $FILE" >&2; exit 1; }

# Parse "name: value", ignoring comments and blank lines.
entries="$(awk -F: '/^[[:space:]]*#/ || NF<2 {next} {gsub(/[[:space:]]/,"",$1); gsub(/[[:space:]]/,"",$2); if ($1!="" && $2!="") print $1, $2}' "$FILE")"
[ -n "$entries" ] || { echo "ERROR: no entries in $FILE" >&2; exit 1; }

echo "context: $ctx  namespace: $NS  placement: $FILE"
patched=()
while read -r dep node; do
  if ! kubectl -n "$NS" get deploy "$dep" >/dev/null 2>&1; then
    echo "SKIP $dep (deployment not found)"
    continue
  fi
  if ! kubectl get nodes -l "exp-node=$node" -o name | grep -q .; then
    echo "ERROR: no node has label exp-node=$node (needed by $dep)" >&2
    exit 1
  fi
  patch="{\"spec\":{\"template\":{\"spec\":{\"affinity\":{\"nodeAffinity\":{\"requiredDuringSchedulingIgnoredDuringExecution\":{\"nodeSelectorTerms\":[{\"matchExpressions\":[{\"key\":\"exp-node\",\"operator\":\"In\",\"values\":[\"$node\"]}]}]}}}}}}}"
  kubectl -n "$NS" patch deploy "$dep" --type=merge -p "$patch"
  patched+=("$dep")
done <<< "$entries"

echo "Waiting for rollouts (timeout $TIMEOUT each)..."
for dep in "${patched[@]}"; do
  kubectl -n "$NS" rollout status deploy "$dep" --timeout="$TIMEOUT"
done
kubectl -n "$NS" get pods -o wide
