#!/usr/bin/env bash
# usage: netem-ctl.sh on <ms> | off   (runs on the control host, ssh to node1/node2)
set -eu
ACTION="${1:-on}"
DELAY="${2:-10}"

for h in node1 node2; do
  if [ "$ACTION" = "on" ]; then
    ssh "$h" "IF=\$(ip -4 -br a | awk '/10\.10\.1\./ {print \$1; exit}'); echo \"$h iface=\$IF\"; sudo -n tc qdisc replace dev \$IF root netem delay ${DELAY}ms; sudo -n tc qdisc show dev \$IF | head -1"
  else
    ssh "$h" "IF=\$(ip -4 -br a | awk '/10\.10\.1\./ {print \$1; exit}'); sudo -n tc qdisc del dev \$IF root 2>/dev/null || true; echo \"$h cleared\""
  fi
done
