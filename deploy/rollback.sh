#!/bin/bash
# Puts back the site from before the latest release (code and data).
# Either run the "Deploy to PythonAnywhere" workflow with action "rollback", or in a PythonAnywhere
# Bash console run:  bash ~/nfl-app-backups/rollback.sh
set -euo pipefail
RID=${RELEASE_ID:-manual}
H=/home/benjimeier
BK=$H/nfl-app-backups
[ -f "$BK/LATEST" ] || { echo "ROLLBACK FAILED $RID: no release has been recorded"; exit 1; }
PREV=$(cat "$BK/LATEST")
[ -d "$PREV" ] || { echo "ROLLBACK FAILED $RID: the backup $PREV is gone"; exit 1; }
KEEP=$BK/rolled-back-$(date -u +%Y%m%d-%H%M%S)
mv "$H/nfl-app" "$KEEP"
mv "$PREV" "$H/nfl-app"
rm "$BK/LATEST"
touch /var/www/nflapp-benjimeier_pythonanywhere_com_wsgi.py
echo "Restored $PREV. The release that was live is kept in $KEEP"
echo "ROLLBACK OK $RID $(date -u)"
