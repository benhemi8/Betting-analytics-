"""Checks for the live track record: save before kickoff only, never change after, grade correctly."""
import datetime

import pandas as pd
import pytest

import track_record as tr

UTC = datetime.timezone.utc
KO = {"g1": datetime.datetime(2026, 12, 27, 18, 0, tzinfo=UTC),    # 1 PM Eastern
      "g2": datetime.datetime(2026, 12, 28, 1, 20, tzinfo=UTC)}    # 8:20 PM Eastern


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(tr, "PATH", str(tmp_path / "track_record.csv"))
    monkeypatch.setattr(tr, "kickoffs", lambda: KO)
    monkeypatch.setattr(tr, "model_version", lambda: "test")
    state = {"margin": {"g1": 5.0, "g2": -1.0}}

    def fake_week(season, week, pbp, games):
        return [dict(game_id=g, home="H" + g, away="A" + g, spread_line=3.0, total_line=44.0,
                     margin=state["margin"][g], total=44.0 if g == "g2" else 47.0, home_win_prob=0.6,
                     blend_margin=3.2, blend_total=44.5) for g in ("g1", "g2")]
    monkeypatch.setattr(tr.lm, "week_predictions", fake_week)
    return state


def games(results=None):
    results = results or {}
    return pd.DataFrame([dict(game_id=g, season=2026, week=16, result=results.get(g, (None, None))[0],
                              total=results.get(g, (None, None))[1]) for g in ("g1", "g2")])


def at(h, m=0):
    return datetime.datetime(2026, 12, 27, h, m, tzinfo=UTC)


def test_saves_only_games_that_have_not_started(env):
    assert sorted(tr.snapshot(now=at(19), pbp=pd.DataFrame(), games=games())) == ["g2"]   # g1 already started
    d = tr.load()
    assert list(d.game_id) == ["g2"] and d.loc[0, "spread_pick"] == "away" and d.loc[0, "saved_utc"] == "2026-12-27T19:00:00Z"


def test_rows_refresh_until_kickoff_then_freeze(env):
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    env["margin"]["g1"] = 1.0                       # model changes its mind before kickoff: row updates
    tr.snapshot(now=at(12), pbp=pd.DataFrame(), games=games())
    d = tr.load().set_index("game_id")
    assert d.loc["g1", "our_margin"] == 1.0 and d.loc["g1", "saved_utc"] == "2026-12-27T12:00:00Z"
    env["margin"]["g1"] = 9.0                       # after kickoff: row must not change
    tr.snapshot(now=at(18, 30), pbp=pd.DataFrame(), games=games())
    d = tr.load().set_index("game_id")
    assert d.loc["g1", "our_margin"] == 1.0 and d.loc["g1", "saved_utc"] == "2026-12-27T12:00:00Z"


def test_grading(env):
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())   # g1: home -3 pick home, over; g2: no total pick
    graded = tr.grade(now=at(23), games=games({"g1": (7.0, 44.0), "g2": (3.0, 50.0)}))
    d = tr.load().set_index("game_id")
    assert sorted(graded) == ["g1", "g2"]
    assert d.loc["g1", "spread_result"] == "win"        # home by 7 covers 3
    assert d.loc["g1", "total_result"] == "push"         # 44 on a 44 line
    assert d.loc["g2", "spread_result"] == "push"        # 3 on a 3 line
    assert pd.isna(d.loc["g2", "total_pick"]) and pd.isna(d.loc["g2", "total_result"])  # ours == line: no pick
    s = tr.summary()
    assert s["spread"]["wins"] == 1 and s["spread"]["pushes"] == 1 and s["total"]["pushes"] == 1
    # grading again changes nothing
    before = tr.load()
    assert tr.grade(now=at(23, 30), games=games({"g1": (7.0, 44.0), "g2": (3.0, 50.0)})) == []
    pd.testing.assert_frame_equal(before, tr.load())


def test_loss(env):
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    tr.grade(now=at(23), games=games({"g1": (-3.0, 30.0)}))
    d = tr.load().set_index("game_id")
    assert d.loc["g1", "spread_result"] == "loss" and d.loc["g1", "total_result"] == "loss"
    assert pd.isna(d.loc["g2", "final_margin"])


def test_file_lives_in_state_folder_outside_the_app(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACK_RECORD_PATH", raising=False)
    state = tmp_path / "nfl-app-state"
    monkeypatch.setenv("NFL_APP_STATE_DIR", str(state))
    assert tr._resolve_path() == tr.LEGACY_PATH          # no state folder: local fallback
    state.mkdir()
    assert tr._resolve_path() == str(state / "track_record.csv")
    monkeypatch.setenv("TRACK_RECORD_PATH", str(tmp_path / "x.csv"))
    assert tr._resolve_path() == str(tmp_path / "x.csv")  # explicit setting wins


def test_old_data_file_is_copied_once_never_overwritten(tmp_path, monkeypatch):
    old, new = tmp_path / "old.csv", tmp_path / "state" / "track_record.csv"
    new.parent.mkdir()
    old.write_text("game_id\nold\n")
    monkeypatch.setattr(tr, "LEGACY_PATH", str(old))
    monkeypatch.setattr(tr, "PATH", str(new))
    assert tr.adopt_legacy_file() and new.read_text() == "game_id\nold\n"
    new.write_text("game_id\nnewer\n")
    assert not tr.adopt_legacy_file() and new.read_text() == "game_id\nnewer\n"
