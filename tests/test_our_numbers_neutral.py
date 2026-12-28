"""A neutral-site game's page uses the saved weekly number, so it matches its graded Record row (QA PR 47)."""
import pytest

import our_numbers as our


def _neutral_games():
    if not our.available():
        pytest.skip("lines file not downloaded")
    games, _ = our._inputs(our._stamp())
    return games[(games["location"] == "Neutral") & (games["season"] == 2026)]


def test_scheduled_neutral_game_uses_the_saved_weekly_number():
    n = _neutral_games()
    assert not n.empty
    for r in n.itertuples():
        saved = our.week(2026, r.week).get((r.away_team, r.home_team))
        assert our.game(2026, r.home_team, r.away_team, week=r.week, neutral=True) == saved


def test_what_if_neutral_for_a_home_game_is_still_worked_out_fresh():
    games, _ = our._inputs(our._stamp())
    g = games[(games["location"] == "Home") & (games["season"] == 2026) & (games["week"] == 1)].iloc[0]
    saved = our.week(2026, 1)[(g["away_team"], g["home_team"])]
    assert our.game(2026, g["home_team"], g["away_team"], week=1) == saved
    what_if = our.game(2026, g["home_team"], g["away_team"], week=1, neutral=True)
    assert what_if is not None and what_if["margin"] != saved["margin"]
