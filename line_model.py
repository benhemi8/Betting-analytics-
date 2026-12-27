"""Spread and total model: our own number for each game, to compare with the closing line.

How it works
1. Team ratings. For every week, fit opponent-adjusted offense and defense ratings for five stats
   (points, EPA per play, success rate, pass EPA, run EPA) from the games played before that week.
   Recent games count more (half-life HALF_LIFE_DAYS) and each season boundary multiplies the weight
   of older games by SEASON_CARRY, so last year still matters in September but fades fast.
2. Game features. Home ratings minus away ratings (for the margin) or their sum (for the total),
   plus neutral site, rest, division game, weather, and whether either team starts a different
   quarterback from its usual one (the biggest injury signal we can measure for free).
3. A linear model turns features into a home margin and a total. Its weights live in
   line_model.json and were fit on 2011-2022 only. research/backtest.py rebuilds them and tests
   on 2023 onward, which the weights never saw.

Honest note (research/RESULTS.md): on 2023-2026 the closing line was more accurate than this model,
for spreads and totals. Treat the model as a second opinion with a track record, not as picks.
"""
import functools
import json
import math
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
WEIGHTS_PATH = os.path.join(HERE, "line_model.json")

METRICS = ["pts", "epa", "sr", "pass_epa", "rush_epa"]
HALF_LIFE_DAYS = 150     # picked on 2020-2022 from 45 / 90 / 150 / 250
SEASON_CARRY = 0.6       # picked on 2020-2022 from 0.3 / 0.6 / 0.85
WINDOW_DAYS = 800        # look back about two seasons
RIDGE_ALPHA = 4.0
TEAM_FIX = {"OAK": "LV", "SD": "LAC", "STL": "LA"}


def fix_teams(df, cols=("home_team", "away_team")):
    df = df.copy()
    for c in cols:
        if c in df:
            df[c] = df[c].replace(TEAM_FIX)
    return df


# ---------- 1. per team-game stats ----------

def team_games(pbp, games):
    """One row per team per game: points and offensive play stats.

    pbp: play-by-play with game_id, posteam, defteam, play_type, epa, success, pass, rush.
    games: lines_history-style rows with game_id, gameday, season, home/away team and scores.
    """
    p = pbp[pbp["play_type"].isin(["pass", "run"]) & pbp["epa"].notna() & pbp["posteam"].notna()]
    p = p.assign(pass_epa=p["epa"].where(p["pass"] == 1), rush_epa=p["epa"].where(p["rush"] == 1))
    stats = (p.groupby(["game_id", "posteam"])
              .agg(epa=("epa", "mean"), sr=("success", "mean"),
                   pass_epa=("pass_epa", "mean"), rush_epa=("rush_epa", "mean"))
              .reset_index())
    g = fix_teams(games)
    g = g[g["home_score"].notna()]
    sides = []
    for us, them, pts, is_home in (("home_team", "away_team", "home_score", True),
                                   ("away_team", "home_team", "away_score", False)):
        s = g[["game_id", "season", "gameday", us, them, pts, "location"]].rename(
            columns={us: "posteam", them: "defteam", pts: "pts"})
        s["home"] = ((s["location"] == "Home") & is_home).astype(int)
        sides.append(s.drop(columns="location"))
    tg = pd.concat(sides).merge(stats, on=["game_id", "posteam"], how="left")
    tg["date"] = pd.to_datetime(tg["gameday"])
    return tg


# ---------- 2. ratings ----------

def _fit(h, metric, asof, season, teams):
    h = h[h[metric].notna()]
    n = len(teams)
    idx = {t: i for i, t in enumerate(teams)}
    age = (asof - h["date"]).dt.days.to_numpy()
    w = 0.5 ** (age / HALF_LIFE_DAYS) * SEASON_CARRY ** (season - h["season"].to_numpy())
    X = np.zeros((len(h), 2 * n + 2))
    rows = np.arange(len(h))
    X[rows, [idx[t] for t in h["posteam"]]] = 1
    X[rows, [n + idx[t] for t in h["defteam"]]] = 1
    X[:, 2 * n] = h["home"].to_numpy()
    X[:, 2 * n + 1] = 1.0                                   # intercept, not shrunk
    pen = np.r_[np.full(2 * n + 1, RIDGE_ALPHA), 0.0]
    Xw = X * w[:, None]
    beta = np.linalg.solve(X.T @ Xw + np.diag(pen), Xw.T @ h[metric].to_numpy())
    return beta[:n], beta[n:2 * n], beta[2 * n + 1]


def ratings(tg, asof, season):
    """Ratings as of a date, from games before it. Returns {metric: (off dict, def dict, league avg)}.

    off: how much more the team gains than average. def: how much more it allows than average.
    """
    asof = pd.Timestamp(asof)
    h = tg[(tg["date"] < asof) & (tg["date"] >= asof - pd.Timedelta(days=WINDOW_DAYS))]
    teams = sorted(set(h["posteam"]) | set(h["defteam"]))
    out = {}
    for m in METRICS:
        off, dfn, ic = _fit(h, m, asof, season, teams)
        out[m] = (dict(zip(teams, off)), dict(zip(teams, dfn)), float(ic))
    return out


# ---------- 3. features ----------

def usual_qbs(games):
    """For each game and side, whether the starting QB differs from the team's most common starter
    over its previous 4 games. Returns a DataFrame indexed by game_id with h_qbchg and a_qbchg."""
    g = fix_teams(games).sort_values(["gameday", "game_id"])
    long = pd.concat([
        g[["game_id", "gameday", "home_team", "home_qb_name"]].set_axis(["game_id", "gameday", "team", "qb"], axis=1).assign(side="h"),
        g[["game_id", "gameday", "away_team", "away_qb_name"]].set_axis(["game_id", "gameday", "team", "qb"], axis=1).assign(side="a"),
    ]).sort_values(["gameday", "game_id"]).reset_index(drop=True)
    flags = np.zeros(len(long), dtype=int)
    for _, grp in long.groupby("team"):
        prev = []
        for i, q in zip(grp.index, grp["qb"]):
            recent = [x for x in prev[-4:] if isinstance(x, str)]
            if recent and isinstance(q, str):
                usual = pd.Series(recent).mode().iloc[0]
                flags[i] = int(q != usual)
            prev.append(q)
    long["chg"] = flags
    w = long.pivot_table(index="game_id", columns="side", values="chg", aggfunc="max").fillna(0)
    return w.rename(columns={"h": "h_qbchg", "a": "a_qbchg"})


# Home teams with a retractable roof. nflverse leaves the roof blank until the game is played; the
# app treats these as closed (venues.RETRACTABLE), and so does the model.
RETRACTABLE_HOME = {"ARI", "ATL", "DAL", "HOU", "IND"}


def _mtime(path):
    return os.path.getmtime(path) if os.path.exists(path) else 0


@functools.lru_cache(maxsize=2)
def _forecasts(_stamp):
    path = os.path.join(HERE, "data", "forecast.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def forecasts():
    return _forecasts(_mtime(os.path.join(HERE, "data", "forecast.json")))


def _blank(v):
    return v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and not v.strip())


def game_conditions(row):
    """Roof, temperature and wind to score a game with.

    Played games use what nflverse recorded (that is what the backtest used). For games not played
    yet, nflverse leaves these blank, so: a blank roof at a retractable-roof home stadium counts as
    closed, and blank temperature or wind come from the forecast in data/forecast.json when there
    is one. Anything still blank falls back to the defaults in game_features (55F, 8 mph).
    """
    roof, temp, wind = row.get("roof"), row.get("temp"), row.get("wind")
    unplayed = _blank(row.get("result")) and _blank(row.get("home_score"))
    if _blank(roof) and row.get("location") != "Neutral" and \
            TEAM_FIX.get(row.get("home_team"), row.get("home_team")) in RETRACTABLE_HOME:
        roof = "closed"
    if unplayed and (_blank(temp) or _blank(wind)):
        fc = forecasts().get(row.get("game_id")) or {}
        if _blank(temp) and fc.get("temp") is not None:
            temp = float(fc["temp"])
        if _blank(wind) and fc.get("wind") is not None:
            wind = float(fc["wind"])
    return str(roof), temp, wind


def game_features(row, r):
    """Feature dict for one game row (lines_history columns plus h_qbchg / a_qbchg) and ratings r."""
    h, a = TEAM_FIX.get(row["home_team"], row["home_team"]), TEAM_FIX.get(row["away_team"], row["away_team"])
    f = {}
    for m in METRICS:
        off, dfn, ic = r[m]
        ho, hd, ao, ad = off.get(h, 0.0), dfn.get(h, 0.0), off.get(a, 0.0), dfn.get(a, 0.0)
        f[f"m_{m}"] = (ho + ad) - (ao + hd)       # expected edge of home over away
        f[f"t_{m}"] = ho + ad + ao + hd           # both offenses vs both defenses
        f[f"ic_{m}"] = ic
    roof, temp, wind = game_conditions(row)
    dome = int(roof in ("dome", "closed"))
    f["neutral"] = int(row.get("location") == "Neutral")
    hr, ar = row.get("home_rest"), row.get("away_rest")
    f["rest_diff"] = float(np.clip((hr if pd.notna(hr) else 7) - (ar if pd.notna(ar) else 7), -7, 7))
    f["div_game"] = int(row.get("div_game") or 0)
    f["dome"] = dome
    f["wind_x"] = 0.0 if dome else float(wind if pd.notna(wind) else 8.0)
    f["cold_x"] = 0.0 if dome else float(max(0.0, 45 - (temp if pd.notna(temp) else 55)))
    f["h_qbchg"] = int(row.get("h_qbchg") or 0)
    f["a_qbchg"] = int(row.get("a_qbchg") or 0)
    return f


MARGIN_X = [f"m_{m}" for m in METRICS] + ["neutral", "rest_diff", "h_qbchg", "a_qbchg", "div_game"]
TOTAL_X = [f"t_{m}" for m in METRICS] + ["ic_pts", "dome", "wind_x", "cold_x", "h_qbchg", "a_qbchg", "div_game"]


# ---------- 4. prediction ----------

@functools.lru_cache(maxsize=1)
def weights():
    with open(WEIGHTS_PATH) as f:
        return json.load(f)


def _apply(part, f):
    return float(part["intercept"] + sum(part["coef"][k] * f[k] for k in part["coef"]))


def predict(features, spread_line=None, total_line=None):
    """Our margin (home minus away) and total for one game, and how they compare with the line.

    blend_* lean on the line, the way the 2011-2022 fit says to weight it against our number.
    """
    w = weights()
    margin = _apply(w["margin"], features)
    total = _apply(w["total"], features)
    out = dict(margin=margin, total=total,
               home_win_prob=0.5 * (1 + math.erf(margin / (w["margin_sd"] * math.sqrt(2)))))
    if spread_line is not None and pd.notna(spread_line):
        b = w["margin_blend"]
        out["spread_edge"] = margin - float(spread_line)
        out["blend_margin"] = float(b["intercept"] + b["line"] * spread_line + b["model"] * margin)
    if total_line is not None and pd.notna(total_line):
        b = w["total_blend"]
        out["total_edge"] = total - float(total_line)
        out["blend_total"] = float(b["intercept"] + b["line"] * total_line + b["model"] * total)
    return out


# ---------- 5. using the app's own data files ----------

def _app_inputs():
    import glob
    import market
    files = sorted(glob.glob(os.path.join(HERE, "data", "pbp_*.csv.gz")))
    cols = ["game_id", "posteam", "defteam", "play_type", "epa", "success", "pass", "rush"]
    pbp = pd.concat(pd.read_csv(f, usecols=cols) for f in files) if files else pd.DataFrame(columns=cols)
    games = fix_teams(market.lines().copy())   # market.lines() is cached: never change it in place
    return pbp, games


def week_predictions(season, week, pbp=None, games=None):
    """Our number for every game in a week, with the closing (or current) line beside it.

    Uses only games played before the week's first kickoff, so a past week shows what we would
    have said at the time.
    """
    if pbp is None or games is None:
        pbp, games = _app_inputs()
    wk = games[(games["season"] == season) & (games["week"] == week)]
    if wk.empty:
        return []
    qb = usual_qbs(games[games["gameday"] <= wk["gameday"].max()])
    wk = wk.join(qb, on="game_id")
    r = ratings(team_games(pbp, games), pd.to_datetime(wk["gameday"]).min(), season)
    out = []
    for _, row in wk.iterrows():
        p = predict(game_features(row, r), row.get("spread_line"), row.get("total_line"))
        out.append(dict(game_id=row["game_id"], home=row["home_team"], away=row["away_team"],
                        spread_line=row.get("spread_line"), total_line=row.get("total_line"),
                        final_margin=row.get("result"), final_total=row.get("total"), **p))
    return out
