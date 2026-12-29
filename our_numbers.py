"""Our spread and total for the app's pages, from the tested model in line_model.py.

The record shown beside these numbers (settings.MODEL_TEST) was measured on this model, so every page
that shows "our number" should get it from here.
"""
import functools
import glob
import os

import pandas as pd

import line_model as lm

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _stamp():
    """Changes whenever the daily refresh rewrites the files the model reads."""
    files = glob.glob(os.path.join(DATA_DIR, "pbp_*.csv.gz")) + [
        os.path.join(DATA_DIR, n) for n in ("lines_history.csv.gz", "forecast.json")]
    return tuple(sorted((os.path.basename(f), os.path.getmtime(f)) for f in files if os.path.exists(f)))


@functools.lru_cache(maxsize=1)
def _inputs(stamp):
    pbp, games = lm._app_inputs()
    return games, lm.team_games(pbp, games)


@functools.lru_cache(maxsize=16)
def _ratings(stamp, season, asof):
    _, tg = _inputs(stamp)
    return lm.ratings(tg, pd.Timestamp(asof), season)


def _result(f, spread_line, total_line):
    p = lm.predict(f, spread_line, total_line)
    return dict(margin=p["margin"], total=p["total"], p_home=p["home_win_prob"], features=f,
                spread_line=spread_line if pd.notna(spread_line) else None,
                total_line=total_line if pd.notna(total_line) else None)


def available():
    """False until the daily refresh has written the closing-lines file the model reads."""
    return os.path.exists(os.path.join(DATA_DIR, "lines_history.csv.gz"))


def _no_history(stamp, season, week):
    """True for the first week of the data: no earlier game to rate either team from."""
    games, tg = _inputs(stamp)
    wk = games[(games["season"] == season) & (games["week"] == week)]
    if wk.empty:
        return False
    # The schedule reaches back further than the play-by-play, so look for rows that have play stats.
    return not ((tg["date"] < pd.to_datetime(wk["gameday"]).min()) & tg["epa"].notna()).any()


@functools.lru_cache(maxsize=8)
def _week(stamp, season, week):
    if not available():
        return {}
    games, _ = _inputs(stamp)
    wk = games[(games["season"] == season) & (games["week"] == week)]
    if wk.empty or _no_history(stamp, season, week):
        return {}
    qb = lm.usual_qbs(games[games["gameday"] <= wk["gameday"].max()])
    wk = wk.join(qb, on="game_id")
    r = _ratings(stamp, season, str(pd.to_datetime(wk["gameday"]).min().date()))
    return {(row["away_team"], row["home_team"]): _result(lm.game_features(row, r), row.get("spread_line"),
                                                          row.get("total_line"))
            for _, row in wk.iterrows()}


def week(season, week):
    """Our number for every game in a week, keyed by (away, home). Uses only games before that week."""
    return _week(_stamp(), int(season), int(week))


def _scheduled_neutral(season, week, home, away):
    games, _ = _inputs(_stamp())
    g = games[(games["season"] == season) & (games["week"] == week) & (games["home_team"] == home)
              & (games["away_team"] == away)]
    return bool(not g.empty and (g["location"] == "Neutral").any())


def game(season, home, away, week=None, neutral=False):
    """Our number for one game: the scheduled game when week is given, otherwise a what-if as of today.

    None when the lines file hasn't been downloaded yet.
    """
    if not available():
        return None
    home, away = lm.TEAM_FIX.get(home, home), lm.TEAM_FIX.get(away, away)
    if week is not None:
        if _no_history(_stamp(), int(season), int(week)):
            return None  # a number made from later games would be hindsight
        found = _week(_stamp(), int(season), int(week)).get((away, home))
        # The saved weekly number already knows where the game is played. Use it whenever the page asks about
        # the game as scheduled (a neutral-site game such as the Super Bowl included), so a game page always
        # matches its graded Record row. Only a "what if it were neutral" for a home game is worked out fresh.
        if found and neutral == _scheduled_neutral(int(season), int(week), home, away):
            return found
    stamp = _stamp()
    games, tg = _inputs(stamp)
    played = tg[tg["season"] == season]
    asof = (played["date"].max() + pd.Timedelta(days=1)) if not played.empty else pd.Timestamp.now()
    r = _ratings(stamp, season, str(asof.date()))
    row = dict(home_team=home, away_team=away, location="Neutral" if neutral else "Home")
    if not neutral:  # score a what-if under the home stadium's roof, as recorded at its last home game
        past = games[(games["home_team"] == home) & (games["location"] == "Home") & games["roof"].notna()]
        if not past.empty:
            roof = past.sort_values("gameday")["roof"].iloc[-1]
            if roof != "open":  # an open retractable roof was a game-day choice
                row["roof"] = roof
    return _result(lm.game_features(row, r), None, None)


# Plain-language groups for "what moves our number".
_GROUPS = {
    "margin": [("Team strength (points, EPA, success rate, passing, running)",
                ["m_pts", "m_epa", "m_sr", "m_pass_epa", "m_rush_epa"]),
               ("Neutral site", ["neutral"]), ("Rest", ["rest_diff"]),
               ("Quarterback change", ["h_qbchg", "a_qbchg"]), ("Division game", ["div_game"])],
    "total": [("Both offenses against both defenses", ["t_pts", "t_epa", "t_sr", "t_pass_epa", "t_rush_epa"]),
              ("League scoring level", ["ic_pts"]), ("Dome, wind and cold", ["dome", "wind_x", "cold_x"]),
              ("Quarterback change", ["h_qbchg", "a_qbchg"]), ("Division game", ["div_game"])],
}


def explain(result):
    """How much each group of inputs adds to our margin (home minus away) and total, in points."""
    if not result:
        return None
    w = lm.weights()
    f = result["features"]
    out = {}
    for part in ("margin", "total"):
        coef = w[part]["coef"]
        rows = [("Starting point" if part == "total" else "Home field and baseline", float(w[part]["intercept"]))]
        for label, keys in _GROUPS[part]:
            rows.append((label, sum(coef.get(k, 0.0) * f.get(k, 0.0) for k in keys)))
        out[part] = rows
    return out
