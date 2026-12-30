#!/bin/bash
# Runs ON PythonAnywhere, started by `deploy/deploy.sh status` as a temporary scheduled task.
# Read-only report: what is in ~/nfl-app-state, the track record so far, Odds API credits and recent visit totals.
# It never runs track_record.py in its saving mode and never changes the state files.
set -uo pipefail
RID=${RELEASE_ID:-manual}
H=/home/benjimeier
STATE=$H/nfl-app-state
PY=python3.13

echo "Status $RID started $(date -u)"
cd "$H/nfl-app" || { echo "STATUS FAILED $RID: $H/nfl-app is missing"; exit 1; }
echo "-- $STATE"
ls -la "$STATE" 2>&1
[ -f "$STATE/track_record.csv" ] && sha256sum "$STATE/track_record.csv"
echo "-- track record summary"
$PY track_record.py --summary 2>&1 || echo "(track record summary failed)"
echo "-- data/status.json (scores_updated_utc is the last game-day refresh that found changes)"
cat "$H/nfl-app/data/status.json" 2>&1 | head -c 1200; echo
echo "-- Odds API credits this month (our count of calls, and the last x-requests-remaining the API sent)"
$PY -c "import live_scores as l; u = l.load_usage(); print(dict(u, credits_left=l.credits_left(u)))" 2>&1 || echo "(credit count failed)"
echo "-- Book lines from The Odds API (fills games nflverse hasn't posted a line for)"
$PY odds_lines.py --status 2>&1 || echo "(line status failed)"
echo "-- visits, last 2 days"
$PY visits.py --days 2 2>&1 || echo "(visit summary failed)"
echo "STATUS OK $RID $(date -u)"
