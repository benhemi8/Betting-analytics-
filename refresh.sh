#!/bin/bash
# Daily data refresh for PythonAnywhere: download the latest play-by-play, then reload the site.
# Scheduled on the Tasks tab as: bash ~/nfl-app/refresh.sh
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
PY=python3.13
WSGI=/var/www/nflapp-benjimeier_pythonanywhere_com_wsgi.py

cd "$APP_DIR" || exit 1
$PY -c "import pyarrow" 2>/dev/null || $PY -m pip install --user -q pyarrow
$PY update_data.py || exit 1
touch "$WSGI"  # touching the WSGI file makes PythonAnywhere reload the web app
echo "Refreshed and reloaded at $(date -u)"
