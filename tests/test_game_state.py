"""Games past kickoff aren't "upcoming", and Best record ranks by win rate. Run: pytest"""
import datetime

import app as appmod
import schedule as sc

UTC = datetime.timezone.utc


def game(day="2026-12-27", time="16:25", home_score=None, **kw):
    g = dict(game_id="2026_16_SF_KC", season=2026, week=16, gameday=day, gametime=time,
             home_team="KC", away_team="SF", home_score=home_score, away_score=None)
    g.update(kw)
    return g


def at(et_hour, et_minute=0, day=27):
    # Eastern is UTC-5 in December
    return datetime.datetime(2026, 12, day, et_hour, et_minute, tzinfo=UTC) + datetime.timedelta(hours=5)


def test_game_state_follows_the_clock():
    g = game()
    assert sc.game_state(g, at(16, 24)) == "upcoming"
    assert sc.game_state(g, at(16, 25)) == "in_progress"
    assert sc.game_state(g, at(20, 24)) == "in_progress"
    assert sc.game_state(g, at(20, 25)) == "score_pending"
    assert sc.game_state(game(home_score=27), at(16, 0)) == "final"


def test_game_with_no_kickoff_time_waits_for_its_day():
    g = game(time=None)
    assert sc.game_state(g, at(23, 0)) == "upcoming"
    assert sc.game_state(g, at(9, 0, day=28)) == "score_pending"


def test_started_game_is_not_next_game(monkeypatch):
    sf_kc = game()
    next_week = game(day="2027-01-02", time="20:00", game_id="2026_17_KC_LAC", week=17, home_team="LAC",
                     away_team="KC")
    monkeypatch.setattr(sc, "upcoming_weeks", lambda season: [16, 17])
    monkeypatch.setattr(sc, "week_games", lambda season, w: [sf_kc] if w == 16 else [next_week])
    assert appmod._next_game(2026, "KC", now=at(12, 0))["game_id"] == "2026_16_SF_KC"
    assert appmod._next_game(2026, "KC", now=at(17, 0))["game_id"] == "2026_17_KC_LAC"  # in progress: skip it
    assert appmod._started(sf_kc, at(17, 0)) and not appmod._started(sf_kc, at(12, 0))


def rec(team, w, l, t=0):
    return dict(team=team, wins=w, losses=l, ties=t)


def test_best_record_is_by_win_rate_not_wins():
    best = appmod.best_record([rec("BUF", 13, 2), rec("SF", 13, 1), rec("DET", 12, 3)])
    assert [r["team"] for r in best] == ["SF"]


def test_a_tie_counts_as_half_a_win():
    # 12-2-1 is 12.5 of 15 (83.3%); 12-3 is 80%; 11-2-2 is 12 of 15 (80%)
    best = appmod.best_record([rec("A", 12, 3), rec("B", 12, 2, 1), rec("C", 11, 2, 2)])
    assert [r["team"] for r in best] == ["B"]


def test_level_teams_are_all_shown():
    best = appmod.best_record([rec("SF", 13, 1), rec("BUF", 13, 1), rec("DET", 12, 2)])
    assert [r["team"] for r in best] == ["BUF", "SF"]


def test_teams_page_shows_best_win_rate():
    page = appmod.app.test_client().get("/teams").get_data(as_text=True)
    t = appmod.ns.team_table(appmod.ns.available_seasons()[0]).reset_index().to_dict("records")
    best = appmod.best_record(t)
    assert f"{best[0]['wins']}-{best[0]['losses']}" in page.split("Best record", 1)[1][:200]
