"""In-game scores from The Odds API, on a hard monthly credit budget, with nflverse as the fallback.

    python live_scores.py            # one check (does nothing unless a game is in progress)
    python live_scores.py --status   # print the credit budget, never the key

quick_refresh.py calls update() on every pass of its loop. Rules:
- Only calls while a game is in progress (kickoff to 4 hours after, and nflverse has no final score yet).
- Book lines (odds_lines.py) share the same credits and usage file. Their unspent monthly share
  (LINES_SHARE) is kept out of this plan, so score checks never count on credits lines may need.
- One call costs 1 credit (live and upcoming games only, no daysFrom). It never spends below RESERVE: it
  stops when The Odds API's own x-requests-remaining header, or our own count for the calendar month,
  says fewer than RESERVE credits are left of MONTHLY_CREDITS.
- Calls are spaced so the credits left last through every game minute left this month, and never closer
  than MIN_INTERVAL.
- Any failure (no key, network, bad reply, low credits) writes nothing new; pages then use nflverse alone.
  A live score older than STALE_AFTER is ignored by pages.
- The key comes from the ODDS_API_KEY environment variable or nfl-app-state/odds_api_key. It is sent only as
  a request parameter and is never printed, logged, saved elsewhere or committed. Error messages leave out
  the URL, which would contain it.
- Never touches the track record (which is graded only from nflverse finals).
Terms: The Odds API allows showing its data on a website, including commercial use, but not reselling or
re-serving it as a raw feed. Attribution isn't required; pages credit it anyway.
"""
import argparse
import datetime
import json
import os
import sys

import pandas as pd
import requests

import schedule as sc
from nfl_stats import TEAMS

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
STATE_DIR = os.environ.get("NFL_APP_STATE") or os.path.join(os.path.dirname(HERE), "nfl-app-state")
KEY_FILE = "odds_api_key"
USAGE_FILE = "odds_api_usage.json"
OUT_FILE = "live_scores.json"
URL = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/scores/"

MONTHLY_CREDITS = 500     # the free plan; raise this if the plan is upgraded
RESERVE = 25              # never spend the last 25
LINES_SHARE = 150         # credits a month set aside for book lines (odds_lines.py); kept out of this plan
MIN_INTERVAL = datetime.timedelta(minutes=10)
GAME_LENGTH = datetime.timedelta(hours=4)
STALE_AFTER = datetime.timedelta(minutes=30)
UTC = datetime.timezone.utc
NAME_TO_ABBR = {name: abbr for abbr, (name, _) in TEAMS.items()}


def _now():
    return datetime.datetime.now(UTC)


def _iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s):
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def api_key():
    """The key, or None. Never print it."""
    key = os.environ.get("ODDS_API_KEY", "").strip()
    if key:
        return key
    path = os.path.join(STATE_DIR, KEY_FILE)
    try:
        with open(path) as f:
            return f.read().strip() or None
    except OSError:
        return None


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def load_usage(now=None):
    """Our own count of calls this calendar month, plus the last x-requests-remaining we saw."""
    month = (now or _now()).astimezone(UTC).strftime("%Y-%m")
    try:
        with open(os.path.join(STATE_DIR, USAGE_FILE)) as f:
            u = json.load(f)
    except (OSError, ValueError):
        u = {}
    if u.get("month") != month:
        # New month: start our count again and forget the provider's old count (its next reply tells us anew).
        u = dict(month=month, calls=0, remaining=None, last_call_utc=u.get("last_call_utc"),
                 lines_credits=0, lines_last_call_utc=u.get("lines_last_call_utc"))
    return u


def credits_left(usage):
    """Credits left this month: the lower of the provider's count (when we have one) and ours."""
    ours = MONTHLY_CREDITS - int(usage.get("calls") or 0)
    theirs = usage.get("remaining")
    return min(ours, int(theirs)) if theirs is not None else ours


def lines_share_left(usage):
    """Credits of this month's book-lines share (odds_lines.py) not spent yet."""
    return max(0, LINES_SHARE - int(usage.get("lines_credits") or 0))


def _in_progress(sched, now):
    """Schedule rows that kicked off within GAME_LENGTH and have no nflverse final score yet."""
    out = []
    for r in sched.to_dict("records"):
        ko = sc.kickoff_time(r)
        if ko is not None and ko <= now <= ko + GAME_LENGTH and pd.isna(r.get("home_score")):
            out.append(r)
    return out


def game_minutes_left(sched, now):
    """Minutes of game time (kickoff to +4 h, overlaps merged) from now to the end of the calendar month."""
    end = (now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
           + datetime.timedelta(days=32)).replace(day=1)
    spans = []
    for r in sched.to_dict("records"):
        ko = sc.kickoff_time(r)
        if ko is None:
            continue
        a, b = max(ko, now), min(ko + GAME_LENGTH, end)
        if a < b:
            spans.append((a, b))
    total, cur = 0.0, None
    for a, b in sorted(spans):
        if cur and a <= cur[1]:
            cur = (cur[0], max(cur[1], b))
        else:
            if cur:
                total += (cur[1] - cur[0]).total_seconds() / 60
            cur = (a, b)
    if cur:
        total += (cur[1] - cur[0]).total_seconds() / 60
    return total


def interval(sched, now, usage):
    """How long to wait between calls so the spendable credits cover every game minute left this month.

    The unspent part of the book-lines share is not spendable here, so lines and scores never compete.
    """
    spendable = credits_left(usage) - RESERVE - lines_share_left(usage)
    if spendable <= 0:
        return None
    minutes = game_minutes_left(sched, now)
    return max(MIN_INTERVAL, datetime.timedelta(minutes=minutes / spendable))


def should_call(sched, now, usage):
    """(True, "") when a call is allowed now, else (False, reason)."""
    if not _in_progress(sched, now):
        return False, "no game in progress"
    wait = interval(sched, now, usage)
    if wait is None:
        return False, f"credit budget reached ({credits_left(usage)} left, keeping {RESERVE})"
    last = _parse(usage.get("last_call_utc")) if usage.get("last_call_utc") else None
    if last and now - last < wait:
        return False, f"next call in {int((wait - (now - last)).total_seconds() // 60) + 1} min"
    return True, ""


def match_games(events, sched):
    """{game_id: score dict} for Odds API events that match a scheduled game (same teams, within a day)."""
    out = {}
    rows = sched.to_dict("records")
    for e in events or []:
        home, away = NAME_TO_ABBR.get(e.get("home_team")), NAME_TO_ABBR.get(e.get("away_team"))
        start = _parse(e.get("commence_time"))
        scores = {s.get("name"): s.get("score") for s in (e.get("scores") or [])}
        if not (home and away and start) or e.get("home_team") not in scores or e.get("away_team") not in scores:
            continue
        for r in rows:
            ko = sc.kickoff_time(r)
            if r.get("home_team") == home and r.get("away_team") == away and ko and abs(ko - start) <= datetime.timedelta(days=1):
                try:
                    out[r["game_id"]] = dict(home_score=int(scores[e["home_team"]]), away_score=int(scores[e["away_team"]]),
                                             completed=bool(e.get("completed")), last_update=e.get("last_update"))
                except (TypeError, ValueError):
                    pass
                break
    return out


def update(sched=None, now=None, get=None):
    """One budgeted check. Returns a short status line (never containing the key)."""
    now = now or _now()
    if sched is None:
        sched = sc.schedule()
    usage = load_usage(now)
    ok, why = should_call(sched, now, usage)
    if not ok:
        return f"live scores: skipped ({why})"
    key = api_key()
    if not key:
        return "live scores: skipped (no API key)"
    usage["calls"] = int(usage.get("calls") or 0) + 1  # counted before the call, so a crash can't undercount
    usage["last_call_utc"] = _iso(now)
    _write_json(os.path.join(STATE_DIR, USAGE_FILE), usage)
    try:
        resp = (get or requests.get)(URL, params={"apiKey": key, "dateFormat": "iso"}, timeout=20)
    except Exception as e:  # noqa: BLE001 - the exception text can include the URL with the key, so leave it out
        return f"live scores: request failed ({type(e).__name__}); using nflverse only"
    remaining = resp.headers.get("x-requests-remaining")
    if remaining is not None:
        try:
            usage["remaining"] = int(float(remaining))
            _write_json(os.path.join(STATE_DIR, USAGE_FILE), usage)
        except ValueError:
            pass
    if resp.status_code != 200:
        return f"live scores: HTTP {resp.status_code}; using nflverse only"
    try:
        games = match_games(resp.json(), sched)
    except ValueError:
        return "live scores: reply was not JSON; using nflverse only"
    _write_json(os.path.join(DATA_DIR, OUT_FILE), dict(fetched_utc=_iso(now), source="The Odds API", games=games))
    return f"live scores: saved {len(games)} games ({usage.get('remaining', '?')} credits left)"


def load(now=None):
    """Fresh live scores for pages: {game_id: score dict}, or {} if missing or older than STALE_AFTER."""
    try:
        with open(os.path.join(DATA_DIR, OUT_FILE)) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    fetched = _parse(d.get("fetched_utc"))
    if not fetched or (now or _now()) - fetched > STALE_AFTER:
        return {}
    games = d.get("games") or {}
    for g in games.values():
        g["fetched_utc"] = d["fetched_utc"]
    return games


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args(argv)
    if args.status:
        usage = load_usage()
        print(dict(key_present=bool(api_key()), month=usage["month"], calls_this_month=usage["calls"],
                   provider_remaining=usage.get("remaining"), lines_credits=int(usage.get("lines_credits") or 0),
                   spendable=credits_left(usage) - RESERVE - lines_share_left(usage)))
        return 0
    print(update())
    return 0


if __name__ == "__main__":
    sys.exit(main())
