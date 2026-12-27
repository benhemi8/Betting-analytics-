"""Checks for the situation splits. Run: python -m pytest tests"""
import pandas as pd
import pytest

import situations as s


def _play(posteam, defteam, down=1, togo=10, qtr=1, lead=0, wp=0.5, epa=0.0, yards=0, first_down=0, kind="run"):
    return dict(game_id="g1", posteam=posteam, defteam=defteam, play_type=kind, down=down, ydstogo=togo, qtr=qtr,
                score_differential=lead, wp=wp, epa=epa, success=int(epa > 0), yards_gained=yards,
                first_down=first_down, touchdown=0, td_team=None, **{"pass": int(kind == "pass")})


@pytest.fixture
def pbp(monkeypatch):
    plays = [
        _play("KC", "BUF", down=3, togo=8, epa=0.5, yards=9, first_down=1, kind="pass"),
        _play("KC", "BUF", down=3, togo=2, epa=-0.4, yards=1),
        _play("KC", "BUF", down=1, qtr=4, lead=14, wp=0.99, epa=-1.0),     # garbage time
        _play("BUF", "KC", down=2, togo=5, qtr=2, lead=-10, epa=0.3, yards=6),  # KC defending, KC up 10
        dict(_play("BUF", "KC"), play_type="no_play"),                    # penalty, not a scrimmage play
    ]
    df = pd.DataFrame(plays)
    s.splits.cache_clear()
    monkeypatch.setattr(s, "load_pbp", lambda season: df)
    yield df
    s.splits.cache_clear()


def test_buckets():
    assert s.down_bucket(3, 7) == "3rd & long (7+)"
    assert s.down_bucket(3, 6) == "3rd & medium (4-6)"
    assert s.down_bucket(2, 8) == "2nd & long (8+)"
    assert s.down_bucket(2, 3) == "2nd & short (1-3)"
    assert s.score_bucket(-9) == "Down 9+" and s.score_bucket(8) == "Up 1-8" and s.score_bucket(0) == "Tied"
    assert s.quarter_bucket(5) == "Overtime"


def test_garbage_time_is_left_out_by_default(pbp):
    kc = s.team_splits(2026, "KC", "offense")
    q4 = next(r for r in kc["quarter"] if r["bucket"] == "4th quarter")
    assert q4["plays"] == 0
    with_garbage = s.team_splits(2026, "KC", "offense", exclude_garbage=False)
    q4 = next(r for r in with_garbage["quarter"] if r["bucket"] == "4th quarter")
    assert q4["plays"] == 1 and q4["epa"] == -1.0


def test_offense_down_and_distance(pbp):
    kc = {r["bucket"]: r for r in s.team_splits(2026, "KC", "offense")["down"]}
    assert kc["3rd & long (7+)"]["plays"] == 1
    assert kc["3rd & long (7+)"]["conv"] == 1.0
    assert kc["3rd & long (7+)"]["pass_rate"] == 1.0
    assert kc["3rd & short (1-3)"]["epa"] == -0.4
    assert len(kc) == len(s.SPLITS["down"])  # empty buckets still listed


def test_defense_score_is_from_the_defenses_point_of_view(pbp):
    kc_def = {r["bucket"]: r for r in s.team_splits(2026, "KC", "defense")["score"]}
    assert kc_def["Up 9+"]["plays"] == 1  # BUF trailed by 10, so KC was up 10
    assert kc_def["Down 9+"]["plays"] == 0


def test_non_scrimmage_plays_are_ignored(pbp):
    buf_off = s.splits(2026)
    buf_off = buf_off[(buf_off.team == "BUF") & (buf_off.side == "offense") & (buf_off.split == "down")]
    assert buf_off["plays"].sum() == 1
