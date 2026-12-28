"""Live scores from The Odds API: hard credit budget, fallback to nflverse, key never shown. Run: pytest"""
import datetime
import json

import pandas as pd
import pytest

import live_scores as ls

UTC = datetime.timezone.utc
KEY = "sekret-test-key-123"


def sched_rows(*games):
    return pd.DataFrame([dict(game_id=gid, home_team=h, away_team=a, gameday=day, gametime=time, home_score=None)
                         for gid, a, h, day, time in games])


SUNDAY = sched_rows(("2026_16_SF_KC", "SF", "KC", "2026-12-27", "16:25"),
                    ("2026_16_JAX_DAL", "JAX", "DAL", "2026-12-27", "20:20"))


def at(h, m=0, day=27, month=12):
    return datetime.datetime(2026, month, day, h, m, tzinfo=UTC)  # UTC; 4:25 PM ET kickoff = 21:25 UTC


class Resp:
    def __init__(self, body, status=200, remaining="480"):
        self.status_code, self._body = status, body
        self.headers = {"x-requests-remaining": remaining} if remaining is not None else {}

    def json(self):
        return self._body


EVENT = [dict(id="x", commence_time="2026-12-27T21:25:00Z", completed=False, home_team="Kansas City Chiefs",
              away_team="San Francisco 49ers", last_update="2026-12-27T23:00:00Z",
              scores=[dict(name="Kansas City Chiefs", score="17"), dict(name="San Francisco 49ers", score="14")])]


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(ls, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ODDS_API_KEY", KEY)
    return tmp_path


def _calls():
    calls = []

    def get(url, params, timeout):
        calls.append(params)
        return Resp(EVENT)
    return calls, get


def test_no_call_when_no_game_is_on(dirs):
    calls, get = _calls()
    assert "no game in progress" in ls.update(SUNDAY, at(18), get)  # 1 PM ET: these games haven't started
    assert calls == []


def test_call_during_a_game_saves_scores_and_counts_credits(dirs):
    calls, get = _calls()
    out = ls.update(SUNDAY, at(23), get)
    assert "saved 1 games" in out and KEY not in out
    assert calls[0]["apiKey"] == KEY and "daysFrom" not in calls[0]  # 1 credit per call
    saved = json.loads((dirs / "data" / "live_scores.json").read_text())
    assert saved["games"]["2026_16_SF_KC"] == dict(home_score=17, away_score=14, completed=False,
                                                    last_update="2026-12-27T23:00:00Z")
    usage = json.loads((dirs / "state" / "odds_api_usage.json").read_text())
    assert usage["calls"] == 1 and usage["remaining"] == 480 and KEY not in json.dumps(usage)


def test_calls_are_spaced(dirs):
    calls, get = _calls()
    ls.update(SUNDAY, at(23), get)
    assert "next call in" in ls.update(SUNDAY, at(23, 5), get)
    assert len(calls) == 1
    ls.update(SUNDAY, at(23, 10), get)
    assert len(calls) == 2


@pytest.mark.parametrize("remaining,ours", [(20, 0), (None, 480)])
def test_stops_before_the_budget_runs_out(dirs, remaining, ours):
    (dirs / "state").mkdir()
    (dirs / "state" / "odds_api_usage.json").write_text(json.dumps(dict(month="2026-12", calls=ours, remaining=remaining)))
    calls, get = _calls()
    assert "credit budget reached" in ls.update(SUNDAY, at(23), get)
    assert calls == []


def test_new_month_starts_a_fresh_count(dirs):
    (dirs / "state").mkdir()
    (dirs / "state" / "odds_api_usage.json").write_text(json.dumps(dict(month="2026-12", calls=490, remaining=3)))
    u = ls.load_usage(at(12, day=1, month=1).replace(year=2027))
    assert u["calls"] == 0 and u["remaining"] is None


def test_a_month_of_games_never_goes_over_500(dirs):
    """Every Thursday, Sunday (1 PM, 4:25 PM, 8:20 PM ET) and Monday slate for a whole month, checked every 10 min."""
    games = []
    for day in range(1, 32):
        wd = datetime.date(2026, 12, day).weekday()
        times = {3: ["20:15"], 6: ["13:00", "16:25", "20:20"], 0: ["20:15"], 5: ["16:30", "20:00"]}.get(wd, [])
        for i, t in enumerate(times):
            games.append((f"g{day}_{i}", "SF", "KC", f"2026-12-{day:02d}", t))
    sched = sched_rows(*games)
    calls, get = _calls()

    def get_counting(url, params, timeout):
        calls.append(1)
        return Resp(EVENT, remaining=str(500 - len(calls)))
    t = at(0, day=1)
    while t.month == 12:
        ls.update(sched, t, get_counting)
        t += datetime.timedelta(minutes=10)
    assert 0 < len(calls) <= ls.MONTHLY_CREDITS - ls.RESERVE


def test_failures_keep_the_key_out_and_write_no_scores(dirs):
    def boom(url, params, timeout):
        raise ConnectionError(f"failed for {url}?apiKey={params['apiKey']}")
    out = ls.update(SUNDAY, at(23), boom)
    assert "request failed" in out and KEY not in out
    assert not (dirs / "data" / "live_scores.json").exists()
    out = ls.update(SUNDAY, at(23, 20), lambda url, params, timeout: Resp({"message": "bad key"}, status=401))
    assert "HTTP 401" in out and not (dirs / "data" / "live_scores.json").exists()


def test_no_key_means_no_call(dirs, monkeypatch):
    monkeypatch.delenv("ODDS_API_KEY")
    calls, get = _calls()
    assert "no API key" in ls.update(SUNDAY, at(23), get) and calls == []


def test_stale_scores_are_ignored(dirs):
    calls, get = _calls()
    ls.update(SUNDAY, at(23), get)
    assert ls.load(at(23, 20))["2026_16_SF_KC"]["home_score"] == 17
    assert ls.load(at(23, 31)) == {}


def test_page_shows_live_score_but_nflverse_final_wins(monkeypatch):
    import app as appmod
    import schedule as sc
    season = appmod.ns.available_seasons()[0]
    week = sc.upcoming_weeks(season)[0]
    g = sc.week_games(season, week)
    unscored = next(x for x in g if pd.isna(x["home_score"]))
    scored = next((x for x in sc.schedule().to_dict("records") if not pd.isna(x["home_score"])
                   and x["season"] == season and x["week"] == week), None)
    live = {unscored["game_id"]: dict(home_score=88, away_score=77, completed=False, fetched_utc="2026-12-27T23:00:00Z")}
    if scored:
        live[scored["game_id"]] = dict(home_score=99, away_score=98, completed=True, fetched_utc="2026-12-27T23:00:00Z")
    monkeypatch.setattr(appmod.live_scores, "load", lambda now=None: live)
    page = appmod.app.test_client().get(f"/?week={week}").get_data(as_text=True)
    assert ">88<" in page and ">77<" in page and "Live scores from The Odds API" in page
    assert ">99<" not in page  # a game nflverse has a final for keeps the nflverse score
