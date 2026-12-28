#!/bin/bash
# Runs on GitHub Actions (see .github/workflows/deploy.yml). Talks to the PythonAnywhere API.
#   deploy.sh check     read-only: confirm the token works and the web app exists
#   deploy.sh deploy    back up the live code, upload this commit, run deploy/release.sh there, check pages
#   deploy.sh rollback  run deploy/rollback.sh there, check pages
#   deploy.sh status    read-only: run deploy/status.sh there (state files, track record, visit totals)
#   deploy.sh domain-status  read-only: web apps on the account, DNS and HTTPS for the custom domain
#   deploy.sh refresh-setup  start the game-day refresh (quick_refresh.py): an always-on task if the plan
#                            has one, otherwise hourly scheduled tasks; never touches the 10:00 UTC task
#   deploy.sh odds-key       write $ODDS_API_KEY to ~/nfl-app-state/odds_api_key (mode 600, never printed)
#                            and restart the always-on refresh task
#   deploy.sh domain-setup   add NEW_DOMAIN as a second web app serving the same code; never changes
#                            or deletes an existing web app
# With SEED_B64 and SEED_SHA256 set, deploy first puts that file at ~/nfl-app-state/track_record.csv,
# but only if no file is there yet; an existing file with other contents stops the deploy.
# Needs PA_TOKEN in the environment. It is only ever sent in a request header, never printed.
set -euo pipefail
ACTION=${1:-check}
: "${PA_TOKEN:?No PythonAnywhere token: the repository secret PYTHON_ANYWHERE_KEY is not set}"
# Accept the secret saved either as the bare token or as "Token <token>", with stray spaces or newlines.
PA_TOKEN=${PA_TOKEN#"Token "}
PA_TOKEN=${PA_TOKEN#"token "}
PA_TOKEN=$(printf '%s' "$PA_TOKEN" | tr -d '[:space:]')
[ -n "$PA_TOKEN" ] || { echo "The PythonAnywhere token secret is empty" >&2; exit 1; }
PA_USER=benjimeier
DOMAIN=nflapp-benjimeier.pythonanywhere.com
SITE=${SITE_OVERRIDE:-https://$DOMAIN}
API=${API_OVERRIDE:-https://www.pythonanywhere.com/api/v0/user/$PA_USER}
POLL=${POLL_SECONDS:-20}
H=/home/$PA_USER
LIVE=$H/nfl-app
NEXT=$H/nfl-app-next
STATE=$H/nfl-app-state
NEW_DOMAIN=${NEW_DOMAIN:-www.lineworka.com}
APEX=${NEW_DOMAIN#www.}
LOG=$H/nfl-app-release.log
RID=${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}
TMP=$(mktemp -d)
AUTH="Authorization: Token $PA_TOKEN"
TASK_ID=""

# api METHOD PATH [curl args...]: prints the response body; retries network errors, 5xx and 429
# (PythonAnywhere limits API calls per minute, and a release makes about 80 file calls).
api() {
  local method=$1 path=$2 code=000 try
  shift 2
  for try in 1 2 3 4 5 6; do
    code=$(curl -sS -o "$TMP/body" -w '%{http_code}' -X "$method" -H "$AUTH" "$@" "$API/$path" 2>"$TMP/err") || code=000
    if [[ $code =~ ^2 ]]; then cat "$TMP/body"; return 0; fi
    if [[ $code == 429 ]]; then echo "PythonAnywhere API rate limit; waiting $((try * 15))s" >&2; sleep $((try * 15)); continue; fi
    if [[ $code =~ ^4 ]]; then break; fi
    sleep $((try * 3))
  done
  echo "PythonAnywhere API: $method $path answered HTTP $code" >&2
  return 1
}

exists() { api GET "files/path$1" >/dev/null 2>&1; }

cleanup() {
  if [ -n "$TASK_ID" ]; then
    api DELETE "schedule/$TASK_ID/" >/dev/null && echo "Removed the temporary scheduled task $TASK_ID" \
      || echo "::warning::Could not remove temporary scheduled task $TASK_ID; delete it on the Tasks tab"
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

check_access() {
  api GET webapps/ > "$TMP/webapps.json"
  python3 - "$TMP/webapps.json" "$DOMAIN" <<'PY'
import json, sys
apps = [w["domain_name"] for w in json.load(open(sys.argv[1]))]
if sys.argv[2] not in apps:
    sys.exit(f"Token works, but there is no web app called {sys.argv[2]} (found: {apps})")
print(f"Token works. Web app {sys.argv[2]} found.")
PY
}

backup_live_code() {
  # Off-site copy of the live code (not data/) kept as a workflow artifact.
  mkdir -p backup
  api GET "files/tree/?path=$LIVE" > "$TMP/tree.json"
  python3 - "$TMP/tree.json" "$LIVE/" > "$TMP/files.txt" <<'PY'
import json, sys
root = sys.argv[2]
for p in json.load(open(sys.argv[1])):
    rel = p[len(root):]
    if p.endswith("/") or rel.startswith("data/") or "__pycache__" in rel or rel.endswith((".pyc", ".zip")):
        continue
    print(rel)
PY
  local n=0 rel
  while read -r rel; do
    mkdir -p "backup/$(dirname "$rel")"
    api GET "files/path$LIVE/$rel" > "backup/$rel"
    n=$((n + 1))
  done < "$TMP/files.txt"
  echo "Backed up $n live code files (kept as a workflow artifact)."
}

seed_track_record() {
  # The track record is the only record of what we said before kickoff, so this never replaces a file.
  [ -n "${SEED_B64:-}" ] || return 0
  [ -n "${SEED_SHA256:-}" ] || { echo "::error::A track record seed needs its sha256"; exit 1; }
  local target=$STATE/track_record.csv sha
  printf '%s' "$SEED_B64" | base64 -d | gunzip > "$TMP/seed.csv"
  sha=$(sha256sum "$TMP/seed.csv" | cut -d' ' -f1)
  [ "$sha" = "$SEED_SHA256" ] || { echo "::error::The seed's sha256 is $sha, not $SEED_SHA256"; exit 1; }
  if exists "$target"; then
    api GET "files/path$target" > "$TMP/existing.csv"
    sha=$(sha256sum "$TMP/existing.csv" | cut -d' ' -f1)
    if [ "$sha" = "$SEED_SHA256" ]; then
      echo "$target is already there with sha256 $sha; left as it is."
      return 0
    fi
    echo "::error::$target already exists (sha256 $sha, $(wc -l < "$TMP/existing.csv") lines). Not overwritten; nothing was released."
    exit 1
  fi
  api POST "files/path$target" -F "content=@$TMP/seed.csv" >/dev/null
  api GET "files/path$target" > "$TMP/check.csv"
  sha=$(sha256sum "$TMP/check.csv" | cut -d' ' -f1)
  [ "$sha" = "$SEED_SHA256" ] || { echo "::error::Uploaded $target but it reads back with sha256 $sha"; exit 1; }
  echo "Put the track record seed at $target ($(wc -l < "$TMP/check.csv") lines, sha256 $sha)."
}

dns() {  # dns TYPE NAME: short answer, or "none"
  local out
  out=$(dig +short "$1" "$2" 2>/dev/null | tr '\n' ' ')
  echo "${out:-none}"
}

domain_status() {
  # Read-only. Prints only non-secret settings of each web app (no password-protection fields).
  api GET webapps/ > "$TMP/webapps.json"
  python3 - "$TMP/webapps.json" > "$TMP/apps.txt" <<'PY'
import json, sys
for w in json.load(open(sys.argv[1])):
    keep = {k: w.get(k) for k in ("id", "domain_name", "python_version", "source_directory", "working_directory",
                                  "virtualenv_path", "force_https", "expiry")}
    print(w.get("id"), w["domain_name"], json.dumps(keep), sep="\t")
PY
  echo "Web apps on the account: $(wc -l < "$TMP/apps.txt")"
  local id dom conf
  while IFS=$'\t' read -r id dom conf; do
    echo "- $conf"
    echo "  webapp-$id.pythonanywhere.com resolves to: $(dns A "webapp-$id.pythonanywhere.com")"
    if api GET "webapps/$dom/ssl/" > "$TMP/ssl.json" 2>/dev/null; then
      python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("  HTTPS:", {k: d.get(k) for k in ("cert_type", "not_after", "domains", "issuer_name")})' "$TMP/ssl.json" || true
    else
      echo "  HTTPS: no certificate info"
    fi
    if api GET "webapps/$dom/static_files/" > "$TMP/static.json" 2>/dev/null; then
      python3 -c 'import json,sys; print("  static files:", [(m["url"], m["path"]) for m in json.load(open(sys.argv[1]))])' "$TMP/static.json" || true
    fi
  done < "$TMP/apps.txt"
  echo "DNS: NS $APEX: $(dns NS "$APEX")"
  echo "DNS: A $APEX: $(dns A "$APEX")  AAAA: $(dns AAAA "$APEX")  CNAME: $(dns CNAME "$APEX")"
  echo "DNS: CNAME $NEW_DOMAIN: $(dns CNAME "$NEW_DOMAIN")  A: $(dns A "$NEW_DOMAIN")"
  local u
  for u in "https://$NEW_DOMAIN/" "https://$APEX/" "http://$APEX/"; do
    echo "$u -> $(curl -s -o /dev/null -m 20 -w '%{http_code} %{redirect_url}' "$u" 2>/dev/null || echo 'no answer')"
  done
}

domain_setup() {
  # Additive only: creates the NEW_DOMAIN web app if it doesn't exist, points it at the live code, and
  # leaves every existing web app (including nflapp-benjimeier) exactly as it is.
  local new_wsgi=/var/www/${NEW_DOMAIN//./_}_wsgi.py old_wsgi=/var/www/${DOMAIN//./_}_wsgi.py code id ip
  api GET webapps/ > "$TMP/webapps.json"
  if python3 -c 'import json,sys; sys.exit(0 if any(w["domain_name"] == sys.argv[2] for w in json.load(open(sys.argv[1]))) else 1)' "$TMP/webapps.json" "$NEW_DOMAIN"; then
    echo "Web app $NEW_DOMAIN already exists; checking its settings."
  else
    # The API has spelled Python versions both ways ("python313" and "3.13"); a refused create makes nothing.
    local pv
    for pv in python313 3.13; do
      code=$(curl -sS -o "$TMP/create.json" -w '%{http_code}' -X POST -H "$AUTH" \
        -d "domain_name=$NEW_DOMAIN" -d "python_version=$pv" "$API/webapps/") || code=000
      [[ $code =~ ^2 ]] && break
      echo "Create with python_version=$pv answered HTTP $code: $(head -c 400 "$TMP/create.json")"
    done
    if [[ ! $code =~ ^2 ]]; then
      echo "::error::PythonAnywhere would not create $NEW_DOMAIN. Nothing was changed on the account."
      exit 1
    fi
    echo "Created web app $NEW_DOMAIN."
  fi
  # Same code, Python and folders as the live web app.
  api PATCH "webapps/$NEW_DOMAIN/" -d "source_directory=$LIVE" -d "working_directory=$H/" >/dev/null
  api GET "files/path$old_wsgi" > "$TMP/old_wsgi.py"
  grep -q "$LIVE" "$TMP/old_wsgi.py" || { echo "::error::$old_wsgi doesn't load $LIVE; stopping"; exit 1; }
  if api GET "files/path$new_wsgi" > "$TMP/new_wsgi.py" 2>/dev/null && cmp -s "$TMP/old_wsgi.py" "$TMP/new_wsgi.py"; then
    echo "$new_wsgi already matches the live app's WSGI file."
  else
    api POST "files/path$new_wsgi" -F "content=@$TMP/old_wsgi.py" >/dev/null
    echo "Wrote $new_wsgi as a copy of $old_wsgi."
  fi
  api GET "webapps/$NEW_DOMAIN/static_files/" > "$TMP/static.json"
  if python3 -c 'import json,sys; sys.exit(0 if any(m["url"] == "/static/" for m in json.load(open(sys.argv[1]))) else 1)' "$TMP/static.json"; then
    echo "Static files mapping /static/ already set."
  else
    api POST "webapps/$NEW_DOMAIN/static_files/" -d "url=/static/" -d "path=$LIVE/static" >/dev/null
    echo "Mapped /static/ to $LIVE/static."
  fi
  api POST "webapps/$NEW_DOMAIN/reload/" >/dev/null && echo "Reloaded $NEW_DOMAIN."
  api GET "webapps/$NEW_DOMAIN/" > "$TMP/new.json"
  id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$TMP/new.json")
  echo "Settings: $(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print({k: d.get(k) for k in ("id", "domain_name", "python_version", "source_directory", "working_directory", "force_https")})' "$TMP/new.json")"
  echo "CNAME target for $NEW_DOMAIN: webapp-$id.pythonanywhere.com"
  # Prove it serves the app before any DNS exists, by sending the new host name straight to PythonAnywhere.
  ip=$(dig +short A "webapp-$id.pythonanywhere.com" 2>/dev/null | head -1) || ip=""
  [ -n "$ip" ] || { echo "::warning::webapp-$id.pythonanywhere.com doesn't resolve yet; skipped the direct check"; return 0; }
  sleep 15
  local u
  for u in / /record /static/style.css; do
    echo "http://$NEW_DOMAIN$u via $ip -> $(curl -s -o /dev/null -m 120 --resolve "$NEW_DOMAIN:80:$ip" -w '%{http_code}' "http://$NEW_DOMAIN$u")"
  done
  curl -s -m 120 --resolve "$NEW_DOMAIN:80:$ip" "http://$NEW_DOMAIN/" | grep -o '<title>[^<]*' | head -1
  # Shows whether PythonAnywhere answers HTTPS for the new name yet (decides Cloudflare's SSL mode).
  echo "https://$NEW_DOMAIN/ via $ip, certificate not checked -> $(curl -s -k -o /dev/null -m 60 --resolve "$NEW_DOMAIN:443:$ip" -w '%{http_code}' "https://$NEW_DOMAIN/")"
  echo "Certificate PythonAnywhere offers for $NEW_DOMAIN: $(echo | timeout 20 openssl s_client -connect "$ip:443" -servername "$NEW_DOMAIN" 2>/dev/null | openssl x509 -noout -subject 2>/dev/null || echo none)"
}

# ---- Game-day refresh (quick_refresh.py) ----
QUICK="$LIVE/quick_refresh.py"
REFRESH_MINUTES="0 20 40"   # hourly fallback: one task at each of these minutes

refresh_ids() {  # ids of always-on tasks running quick_refresh.py
  api GET always_on/ 2>/dev/null | python3 -c 'import json,sys
for t in json.load(sys.stdin): print(t["id"]) if "quick_refresh.py" in t.get("command", "") else None' || true
}

show_refresh_tasks() {
  echo "Always-on tasks:"
  api GET always_on/ 2>/dev/null | python3 -c 'import json,sys
ts = json.load(sys.stdin)
for t in ts: print("-", {k: t.get(k) for k in ("id", "command", "enabled", "state", "description")})
print("- none") if not ts else None' || echo "- (could not list)"
  echo "Scheduled tasks running quick_refresh.py:"
  api GET schedule/ 2>/dev/null | python3 -c 'import json,sys
ts = [t for t in json.load(sys.stdin) if "quick_refresh.py" in t.get("command", "")]
for t in ts: print("-", {k: t.get(k) for k in ("id", "command", "interval", "minute", "enabled")})
print("- none") if not ts else None' || echo "- (could not list)"
}

show_refresh_log() {  # the newest lines PythonAnywhere logged for the refresh task(s)
  local id f found=0
  api GET "files/path/var/log/" > "$TMP/varlog.json" 2>/dev/null || { echo "(could not list /var/log)"; return 0; }
  for id in "$@"; do
    for f in $(python3 -c 'import json,sys; print(" ".join(n for n in json.load(open(sys.argv[1])) if sys.argv[2] in n))' "$TMP/varlog.json" "$id"); do
      found=1; echo "-- /var/log/$f (last lines)"
      api GET "files/path/var/log/$f" 2>/dev/null | tail -n 8 || echo "(could not read)"
    done
  done
  [ $found = 1 ] || echo "(no log file for task(s) $* in /var/log yet)"
}

refresh_setup() {
  local ids code m existing body
  exists "$QUICK" || { echo "::error::$QUICK isn't on the live site yet; release main first"; exit 1; }
  ids=$(refresh_ids)
  if [ -n "$ids" ]; then
    echo "The always-on refresh task already exists: $ids"
  else
    code=$(curl -sS -o "$TMP/ao.json" -w '%{http_code}' -X POST -H "$AUTH" \
      --data-urlencode "command=python3.13 $QUICK --loop" \
      --data-urlencode "description=Linework game-day refresh: scores and lines every 10 minutes around kickoffs" \
      -d enabled=true "$API/always_on/") || code=000
    if [[ $code =~ ^2 ]]; then
      ids=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$TMP/ao.json")
      echo "Created always-on task $ids: python3.13 $QUICK --loop"
    else
      echo "PythonAnywhere would not create an always-on task (HTTP $code): $(head -c 300 "$TMP/ao.json")"
      echo "Using hourly scheduled tasks at minutes $REFRESH_MINUTES instead."
      api GET schedule/ > "$TMP/sched.json"
      for m in $REFRESH_MINUTES; do
        existing=$(python3 -c 'import json,sys
print(" ".join(str(t["id"]) for t in json.load(open(sys.argv[1])) if "quick_refresh.py" in t.get("command", "") and t.get("interval") == "hourly" and int(t.get("minute", -1)) == int(sys.argv[2])))' "$TMP/sched.json" "$m")
        if [ -n "$existing" ]; then echo "Hourly task at :$(printf %02d "$m") already exists ($existing)."; continue; fi
        body=$(api POST schedule/ --data-urlencode "command=python3.13 $QUICK" \
          --data-urlencode "description=Linework game-day refresh (scores and lines), hourly at :$(printf %02d "$m")" \
          -d enabled=true -d interval=hourly -d minute="$m")
        echo "Created hourly task $(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$body") at :$(printf %02d "$m")."
      done
    fi
  fi
  show_refresh_tasks
  if [ -n "$ids" ]; then
    echo "Waiting for the first check to be logged..."
    local i
    for i in 1 2 3 4 5 6 7 8; do
      sleep 20
      if api GET "files/path/var/log/" 2>/dev/null | grep -q "$ids"; then break; fi
    done
    sleep 10
    show_refresh_log $ids
  fi
}

restart_refresh() {  # after a release or rollback, so the always-on refresh runs the new code
  local id
  for id in $(refresh_ids); do
    if api POST "always_on/$id/restart/" >/dev/null 2>&1; then
      echo "Restarted always-on refresh task $id."
    elif api PATCH "always_on/$id/" -d enabled=false >/dev/null && sleep 5 && api PATCH "always_on/$id/" -d enabled=true >/dev/null; then
      echo "Restarted always-on refresh task $id (turned off and on)."
    else
      echo "::warning::Could not restart always-on task $id; restart it on the Tasks tab so it runs the new code."
    fi
  done
}

odds_key() {
  # The key goes runner -> file in $TMP (mode 600, removed on exit) -> PythonAnywhere file API -> mode 600.
  # It is never put on a command line, in a scheduled task's command, in a log or in an artifact.
  set +x  # even if someone runs this script with bash -x, the key must not be traced
  local key keyfile="$TMP/odds_api_key" dest="$H/nfl-app-state/odds_api_key" helper="$H/.nfl-app-odds-key.sh"
  key=${ODDS_API_KEY:-}
  key=${key//[$'\r\n\t ']/}
  [ -n "$key" ] || { echo "::error::The ODDS_API_KEY secret is empty or wasn't passed to this run"; exit 1; }
  [[ $key =~ ^[A-Za-z0-9_-]{16,128}$ ]] || { echo "::error::ODDS_API_KEY doesn't look like an API key (letters and digits only); nothing written"; exit 1; }
  ( umask 077; printf '%s\n' "$key" > "$keyfile" )
  unset key
  api POST "files/path$dest" -F "content=@$keyfile;filename=odds_api_key" >/dev/null
  rm -f "$keyfile"
  echo "Wrote $dest (one line; the key itself is not shown)."
  # Lock it down on PythonAnywhere: the file API can't set permissions, so a one-off task runs chmod.
  api POST "files/path$helper" -F "content=@deploy/odds_key.sh;filename=odds_key.sh" >/dev/null
  run_on_pythonanywhere "$helper" "ODDS KEY OK" "ODDS KEY FAILED" || { api DELETE "files/path$helper" >/dev/null 2>&1 || true; exit 1; }
  api DELETE "files/path$helper" >/dev/null 2>&1 || echo "::warning::Could not remove $helper (it holds no secret)"
  restart_refresh
}

upload_code() {
  # Everything tracked in git except data and dev-only folders.
  local n=0 f
  while read -r f; do
    api POST "files/path$NEXT/$f" -F "content=@$f" >/dev/null
    n=$((n + 1))
  done < <(git ls-files | grep -Ev '^(data|research|tests|\.github)/' | grep -Ev '^\.gitignore$')
  echo "Uploaded $n files to $NEXT."
}

run_on_pythonanywhere() {
  # PythonAnywhere's API cannot run a command directly, so a one-off daily task is scheduled a few
  # minutes ahead, its output is read from $LOG, and the task is removed again afterwards.
  local script=$1 ok=$2 failed=$3 when hour minute i
  when=$(date -u -d '+3 minutes' +%H:%M)
  hour=${when%:*}; minute=${when#*:}
  api POST schedule/ \
    --data-urlencode "command=RELEASE_ID=$RID bash $script > $LOG 2>&1" \
    --data-urlencode "description=One-off from GitHub Actions run $RID (removed automatically)" \
    -d enabled=true -d interval=daily -d hour=$((10#$hour)) -d minute=$((10#$minute)) > "$TMP/task.json"
  TASK_ID=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$TMP/task.json")
  echo "Scheduled task $TASK_ID for $when UTC to run $script"
  for i in $(seq 1 $((1500 / POLL))); do
    sleep "$POLL"
    if api GET "files/path$LOG" > "$TMP/log.txt" 2>/dev/null && grep -q " $RID" "$TMP/log.txt"; then
      if grep -q "^$ok $RID" "$TMP/log.txt"; then cat "$TMP/log.txt"; return 0; fi
      if grep -q "^$failed $RID" "$TMP/log.txt"; then cat "$TMP/log.txt"; return 1; fi
    fi
  done
  echo "No result after 25 minutes. Last log:"; cat "$TMP/log.txt" 2>/dev/null || true
  return 1
}

# Reload through the API as well: unlike touching the WSGI file, this call returns only once the
# web app has restarted, so no worker is left running the old code against the new templates.
reload_site() {
  if api POST "webapps/$DOMAIN/reload/" >/dev/null; then
    echo "Reloaded the web app through the API."
  else
    echo "::warning::The API reload failed; the reload done on PythonAnywhere still applies."
  fi
  # The custom domain's web app serves the same code, so it reloads too (when it exists).
  if api GET webapps/ > "$TMP/apps_now.json" 2>/dev/null && grep -q "\"$NEW_DOMAIN\"" "$TMP/apps_now.json"; then
    api POST "webapps/$NEW_DOMAIN/reload/" >/dev/null && echo "Reloaded $NEW_DOMAIN through the API." \
      || echo "::warning::The API reload of $NEW_DOMAIN failed; the WSGI touch on PythonAnywhere still applies."
  fi
}

# Every page must answer 200. Pages that don't are tried again a few times, because the site can
# answer 500 for a short while as it restarts.
check_pages() {
  local u code round failed
  local pending=(/ /games /matchup /team/KC "/team/KC?season=2025" /players /trends /defense /weather /static/style.css)
  for round in 1 2 3 4; do
    failed=()
    for u in "${pending[@]}"; do
      code=$(curl -s -o /dev/null -m 120 -w '%{http_code} %{time_total}s' "$SITE$u") || code="000"
      echo "$SITE$u -> $code"
      [[ $code == 200* ]] || failed+=("$u")
    done
    [ ${#failed[@]} -eq 0 ] && { echo "All pages answer 200."; return 0; }
    pending=("${failed[@]}")
    if [ "$round" -lt 4 ]; then echo "${#failed[@]} page(s) not ready yet; checking them again in ${POLL}s."; sleep "$POLL"; fi
  done
  echo "::error::These pages still fail: ${pending[*]}"
  return 1
}

case "$ACTION" in
  check)
    check_access
    ;;
  deploy)
    check_access
    if exists "$NEXT/"; then
      echo "::error::$NEXT already exists on PythonAnywhere (left from an earlier run). Move it away first."
      exit 1
    fi
    seed_track_record
    backup_live_code
    upload_code
    run_on_pythonanywhere "$NEXT/deploy/release.sh" "RELEASE OK" "RELEASE FAILED"
    reload_site
    restart_refresh
    check_pages
    echo "Released $(git rev-parse --short HEAD). To undo, run this workflow with action rollback."
    ;;
  rollback)
    check_access
    exists "$H/nfl-app-backups/rollback.sh" || { echo "::error::No rollback script on PythonAnywhere yet"; exit 1; }
    run_on_pythonanywhere "$H/nfl-app-backups/rollback.sh" "ROLLBACK OK" "ROLLBACK FAILED"
    reload_site
    restart_refresh
    check_pages
    ;;
  domain-status)
    check_access
    domain_status
    ;;
  domain-setup)
    check_access
    domain_setup
    ;;
  refresh-setup)
    check_access
    refresh_setup
    ;;
  odds-key)
    check_access
    odds_key
    ;;
  refresh-status)
    check_access
    show_refresh_tasks
    show_refresh_log $(refresh_ids) $(api GET schedule/ 2>/dev/null | python3 -c 'import json,sys; print(" ".join(str(t["id"]) for t in json.load(sys.stdin) if "quick_refresh.py" in t.get("command", "")))' || true)
    ;;
  status)
    check_access
    exists "$LIVE/deploy/status.sh" || { echo "::error::The live site has no deploy/status.sh yet"; exit 1; }
    run_on_pythonanywhere "$LIVE/deploy/status.sh" "STATUS OK" "STATUS FAILED"
    show_refresh_tasks
    ;;
  *)
    echo "Unknown action: $ACTION" >&2; exit 2 ;;
esac
