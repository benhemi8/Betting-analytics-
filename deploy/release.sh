#!/bin/bash
# Runs ON PythonAnywhere, started once by deploy/deploy.sh as a temporary scheduled task.
# The new code has already been uploaded to ~/nfl-app-next. This script copies the live data in,
# runs one data refresh, checks the pages, then swaps the new copy in and reloads the site.
# The old site (code and data) is moved to ~/nfl-app-backups, never deleted.
set -euo pipefail
RID=${RELEASE_ID:-manual}
H=/home/benjimeier
LIVE=$H/nfl-app
NEXT=$H/nfl-app-next
BK=$H/nfl-app-backups
STAMP=$(date -u +%Y%m%d-%H%M%S)
PREV=$BK/before-release-$STAMP
WSGI=/var/www/nflapp-benjimeier_pythonanywhere_com_wsgi.py
SITE_URL=https://nflapp-benjimeier.pythonanywhere.com
PY=python3.13
SWAPPED=0

fail() {
  trap - ERR
  echo "RELEASE FAILED $RID: $1"
  if [ "$SWAPPED" = 0 ] && [ -d "$NEXT" ]; then
    mkdir -p "$BK"
    mv "$NEXT" "$BK/failed-release-$STAMP"
    echo "The live site was not changed. The unreleased copy is in $BK/failed-release-$STAMP"
  fi
  exit 1
}
trap 'fail "command on line $LINENO failed"' ERR

echo "Release $RID started $(date -u)"
mkdir -p "$BK"
[ -d "$NEXT" ] || fail "$NEXT is missing"
[ -d "$LIVE/data" ] || fail "$LIVE/data is missing"
[ ! -e "$NEXT/data" ] || fail "$NEXT already has a data folder"

cp -a "$LIVE/data" "$NEXT/data"
cd "$NEXT"
$PY -c "import flask, pandas, numpy, requests" 2>/dev/null || $PY -m pip install --user -q -r requirements.txt
$PY -c "import pyarrow" 2>/dev/null || $PY -m pip install --user -q pyarrow
$PY update_data.py

$PY - <<'PYEOF'
import sys
import app
c = app.app.test_client()
urls = ["/", "/games", "/matchup", "/team/KC", "/team/KC?season=2025", "/players", "/trends",
        "/defense", "/weather"]
bad = [(u, c.get(u).status_code) for u in urls]
bad = [b for b in bad if b[1] != 200]
print("Page check before swapping:", "all 200" if not bad else bad)
sys.exit(1 if bad else 0)
PYEOF

cp "$NEXT/deploy/rollback.sh" "$BK/rollback.sh"
mv "$LIVE" "$PREV"
if ! mv "$NEXT" "$LIVE"; then
  mv "$PREV" "$LIVE"
  fail "could not move the new copy into place; the old site was put back"
fi
SWAPPED=1
echo "$PREV" > "$BK/LATEST"
touch "$WSGI"
# Any other web app serving this code (the custom domain) reloads too.
for f in /var/www/*_wsgi.py; do
  if [ "$f" != "$WSGI" ] && grep -q "/home/benjimeier/nfl-app" "$f" 2>/dev/null; then touch "$f"; echo "Also reloaded $(basename "$f")"; fi
done
echo "Swapped in and reloaded at $(date -u). The old site is in $PREV"
sleep 20
curl -s -o /dev/null -m 180 -w "Warmed home page: HTTP %{http_code} in %{time_total}s\n" "$SITE_URL/" || echo "Warm-up request failed"
# Read-only: the release never runs the track record itself (the daily refresh does), so saved rows
# for games under way can't change here.
if [ -f "$LIVE/track_record.py" ]; then
  (cd "$LIVE" && $PY track_record.py --summary) || echo "Track record summary failed"
fi
# Eagle Eye: save runs for prime-time games not yet frozen (frozen games are never rewritten).
if [ -f "$LIVE/eagle_eye.py" ]; then
  (cd "$LIVE" && $PY eagle_eye.py) || echo "Eagle Eye step failed"
fi
echo "RELEASE OK $RID $(date -u)"
