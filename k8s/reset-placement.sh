#!/usr/bin/env bash
# Remove the affinity added by apply-placement.sh from all Deployments in the namespace,
# restoring default scheduling. Deployments without affinity are skipped (no rollout).
# Usage: ./reset-placement.sh [NAMESPACE]   (default: boutique)
set -euo pipefail
NS="${1:-boutique}"
EXPECTED_CTX="kind-colocation"
TIMEOUT="${ROLLOUT_TIMEOUT:-300s}"

ctx="$(kubectl config current-context)"
if [ "$ctx" != "$EXPECTED_CTX" ]; then
  echo "ERROR: current context is '$ctx', expected '$EXPECTED_CTX'" >&2
  exit 1
fi
echo "context: $ctx  namespace: $NS"

reset=()
for dep in $(kubectl -n "$NS" get deploy -o jsonpath='{.items[*].metadata.name}'); do
  aff="$(kubectl -n "$NS" get deploy "$dep" -o jsonpath='{.spec.template.spec.affinity}')"
  if [ -z "$aff" ] || [ "$aff" = "{}" ]; then
    echo "SKIP $dep (no affinity)"
    continue
  fi
  kubectl -n "$NS" patch deploy "$dep" --type=json \
    -p '[{"op":"remove","path":"/spec/template/spec/affinity"}]'
  reset+=("$dep")
done

for dep in "${reset[@]}"; do
  replicas="$(kubectl -n "$NS" get deploy "$dep" -o jsonpath='{.spec.replicas}')"
  [ "$replicas" = "0" ] && continue
  kubectl -n "$NS" rollout status deploy "$dep" --timeout="$TIMEOUT"
done
kubectl -n "$NS" get pods -o wide
