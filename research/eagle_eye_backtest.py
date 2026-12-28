"""Eagle Eye on past games: re-run every tested game 10,000 times and save the summary the page shows.

    python research/eagle_eye_backtest.py      # writes eagle_eye_test.json in the app folder

These are tests, not the live record. Each game uses the model's number from research/test_games.csv
(made with only games played before that week, by weights that never saw a 2023+ game; see RESULTS.md),
run through eagle_eye.simulate with a seed from the game id. The live record only ever counts runs that
were saved and frozen before kickoff (eagle_eye.json in nfl-app-state).
"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
import eagle_eye as ee  # noqa: E402

SRC = os.path.join(HERE, "test_games.csv")
OUT = os.path.join(APP, "eagle_eye_test.json")
VERSION = "backtest"
BANDS = ((50, 60), (60, 70), (70, 80), (80, 101))
RECENT = 16


def build(src=SRC):
    d = pd.read_csv(src)
    rows = []
    for r in d.itertuples():
        s = ee.simulate(r.margin_pred, r.total_pred, ee.seed_for(r.game_id, VERSION, r.margin_pred, r.total_pred))
        rows.append(dict(game_id=r.game_id, season=int(r.season), week=int(r.week), home=r.home_team,
                         away=r.away_team, home_win=s["home_win"], home_mid=s["home_score"][1],
                         away_mid=s["away_score"][1], total_lo=s["total_range"][0], total_hi=s["total_range"][2],
                         result=float(r.result), total=float(r.total), spread_line=float(r.spread_line)))
    t = pd.DataFrame(rows)
    fav_home = t.home_win >= 50
    fav_p = np.where(fav_home, t.home_win, 100 - t.home_win)
    won = np.where(t.result == 0, 0.5, np.where(fav_home, t.result > 0, t.result < 0).astype(float))
    dec = t.result != 0
    book = dec & (t.spread_line != 0)
    book_right = (t.spread_line > 0) == (t.result > 0)
    in_range = (t.total_lo <= t.total) & (t.total <= t.total_hi)
    cal = []
    for lo, hi in BANDS:
        m = (fav_p >= lo) & (fav_p < hi)
        cal.append(dict(lo=lo, hi=min(hi, 100), games=int(m.sum()), said=round(float(fav_p[m].mean()), 1),
                        won=round(100 * float(won[m].mean()), 1)))
    recent = t.sort_values(["season", "week", "game_id"]).tail(RECENT)
    return dict(
        games=len(t), seasons=f"{t.season.min()} to {t.season.max()}",
        through=dict(season=int(t.season.max()), week=int(t[t.season == t.season.max()].week.max())),
        decided=int(dec.sum()), fav_won=int((won[dec] == 1).sum()),
        book_games=int(book.sum()), book_won=int(book_right[book].sum()),
        in_range=int(in_range.sum()), calibration=cal,
        recent=recent.to_dict("records"))


def main():
    out = build()
    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(f"{out['games']} games: favorite won {out['fav_won']}/{out['decided']}, "
          f"book {out['book_won']}/{out['book_games']}, total in range {out['in_range']}/{out['games']}")


if __name__ == "__main__":
    main()
