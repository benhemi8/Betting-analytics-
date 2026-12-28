"""A team's W-L changes as soon as a final score lands, before the play-by-play catches up. Run: pytest"""
import pandas as pd

import app as appmod
import nfl_stats as ns

SEASON = ns.available_seasons()[0]


def finals(monkeypatch, rows, stamp):
    df = pd.DataFrame(rows, columns=["game_id", "season", "home_team", "away_team", "home_score", "away_score"])
    monkeypatch.setattr(ns, "_schedule_finals", lambda _s: df)
    monkeypatch.setattr(ns, "_schedule_stamp", lambda: stamp)
    ns._team_table_with_finals.cache_clear()


def test_final_not_in_play_by_play_counts(monkeypatch):
    before = ns.team_table_stats(SEASON)
    finals(monkeypatch, [(f"{SEASON}_99_SF_KC", SEASON, "KC", "SF", 20, 9)], "a")
    t = ns.team_table(SEASON)
    assert t.loc["KC", "wins"] == before.loc["KC", "wins"] + 1
    assert t.loc["SF", "losses"] == before.loc["SF", "losses"] + 1
    # stats and games played stay play-by-play only
    assert t.loc["KC", "gp"] == before.loc["KC", "gp"]
    assert t.loc["KC", "off_ppg"] == before.loc["KC", "off_ppg"]
    assert ns.team_table_stats(SEASON).loc["KC", "wins"] == before.loc["KC", "wins"]
    ns._team_table_with_finals.cache_clear()


def test_game_already_in_play_by_play_is_not_counted_twice(monkeypatch):
    before = ns.team_table_stats(SEASON)
    g = ns.games(SEASON).iloc[0]
    home, away = (g.team, g.opponent) if g.is_home else (g.opponent, g.team)
    finals(monkeypatch, [(g.game_id, SEASON, home, away, 30, 3)], "b")
    t = ns.team_table(SEASON)
    assert (t[["wins", "losses", "ties"]] == before[["wins", "losses", "ties"]]).all().all()
    ns._team_table_with_finals.cache_clear()


def test_tie_and_other_season(monkeypatch):
    before = ns.team_table_stats(SEASON)
    finals(monkeypatch, [(f"{SEASON}_99_BUF_MIA", SEASON, "MIA", "BUF", 17, 17),
                         (f"{SEASON - 1}_99_DET_GB", SEASON - 1, "GB", "DET", 30, 3)], "c")
    t = ns.team_table(SEASON)
    assert t.loc["MIA", "ties"] == before.loc["MIA", "ties"] + 1
    assert t.loc["GB", "wins"] == before.loc["GB", "wins"]
    ns._team_table_with_finals.cache_clear()


def test_pages_show_new_record(monkeypatch):
    before = ns.team_table_stats(SEASON)
    finals(monkeypatch, [(f"{SEASON}_99_SF_KC", SEASON, "KC", "SF", 20, 9)], "d")
    w, l = int(before.loc["KC", "wins"]) + 1, int(before.loc["KC", "losses"])
    page = appmod.app.test_client().get(f"/team/KC?season={SEASON}").get_data(as_text=True)
    assert f">{w}-{l}<" in page
    ns._team_table_with_finals.cache_clear()


def test_ios_help_hidden_until_script_finds_ios():
    page = appmod.app.test_client().get("/").get_data(as_text=True)
    assert '<details class="add-ios" hidden>' in page
    assert "iPhone|iPad|iPod" in page
