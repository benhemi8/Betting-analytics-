"""Betting lines and injury reports, read from the files update_data.py saves in data/.

Lines are one consensus closing line per game from nflverse (not per sportsbook).
spread_line is the home team's expected margin: +3 means the home team is a 3-point favorite.
Odds are American style (-110, +150).
"""
import functools
import os

import numpy as np
import pandas as pd

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

# Statuses that mean a player is not expected to play, or might not.
GAME_STATUS_ORDER = ["Out", "Doubtful", "Questionable"]


def _mtime(name):
    path = os.path.join(DATA_DIR, name)
    return os.path.getmtime(path) if os.path.exists(path) else 0


def implied_prob(american):
    """Win probability implied by American odds, before removing the bookmaker's margin."""
    if american is None or pd.isna(american) or american == 0:
        return None
    a = float(american)
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


def no_vig(odds_a, odds_b):
    """Fair probabilities for a two-way market, with the bookmaker's margin taken out.

    Returns (prob_a, prob_b, margin) or None when either side is missing.
    """
    pa, pb = implied_prob(odds_a), implied_prob(odds_b)
    if pa is None or pb is None:
        return None
    total = pa + pb
    return pa / total, pb / total, total - 1


@functools.lru_cache(maxsize=2)
def _lines(_stamp):
    path = os.path.join(DATA_DIR, "lines_history.csv.gz")
    if not os.path.exists(path):
        return pd.DataFrame()
    d = pd.read_csv(path)
    played = d["result"].notna() & d["spread_line"].notna()
    # Home team covered / push / did not cover, and over / push / under, for graded games.
    d.loc[played, "home_cover"] = np.sign(d["result"] - d["spread_line"])
    d.loc[played & d["total_line"].notna(), "over"] = np.sign(d["total"] - d["total_line"])
    return d


def lines():
    """Every game since 1999 with its closing spread, total and moneylines.

    Extra columns for played games: home_cover and over, each 1 (yes), 0 (push) or -1 (no).
    """
    return _lines(_mtime("lines_history.csv.gz"))


def game_line(game_id):
    """Closing line for one game as a dict, with no-vig moneyline win chances where available."""
    d = lines()
    if d.empty:
        return None
    row = d[d["game_id"] == game_id]
    if row.empty:
        return None
    r = row.iloc[0].to_dict()
    fair = no_vig(r.get("home_moneyline"), r.get("away_moneyline"))
    if fair:
        r["home_win_prob"], r["away_win_prob"], r["moneyline_margin"] = fair
    return r


@functools.lru_cache(maxsize=2)
def _injuries(_stamp):
    path = os.path.join(DATA_DIR, "injuries.csv.gz")
    return pd.read_csv(path) if os.path.exists(path) else pd.DataFrame()


def injuries():
    """All saved injury report rows (one per player per report week)."""
    return _injuries(_mtime("injuries.csv.gz"))


def team_injuries(team, season, week=None, statuses=GAME_STATUS_ORDER):
    """A team's injury report for one week (latest available if week is None).

    By default only players with a game status (Out, Doubtful, Questionable), worst first.
    Pass statuses=None to include players who were only limited in practice.
    """
    d = injuries()
    if d.empty:
        return d
    d = d[(d["team"] == team) & (d["season"] == season)]
    if d.empty:
        return d
    week = int(d["week"].max()) if week is None else week
    d = d[d["week"] == week].copy()
    if statuses is not None:
        d = d[d["report_status"].isin(statuses)]
    rank = {s: i for i, s in enumerate(GAME_STATUS_ORDER)}
    d["_rank"] = d["report_status"].map(rank).fillna(len(rank))
    return d.sort_values(["_rank", "position", "full_name"]).drop(columns="_rank")
