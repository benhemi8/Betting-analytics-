"""How each team plays by situation: down and distance, quarter, and score.

Every split works for offense (the team has the ball) or defense (the team is defending), and can leave out
garbage time. Plays are runs and passes (including sacks and scrambles), the same plays nfl_stats uses.

Garbage time: a play where the team with the ball had under a 5% or over a 95% chance to win (nflverse `wp`),
in other words the game was all but decided. Change GARBAGE_WP to move the cutoff.
"""
from functools import lru_cache

import numpy as np
import pandas as pd

from nfl_stats import TEAMS, load_pbp

GARBAGE_WP = 0.05  # plays with win probability below this, or above 1 minus this, are garbage time
SIDES = ("offense", "defense")

# The order each split's buckets are shown in.
SPLITS = {
    "down": ["1st down", "2nd & short (1-3)", "2nd & medium (4-7)", "2nd & long (8+)",
             "3rd & short (1-3)", "3rd & medium (4-6)", "3rd & long (7+)", "4th down"],
    "quarter": ["1st quarter", "2nd quarter", "3rd quarter", "4th quarter", "Overtime"],
    "score": ["Down 9+", "Down 1-8", "Tied", "Up 1-8", "Up 9+"],
}
SPLIT_LABELS = {"down": "Down and distance", "quarter": "Quarter", "score": "Score"}

# Columns in the output, for the page designer: (key, label, higher is better for the offense)
STATS = [
    ("plays", "Plays", None),
    ("epa", "EPA per play", True),
    ("success", "Success rate", True),
    ("yards", "Yards per play", True),
    ("conv", "First down or TD rate", True),
    ("pass_rate", "Pass rate", None),
]


def is_garbage(wp, cutoff=GARBAGE_WP):
    """True where the game was all but decided. Plays with no win probability are kept (not garbage)."""
    wp = pd.to_numeric(wp, errors="coerce")
    return (wp < cutoff) | (wp > 1 - cutoff)


def down_bucket(down, togo):
    if down == 1:
        return "1st down"
    if down == 4:
        return "4th down"
    if down in (2, 3):
        n = "2nd" if down == 2 else "3rd"
        medium_max = 7 if down == 2 else 6
        if togo <= 3:
            return f"{n} & short (1-3)"
        if togo <= medium_max:
            return f"{n} & medium (4-{medium_max})"
        return f"{n} & long ({medium_max + 1}+)"
    return None


def score_bucket(lead):
    """Score from the point of view of the team the split is for (positive = that team is ahead)."""
    if pd.isna(lead):
        return None
    if lead == 0:
        return "Tied"
    if lead > 0:
        return "Up 1-8" if lead <= 8 else "Up 9+"
    return "Down 1-8" if lead >= -8 else "Down 9+"


def quarter_bucket(qtr):
    return {1: "1st quarter", 2: "2nd quarter", 3: "3rd quarter", 4: "4th quarter"}.get(qtr, "Overtime" if qtr and qtr >= 5 else None)


def tag_plays(df):
    """Scrimmage plays with a bucket for each split. `lead` is the offense's lead before the snap."""
    p = df[df["play_type"].isin(["pass", "run"]) & df["posteam"].notna()].copy()
    p["garbage"] = is_garbage(p["wp"])
    p["down_split"] = [down_bucket(d, t) for d, t in zip(p["down"], p["ydstogo"])]
    p["quarter_split"] = p["qtr"].map(quarter_bucket)
    p["off_lead"] = p["score_differential"]
    p["conv"] = ((p["first_down"] == 1) | ((p["touchdown"] == 1) & (p["td_team"] == p["posteam"]))).astype(int)
    return p


def _summarize(plays, team_col, bucket_col):
    g = plays.groupby([team_col, bucket_col])
    out = pd.DataFrame({
        "plays": g.size(),
        "epa": g["epa"].mean(),
        "success": g["success"].mean(),
        "yards": g["yards_gained"].mean(),
        "conv": g["conv"].mean(),
        "pass_rate": g["pass"].mean(),
    })
    out.index.names = ["team", "bucket"]
    return out.reset_index()


@lru_cache(maxsize=8)
def splits(season, exclude_garbage=True):
    """Every team's situation splits, offense and defense, as one long table.

    One row per team, side, split and bucket, with columns:
        team, side ('offense'/'defense'), split ('down'/'quarter'/'score'), bucket (label, see SPLITS),
        plays, epa, success, yards, conv, pass_rate,
        rank (1 = best of 32 by EPA per play; for defense, lowest EPA allowed is best),
        league_epa, league_success, league_yards, league_conv, league_pass_rate (all plays league-wide).
    Score buckets are from the team's own point of view on both sides.
    """
    p = tag_plays(load_pbp(season))
    if exclude_garbage:
        p = p[~p["garbage"]]
    frames = []
    for side in SIDES:
        team_col = "posteam" if side == "offense" else "defteam"
        q = p.copy()
        lead = q["off_lead"] if side == "offense" else -q["off_lead"]
        q["score_split"] = lead.map(score_bucket)
        for split in SPLITS:
            col = f"{split}_split"
            s = _summarize(q.dropna(subset=[col]), team_col, col)
            s = s[s["team"].isin(TEAMS)]
            lg = q.dropna(subset=[col]).groupby(col).agg(
                league_epa=("epa", "mean"), league_success=("success", "mean"), league_yards=("yards_gained", "mean"),
                league_conv=("conv", "mean"), league_pass_rate=("pass", "mean"))
            s = s.merge(lg, left_on="bucket", right_index=True, how="left")
            s["rank"] = s.groupby("bucket")["epa"].rank(ascending=(side == "defense"), method="min").astype("Int64")
            s.insert(1, "side", side)
            s.insert(2, "split", split)
            frames.append(s)
    out = pd.concat(frames, ignore_index=True)
    order = {b: i for buckets in SPLITS.values() for i, b in enumerate(buckets)}
    out["_o"] = out["bucket"].map(order)
    return out.sort_values(["team", "side", "split", "_o"]).drop(columns="_o").reset_index(drop=True)


def team_splits(season, team, side="offense", exclude_garbage=True):
    """One team's splits for one side, grouped for a page: {split: [row dict, ...]} in display order.

    Buckets with no plays are included with plays=0 and empty stats, so every team shows the same rows.
    """
    s = splits(season, exclude_garbage)
    s = s[(s["team"] == team) & (s["side"] == side)]
    result = {}
    for split, buckets in SPLITS.items():
        rows = s[s["split"] == split].set_index("bucket")
        result[split] = [dict(bucket=b, **(rows.loc[b].drop(["team", "side", "split"]).to_dict()
                                           if b in rows.index else dict(plays=0)))
                         for b in buckets]
    return result


def garbage_share(season):
    """Share of each team's offensive plays that fall in garbage time (useful as a page footnote)."""
    p = tag_plays(load_pbp(season))
    return p.groupby("posteam")["garbage"].mean().reindex(sorted(TEAMS)).replace({np.nan: None})
