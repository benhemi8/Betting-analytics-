"""Book lines from The Odds API for upcoming games that nflverse hasn't posted a line for yet.

    python odds_lines.py            # one check (does nothing unless a game is missing its line)
    python odds_lines.py --status   # print what this month's line calls have spent, never the key

nflverse posts lines for next week's games late (week 18 had none on Dec 30), so the board and the
matchup page showed blank spread, total and moneyline cells. This fills only those blanks:
- nflverse stays the source whenever it has a line. The Odds API only fills fields nflverse left empty,
  only for games not played yet, and the track record still grades against nflverse lines only.
- A call is made only when an unplayed game kicking off in the next LOOKAHEAD (14 days) has no nflverse spread,
  total or moneyline, and at most once every LINE_INTERVAL.
- One call asks for 3 markets (moneyline, spread, total) in the US region, so it costs 3 credits.
- Credits come from the same monthly pool as live scores (same usage file, same RESERVE). Lines may
  spend at most LINES_MONTHLY_CAP credits a month, and live_scores.py keeps that unspent share out of
  its own plan, so lines can never eat the credits live scores counts on.
- The line shown is the most common one across US books (the median breaks ties), and prices are the
  median price across books, so one odd book can't move it.
- Any failure (no key, network, bad reply, budget reached) writes nothing new and never raises. A
  good reply is merged into the saved file, so a game it leaves out keeps the line saved earlier.
  Each game keeps its own fetch time, and pages ignore a game's line once it is older than MAX_AGE.
- The key is sent only as a request parameter and never printed, logged or saved elsewhere.
"""
import argparse
import datetime
import json
import os
import statistics
import sys
from collections import Counter

import pandas as pd
import requests

import live_scores as ls

URL = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds/"
OUT_FILE = "odds_lines.json"
MARKETS = "h2h,spreads,totals"
COST = 3                  # credits per call: 3 markets x 1 region
LINES_MONTHLY_CAP = ls.LINES_SHARE  # most credits lines may use in a calendar month (150 of the 500 free)
LINE_INTERVAL = datetime.timedelta(hours=6)
LOOKAHEAD = datetime.timedelta(days=14)
MAX_AGE = datetime.timedelta(days=3)
SOURCE = "The Odds API"
FIELDS = ("spread_line", "total_line", "home_moneyline", "away_moneyline",
          "home_spread_odds", "away_spread_odds", "over_odds", "under_odds")
NEEDED = ("spread_line", "total_line", "home_moneyline", "away_moneyline")  # a blank here triggers a call
UTC = datetime.timezone.utc


def _blank(v):
    return v is None or (isinstance(v, float) and v != v) or (not isinstance(v, str) and pd.isna(v))


def games_missing_lines(sched, now):
    """Unplayed games kicking off between now and now + LOOKAHEAD with a blank spread, total or moneyline."""
    out = []
    for r in sched.to_dict("records"):
        ko = ls.sc.kickoff_time(r)
        if ko is None or not (now <= ko <= now + LOOKAHEAD) or not _blank(r.get("home_score")):
            continue
        if any(_blank(r.get(f)) for f in NEEDED):
            out.append(r)
    return out


def lines_credits_used(usage):
    return int(usage.get("lines_credits") or 0)


def should_call(sched, now, usage):
    """(True, "") when a call is allowed now, else (False, reason)."""
    if not games_missing_lines(sched, now):
        return False, "every upcoming game has a line"
    if lines_credits_used(usage) + COST > LINES_MONTHLY_CAP:
        return False, f"monthly line budget used ({lines_credits_used(usage)} of {LINES_MONTHLY_CAP} credits)"
    if ls.credits_left(usage) - COST < ls.RESERVE:
        return False, f"credit budget reached ({ls.credits_left(usage)} left, keeping {ls.RESERVE})"
    last = ls._parse(usage.get("lines_last_call_utc")) if usage.get("lines_last_call_utc") else None
    if last and now - last < LINE_INTERVAL:
        return False, f"next call in {int((LINE_INTERVAL - (now - last)).total_seconds() // 60) + 1} min"
    return True, ""


def _american_to_decimal(a):
    a = float(a)
    return 1 + a / 100 if a > 0 else 1 + 100 / -a


def _decimal_to_american(d):
    return int(round((d - 1) * 100)) if d >= 2 else int(round(-100 / (d - 1)))


def _price(p):
    """An American price as a float, or None when it isn't one (text, 0, between -100 and +100)."""
    try:
        p = float(p)
    except (TypeError, ValueError):
        return None
    return p if p == p and abs(p) >= 100 else None


def _median_price(prices):
    """Median of American prices, taken in decimal odds so -105 and +105 don't average to 0."""
    prices = [p for p in (_price(x) for x in prices) if p is not None]
    if not prices:
        return None
    return _decimal_to_american(statistics.median(_american_to_decimal(p) for p in prices))


def _common_point(points):
    """The most common line; on a tie, the tied line nearest the median."""
    if not points:
        return None
    counts = Counter(points)
    top = max(counts.values())
    tied = [p for p, c in counts.items() if c == top]
    med = statistics.median(points)
    return min(tied, key=lambda p: (abs(p - med), p))


def consensus(event):
    """One event's lines in nflverse terms (spread_line > 0 means the home team is favored), or {}."""
    home, away = event.get("home_team"), event.get("away_team")
    spreads, totals, ml = [], [], {home: [], away: []}
    for b in event.get("bookmakers") or []:
        for m in b.get("markets") or []:
            out = {o.get("name"): o for o in m.get("outcomes") or []}
            try:
                if m.get("key") == "spreads" and home in out and away in out:
                    spreads.append((-float(out[home]["point"]), out[home].get("price"), out[away].get("price")))
                elif m.get("key") == "totals" and "Over" in out and "Under" in out:
                    totals.append((float(out["Over"]["point"]), out["Over"].get("price"), out["Under"].get("price")))
                elif m.get("key") == "h2h" and home in out and away in out:
                    ml[home].append(out[home].get("price"))
                    ml[away].append(out[away].get("price"))
            except (KeyError, TypeError, ValueError):
                continue
    res = {}
    line = _common_point([s[0] for s in spreads])
    if line is not None:
        at = [s for s in spreads if s[0] == line]
        res.update(spread_line=line, home_spread_odds=_median_price([s[1] for s in at]),
                   away_spread_odds=_median_price([s[2] for s in at]))
    line = _common_point([t[0] for t in totals])
    if line is not None:
        at = [t for t in totals if t[0] == line]
        res.update(total_line=line, over_odds=_median_price([t[1] for t in at]),
                   under_odds=_median_price([t[2] for t in at]))
    if ml[home] and ml[away]:
        res.update(home_moneyline=_median_price(ml[home]), away_moneyline=_median_price(ml[away]))
    if res:
        res["books"] = len(event.get("bookmakers") or [])
    return res


def match_games(events, sched):
    """{game_id: lines} for events that match an unplayed scheduled game (same teams, within a day)."""
    out = {}
    rows = [r for r in sched.to_dict("records") if _blank(r.get("home_score"))]
    if not isinstance(events, list):  # e.g. a 200 reply that is an error object
        return out
    for e in events:
        if not isinstance(e, dict):
            continue
        home, away = ls.NAME_TO_ABBR.get(e.get("home_team")), ls.NAME_TO_ABBR.get(e.get("away_team"))
        start = ls._parse(e.get("commence_time"))
        if not (home and away and start):
            continue
        for r in rows:
            ko = ls.sc.kickoff_time(r)
            if r.get("home_team") == home and r.get("away_team") == away and ko and abs(ko - start) <= datetime.timedelta(days=1):
                try:
                    c = consensus(e)
                except (AttributeError, TypeError, ValueError, KeyError, ZeroDivisionError):
                    c = {}  # one malformed event is skipped; the rest are still used
                if c:
                    out[r["game_id"]] = c
                break
    return out


def update(sched=None, now=None, get=None):
    """One budgeted check. Returns a short status line (never containing the key)."""
    now = now or ls._now()
    if sched is None:
        sched = ls.sc.schedule()
    usage = ls.load_usage(now)
    ok, why = should_call(sched, now, usage)
    if not ok:
        return f"book lines: skipped ({why})"
    key = ls.api_key()
    if not key:
        return "book lines: skipped (no API key)"
    # Counted before the call, so a crash can't undercount. "calls" is the shared credit count.
    usage["calls"] = int(usage.get("calls") or 0) + COST
    usage["lines_credits"] = lines_credits_used(usage) + COST
    usage["lines_last_call_utc"] = ls._iso(now)
    ls._write_json(os.path.join(ls.STATE_DIR, ls.USAGE_FILE), usage)
    params = {"apiKey": key, "regions": "us", "markets": MARKETS, "oddsFormat": "american", "dateFormat": "iso",
              "commenceTimeFrom": ls._iso(now), "commenceTimeTo": ls._iso(now + LOOKAHEAD)}
    try:
        resp = (get or requests.get)(URL, params=params, timeout=20)
    except Exception as e:  # noqa: BLE001 - the exception text can include the URL with the key, so leave it out
        return f"book lines: request failed ({type(e).__name__})"
    remaining = resp.headers.get("x-requests-remaining")
    if remaining is not None:
        try:
            usage["remaining"] = int(float(remaining))
            ls._write_json(os.path.join(ls.STATE_DIR, ls.USAGE_FILE), usage)
        except ValueError:
            pass
    if resp.status_code != 200:
        return f"book lines: HTTP {resp.status_code}"
    try:
        body = resp.json()
    except ValueError:
        return "book lines: reply was not JSON"
    try:
        games = match_games(body, sched)
    except Exception as e:  # noqa: BLE001 - an odd reply writes nothing; it must not stop the refresh loop
        return f"book lines: reply could not be read ({type(e).__name__})"
    if not games:
        return f"book lines: no lines posted yet ({usage.get('remaining', '?')} credits left)"
    # Keep lines saved earlier for games this reply left out (books pulled the line, or a short reply),
    # the same "keep a line once seen" rule nflverse lines follow. Each game keeps its own fetch time.
    stamp = ls._iso(now)
    merged = _saved_games()
    merged.update({gid: dict(g, fetched_utc=stamp) for gid, g in games.items()})
    ls._write_json(os.path.join(ls.DATA_DIR, OUT_FILE), dict(fetched_utc=stamp, source=SOURCE, games=merged))
    return f"book lines: saved {len(games)} games ({usage.get('remaining', '?')} credits left)"


def _saved_games():
    """Every game in the saved file, each with its own fetched_utc (older files had one for the file)."""
    try:
        with open(os.path.join(ls.DATA_DIR, OUT_FILE)) as f:
            d = json.load(f)
        games = d.get("games") or {}
        return {gid: dict(g, fetched_utc=g.get("fetched_utc") or d.get("fetched_utc"))
                for gid, g in games.items() if isinstance(g, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def load(now=None):
    """Saved Odds API lines: {game_id: lines}, leaving out any game whose line is older than MAX_AGE."""
    now = now or ls._now()
    out = {}
    for gid, g in _saved_games().items():
        fetched = ls._parse(g.get("fetched_utc")) if g.get("fetched_utc") else None
        if fetched and now - fetched <= MAX_AGE:
            out[gid] = g
    return out


def fill(row, saved):
    """The schedule row with blank line fields filled from saved Odds API lines (unplayed games only).

    Sets line_source and line_fetched_utc when anything was filled, so pages can say where it came from.
    """
    got = saved.get(row.get("game_id"))
    if not got or not _blank(row.get("home_score")):
        return row
    filled = {f: got[f] for f in FIELDS if _blank(row.get(f)) and got.get(f) is not None}
    if not filled:
        return row
    return dict(row, **filled, line_source=SOURCE, line_fetched_utc=got["fetched_utc"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args(argv)
    if args.status:
        usage = ls.load_usage()
        print(dict(key_present=bool(ls.api_key()), month=usage["month"], lines_credits=lines_credits_used(usage),
                   lines_cap=LINES_MONTHLY_CAP, last_call_utc=usage.get("lines_last_call_utc"),
                   credits_left=ls.credits_left(usage)))
        return 0
    print(update())
    return 0


if __name__ == "__main__":
    sys.exit(main())
