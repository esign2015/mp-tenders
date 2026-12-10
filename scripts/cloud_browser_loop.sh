#!/usr/bin/env bash
# An already-open dedicated desktop can serve the next scheduled evening too.
set -u
export TZ=Asia/Kolkata
state="$HOME/.local/share/mp-tenders"
last_attempt=""
first=true
while true; do
  today=$(date +%F)
  if [[ "$last_attempt" != "$today" && ! -e "$state/queued-$today" ]] &&
     { "$first" || [[ "$(date +%H%M)" > "1904" ]]; }; then
    last_attempt="$today"
    "$HOME/.local/share/mp-browser-python/bin/python" -u backend/cloud_browser.py
  fi
  first=false
  sleep 60
done
