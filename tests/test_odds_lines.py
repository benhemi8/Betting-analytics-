"""Book lines from The Odds API fill only the blanks nflverse leaves, on a hard shared credit budget. Run: pytest"""
import datetime
import json

import pandas as pd
import pytest

import live_scores as ls
import odds_lines as ol
import schedule as sc

UTC = datetime.timezone.utc
KEY = "sekret-test-key-123"
NOW = datetime.datetime(2026, 12, 30, 3, 0, tzinfo=UTC)


def sched(*rows):
    base = dict(home_score=None, spread_line=None, total_line=None, home_moneyline=None, away_moneyline=None)
    return pd.DataFrame([dict(base, game_id=gid, away_team=a, home_team=h, gameday=day, gametime=t, **extra)
                         for gid, a, h, day, t, extra in rows])


WEEK18 = sched(("2026_18_SF_ARI", "SF", "ARI", "2027-01-10", "13:00", {}),
               ("2026_18_PIT_BAL", "PIT", "BAL", "2027-01-10", "13:00", {}))
POSTED = sched(("2026_17_KC_LAC", "KC", "LAC", "2027-01-02", "16:30",
                dict(spread_line=-7.5, total_line=45.5, home_moneyline=300, away_moneyline=-380)))


def book(key, spread_home, total, ml_home, ml_away, home="Arizona Cardinals", away="San Francisco 49ers",
         sp=(-110, -110), tp=(-110, -110)):
    return dict(key=key, markets=[
        dict(key="h2h", outcomes=[dict(name=home, price=ml_home), dict(name=away, price=ml_away)]),
        dict(key="spreads", outcomes=[dict(name=home, price=sp[0], point=spread_home),
                                      dict(name=away, price=sp[1], point=-spread_home)]),
        dict(key="totals", outcomes=[dict(name="Over", price=tp[0], point=total),
                                     dict(name="Under", price=tp[1], point=total)])])


SF_ARI = dict(id="e1", commence_time="2027-01-10T18:00:00Z", home_team="Arizona Cardinals",
              away_team="San Francisco 49ers",
              bookmakers=[book("a", 10.5, 47.5, 400, -550, sp=(-105, -115)),
                          book("b", 10.5, 47.5, 420, -600),
                          book("c", 11.5, 48.5, 380, -500)])


class Resp:
    def __init__(self, body, status=200, remaining="470"):
        self.status_code, self._body = status, body
        self.headers = {"x-requests-remaining": remaining} if remaining is not None else {}

    def json(self):
        return self._body


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(ls, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ODDS_API_KEY", KEY)
    return tmp_path


def recorder(body=None, **kw):
    calls = []

    def get(url, params, timeout):
        calls.append(dict(params, url=url))
        return Resp([SF_ARI] if body is None else body, **kw)
    return calls, get


def usage(d):
    return json.loads((d / "state" / ls.USAGE_FILE).read_text())


def test_consensus_takes_the_most_common_line_in_nflverse_terms():
    c = ol.consensus(SF_ARI)
    assert c["spread_line"] == -10.5          # ARI +10.5 at most books: the away team is favored
    assert c["total_line"] == 47.5
    assert c["home_spread_odds"] == -107      # median of -105 and -110 in decimal odds (books at the common line)
    assert c["away_moneyline"] in (-550, -551) and c["home_moneyline"] == 400
    assert c["books"] == 3


def test_median_price_crosses_even_money_correctly():
    assert ol._median_price([-105, 105]) in (-100, 100)  # not 0
    assert ol._median_price([]) is None


def test_no_call_when_every_game_has_a_line(dirs):
    calls, get = recorder()
    assert "every upcoming game has a line" in ol.update(POSTED, NOW, get)
    assert calls == []


def test_no_call_for_games_far_away_or_played(dirs):
    far = sched(("2027_01_X", "SF", "ARI", "2027-02-20", "13:00", {}))
    played = sched(("2026_16_SF_ARI", "SF", "ARI", "2026-12-29", "13:00", dict(home_score=20)))
    calls, get = recorder()
    for s in (far, played):
        assert "skipped" in ol.update(s, NOW, get)
    assert calls == []


def test_one_call_fills_blank_games_and_counts_three_credits(dirs):
    calls, get = recorder()
    msg = ol.update(WEEK18, NOW, get)
    assert "saved 1 games" in msg and KEY not in msg
    p = calls[0]
    assert p["markets"] == "h2h,spreads,totals" and p["regions"] == "us" and p["oddsFormat"] == "american"
    u = usage(dirs)
    assert u["calls"] == 3 and u["lines_credits"] == 3 and u["remaining"] == 470
    saved = json.loads((dirs / "data" / ol.OUT_FILE).read_text())
    assert saved["games"]["2026_18_SF_ARI"]["spread_line"] == -10.5
    assert KEY not in json.dumps(saved) and KEY not in json.dumps(u)


def test_waits_six_hours_between_calls(dirs):
    calls, get = recorder()
    ol.update(WEEK18, NOW, get)
    assert "next call in" in ol.update(WEEK18, NOW + datetime.timedelta(hours=5), get)
    ol.update(WEEK18, NOW + datetime.timedelta(hours=6), get)
    assert len(calls) == 2


def test_monthly_line_cap_is_hard(dirs):
    (dirs / "state").mkdir()
    (dirs / "state" / ls.USAGE_FILE).write_text(json.dumps(dict(month="2026-12", calls=150, lines_credits=148)))
    calls, get = recorder()
    assert "monthly line budget used" in ol.update(WEEK18, NOW, get)
    assert calls == []


def test_never_spends_the_shared_reserve(dirs):
    (dirs / "state").mkdir()
    (dirs / "state" / ls.USAGE_FILE).write_text(json.dumps(dict(month="2026-12", calls=10, remaining=27)))
    calls, get = recorder()
    assert "credit budget reached" in ol.update(WEEK18, NOW, get)
    assert calls == []


def test_live_scores_keep_the_unspent_line_share_out_of_their_plan():
    fresh = dict(month="2026-12", calls=0, remaining=None)
    assert ls.lines_share_left(fresh) == ls.LINES_SHARE
    # 500 credits, 25 reserve, 150 set aside for lines: live scores plan with 325.
    games = pd.DataFrame([dict(game_id="g", home_team="KC", away_team="SF", gameday="2026-12-30",
                               gametime="20:00", home_score=None)])
    now = datetime.datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    minutes = ls.game_minutes_left(games, now)
    assert ls.interval(games, now, fresh) >= datetime.timedelta(minutes=minutes / 325) or minutes / 325 < 10
    # Once lines have used their share, nothing more is held back.
    assert ls.lines_share_left(dict(fresh, lines_credits=150)) == 0


def test_lines_and_scores_together_never_pass_the_reserve(dirs):
    """Lines at their cap plus scores at their full plan stay above the reserve."""
    assert ls.MONTHLY_CREDITS - ls.RESERVE - ls.LINES_SHARE > 0


def test_new_month_resets_the_line_count(dirs):
    (dirs / "state").mkdir()
    (dirs / "state" / ls.USAGE_FILE).write_text(json.dumps(dict(month="2026-12", calls=200, lines_credits=150)))
    u = ls.load_usage(datetime.datetime(2027, 1, 1, 12, tzinfo=UTC))
    assert u["calls"] == 0 and u["lines_credits"] == 0


def test_failures_write_nothing_and_hide_the_key(dirs):
    def boom(url, params, timeout):
        raise ConnectionError(f"https://x/?apiKey={params['apiKey']}")
    msg = ol.update(WEEK18, NOW, boom)
    assert "request failed" in msg and KEY not in msg
    assert not (dirs / "data" / ol.OUT_FILE).exists()
    _, get = recorder(status=401)
    assert "HTTP 401" in ol.update(WEEK18, NOW + datetime.timedelta(hours=7), get)
    assert not (dirs / "data" / ol.OUT_FILE).exists()


def test_no_key_no_call(dirs, monkeypatch):
    monkeypatch.delenv("ODDS_API_KEY")
    calls, get = recorder()
    assert "no API key" in ol.update(WEEK18, NOW, get)
    assert calls == []


def test_fill_only_blanks_and_never_played_games():
    saved = {"g1": dict(spread_line=-3.0, total_line=44.5, home_moneyline=140, fetched_utc="2026-12-30T03:00:00Z"),
             "g2": dict(spread_line=-3.0, fetched_utc="2026-12-30T03:00:00Z")}
    row = dict(game_id="g1", home_score=None, spread_line=-2.5, total_line=float("nan"), home_moneyline=None)
    out = ol.fill(row, saved)
    assert out["spread_line"] == -2.5               # nflverse wins
    assert out["total_line"] == 44.5 and out["home_moneyline"] == 140
    assert out["line_source"] == "The Odds API"
    played = dict(game_id="g2", home_score=21.0, spread_line=None)
    assert ol.fill(played, saved) is played
    full = dict(game_id="g1", home_score=None, spread_line=1.0, total_line=40.0, home_moneyline=100)
    assert "line_source" not in ol.fill(dict(full, away_moneyline=-120, home_spread_odds=-110, away_spread_odds=-110,
                                             over_odds=-110, under_odds=-110), saved)


def test_old_saved_lines_are_ignored(dirs):
    (dirs / "data").mkdir()
    (dirs / "data" / ol.OUT_FILE).write_text(json.dumps(dict(fetched_utc="2026-12-20T00:00:00Z",
                                                             games={"g": dict(spread_line=1.0)})))
    assert ol.load(NOW) == {}
    assert ol.load(datetime.datetime(2026, 12, 21, tzinfo=UTC))["g"]["spread_line"] == 1.0


def test_pages_show_the_filled_line_and_say_where_it_came_from(dirs):
    """Week 18 on the board and its matchup page: the blank cells now carry the Odds API line."""
    import app as appmod
    s = sc.schedule()
    wk = s[(s["season"] == s["season"].max()) & s["spread_line"].isna() & s["home_score"].isna()]
    if wk.empty:
        pytest.skip("no unposted games in the saved schedule")
    g = wk.iloc[0]
    (dirs / "data").mkdir()
    (dirs / "data" / ol.OUT_FILE).write_text(json.dumps(dict(
        fetched_utc=ls._iso(ls._now()), source="The Odds API",
        games={g["game_id"]: dict(spread_line=-10.5, total_line=47.5, home_moneyline=400, away_moneyline=-550,
                                  home_spread_odds=-108, away_spread_odds=-112, over_odds=-110, under_odds=-110)})))
    c = appmod.app.test_client()
    season, week, home, away = int(g["season"]), int(g["week"]), g["home_team"], g["away_team"]
    board = c.get(f"/?season={season}&week={week}").get_data(as_text=True)
    assert f"{away} -10.5" in board and "47.5" in board
    page = c.get(f"/matchup?home={home}&away={away}&season={season}&week={week}").get_data(as_text=True)
    assert f"{away} -10.5" in page and "Lines from The Odds API" in page and "+400" in page
    # A game nflverse has a line for shows no Odds API note.
    posted = s[(s["season"] == season) & s["spread_line"].notna() & s["home_score"].isna()]
    if len(posted):
        p = posted.iloc[0]
        other = c.get(f"/matchup?home={p['home_team']}&away={p['away_team']}&season={season}&week={int(p['week'])}")
        assert "Lines from The Odds API" not in other.get_data(as_text=True)


@pytest.mark.parametrize("body", [
    {"message": "You have reached your quota"},          # a 200 reply that is an error object
    ["not", "objects", 3],                                # a list of non-objects
    [dict(SF_ARI, bookmakers=[book("a", 10.5, 47.5, 0, 0, sp=(0, 0), tp=(0, 0))])],   # prices of 0
    [dict(SF_ARI, bookmakers=[book("a", 10.5, 47.5, "x", "y", sp=("x", "y"))])],      # text prices
    [dict(SF_ARI, bookmakers=["junk", dict(key="b", markets=["junk", dict(key="spreads", outcomes="x")])])],
])
def test_bad_but_successful_replies_never_raise(dirs, body):
    _, get = recorder(body)
    msg = ol.update(WEEK18, NOW, get)              # must not raise
    assert msg.startswith("book lines:") and KEY not in msg
    saved = ol.load(NOW)
    for g in saved.values():                        # anything saved is a real price, never 0 or text
        for f in ("home_moneyline", "away_moneyline", "home_spread_odds", "over_odds"):
            assert g.get(f) is None or abs(g[f]) >= 100


def test_a_bad_price_at_one_book_keeps_the_others():
    e = dict(SF_ARI, bookmakers=SF_ARI["bookmakers"] + [book("z", 10.5, 47.5, 0, "x", sp=(0, "x"))])
    c = ol.consensus(e)
    assert c["home_moneyline"] == 400 and c["spread_line"] == -10.5


PIT_BAL = dict(id="e2", commence_time="2027-01-10T18:00:00Z", home_team="Baltimore Ravens",
               away_team="Pittsburgh Steelers",
               bookmakers=[book("a", -1.5, 41.5, -125, 105, home="Baltimore Ravens", away="Pittsburgh Steelers")])


def test_a_shorter_later_reply_keeps_lines_saved_earlier(dirs):
    _, get = recorder([SF_ARI, PIT_BAL])
    assert "saved 2 games" in ol.update(WEEK18, NOW, get)
    later = NOW + datetime.timedelta(hours=7)
    moved = dict(PIT_BAL, bookmakers=[book("a", -2.5, 42.5, -135, 115, home="Baltimore Ravens",
                                           away="Pittsburgh Steelers")])
    _, get = recorder([moved])                      # SF-ARI's line was pulled
    assert "saved 1 games" in ol.update(WEEK18, later, get)
    saved = ol.load(later)
    assert saved["2026_18_SF_ARI"]["spread_line"] == -10.5          # kept from the first reply
    assert saved["2026_18_SF_ARI"]["fetched_utc"] == ls._iso(NOW)   # with its own, older time
    assert saved["2026_18_PIT_BAL"]["spread_line"] == 2.5           # updated
    assert saved["2026_18_PIT_BAL"]["fetched_utc"] == ls._iso(later)
    # Each game ages out on its own clock.
    assert set(ol.load(NOW + datetime.timedelta(days=3, hours=1))) == {"2026_18_PIT_BAL"}


def test_a_failed_reply_keeps_the_saved_file(dirs):
    _, get = recorder([SF_ARI])
    ol.update(WEEK18, NOW, get)
    before = (dirs / "data" / ol.OUT_FILE).read_text()
    _, get = recorder({"message": "quota"})
    ol.update(WEEK18, NOW + datetime.timedelta(hours=7), get)
    assert (dirs / "data" / ol.OUT_FILE).read_text() == before
