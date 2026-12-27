"""Quick checks for the spread/total model. Run: python -m pytest tests"""
import pandas as pd

import line_model as lm


def _games():
    rows = []
    # A beats B by 14 every week at home and away; C and D are average.
    for wk in range(1, 9):
        day = f"2026-09-{wk + 6:02d}" if wk < 4 else f"2026-10-{wk:02d}"
        rows += [dict(game_id=f"g{wk}a", season=2026, week=wk, gameday=day, home_team="A", away_team="B",
                      home_score=24, away_score=10, location="Home", home_qb_name="qa", away_qb_name="qb"),
                 dict(game_id=f"g{wk}b", season=2026, week=wk, gameday=day, home_team="D", away_team="C",
                      home_score=17, away_score=17, location="Home", home_qb_name="qd", away_qb_name="qc")]
    return pd.DataFrame(rows)


def _pbp(games):
    plays = []
    for g in games.itertuples():
        for team, opp, epa in ((g.home_team, g.away_team, 0.2 if g.home_team == "A" else 0.0),
                               (g.away_team, g.home_team, -0.2 if g.away_team == "B" else 0.0)):
            for i in range(20):
                plays.append(dict(game_id=g.game_id, posteam=team, defteam=opp, play_type="pass" if i % 2 else "run",
                                  epa=epa, success=int(epa > 0), **{"pass": i % 2, "rush": 1 - i % 2}))
    return pd.DataFrame(plays)


def test_ratings_rank_the_strong_team_first():
    g = _games()
    r = lm.ratings(lm.team_games(_pbp(g), g), "2026-12-01", 2026)
    off = r["pts"][0]
    assert off["A"] > off["C"] > off["B"]


def test_prediction_favors_the_strong_team_and_reports_edge():
    g = _games()
    r = lm.ratings(lm.team_games(_pbp(g), g), "2026-12-01", 2026)
    row = dict(home_team="A", away_team="B", location="Home", home_rest=7, away_rest=7, div_game=0,
               roof="outdoors", temp=60, wind=5, h_qbchg=0, a_qbchg=0)
    p = lm.predict(lm.game_features(row, r), spread_line=3.0, total_line=40.0)
    assert p["margin"] > 3 and p["home_win_prob"] > 0.5
    assert abs(p["spread_edge"] - (p["margin"] - 3.0)) < 1e-9
    # the blend sits between the line and our number
    assert 3.0 <= p["blend_margin"] <= p["margin"] + 1


def test_qb_change_flag():
    g = _games()
    g.loc[g.game_id == "g8a", "home_qb_name"] = "backup"
    q = lm.usual_qbs(g)
    assert q.loc["g8a", "h_qbchg"] == 1 and q.loc["g7a", "h_qbchg"] == 0
