"""Does adding the weekly injury report (beyond the starting QB) improve the spread/total model?

    python research/injuries_test.py PBP_DIR INJ_DIR

PBP_DIR: nflverse play_by_play_<year>.parquet, 2010-2026.
INJ_DIR: nflverse injuries_<year>.parquet and snap_counts_<year>.parquet (snap counts start 2013)
         https://github.com/nflverse/nflverse-data/releases/tag/injuries and .../tag/snap_counts

Injury load for a team-week: for each player listed Out (weight 1), Doubtful (0.9) or Questionable
(0.25), take his average snap share over the team's previous 4 games, and add these up by
position group (OL, WR/TE/RB, DL, LB, DB, QB). A starter who is out counts about 1, a backup about 0.
Margin model gets home minus away load; total model gets the sum. Same splits as backtest.py, but
training starts 2014 (first season with a full year of snap counts before it). Writes
research/injuries_results.json.
"""
import glob
import json
import os
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression, RidgeCV

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import backtest as bt  # noqa: E402
import line_model as lm  # noqa: E402

STATUS_WEIGHT = {"Out": 1.0, "Doubtful": 0.9, "Questionable": 0.25}
GROUPS = ["ol", "skill", "dl", "lb", "db", "qb"]
POS_GROUP = {**dict.fromkeys(["T", "G", "C", "OT", "OG", "OL"], "ol"), **dict.fromkeys(["WR", "TE", "RB", "FB"], "skill"),
             **dict.fromkeys(["DE", "DT", "NT", "DL"], "dl"), **dict.fromkeys(["LB", "ILB", "OLB", "MLB"], "lb"),
             **dict.fromkeys(["CB", "S", "SS", "FS", "DB"], "db"), "QB": "qb"}
TEAM_FIX = {**lm.TEAM_FIX, "LAR": "LA", "JAC": "JAX"}


def name_key(s):
    return (s.fillna("").str.lower().str.replace(r"[^a-z]", "", regex=True)
             .str.replace(r"(jr|sr|ii|iii|iv)$", "", regex=True))


def injury_load(inj_dir):
    inj = pd.concat(pd.read_parquet(f) for f in glob.glob(os.path.join(inj_dir, "injuries_*.parquet")))
    snap = pd.concat(pd.read_parquet(f) for f in glob.glob(os.path.join(inj_dir, "snap_counts_*.parquet")))
    for d in (inj, snap):
        d["team"] = d["team"].replace(TEAM_FIX)
    inj["key"], snap["key"] = name_key(inj["full_name"]), name_key(snap["player"])
    snap["pct"] = np.maximum(snap["offense_pct"].fillna(0), snap["defense_pct"].fillna(0))
    snap = snap.sort_values(["season", "week"])
    rows = []
    for team, s in snap.groupby("team"):
        order = s.drop_duplicates("game_id")[["game_id", "season", "week"]].reset_index(drop=True)
        piv = s.pivot_table(index="game_id", columns="key", values="pct", aggfunc="max").reindex(order["game_id"]).fillna(0)
        use = piv.rolling(4, min_periods=1).mean().shift(1)          # usage entering each game
        use.index = pd.MultiIndex.from_frame(order[["season", "week"]])
        u = use.stack().rename("usage").reset_index()
        rows.append(u[u["usage"] > 0].assign(team=team))
    usage = pd.concat(rows)
    i = inj[inj["report_status"].isin(STATUS_WEIGHT)].drop_duplicates(["season", "week", "team", "key"]).copy()
    i["grp"] = i["position"].map(POS_GROUP).fillna("other")
    m = i.merge(usage, on=["season", "week", "team", "key"], how="left")
    m["load"] = m["report_status"].map(STATUS_WEIGHT) * m["usage"].fillna(0)
    load = m.pivot_table(index=["season", "week", "team"], columns="grp", values="load", aggfunc="sum").fillna(0)
    return load.reindex(columns=GROUPS, fill_value=0).add_prefix("inj_").reset_index(), float((m["usage"] > 0).mean())


def evaluate(X, y, line, fit, df):
    mdl = RidgeCV(alphas=np.logspace(-2, 3, 20)).fit(fit[X], fit[y])
    pred = mdl.predict(df[X])
    edge, res = pred - df[line], df[y] - df[line]
    keep = res != 0
    tv = fit.assign(p=mdl.predict(fit[X]))
    blend = LinearRegression().fit(tv[[line, "p"]], tv[y]).predict(pd.DataFrame({line: df[line], "p": pred}))
    return dict(our_avg_miss=round(float((df[y] - pred).abs().mean()), 3),
                blend_avg_miss=round(float((df[y] - blend).abs().mean()), 3),
                line_avg_miss=round(float((df[y] - df[line]).abs().mean()), 3),
                ats_pct=round(100 * float((np.sign(edge) == np.sign(res))[keep].mean()), 1),
                injury_coefs={k: round(float(c), 2) for k, c in zip(X, mdl.coef_) if "inj" in k})


def main(pbp_dir, inj_dir):
    tg, games = bt.load(pbp_dir)
    d = bt.build_features(tg, games)
    load, matched = injury_load(inj_dir)
    for side, team in (("h", "home_team"), ("a", "away_team")):
        x = load.rename(columns={"team": team, **{f"inj_{g}": f"{side}_inj_{g}" for g in GROUPS}})
        d = d.merge(x, on=["season", "week", team], how="left")
    for g in GROUPS:
        d[[f"h_inj_{g}", f"a_inj_{g}"]] = d[[f"h_inj_{g}", f"a_inj_{g}"]].fillna(0)
        d[f"d_inj_{g}"] = d[f"h_inj_{g}"] - d[f"a_inj_{g}"]
        d[f"s_inj_{g}"] = d[f"h_inj_{g}"] + d[f"a_inj_{g}"]
    p = d[d["result"].notna() & d["spread_line"].notna() & d["total_line"].notna()]
    train, valid, test = p[p.season.between(2014, 2019)], p[p.season.between(2020, 2022)], p[p.season >= 2023]
    with_inj = {"margin": lm.MARGIN_X + [f"d_inj_{g}" for g in GROUPS], "total": lm.TOTAL_X + [f"s_inj_{g}" for g in GROUPS]}
    base = {"margin": lm.MARGIN_X, "total": lm.TOTAL_X}
    out = {"injured_players_matched_to_snap_counts_pct": round(100 * matched, 1)}
    for split, fit, df in (("tuning_2020_22", train, valid), ("test_2023_on", pd.concat([train, valid]), test)):
        for kind, y, line in (("margin", "result", "spread_line"), ("total", "total", "total_line")):
            out[f"{kind}_{split}"] = dict(without=evaluate(base[kind], y, line, fit, df),
                                          with_injuries=evaluate(with_inj[kind], y, line, fit, df))
    json.dump(out, open(os.path.join(HERE, "injuries_results.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
