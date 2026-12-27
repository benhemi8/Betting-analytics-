"""What each defense gives up to running backs, wide receivers and tight ends.

Positions come from the nflverse season roster (data/rosters.csv.gz, saved by update_data.py).
Fullbacks count as running backs. A touchdown counts for the position of the player who scored it, also
after a lateral or a fumble recovered by a teammate. Yards gained after a lateral are not counted at all (the slim
play-by-play files don't keep them); the catch or carry before the lateral keeps its own yards.
Plays are regular-season runs and passes that count (no penalties
that wiped out the play, no two-point tries), the same plays nfl_stats uses.

Per defense and position group, per game played:
    targets, catches, rec_yards, rush_att, rush_yards, yards (rec + rush), tds (receiving + rushing)
plus the season totals, a league rank for each per-game stat (1 = allows the least) and the league average.
"""
import os
from functools import lru_cache

import pandas as pd

from nfl_stats import DATA_DIR, TEAMS, load_pbp

GROUPS = ["RB", "WR", "TE"]
GROUP_LABELS = {"RB": "Running backs", "WR": "Wide receivers", "TE": "Tight ends"}
POSITION_GROUP = {"RB": "RB", "FB": "RB", "HB": "RB", "WR": "WR", "TE": "TE"}
# If fewer targets than this go to players listed as RB, WR or TE, the roster's position names have
# probably changed (say "WR" became "Wide Receiver"), so the numbers would be wrong zeros: treat as unavailable.
MIN_SKILL_SHARE = 0.9
# Every position name the roster is expected to use. A target or carry by a player listed under any other name
# (say "FB" renamed to "Fullback") means a rename we don't understand, so the numbers are treated as unavailable
# instead of letting those plays drop out quietly. The share guard above can't catch a small group like fullbacks.
OTHER_POSITIONS = {"QB", "OL", "T", "G", "C", "OT", "OG", "DL", "DE", "DT", "NT", "LB", "ILB", "OLB", "MLB",
                   "DB", "CB", "S", "FS", "SS", "SAF", "K", "P", "LS"}
PER_GAME = ["targets", "catches", "rec_yards", "rush_att", "rush_yards", "yards", "tds"]
STAT_LABELS = {"targets": "Targets", "catches": "Catches", "rec_yards": "Receiving yards", "rush_att": "Carries",
               "rush_yards": "Rushing yards", "yards": "Total yards", "tds": "Touchdowns"}


def _mtime(name):
    path = os.path.join(DATA_DIR, name)
    return os.path.getmtime(path) if os.path.exists(path) else 0


@lru_cache(maxsize=2)
def _rosters(_stamp):
    path = os.path.join(DATA_DIR, "rosters.csv.gz")
    return pd.read_csv(path) if os.path.exists(path) else pd.DataFrame(columns=["season", "gsis_id", "position"])


def positions(season):
    """gsis_id -> position group for one season: RB / WR / TE, "other" for a known non-skill position
    (QB, linemen, defense, specialists), or "unrecognized" for a position name we don't know."""
    r = _rosters(_mtime("rosters.csv.gz"))
    r = r[r["season"] == season].drop_duplicates("gsis_id", keep="last")
    pos = r.set_index("gsis_id")["position"]
    group = pos.map(POSITION_GROUP)
    group = group.where(group.notna(), pos.where(~pos.isin(OTHER_POSITIONS), "other").map(
        lambda x: "other" if x == "other" else "unrecognized"))
    return group


def player_plays(df, season):
    """One row per target or carry: defteam, game_id, group, and what happened."""
    p = df[df["play_type"].isin(["pass", "run"]) & df["down"].notna() & df["defteam"].notna()]
    pos = positions(season)
    rec = p[p["receiver_player_id"].notna() & (p["pass_attempt"] == 1) & (p["sack"] != 1)]
    rec = pd.DataFrame({
        "defteam": rec["defteam"], "game_id": rec["game_id"], "player_id": rec["receiver_player_id"],
        "targets": 1, "catches": (rec["complete_pass"] == 1).astype(int),
        "rec_yards": rec["receiving_yards"].fillna(0), "rush_att": 0, "rush_yards": 0.0, "tds": 0})
    run = p[p["rusher_player_id"].notna() & (p["rush"] == 1)]
    run = pd.DataFrame({
        "defteam": run["defteam"], "game_id": run["game_id"], "player_id": run["rusher_player_id"],
        "targets": 0, "catches": 0, "rec_yards": 0.0, "rush_att": 1, "rush_yards": run["rushing_yards"].fillna(0),
        "tds": 0})
    # Offensive touchdowns go to whoever scored, also after a lateral or a teammate's fumble recovery.
    td = p[(p["touchdown"] == 1) & (p["td_team"] == p["posteam"]) & p["td_player_id"].notna()]
    td = pd.DataFrame({
        "defteam": td["defteam"], "game_id": td["game_id"], "player_id": td["td_player_id"],
        "targets": 0, "catches": 0, "rec_yards": 0.0, "rush_att": 0, "rush_yards": 0.0, "tds": 1})
    out = pd.concat([rec, run, td], ignore_index=True)
    out["group"] = out["player_id"].map(pos).fillna("unknown")
    return out


@lru_cache(maxsize=8)
def allowed(season):
    """Long table: one row per defense and position group (RB, WR, TE).

    Columns: team, group, games, <stat>_total and <stat> (per game) for each of PER_GAME,
    <stat>_rank (1 = allows the least per game) and league_<stat> (average per game over all 32 defenses).
    Empty when there is no roster for the season yet, or when under MIN_SKILL_SHARE of targets go to a
    listed RB, WR or TE, so a page can say "not available" instead of showing zeros.
    """
    if positions(season).empty:
        return pd.DataFrame()
    df = load_pbp(season)
    plays = player_plays(df, season)
    share = skill_share(plays)
    if share is None or share < MIN_SKILL_SHARE or (plays["group"] == "unrecognized").any():
        return pd.DataFrame()
    games = df.dropna(subset=["defteam"]).groupby("defteam")["game_id"].nunique()
    plays = plays[plays["group"].isin(GROUPS) & plays["defteam"].isin(TEAMS)]
    plays["yards"] = plays["rec_yards"] + plays["rush_yards"]
    tot = plays.groupby(["defteam", "group"])[PER_GAME].sum()
    idx = pd.MultiIndex.from_product([sorted(TEAMS), GROUPS], names=["defteam", "group"])
    tot = tot.reindex(idx, fill_value=0).reset_index().rename(columns={"defteam": "team"})
    tot["games"] = tot["team"].map(games).fillna(0).astype(int)
    for s in PER_GAME:
        tot[f"{s}_total"] = tot[s]
        tot[s] = tot[s] / tot["games"].where(tot["games"] > 0)
        tot[f"{s}_rank"] = tot.groupby("group")[s].rank(ascending=True, method="min").astype("Int64")
        tot[f"league_{s}"] = tot.groupby("group")[s].transform("mean")
    return tot


def team_allowed(season, team):
    """One defense, ready for a page: {"RB": {...}, "WR": {...}, "TE": {...}} with the columns of allowed()."""
    a = allowed(season)
    if a.empty:
        return {}
    rows = a[a["team"] == team].set_index("group")
    return {g: rows.loc[g].to_dict() for g in GROUPS if g in rows.index}


def coverage(season):
    """Share of targets and carries whose player has a known position (should be close to 1.0)."""
    p = player_plays(load_pbp(season), season)
    return float((p["group"] != "unknown").mean()) if len(p) else None


def skill_share(plays):
    """Share of targets that went to a player listed as RB, WR or TE (normally above 99%)."""
    t = plays[plays["targets"] == 1]
    return float(t["group"].isin(GROUPS).mean()) if len(t) else None
