"""Light game-day refresh: re-download only the scores-and-lines file, so finals show within minutes.

    python quick_refresh.py            # one run: only does work around game time (see in_game_window)
    python quick_refresh.py --force    # one run, even outside game time
    python quick_refresh.py --loop     # keep running: one check every LOOP_MINUTES (for an always-on task)

What it does, and what it never does
- Downloads the nflverse games file and rewrites data/schedule.csv and data/lines_history.csv.gz,
  using the same rules as the daily refresh: a line the source has blanked is kept, never erased.
- A failed or odd-looking download changes nothing. Files are replaced in one step.
- Files are only rewritten when the scores or lines actually changed, so pages don't recompute for nothing.
- Never touches the track record, play-by-play, injuries, rosters or forecasts (the daily refresh does those).
- Pages pick up the new files on their own: the schedule and lines are cached by file time, so no reload is needed.
- Waits if the daily refresh is running (shared lock file), so the two never write at the same time.
Each pass also asks live_scores.py for in-game scores from The Odds API, on a hard monthly credit budget,
and odds_lines.py for book lines on upcoming games nflverse hasn't posted a line for (same budget).
Team records and stats still come from play-by-play, which the daily refresh updates.
"""
import argparse
import datetime
import fcntl
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

import pandas as pd

import schedule as sc
import update_data as u

EASTERN = ZoneInfo("America/New_York")
LOOP_MINUTES = 10
LOCK_NAME = ".refresh.lock"
COMPARE = ["game_id", "away_score", "home_score", "spread_line", "total_line", "away_moneyline",
           "home_moneyline", "away_spread_odds", "home_spread_odds", "over_odds", "under_odds", "gameday", "gametime"]


def in_game_window(sched, now):
    """True from 30 minutes before any kickoff until 5 hours after it."""
    return sc.in_game_window(sched, now)


def _saved_schedule():
    path = os.path.join(u.DATA_DIR, "schedule.csv")
    return pd.read_csv(path) if os.path.exists(path) else pd.DataFrame(columns=COMPARE)


def _changed(old, new):
    """True when scores, kickoff times or lines differ. Both sides go through CSV so types match."""
    import io
    cols = [c for c in COMPARE if c in old.columns and c in new.columns]
    norm = [pd.read_csv(io.StringIO(d[cols].to_csv(index=False))).sort_values("game_id").reset_index(drop=True)
            for d in (old, new)]
    return not norm[0].equals(norm[1])


def _has_current_season(sched, now):
    return "season" in sched.columns and (sched["season"] == u.current_season(now.date())).any()


def _seasons():
    on_disk = {int(f[4:8]) for f in os.listdir(u.DATA_DIR) if f.startswith("pbp_") and f[4:8].isdigit()}
    return sorted(on_disk) or [u.current_season()]


def _note_status(now):
    """Add the time of this refresh to status.json without touching the daily refresh's fields."""
    path = os.path.join(u.DATA_DIR, "status.json")
    try:
        with open(path) as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = {}
    status["scores_updated_utc"] = now.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(status, f, indent=1)
    os.replace(tmp, path)


def run_once(now=None, force=False):
    """One check. Returns "outside game time", "unchanged", "updated" or "download failed: ..."."""
    now = now or datetime.datetime.now(EASTERN)
    old = _saved_schedule()
    if not force and len(old) and not in_game_window(old, now) and _has_current_season(old, now):
        return "outside game time"  # (a schedule missing this season's games is always re-fetched)
    os.makedirs(u.DATA_DIR, exist_ok=True)
    with open(os.path.join(u.DATA_DIR, LOCK_NAME), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # waits while the daily refresh holds it
        try:
            g = u.download_games()
        except Exception as e:  # noqa: BLE001 - a bad download changes nothing
            return f"download failed: {e}"
        seasons = _seasons()
        preview = g[g["season"].isin(seasons) & g["game_type"].isin(u.SCHEDULE_TYPES)]
        if len(old) and not _changed(old, u.keep_known_lines(preview)):
            return "unchanged"
        u.write_schedule_files(g, seasons)
        _note_status(now)
    return "updated"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--loop", action="store_true")
    args = ap.parse_args(argv)
    while True:
        stamp = datetime.datetime.now(EASTERN).strftime("%Y-%m-%d %H:%M ET")
        result = run_once(force=args.force)
        print(f"{stamp} quick refresh: {result}", flush=True)
        if result == "updated":  # new lines or kickoff times: refresh any prime-time run that isn't frozen yet
            try:
                import eagle_eye
                print(f"{stamp} Eagle Eye: {len(eagle_eye.update())} game(s) rerun", flush=True)
            except Exception as e:  # noqa: BLE001 - the daily refresh runs it too
                print(f"{stamp} Eagle Eye: failed ({type(e).__name__})", flush=True)
        try:
            import live_scores
            print(f"{stamp} {live_scores.update()}", flush=True)  # budgeted; does nothing unless a game is on
        except Exception as e:  # noqa: BLE001 - live scores are extra; nflverse keeps the site right
            print(f"{stamp} live scores: failed ({type(e).__name__})", flush=True)
        try:
            import odds_lines
            print(f"{stamp} {odds_lines.update()}", flush=True)  # budgeted; does nothing unless a line is blank
        except Exception as e:  # noqa: BLE001 - extra lines only fill blanks; nflverse keeps the site right
            print(f"{stamp} book lines: failed ({type(e).__name__})", flush=True)
        if not args.loop:
            return 0
        time.sleep(LOOP_MINUTES * 60)


if __name__ == "__main__":
    sys.exit(main())
