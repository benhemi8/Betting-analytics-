"""Re-run the tuning step: the half-life and season-carry grid, scored on 2020-2022 only.

    python research/tune.py PBP_DIR

Fits the margin and total weights on 2011-2019 for each setting and prints the average miss on
2020-2022. The test years (2023 on) are not used. Writes research/tuning.json.

History: the settings in line_model.py (150 days, 0.6) were picked with an earlier version that
used garbage-time-filtered EPA, which needs a win-probability column the app's data doesn't keep.
With the plain EPA used now, this grid puts 150 / 0.6 within about 0.02 points of the best setting.
"""
import itertools
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from sklearn.linear_model import RidgeCV

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest as bt  # noqa: E402
import line_model as lm  # noqa: E402

HALF_LIVES = [45, 90, 150, 250]
CARRIES = [0.3, 0.6, 0.85]


def score(args):
    pbp_dir, hl, carry = args
    lm.HALF_LIFE_DAYS, lm.SEASON_CARRY = hl, carry
    tg, games = bt.load(pbp_dir)
    d = bt.build_features(tg, games)
    d = d[d["result"].notna() & d["spread_line"].notna() & d["total_line"].notna()]
    train, valid = d[d.season.between(2011, 2019)], d[d.season.between(2020, 2022)]
    out = dict(half_life_days=hl, season_carry=carry)
    for kind, X, y in (("margin", lm.MARGIN_X, "result"), ("total", lm.TOTAL_X, "total")):
        m = RidgeCV(alphas=np.logspace(-2, 3, 20)).fit(train[X], train[y])
        out[f"{kind}_avg_miss_2020_22"] = round(float((valid[y] - m.predict(valid[X])).abs().mean()), 3)
    return out


def main(pbp_dir):
    jobs = [(pbp_dir, hl, c) for hl, c in itertools.product(HALF_LIVES, CARRIES)]
    with ProcessPoolExecutor(max_workers=3) as ex:
        rows = list(ex.map(score, jobs))
    rows.sort(key=lambda r: r["margin_avg_miss_2020_22"] + r["total_avg_miss_2020_22"])
    json.dump(rows, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tuning.json"), "w"), indent=1)
    for r in rows:
        print(r)


if __name__ == "__main__":
    main(sys.argv[1])
