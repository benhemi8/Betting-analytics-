"""The short version at the top of each matchup, and the wording fixes shipped with it."""
import re

import app as webapp
import plain
import schedule as sc

KEY = dict(label="Passing game", off="DET", deff="NYG", off_rank=2, def_rank=30, gap=28)
QB = dict(name="Jared Goff", pos="QB", status="Out", key=True)
BENCH = dict(name="Some Backup", pos="WR", status="Out", key=False)


def read(**kw):
    args = dict(home="DET", away="NYG", spread=6.5, total=47.5, keys=[KEY], injuries={"NYG": [BENCH], "DET": [BENCH]})
    args.update(kw)
    return dict(plain.quick_read(**args))


def test_line_mismatch_and_nobody_key_out():
    r = read()
    assert r["Line"] == "Lions favored by 6.5 points. The book's total is 47.5 points."
    assert r["Biggest mismatch"].startswith("The Lions are top 5 at passing")
    assert r["Key players"] == "No leading passer, rusher or receiver is listed out or doubtful."


def test_only_key_players_are_named():
    assert read(injuries={"NYG": [BENCH], "DET": [QB, BENCH]})["Key players"] == "Jared Goff, Lions quarterback, is out."


def test_no_report_is_never_read_as_healthy():
    assert read(injuries={"NYG": None, "DET": [BENCH]})["Key players"] == "No injury report yet for the Giants."
    both = read(injuries={"NYG": None, "DET": [QB]})["Key players"]
    assert both == "Jared Goff, Lions quarterback, is out. No injury report yet for the Giants."


def test_no_line_what_if_and_played():
    assert read(spread=None)["Line"] == "No book line posted yet."
    r = read(spread=None, scheduled=False, injuries={"NYG": None, "DET": None})
    assert "isn't a game on the schedule" in r["Line"] and "Key players" not in r
    assert read(played=True)["Line"].startswith("Before the game: Lions favored by")
    assert read(spread=0, total=None)["Line"] == "No favorite: the book has it even."


def test_matchup_page_shows_it_above_the_game_screen():
    html = webapp.app.test_client().get("/matchup?home=KC&away=DEN").data.decode()
    assert html.index('class="tm-quick"') < html.index('class="tm-grid"')
    for word in ("pick", "bet", "edge"):
        block = re.search(r'<dl class="tm-quick".*?</dl>', html, re.S).group(0)
        assert not re.search(rf"\b{word}\b", block, re.I), word


def test_pickem_and_stat_shorthand_read_as_words():
    assert webapp._fmt_spread("KC", 0) == "KC Even"
    client = webapp.app.test_client()
    assert ">Raw</a>" not in client.get("/trends").data.decode()
    assert "yds/dropback" not in client.get("/defense").data.decode()


def test_practice_only_report_is_not_called_healthy():
    assert read(injuries={"NYG": [], "DET": [BENCH]})["Key players"] == "No game statuses yet for the Giants."


def test_what_if_never_quotes_an_old_report():
    assert "Key players" not in read(spread=None, scheduled=False, injuries={"NYG": [], "DET": [QB]})


def test_a_played_game_opened_without_a_week_is_not_a_what_if():
    s = sc.schedule()
    g = s[(s["season"] == 2025) & (s["game_type"] == "REG") & s["home_score"].notna()].iloc[-1]
    html = webapp.app.test_client().get(f"/matchup?season=2025&home={g.home_team}&away={g.away_team}").data.decode()
    assert "Before the game:" in html or "No book line posted yet." in html
    assert "what-if" not in html


def test_first_week_of_the_data_has_no_number_instead_of_an_error():
    client = webapp.app.test_client()
    s = sc.schedule()
    g = s[(s["season"] == 2025) & (s["week"] == 1)].iloc[0]
    for path in (f"/matchup?season=2025&home={g.home_team}&away={g.away_team}&week=1", "/games?season=2025&week=1"):
        r = client.get(path)
        assert r.status_code == 200, path
    html = client.get(f"/matchup?season=2025&home={g.home_team}&away={g.away_team}&week=1").data.decode()
    assert "Before the game:" in html
