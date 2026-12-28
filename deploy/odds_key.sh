#!/bin/bash
# Runs ON PythonAnywhere, started by `deploy/deploy.sh odds-key` as a temporary scheduled task.
# Locks the Odds API key file to its owner (mode 600) and checks it is one non-empty line.
# It never prints the key.
set -uo pipefail
RID=${RELEASE_ID:-manual}
F=/home/benjimeier/nfl-app-state/odds_api_key

echo "Odds key $RID started $(date -u)"
[ -s "$F" ] || { echo "ODDS KEY FAILED $RID: $F is missing or empty"; exit 1; }
chmod 600 "$F" || { echo "ODDS KEY FAILED $RID: could not chmod $F"; exit 1; }
lines=$(wc -l < "$F")
mode=$(stat -c %a "$F")
size=$(stat -c %s "$F")
if [ "$lines" = 1 ] && [ "$mode" = 600 ]; then
  echo "ODDS KEY OK $RID: $F is one line, $size bytes, mode $mode"
else
  echo "ODDS KEY FAILED $RID: $F has $lines lines and mode $mode"
  exit 1
fi
