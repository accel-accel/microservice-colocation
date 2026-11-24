#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
exec python3 -u "$HERE/cluster.py" prepare "$@"
