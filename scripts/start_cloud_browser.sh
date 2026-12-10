#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
state="${HOME}/.local/share/mp-tenders"
mkdir -p "$state"
chmod 700 "$state"
# One collector owns the graphical browser even when the codespace is resumed.
nohup flock -n "$state/collector.lock" bash scripts/cloud_browser_loop.sh >> "$state/collector.log" 2>&1 </dev/null &
