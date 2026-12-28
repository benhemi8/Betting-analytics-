"""Eagle Eye: the team's simulation model for prime-time games.

    python eagle_eye.py          # save or refresh the run for every upcoming prime-time game
    python eagle_eye.py --show   # print what is saved

How it works
- For each prime-time game (kickoff 7 PM Eastern or later), our model in line_model.py gives a margin
  and a total. Eagle Eye plays the game RUNS (10,000) times: each run draws a margin and a total around
  our numbers with the spreads the model was measured at (margin_sd from line_model.json, TOTAL_SD
  below), turns them into a whole-number score for each team, and counts what happened.
- Runs are seeded from the game, the model version and our two numbers, so the same inputs always give
  the same 10,000 results. The seed is saved with each game.
- A game's run is refreshed until FREEZE (10 minutes) before kickoff. After that it is never
  rewritten: a saved game past its freeze time is skipped, whatever else changes.
- Results live in nfl-app-state/eagle_eye.json beside the app folder (the same folder as the track
  record), so releases and rollbacks don't replace them. EAGLE_EYE_PATH overrides the file.
- This file never reads or writes the track record.

Honest limits: the model behind these runs did not beat the closing line in testing (settings.MODEL_TEST),
so a simulated spread or win chance is a description of our model, not a pick or a value bet.
"""
import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import line_model as lm

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
EASTERN = ZoneInfo("America/New_York")
UTC = datetime.timezone.utc

NAME = "Eagle Eye"
RUNS = 10_000
# Spread of totals around our number. Our totals missed by 10.47 points on average in testing
# (research/RESULTS.md); for a normal spread the standard deviation is that times sqrt(pi/2).
TOTAL_SD = 13.1
PRIME_HOUR = 19                     # kickoff at or after 7 PM Eastern counts as prime time
FREEZE = datetime.timedelta(minutes=10)
HORIZON = datetime.timedelta(days=8)  # run games kicking off within this long
FORMAT = 1


def _resolve_path():
    if os.environ.get("EAGLE_EYE_PATH"):
        return os.environ["EAGLE_EYE_PATH"]
    state = os.environ.get("NFL_APP_STATE") or os.path.join(os.path.dirname(HERE), "nfl-app-state")
    return os.path.join(state, "eagle_eye.json")


PATH = _resolve_path()


def _now():
    return datetime.datetime.now(UTC)


def _iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s):
    return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def model_version():
    h = hashlib.sha256()
    for name in ("line_model.py", "line_model.json"):
        with open(os.path.join(HERE, name), "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:10]


def margin_sd():
    return float(lm.weights()["margin_sd"])


# ---------- which games ----------

def prime_time_games(sched):
    """Rows of the schedule that kick off at 7 PM Eastern or later, with kickoff_utc added."""
    rows = []
    for r in sched.itertuples():
        try:
            local = datetime.datetime.strptime(f"{r.gameday} {r.gametime}", "%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            continue
        if local.hour >= PRIME_HOUR:
            rows.append(dict(game_id=r.game_id, season=int(r.season), week=int(r.week),
                             home=r.home_team, away=r.away_team,
                             kickoff_utc=local.replace(tzinfo=EASTERN).astimezone(UTC)))
    return rows


def _schedule():
    return pd.read_csv(os.path.join(DATA_DIR, "schedule.csv"))


# ---------- the simulation ----------

def seed_for(game_id, version, margin, total):
    key = f"{game_id}|{version}|{margin:.2f}|{total:.2f}"
    return int(hashlib.sha256(key.encode()).hexdigest()[:12], 16)


def _pct(x):
    return round(100.0 * float(x), 1)


def simulate(margin, total, seed, runs=RUNS, m_sd=None, t_sd=TOTAL_SD):
    """Play one game `runs` times around our margin (home minus away) and total. Same seed, same result."""
    m_sd = margin_sd() if m_sd is None else m_sd
    rng = np.random.default_rng(seed)
    m = rng.normal(margin, m_sd, runs)
    t = rng.normal(total, t_sd, runs)
    home = np.clip(np.rint((t + m) / 2), 0, None).astype(int)
    away = np.clip(np.rint((t - m) / 2), 0, None).astype(int)
    diff, tot = home - away, home + away
    edges = [(None, -8, "away8"), (-7, -4, "away4"), (-3, -1, "away1"), (0, 0, "tie"),
             (1, 3, "home1"), (4, 7, "home4"), (8, None, "home8")]
    buckets = {}
    for lo, hi, key in edges:
        ok = np.ones(runs, bool)
        if lo is not None:
            ok &= diff >= lo
        if hi is not None:
            ok &= diff <= hi
        buckets[key] = _pct(ok.mean())
    def q(a):
        return [int(v) for v in np.percentile(a, [10, 50, 90], method="lower")]

    mean_margin = float(diff.mean())
    return dict(
        runs=runs, seed=int(seed),
        sim_margin=round(mean_margin, 1),
        sim_spread=round(mean_margin * 2) / 2,   # same sign as the book's spread_line: home margin, half points
        sim_total=round(float(tot.mean()) * 2) / 2,
        # A tie after 60 minutes goes to overtime, treated as a coin flip; tie is the regulation tie share.
        home_win=_pct((diff > 0).mean() + (diff == 0).mean() / 2),
        away_win=_pct((diff < 0).mean() + (diff == 0).mean() / 2), tie=_pct((diff == 0).mean()),
        home_score=q(home), away_score=q(away), total_range=q(tot),
        margin_buckets=buckets,
    )


def run_game(g, pred, version, now):
    """One saved record: the game, our numbers, the book's lines at the time, and the 10,000 runs."""
    margin, total = float(pred["margin"]), float(pred["total"])
    seed = seed_for(g["game_id"], version, margin, total)
    rec = dict(game_id=g["game_id"], season=g["season"], week=g["week"], home=g["home"], away=g["away"],
               kickoff_utc=_iso(g["kickoff_utc"]), saved_utc=_iso(now), model_version=version, format=FORMAT,
               our_margin=round(margin, 2), our_total=round(total, 2),
               spread_line=_num(pred.get("spread_line")), total_line=_num(pred.get("total_line")))
    rec.update(simulate(margin, total, seed))
    return rec


def _num(v):
    return None if v is None or pd.isna(v) else float(v)


# ---------- saved file ----------

def load(path=None):
    """Saved games keyed by game_id. A missing file is empty; a damaged one raises."""
    path = path or PATH
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        d = json.load(f)
    games = d.get("games", {})
    if not isinstance(games, dict):
        raise ValueError("eagle eye file is damaged")
    return games


def save(games, path=None):
    path = path or PATH
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(dict(format=FORMAT, games=games), f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    json.load(open(tmp))  # never swap in a file that doesn't read back
    os.replace(tmp, path)


def frozen(rec, now):
    return _parse(rec["kickoff_utc"]) - FREEZE <= now


@contextlib.contextmanager
def _lock(path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def update(now=None, sched=None, pbp=None, games=None, path=None):
    """Save or refresh runs for prime-time games not yet frozen. Returns the game_ids written."""
    now = now or _now()
    path = path or PATH
    sched = _schedule() if sched is None else sched
    todo = [g for g in prime_time_games(sched)
            if g["kickoff_utc"] - FREEZE > now and g["kickoff_utc"] - now <= HORIZON]
    if not todo:
        return []
    with _lock(path):
        saved = load(path)
        todo = [g for g in todo if not (g["game_id"] in saved and frozen(saved[g["game_id"]], now))]
        if not todo:
            return []
        if pbp is None or games is None:
            pbp, games = lm._app_inputs()
        version, written = model_version(), []
        for (season, week) in sorted({(g["season"], g["week"]) for g in todo}):
            preds = {p["game_id"]: p for p in lm.week_predictions(season, week, pbp, games)}
            for g in todo:
                if (g["season"], g["week"]) == (season, week) and g["game_id"] in preds:
                    saved[g["game_id"]] = run_game(g, preds[g["game_id"]], version, now)
                    written.append(g["game_id"])
        if written:
            save(saved, path)
    return written


# ---------- for the page ----------

def view(now=None, path=None, preview=None):
    """(upcoming, past) records for the page. Upcoming prime-time games not saved yet are run on the fly
    by `preview(game) -> pred or None` and marked preview=True (shown, never saved here)."""
    now = now or _now()
    saved = load(path)
    out = []
    for rec in saved.values():
        r = dict(rec, preview=False, is_frozen=frozen(rec, now))
        out.append(r)
    if preview is not None:
        try:
            sched = _schedule()
        except OSError:
            sched = None
        if sched is not None:
            version = model_version()
            for g in prime_time_games(sched):
                if g["game_id"] in saved or not (now < g["kickoff_utc"] - FREEZE and g["kickoff_utc"] - now <= HORIZON):
                    continue
                pred = preview(g)
                if pred:
                    out.append(dict(run_game(g, pred, version, now), preview=True, is_frozen=False))
    out.sort(key=lambda r: (r["kickoff_utc"], r["game_id"]))
    kicked = [r for r in out if _parse(r["kickoff_utc"]) <= now]
    upcoming = [r for r in out if _parse(r["kickoff_utc"]) > now]
    return upcoming, kicked[::-1]


# ---------- grading (read only: the saved runs are never rewritten) ----------

TEST_PATH = os.path.join(HERE, "eagle_eye_test.json")


def finals(sched):
    """{game_id: (home_score, away_score)} for games nflverse lists as final."""
    if sched is None or sched.empty or "home_score" not in sched:
        return {}
    done = sched.dropna(subset=["home_score", "away_score"])
    return {r.game_id: (int(r.home_score), int(r.away_score)) for r in done.itertuples()}


def bucket(margin):
    """Which of the seven margin_buckets a home-minus-away margin falls in."""
    if margin >= 8:
        return "home8"
    if margin >= 4:
        return "home4"
    if margin >= 1:
        return "home1"
    if margin == 0:
        return "tie"
    if margin >= -3:
        return "away1"
    return "away4" if margin >= -7 else "away8"


def grade(rec, final):
    """How one frozen run turned out. final is (home_score, away_score) or None while the game isn't final.
    'fav' is the side Eagle Eye gave the better win chance (None at exactly 50%); 'book_fav' is the side
    the book's spread favored when the run was saved (None for a pick'em or no line)."""
    home, away = rec["home"], rec["away"]
    fav = home if rec["home_win"] > 50 else away if rec["home_win"] < 50 else None
    line = rec.get("spread_line")
    book_fav = None if not line else (home if line > 0 else away)
    out = dict(fav=fav, fav_pct=max(rec["home_win"], rec["away_win"]), book_fav=book_fav, final=None)
    if final is None:
        return out
    hs, as_ = final
    margin, total = hs - as_, hs + as_
    winner = home if margin > 0 else away if margin < 0 else None
    lo, hi = rec["total_range"][0], rec["total_range"][2]
    out.update(final=(hs, as_), margin=margin, total=total, winner=winner,
               fav_right=None if winner is None or fav is None else fav == winner,
               book_right=None if winner is None or book_fav is None else book_fav == winner,
               in_range=lo <= total <= hi, bucket=bucket(margin),
               bucket_pct=rec["margin_buckets"][bucket(margin)])
    return out


def saved_before_freeze(rec):
    """True when the run was saved at least FREEZE before kickoff (a damaged or hand-edited file can't sneak in)."""
    try:
        return _parse(rec["saved_utc"]) <= _parse(rec["kickoff_utc"]) - FREEZE
    except (KeyError, TypeError, ValueError):
        return False


def ledger(past, final_scores):
    """The live record from frozen runs only: graded rows (newest first) and the tally."""
    rows, tally = [], dict(games=0, pending=0, decided=0, fav_won=0, book_games=0, book_won=0, in_range=0)
    for rec in past:
        if rec.get("preview") or not rec.get("is_frozen") or not saved_before_freeze(rec):
            continue  # never count a run that wasn't saved and frozen before kickoff
        g = grade(rec, final_scores.get(rec["game_id"]))
        rows.append(dict(rec, grade=g))
        if g["final"] is None:
            tally["pending"] += 1
            continue
        tally["games"] += 1
        tally["in_range"] += g["in_range"]
        if g["fav_right"] is not None:
            tally["decided"] += 1
            tally["fav_won"] += g["fav_right"]
        if g["book_right"] is not None and g["fav_right"] is not None:  # the same games on both sides
            tally["book_games"] += 1
            tally["book_won"] += g["book_right"]
    return rows, tally


_test_cache = {}


def tests(path=None):
    """The re-run of past games (research/eagle_eye_backtest.py). Tests, never the live record."""
    path = path or TEST_PATH
    stamp = os.path.getmtime(path) if os.path.exists(path) else None
    if stamp is None:
        return None
    if _test_cache.get(path, (None,))[0] != stamp:
        with open(path) as f:
            _test_cache[path] = (stamp, json.load(f))
    return _test_cache[path][1]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args(argv)
    if args.show:
        for gid, r in sorted(load().items()):
            print(gid, r["kickoff_utc"], "spread", r["sim_spread"], "total", r["sim_total"],
                  "home win", r["home_win"], "saved", r["saved_utc"])
        return 0
    written = update()
    print(f"{NAME}: {len(written)} game(s) run {RUNS:,} times: {', '.join(written) or 'none due'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
