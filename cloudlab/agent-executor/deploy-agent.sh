#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
for phase in tools policy storage deploy verify; do
  python3 -u "$HERE/deploy.py" "$phase"
done
