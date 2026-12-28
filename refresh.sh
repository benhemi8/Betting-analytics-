#!/bin/bash
# Daily data refresh for PythonAnywhere: download the latest play-by-play, then reload the site.
# Scheduled on the Tasks tab as: bash ~/nfl-app/refresh.sh
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
PY=python3.13
WSGI=/var/www/nflapp-benjimeier_pythonanywhere_com_wsgi.py
SITE_URL=https://nflapp-benjimeier.pythonanywhere.com

cd "$APP_DIR" || exit 1
$PY -c "import pyarrow" 2>/dev/null || $PY -m pip install --user -q pyarrow
$PY update_data.py || exit 1
# Save our numbers for games not started yet and grade finished ones. The file lives beside the app
# folder (../nfl-app-state/track_record.csv) so releases and rollbacks can't replace it.
$PY track_record.py || echo "Track record step failed"
# Eagle Eye: run each prime-time game 10,000 times; a game freezes 10 min before kickoff (../nfl-app-state/eagle_eye.json).
$PY eagle_eye.py || echo "Eagle Eye step failed"
touch "$WSGI"  # touching the WSGI file makes PythonAnywhere reload the web app
# Any other web app serving this code (the custom domain) reloads too.
for f in /var/www/*_wsgi.py; do
  if [ "$f" != "$WSGI" ] && grep -q "/home/benjimeier/nfl-app" "$f" 2>/dev/null; then touch "$f"; echo "Also reloaded $(basename "$f")"; fi
done
echo "Refreshed and reloaded at $(date -u)"
# Load the home page once so the model's numbers are computed now, not for the first visitor.
sleep 20
curl -s -o /dev/null -m 180 -w "Warmed home page: HTTP %{http_code} in %{time_total}s\n" "$SITE_URL/" || echo "Home page warm-up failed"
curl -s -o /dev/null -m 180 -w "Warmed team page: HTTP %{http_code} in %{time_total}s\n" "$SITE_URL/team/KC" || echo "Team page warm-up failed"
