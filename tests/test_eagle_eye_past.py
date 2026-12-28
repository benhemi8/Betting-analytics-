"""Eagle Eye past games: frozen runs graded from finals, kept apart from the re-run tests."""
import datetime
import json
import os

import pandas as pd
import pytest

import app as webapp
import eagle_eye as ee

UTC = datetime.timezone.utc
KICK = datetime.datetime(2026, 12, 28, 1, 20, tzinfo=UTC)   # JAX at DAL, 8:20 PM ET
SAVED = datetime.datetime(2026, 12, 28, 1, 7, tzinfo=UTC)   # last refresh before the freeze: 8:07 PM ET


def rec(game_id="2026_16_JAX_DAL", home="DAL", away="JAX", margin=-4.0, line=-3.0, kick=KICK, saved=SAVED):
    g = dict(game_id=game_id, season=2026, week=16, home=home, away=away, kickoff_utc=kick)
    return ee.run_game(g, dict(margin=margin, total=56.0, spread_line=line, total_line=56.5), "v1", saved)


def sched(*finals):
    return pd.DataFrame([dict(game_id=g, home_score=h, away_score=a) for g, h, a in finals])


def test_grade_marks_favorite_book_total_and_bucket():
    r = rec()
    assert r["away_win"] > 50
    g = ee.grade(r, (20, 27))                    # JAX won by 7, 47 total
    assert g["fav"] == "JAX" and g["fav_right"] is True
    assert g["book_fav"] == "JAX" and g["book_right"] is True
    assert g["bucket"] == "away4" and g["bucket_pct"] == r["margin_buckets"]["away4"]
    assert g["in_range"] == (r["total_range"][0] <= 47 <= r["total_range"][2])
    g = ee.grade(r, (31, 10))
    assert g["fav_right"] is False and g["book_right"] is False and g["bucket"] == "home8"
    tie = ee.grade(r, (20, 20))
    assert tie["fav_right"] is None and tie["book_right"] is None and tie["bucket"] == "tie"
    assert ee.grade(r, None)["final"] is None
    assert ee.grade(rec(line=0.0), (20, 27))["book_fav"] is None


def test_buckets_match_the_simulation_edges():
    assert [ee.bucket(m) for m in (-8, -7, -4, -3, -1, 0, 1, 3, 4, 7, 8)] == [
        "away8", "away4", "away4", "away1", "away1", "tie", "home1", "home1", "home4", "home4", "home8"]


def test_ledger_counts_only_frozen_saved_runs():
    done = dict(rec(), preview=False, is_frozen=True)
    waiting = dict(rec("2026_17_A_B", "B", "A"), preview=False, is_frozen=True)
    preview = dict(rec("2026_17_C_D", "D", "C"), preview=True, is_frozen=False)
    unfrozen = dict(rec("2026_17_E_F", "F", "E"), preview=False, is_frozen=False)
    finals = {"2026_16_JAX_DAL": (20, 27), "2026_17_C_D": (0, 50), "2026_17_E_F": (0, 50)}
    rows, t = ee.ledger([done, waiting, preview, unfrozen], finals)
    assert [r["game_id"] for r in rows] == ["2026_16_JAX_DAL", "2026_17_A_B"]
    assert t["games"] == 1 and t["pending"] == 1 and t["decided"] == 1 and t["fav_won"] == 1
    assert t["book_games"] == 1 and t["book_won"] == 1


def test_finals_only_lists_finished_games():
    s = sched(("a", 20, 27), ("b", None, None))
    assert ee.finals(s) == {"a": (20, 27)}
    assert ee.finals(pd.DataFrame()) == {}


def test_saved_test_summary_matches_a_fresh_rerun():
    import importlib.util
    spec = importlib.util.spec_from_file_location("eeb", os.path.join(ee.HERE, "research", "eagle_eye_backtest.py"))
    eeb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(eeb)
    with open(ee.TEST_PATH) as f:
        saved = json.load(f)
    assert json.loads(json.dumps(eeb.build())) == saved


@pytest.fixture
def page(tmp_path, monkeypatch):
    path = str(tmp_path / "eagle_eye.json")
    monkeypatch.setattr(ee, "PATH", path)
    monkeypatch.setattr(ee, "_now", lambda: datetime.datetime(2026, 12, 28, 6, 0, tzinfo=UTC))

    def get(games, finals=()):
        if games is not None:
            ee.save({g["game_id"]: g for g in games}, path)
        monkeypatch.setattr(webapp.sc, "schedule", lambda: sched(*finals))
        r = webapp.app.test_client().get("/eagle-eye/past")
        assert r.status_code == 200
        return r.data.decode()
    return get


def test_page_waits_for_the_final_then_grades(page):
    html = page([rec()])
    assert "Live record" in html and "0-0" in html and "waiting on the final" in html
    assert "Saved Sun Dec 27, 8:07 PM ET" in html      # the real save time, not the freeze time
    assert "Waiting on the final. Not graded yet." in html
    html = page([rec()], [("2026_16_JAX_DAL", 20, 27)])
    assert "<b>1-0</b>" in html and "JAX 27,</span> <span class=\"nw\">DAL 20" in html and ">Right<" in html
    assert "The book's favorite on the same games: 1-0" in html
    assert 'class="hit"' in html and "<b>final</b>" in html   # the frozen card marks how it ended


def test_tests_are_labeled_apart_and_never_repeat_a_live_game(page):
    tid = ee.tests()["recent"][-1]["game_id"]
    t = ee.tests()["recent"][-1]
    html = page([rec(tid, t["home"], t["away"])])
    live, rest = html.split('id="ee-test"', 1)
    assert "test, not live" in rest and "Background, not a pick." in rest
    assert f'{t["away"]} @ {t["home"]}' not in rest.split("Saved runs, as they were frozen")[0]
    assert "The book was right more often." in rest
    for word in ("lock", "value bet", "edge", "best bet", "favors", "take the"):
        assert word not in html.lower().replace("block", "")


def test_page_with_nothing_saved_and_damaged_file(page, tmp_path):
    html = page(None)
    assert "No run has been frozen yet" in html and "0-0" in html
    with open(ee.PATH, "w") as f:
        f.write("{oops")
    assert "can't be read" in page(None)


def test_tabs_link_both_views(page):
    html = page(None)
    assert 'aria-current="page">Past games' in html
    nxt = webapp.app.test_client().get("/eagle-eye").data.decode()
    assert 'aria-current="page">Coming up' in nxt and "/eagle-eye/past" in nxt


def test_a_run_saved_after_the_freeze_never_counts():
    late = dict(rec("2026_16_CIN_IND", "IND", "CIN", saved=KICK + datetime.timedelta(hours=1)),
                preview=False, is_frozen=True)
    edge = dict(rec("2026_16_A_B", "B", "A", saved=KICK - ee.FREEZE), preview=False, is_frozen=True)
    rows, t = ee.ledger([late, edge], {"2026_16_CIN_IND": (10, 41), "2026_16_A_B": (10, 41)})
    assert [r["game_id"] for r in rows] == ["2026_16_A_B"] and t["games"] == 1


def test_book_count_uses_the_same_games_as_eagle_eye():
    even = dict(rec("2026_16_E_F", "F", "E", margin=0.0), preview=False, is_frozen=True)
    even["home_win"] = even["away_win"] = 50.0
    done = dict(rec(), preview=False, is_frozen=True)
    rows, t = ee.ledger([even, done], {"2026_16_E_F": (24, 17), "2026_16_JAX_DAL": (20, 27)})
    assert t["games"] == 2 and t["decided"] == 1 and t["book_games"] == 1


def test_an_even_tested_game_has_no_favorite(page, monkeypatch):
    t = dict(ee.tests())
    g = dict(t["recent"][-1], home_win=50.0)
    monkeypatch.setattr(ee, "tests", lambda: dict(t, recent=t["recent"][:-1] + [g]))
    rest = page(None).split('id="ee-recent"', 1)[1]
    assert ">Even<" in rest and "No favorite" in rest
