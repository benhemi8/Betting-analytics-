"""Rebuild the spread/total model weights and test them on games they never saw.

    python research/backtest.py PBP_DIR        # PBP_DIR holds play_by_play_<year>.parquet, 2010-2026
    (download: https://github.com/nflverse/nflverse-data/releases/tag/pbp)

Train 2011-2019, tune 2020-2022 (half-life and season carry were picked there), final weights fit on
2011-2022 and written to line_model.json, then tested on 2023 onward. Writes research/results.json
and research/test_games.csv (every test game with our number and the line).
Needs scikit-learn and scipy on top of requirements.txt.
"""
import glob
import json
import os
import sys

import numpy as np
import pandas as pd
from scipy.stats import binomtest
from sklearn.linear_model import LinearRegression, RidgeCV

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import line_model as lm  # noqa: E402

BREAKEVEN = 110 / 210    # win rate needed at -110 to break even (52.4%)


def load(pbp_dir):
    cols = ["game_id", "posteam", "defteam", "play_type", "epa", "success", "pass", "rush"]
    pbp = pd.concat(pd.read_parquet(f, columns=cols) for f in sorted(glob.glob(os.path.join(pbp_dir, "*.parquet"))))
    games = lm.fix_teams(pd.read_csv(os.path.join(ROOT, "data", "lines_history.csv.gz")))
    games = games[games["season"] >= 2010]
    return lm.team_games(pbp, games), games


def build_features(tg, games):
    qb = lm.usual_qbs(games)
    g = games.join(qb, on="game_id")
    g = g[g["season"] >= 2011]
    rows = []
    for (season, week), wk in g.groupby(["season", "week"]):
        r = lm.ratings(tg, pd.to_datetime(wk["gameday"]).min(), season)
        for _, row in wk.iterrows():
            rows.append({"game_id": row["game_id"], **lm.game_features(row, r)})
    f = pd.DataFrame(rows)
    return g.drop(columns=[c for c in f.columns if c in g.columns and c != "game_id"]).merge(f, on="game_id")


def graded(df, pred, line, actual, edges):
    edge = df[pred] - df[line]
    res = df[actual] - df[line]
    out = []
    for k in edges:
        m = (edge.abs() >= k) & (res != 0)
        n = int(m.sum())
        w = int(((np.sign(res) == np.sign(edge)) & m).sum())
        out.append(dict(min_edge=k, bets=n, wins=w,
                        win_pct=round(100 * w / n, 1) if n else None,
                        roi_pct_at_110=round(100 * (w * 100 / 110 - (n - w)) / n, 1) if n else None,
                        p_value_vs_breakeven=round(binomtest(w, n, BREAKEVEN, alternative="greater").pvalue, 3) if n else None))
    return out


def summary(df, pred, line, actual, edges=(0, 1, 2, 3, 4)):
    return dict(games=len(df),
                our_avg_miss=round(float((df[actual] - df[pred]).abs().mean()), 2),
                line_avg_miss=round(float((df[actual] - df[line]).abs().mean()), 2),
                when_we_disagree=graded(df, pred, line, actual, edges))


def main(pbp_dir):
    tg, games = load(pbp_dir)
    d = build_features(tg, games)
    played = d[d["result"].notna() & d["spread_line"].notna() & d["total_line"].notna()]
    train, valid, test = (played[played.season.between(2011, 2019)], played[played.season.between(2020, 2022)],
                          played[played.season >= 2023])
    fit_on = pd.concat([train, valid])
    res, weights = {}, {}
    for kind, X, y, line in (("margin", lm.MARGIN_X, "result", "spread_line"),
                             ("total", lm.TOTAL_X, "total", "total_line")):
        alphas = np.logspace(-2, 3, 20)
        early = RidgeCV(alphas=alphas).fit(train[X], train[y])
        v = valid.copy(); v["pred"] = early.predict(v[X])
        res[f"{kind}_tuning_2020_22"] = summary(v, "pred", line, y)
        if kind == "margin":   # spread of real margins around our number, for win chances (never test years)
            weights["margin_sd"] = round(float((v[y] - v["pred"]).std()), 2)
        mdl = RidgeCV(alphas=alphas).fit(fit_on[X], fit_on[y])
        weights[kind] = dict(intercept=float(mdl.intercept_), coef={k: float(c) for k, c in zip(X, mdl.coef_)})
        tv = fit_on.copy(); tv["pred"] = mdl.predict(tv[X])
        blend = LinearRegression().fit(tv[[line, "pred"]], tv[y])
        weights[f"{kind}_blend"] = dict(intercept=float(blend.intercept_), line=float(blend.coef_[0]),
                                        model=float(blend.coef_[1]))
        t = test.copy(); t["pred"] = mdl.predict(t[X]); t["blend"] = blend.predict(t[[line, "pred"]])
        res[f"{kind}_test_2023_on"] = summary(t, "pred", line, y)
        res[f"{kind}_blend_test_2023_on"] = summary(t, "blend", line, y, edges=(0, 0.5, 1, 1.5, 2))
        for season, s in t.groupby("season"):
            res.setdefault(f"{kind}_test_by_season", {})[int(season)] = summary(s, "pred", line, y, edges=(0, 2))
        test[f"{kind}_pred"] = t["pred"]; test[f"{kind}_blend"] = t["blend"]
    nz = test[test.result != 0]
    res["winner_pct_test"] = dict(ours=round(100 * float((np.sign(nz.margin_pred) == np.sign(nz.result)).mean()), 1),
                                  line=round(100 * float((np.sign(nz.spread_line) == np.sign(nz.result)).mean()), 1))
    res["margin_miss_sd_test"] = round(float((test.result - test.margin_pred).std()), 2)
    weights["fit_on"] = "2011-2022 regular season and playoffs"
    weights["settings"] = dict(half_life_days=lm.HALF_LIFE_DAYS, season_carry=lm.SEASON_CARRY)
    json.dump(weights, open(lm.WEIGHTS_PATH, "w"), indent=1)
    json.dump(res, open(os.path.join(ROOT, "research", "results.json"), "w"), indent=1)
    test[["game_id", "season", "week", "home_team", "away_team", "result", "spread_line", "margin_pred",
          "margin_blend", "total", "total_line", "total_pred", "total_blend"]].round(2).to_csv(
        os.path.join(ROOT, "research", "test_games.csv"), index=False)
    print(json.dumps({k: v for k, v in res.items() if "by_season" not in k}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
