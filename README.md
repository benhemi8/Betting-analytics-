# Linework Analytics

Linework Analytics is a Flask web app that shows, for every NFL team: weaknesses and strengths (league ranks),
top performers, offensive stats, touchdowns this season, and performance by weather.

Data comes from nflverse play-by-play (free, updated during the season). The app reads the
small files in `data/`, so it never needs internet access while running.

## Pages
The menu has five parts: **This week**, **Teams**, **Players**, **Insights** and **Record**. Every page footer shows how far the data
goes and when it last refreshed (a yellow banner appears if it hasn't refreshed for more than 3 days in season).

- **This week** `/` (also `/games`) every game this week in one table: the book's spread and total with our number beside
  it for reference, plus the model's tested record (`MODEL_TEST` in `settings.py`). Our number comes from the
  tested spread and total model in `line_model.py` (see `research/RESULTS.md`), through `our_numbers.py`. Yellow marks a team's leading passer,
  rusher or receiver listed out or doubtful. Played games fold into "Earlier this week".
- **Teams** `/teams` standings by division (or every stat in one sortable table) and league leaders.
  `/team/KC` has tabs: Overview (next game, key numbers, strengths and weaknesses), Players, Form (last 3 games vs
  season, opponent-adjusted), Defense (every defensive stat with ranks, where it gets beaten by pass depth and side
  and by run gap, what it allows to RBs, WRs and TEs, how opponents' drives end), Situations (by down and distance,
  quarter and score), Weather and Games (game log). Links can open a tab, e.g. `/team/KC#defense`.
- **Matchup** `/matchup?away=KC&home=BUF` one matchup: book vs our line, the injury report for both teams, then tabs for key matchups, stat by stat, players, weather and
  how the prediction is built. Add `cond=Snow` to try other weather or `neutral=1` for a neutral site.
- **Players** `/players` leaders and every passer, runner and receiver; `/player/<id>` season stats, game-by-game
  chart, weather splits.
- **Insights** `/trends` who's heating up or cooling off and rank over time for any stat; `/defense` every defense
  compared (run vs pass chart, easiest to attack, most exploitable spots, full table); `/positions` yards each
  defense allows per game to running backs, wide receivers and tight ends (`?group=RB|WR|TE`); `/weather` league and
  team results by condition.
- **Record** `/record` the live track record: our numbers and the book's line saved before each kickoff and graded
  after, kept apart from the tested record (see `track_record.py`).

Old links still work: `/upcoming`, `/predict` and `/compare` forward to Games and Matchup, and `/defense?team=KC`
opens that team's Defense tab.

Add `?season=2025` to any page to see last season.

## Run it on your computer
```
pip install -r requirements.txt
python app.py
```
Then open http://127.0.0.1:5000

Run the tests with `python -m pytest` (it only collects `tests/`; `research/` holds scripts, not tests).

## Update the data (weekly during the season)
```
python update_data.py
```
This downloads the current season and rewrites `data/pbp_<season>.csv.gz`. It also saves the schedule
(`data/schedule.csv`), typical game-day weather per stadium (`data/stadium_climate.csv`) and kickoff forecasts for
the next 8 days (`data/forecast.json`, from the US National Weather Service, or Open-Meteo for games abroad).
The schedule includes playoff games once the NFL sets them. Last, it writes `data/status.json` with the refresh time
and the latest week, which the site footer shows.

## Release to the live site (GitHub Actions)
The **Deploy to PythonAnywhere** workflow releases `main` to https://nflapp-benjimeier.pythonanywhere.com.
Start it from the repository's **Actions** tab with **Run workflow** (it never runs on its own). It needs the
PythonAnywhere API token saved as the repository secret `PYTHON_ANYWHERE_KEY`.

- **deploy** backs up the live code (kept as a workflow artifact for 90 days), uploads this commit to
  `~/nfl-app-next`, then runs `deploy/release.sh` on PythonAnywhere: it copies the live data in, runs
  `update_data.py` once, checks the pages, moves the old site to `~/nfl-app-backups/before-release-<time>`,
  swaps the new copy in and reloads. If any step fails, the live site is left as it was.
- **rollback** puts back the site from before the last deploy. The same thing can be done in a PythonAnywhere
  Bash console with `bash ~/nfl-app-backups/rollback.sh`.

PythonAnywhere's API can't run commands directly, so the workflow adds a one-off scheduled task a few minutes
ahead, reads its output from `~/nfl-app-release.log`, and removes the task afterwards. Pull requests that change
the deploy files only run a read-only check that the token works.

## Deploy to PythonAnywhere by hand
1. Upload `nfl-app.zip` on the **Files** tab, then in a **Bash console** run
   `unzip nfl-app.zip -d ~/` so the code lives in `~/nfl-app`.
2. In the same console: `pip3.10 install --user flask pandas requests pyarrow`
   (match the Python version you pick in step 3; Flask and pandas are usually already installed).
3. **Web** tab, **Add a new web app**, choose **Manual configuration** and the same Python version.
4. Set **Source code** and **Working directory** to `/home/YOURUSERNAME/nfl-app`.
5. Click the **WSGI configuration file** link and replace its contents with:
   ```python
   import sys
   path = '/home/YOURUSERNAME/nfl-app'
   if path not in sys.path:
       sys.path.insert(0, path)
   from app import app as application
   ```
6. In **Static files** add URL `/static/` with directory `/home/YOURUSERNAME/nfl-app/static`.
7. Click **Reload**. Your site is at `https://YOURUSERNAME.pythonanywhere.com`.

### Keeping data fresh on PythonAnywhere
`refresh.sh` downloads the latest play-by-play (installing `pyarrow` if needed) and then touches the
WSGI file, which makes PythonAnywhere reload the site. It runs as a daily task on the **Tasks** tab:
`bash /home/benjimeier/nfl-app/refresh.sh`. Its output is in the task's log file on that tab.
If you rename the web app, update the `WSGI=` line at the top of `refresh.sh`.

### Game-day score refresh
`python quick_refresh.py` re-downloads only the scores-and-lines file, so finals show within minutes
instead of the next morning. It does nothing outside game time (30 minutes before a kickoff to 5 hours
after), rewrites files only when something changed, keeps any line the source has blanked, and never
touches the track record or play-by-play. A failed download changes nothing. Pages pick up the new
files by themselves, and This week reloads itself every 5 minutes while games are on. It shares a lock
with the daily refresh, so the two never write at once.
- Always-on task (best): `python3.13 /home/benjimeier/nfl-app/quick_refresh.py --loop` (checks every 10 minutes).
  Restart it after a release so it runs the new code.
- Or a scheduled task set to Hourly: `python3.13 /home/benjimeier/nfl-app/quick_refresh.py`.

### Live scores (The Odds API)
Each pass of `quick_refresh.py --loop` also runs `live_scores.update()`. It calls The Odds API's NFL scores
endpoint (1 credit a call) only while a game is in progress, spaces calls so the credits last through every
game minute left in the month (never closer than 10 minutes), and never spends the last 25 of the 500 free
monthly credits. It checks both the provider's `x-requests-remaining` header and its own count in
`nfl-app-state/odds_api_usage.json`. On any failure it writes nothing, and pages fall back to nflverse; a live
score older than 30 minutes is ignored, and an nflverse final always wins. The track record only uses nflverse.
The key is read from `ODDS_API_KEY` or `/home/benjimeier/nfl-app-state/odds_api_key` and is never printed.
`python3.13 live_scores.py --status` shows the budget. On a bigger plan, raise `MONTHLY_CREDITS`.

### Live track record
After the data download, `refresh.sh` runs `python track_record.py`. It saves our spread, total and
the book's line for every game that hasn't kicked off yet to `nfl-app-state/track_record.csv` beside
the app folder (on PythonAnywhere `/home/benjimeier/nfl-app-state/`, so releases and rollbacks can't
replace it), and grades
saved games once they're final. A row keeps updating until 10 minutes before kickoff and is never changed after that.
A game that started before it was saved is skipped, not backfilled. `python track_record.py --summary`
prints the record. Games saved on a line the source last showed more than 24 hours earlier are
graded but counted apart from the record. **Never delete this file**: it's the only proof of what we said before kickoff,
and it can't be rebuilt. `NFL_APP_STATE` overrides the folder (same as the visit counter) and
`TRACK_RECORD_PATH` the file. If an older `data/track_record.csv` exists and the state file doesn't,
the first run copies it over.

Saving is safe: each save writes a temp file, checks it, keeps a dated copy of the old file in
`nfl-app-state/track_record_backups/`, then swaps the new one in. A save never drops a saved game.
If the file is damaged, missing while dated copies exist, or has lost games that its newest copy
has, the run writes nothing, exits with code 2 and logs why in `nfl-app-state/track_record_problems.log`.
Only one run works at a time; a run that waits more than 10 minutes for another gives up, writes
nothing, logs it and exits with code 3. The rest of the daily refresh carries on either way. To recover, check the newest file in `track_record_backups/`
and copy it back as `track_record.csv`.

## Visit counter (private)
The site keeps running totals of page views per day (Eastern), by page and by where visitors came from, in
`~/nfl-app-state/visits.sqlite3`, next to the app folder rather than in it. It stores no IP addresses, cookies,
user agents or full referring links, uses no outside service, and shows nothing on the site. Crawlers, link previews and our own release checks aren't counted.
Read it in a PythonAnywhere console:
```
cd ~/nfl-app && python3.13 visits.py            # last 7 days; --days 30, or --json for reports
```
"Entries" are views that didn't come from one of our own pages, so they're roughly visits. To see exactly what a
TikTok post brings in, link to it as `https://nflapp-benjimeier.pythonanywhere.com/?utm_source=tiktok`; visits
from TikTok without the tag still show as `tiktok` when the app passes the referring site along.
Because the file is outside `~/nfl-app`, releases and rollbacks never move or reset it. Sources are limited to a
known list (tiktok, instagram, google, ...) plus `direct`, `internal` and `other`.

## How the numbers work
- **Weaknesses** are categories where the team ranks in the bottom third of the league
  (always at least its 3 worst). **Strengths** are top-third categories.
- **EPA** (expected points added) measures how much each play helped; above 0 is good for an offense.
- **Weather** is the game-time reading from the official game book. Dome or closed-roof games count
  as Indoors. Early in a season most games are warm, so the team page also shows last season
  combined, for cold, wind and snow samples.
- **Predictions** start from the league's average points per game, then add each team's scoring above or below
  average, the opponent's points allowed above or below average, 1 point each way for home field, and a weather
  adjustment. Early in a season the team numbers lean on half of last season's until a team has about 4 games.
  Win chance assumes real results land within about 13.5 points of the prediction. It knows nothing about injuries.
- **Game weather** uses the live forecast when the game is within 8 days, otherwise the stadium's typical
  temperature and wind for that month from past games. Domes and retractable roofs count as Indoors.
- **Opponent-adjusted** EPA takes out how good each opponent was on the other side of the ball, measured on that
  opponent's other games and pulled toward average until it has a few games of data.
- **Zones**: deep passes travel 15+ yards in the air; left and right are from the offense's view. Run gaps are
  end (outside), tackle, guard and middle.
- Stats are regular season only; the playoff schedule and predictions use regular-season numbers.
