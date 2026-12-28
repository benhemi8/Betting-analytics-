"""Data for the game terminal (the matchup page): the field map and its drill-downs.

The field shows, for one offense against one defense, every pass zone (deep/short by left/middle/right)
and run gap: how the defense ranks there (nfl_stats.team_zones, 1 = best defense), how often this
offense goes there, and who gets the ball. Everything comes from the play-by-play the app already has.
"""
import functools

import pandas as pd

import nfl_stats as ns
import our_numbers as our


def _zone(a, b):
    return f"{a} {b}".capitalize() if isinstance(b, str) else str(a).capitalize()


@functools.lru_cache(maxsize=4)
def _usage(season, _stamp):
    """Targets by (offense, pass zone, receiver) and carries by (offense, run gap, rusher)."""
    df = ns.load_pbp(season)
    plays = df[df["play_type"].isin(["pass", "run"])]
    p = plays[(plays["pass"] == 1) & plays["pass_length"].notna() & plays["pass_location"].notna()
              & plays["receiver_player_name"].notna()].copy()
    p["zone"] = [_zone(a, b) for a, b in zip(p["pass_length"], p["pass_location"])]
    p["receiving_yards"] = p["receiving_yards"].fillna(0)
    targets = (p.groupby(["posteam", "zone", "receiver_player_name"])
               .agg(tgt=("pass", "size"), rec=("complete_pass", "sum"), yds=("receiving_yards", "sum"),
                    td=("pass_touchdown", "sum")).reset_index())
    r = plays[(plays["rush"] == 1) & plays["run_location"].notna() & plays["rusher_player_name"].notna()].copy()
    r["zone"] = [_zone(a, b) for a, b in zip(r["run_location"], r["run_gap"])]
    r["rushing_yards"] = r["rushing_yards"].fillna(0)
    carries = (r.groupby(["posteam", "zone", "rusher_player_name"])
               .agg(car=("rush", "size"), yds=("rushing_yards", "sum"), td=("rush_touchdown", "sum")).reset_index())
    return targets, carries


def usage(season):
    return _usage(season, our._stamp())


def _rank(v):
    return None if v is None or pd.isna(v) else int(v)


def offense_map(season, off, deff, top=4):
    """Every pass zone and run gap for `off` against `deff`.

    Each cell: zone, kind, rank (defense, 1 best, None without plays), yds (allowed per play), n (plays the
    defense faced there), vol (this offense's plays there), share (of its charted throws or runs) and the
    players who get the ball there, most used first.
    """
    zones = ns.team_zones(season, deff)
    targets, carries = usage(season)
    t = targets[targets["posteam"] == off]
    c = carries[carries["posteam"] == off]
    total_t, total_c = int(t["tgt"].sum()), int(c["car"].sum())

    def cells(rows, kind, df, count, total):
        out = []
        for z in rows:
            mine = df[df["zone"] == z["zone"]].sort_values(count, ascending=False)
            vol = int(mine[count].sum())
            players = []
            for x in mine.head(top).itertuples():
                n = int(getattr(x, count))
                d = dict(name=x.receiver_player_name if kind == "pass" else x.rusher_player_name,
                         n=n, yds=int(x.yds), td=int(x.td), share=n / vol if vol else 0.0)
                if kind == "pass":
                    d["rec"] = int(x.rec)
                else:
                    d["ypc"] = round(x.yds / n, 1) if n else 0.0
                players.append(d)
            out.append(dict(zone=z["zone"], kind=kind, rank=_rank(z.get("rank")), n=int(z.get("n") or 0),
                            yds=None if pd.isna(z.get("yds", float("nan"))) else round(float(z["yds"]), 1),
                            vol=vol, share=vol / total if total else 0.0, players=players))
        return out

    return dict(off=off, deff=deff, n_teams=zones.get("n_teams", 32),
                passing=cells(zones["passing"], "pass", t, "tgt", total_t),
                running=cells(zones["running"], "run", c, "car", total_c), throws=total_t, runs=total_c)


def pick_zone(cells, wanted=None, min_vol=10):
    """The zone the visitor asked for, else the defense's worst-ranked zone this offense uses at least min_vol times."""
    by_name = {c["zone"]: c for c in cells}
    if wanted in by_name:
        return by_name[wanted]
    used = [c for c in cells if c["rank"] and c["vol"] >= min_vol] or [c for c in cells if c["rank"]] or cells
    return max(used, key=lambda c: (c["rank"] or 0, c["vol"]))


def heat(rank, n=32):
    """Fill strength 0-1 for a zone: brighter where the defense ranks worse."""
    if not rank:
        return 0.0
    a = 0.05 + 0.9 * ((rank - 1) / max(n - 1, 1)) ** 1.6
    # Text turns dark from rank 19 (templates use rank > 18). Around that switch neither light nor dark
    # text reaches 4.5:1 on the mixed colour, so the fill skips the middle band: up to 0.33 with light
    # text, 0.53 and up with dark text.
    a = max(a, 0.53) if rank > 18 else min(a, 0.33)
    return round(a, 2)


def form(season, team, last=5):
    g = ns.games(season)
    rows = g[g["team"] == team].sort_values("week").tail(last)
    return rows[["week", "pf", "pa", "result", "opponent"]].to_dict("records")


def implied_home(home_ml, away_ml):
    """The books' win chance for the home team from the two moneylines, with the vig taken out. None without both."""
    def p(ml):
        ml = float(ml)
        return -ml / (-ml + 100) if ml < 0 else 100 / (ml + 100)
    try:
        if pd.isna(home_ml) or pd.isna(away_ml):
            return None
        h, a = p(home_ml), p(away_ml)
    except (TypeError, ValueError):
        return None
    return h / (h + a)
