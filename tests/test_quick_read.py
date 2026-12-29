"""The short version at the top of each matchup, and the wording fixes shipped with it."""
import re

import app as webapp
import plain

KEY = dict(label="Passing game", off="DET", deff="NYG", off_rank=2, def_rank=30, gap=28)
QB = dict(name="Jared Goff", pos="QB", status="Out", key=True)
BENCH = dict(name="Some Backup", pos="WR", status="Out", key=False)


def read(**kw):
    args = dict(home="DET", away="NYG", spread=6.5, total=47.5, keys=[KEY], injuries={"NYG": [], "DET": [BENCH]})
    args.update(kw)
    return dict(plain.quick_read(**args))


def test_line_mismatch_and_nobody_key_out():
    r = read()
    assert r["Line"] == "Lions favored by 6.5 points. The book's total is 47.5 points."
    assert r["Biggest mismatch"].startswith("The Lions are top 5 at passing")
    assert r["Key players"] == "No leading passer, rusher or receiver is listed out or doubtful."


def test_only_key_players_are_named():
    assert read(injuries={"NYG": [], "DET": [QB, BENCH]})["Key players"] == "Jared Goff, Lions quarterback, is out."


def test_no_report_is_never_read_as_healthy():
    assert read(injuries={"NYG": None, "DET": []})["Key players"] == "No injury report yet for the Giants."
    both = read(injuries={"NYG": None, "DET": [QB]})["Key players"]
    assert both == "Jared Goff, Lions quarterback, is out. No injury report yet for the Giants."


def test_no_line_what_if_and_played():
    assert read(spread=None)["Line"] == "No book line posted yet."
    r = read(spread=None, scheduled=False, injuries={"NYG": None, "DET": None})
    assert "aren't scheduled" in r["Line"] and "Key players" not in r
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
