"""Light game-day refresh of scores and lines. Run: pytest"""
import datetime
import json
import os

import pandas as pd
import pytest

import quick_refresh as q
import schedule as sc
import update_data as u

_real_download = u.download_games

ET = q.EASTERN
GAME = "2026_16_SF_KC"


def _games(home_score=None, spread=-1.5):
    cols = sorted(set(u.SCHEDULE_KEEP + u.LINES_KEEP))
    filler = pd.DataFrame({c: [None] * 7000 for c in cols})
    filler["game_id"] = [f"2000_01_X{i}" for i in range(7000)]
    filler["season"], filler["game_type"] = 2000, "REG"
    row = {c: None for c in cols}
    row.update(game_id=GAME, season=2026, game_type="REG", week=16, gameday="2026-12-27", gametime="16:25",
               home_team="KC", away_team="SF", home_score=home_score, away_score=20 if home_score else None,
               spread_line=spread, away_spread_odds=-110, home_spread_odds=-110, total_line=47.5,
               over_odds=-110, under_odds=-110)
    return pd.concat([filler, pd.DataFrame([row])], ignore_index=True)


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir()
    (d / "pbp_2026.csv.gz").write_bytes(b"")  # marks 2026 as a season on disk
    (d / "status.json").write_text(json.dumps({"updated_utc": "2026-12-27T10:00:00Z", "seasons": {}}))
    (d / "track_record.csv").write_text("game_id\nkeep-me\n")
    monkeypatch.setattr(u, "DATA_DIR", str(d))
    monkeypatch.setattr(u, "SNAPSHOT_DIR", str(tmp_path / "no-snapshots"))
    monkeypatch.setattr(u, "download_games", lambda: _games())
    u.write_schedule_files(_games(), [2026])  # what the morning refresh saved
    return d


def at(h, m=0, day=27):
    return datetime.datetime(2026, 12, day, h, m, tzinfo=ET)


def _sched(d):
    s = pd.read_csv(d / "schedule.csv")
    return s[s["game_id"] == GAME].iloc[0]


def test_game_window():
    g = [dict(gameday="2026-12-27", gametime="16:25")]
    assert not sc.in_game_window(g, at(15, 54))
    assert sc.in_game_window(g, at(15, 55)) and sc.in_game_window(g, at(21, 25))
    assert not sc.in_game_window(g, at(21, 26))


def test_outside_game_time_does_nothing(data, monkeypatch):
    def boom():
        raise AssertionError("should not download")
    monkeypatch.setattr(u, "download_games", boom)
    assert q.run_once(now=at(9)) == "outside game time"


def test_new_score_is_saved_and_stamped(data, monkeypatch):
    monkeypatch.setattr(u, "download_games", lambda: _games(home_score=27))
    assert q.run_once(now=at(19, 30)) == "updated"
    assert _sched(data)["home_score"] == 27
    assert json.loads((data / "status.json").read_text())["scores_updated_utc"] == "2026-12-28T00:30:00Z"
    assert json.loads((data / "status.json").read_text())["updated_utc"] == "2026-12-27T10:00:00Z"
    assert (data / "track_record.csv").read_text() == "game_id\nkeep-me\n"  # never touched


def test_nothing_new_rewrites_nothing(data):
    before = os.path.getmtime(data / "schedule.csv"), os.path.getmtime(data / "lines_history.csv.gz")
    assert q.run_once(now=at(17)) == "unchanged"
    assert (os.path.getmtime(data / "schedule.csv"), os.path.getmtime(data / "lines_history.csv.gz")) == before


def test_failed_download_changes_nothing(data, monkeypatch):
    before = (data / "schedule.csv").read_bytes(), (data / "lines_history.csv.gz").read_bytes()

    def down():
        raise ConnectionError("offline")
    monkeypatch.setattr(u, "download_games", down)
    assert q.run_once(now=at(17)).startswith("download failed")
    assert ((data / "schedule.csv").read_bytes(), (data / "lines_history.csv.gz").read_bytes()) == before


def test_bad_file_is_refused(monkeypatch):
    class R:
        status_code, content = 200, b"game_id,season\n1,2026\n"

        def raise_for_status(self):
            pass
    monkeypatch.setattr(u.requests, "get", lambda url, timeout: R())
    with pytest.raises(ValueError):
        u.download_games()


def test_blanked_line_is_kept(data, monkeypatch):
    monkeypatch.setattr(u, "download_games", lambda: _games(home_score=27, spread=None))
    assert q.run_once(now=at(19, 30)) == "updated"
    r = _sched(data)
    assert r["home_score"] == 27 and r["spread_line"] == -1.5  # score updated, known line kept


def test_games_page_reloads_itself_only_during_games(monkeypatch):
    import app as appmod
    client = appmod.app.test_client()
    monkeypatch.setattr(sc, "in_game_window", lambda games, now=None: True)
    assert 'http-equiv="refresh"' in client.get("/").get_data(as_text=True)
    monkeypatch.setattr(sc, "in_game_window", lambda games, now=None: False)
    assert 'http-equiv="refresh"' not in client.get("/").get_data(as_text=True)


def test_cut_off_download_is_refused_and_changes_nothing(data, monkeypatch):
    before = (data / "schedule.csv").read_bytes(), (data / "lines_history.csv.gz").read_bytes()
    full = _games()
    cut = pd.concat([full.iloc[:4000], full.iloc[4500:]], ignore_index=True)  # still 6,500 rows, our game kept

    class R:
        status_code = 200
        content = cut.to_csv(index=False).encode()

        def raise_for_status(self):
            pass
    monkeypatch.setattr(u, "download_games", _real_download)
    monkeypatch.setattr(u.requests, "get", lambda url, timeout: R())
    assert len(cut) > 6000
    result = q.run_once(now=at(17))
    assert result.startswith("download failed") and "500 games we already have are missing" in result
    assert ((data / "schedule.csv").read_bytes(), (data / "lines_history.csv.gz").read_bytes()) == before


def test_schedule_without_this_season_is_fetched_outside_game_time(data, monkeypatch):
    pd.DataFrame(columns=["game_id", "season", "gameday", "gametime"]).to_csv(data / "schedule.csv", index=False)
    monkeypatch.setattr(u, "download_games", lambda: _games(home_score=27))
    assert q.run_once(now=at(9)) == "updated"  # not "outside game time": the schedule heals
    assert _sched(data)["home_score"] == 27


def _serve(monkeypatch, body):
    class R:
        status_code, content = 200, body

        def raise_for_status(self):
            pass
    monkeypatch.setattr(u, "download_games", _real_download)
    monkeypatch.setattr(u.requests, "get", lambda url, timeout: R())


@pytest.mark.parametrize("cut", ["rows_6000", "mid_row", "last_row"])
def test_truncated_file_is_refused_by_quick_and_daily_refresh(data, monkeypatch, cut):
    full = _games(home_score=27)
    u.write_schedule_files(full, [2026])  # saved: this season's game is final
    before = (data / "schedule.csv").read_bytes(), (data / "lines_history.csv.gz").read_bytes()
    text = full.to_csv(index=False)
    lines = text.splitlines(keepends=True)
    if cut == "rows_6000":
        body = "".join(lines[:6001])                 # header + 6,000 rows, on a row boundary
    elif cut == "mid_row":
        body = "".join(lines[:6800]) + lines[6800][:15]
    else:
        body = text[:text.rindex(",27")]               # cut inside the last row, just before its score
    _serve(monkeypatch, body.encode())
    assert q.run_once(now=at(17)).startswith("download failed")
    with pytest.raises(ValueError):
        u.fetch_schedule([2026])                     # the daily refresh refuses it too
    assert ((data / "schedule.csv").read_bytes(), (data / "lines_history.csv.gz").read_bytes()) == before


def test_moved_or_cancelled_games_are_accepted(data, monkeypatch):
    full = _games(home_score=27)
    u.write_schedule_files(full, [2026])
    moved = full.copy()
    moved.loc[moved["game_id"] == "2000_01_X5", "game_id"] = "2000_02_X5"  # moved a week: new id
    moved = moved[moved["game_id"] != "2000_01_X6"]                       # cancelled: gone from the file
    moved.loc[moved["game_id"] == GAME, "spread_line"] = -2.5              # and something real changed
    _serve(monkeypatch, moved.to_csv(index=False).encode())
    assert q.run_once(now=at(17)) == "updated"
    assert _sched(data)["spread_line"] == -2.5


def test_many_missing_games_are_still_refused(data, monkeypatch):
    full = _games(home_score=27)
    u.write_schedule_files(full, [2026])
    _serve(monkeypatch, full.iloc[6:].to_csv(index=False).encode())  # 6 known games gone: more than a few
    assert q.run_once(now=at(17)).startswith("download failed")


def test_refused_schedule_does_not_stop_the_daily_refresh(data, monkeypatch):
    ran = []
    monkeypatch.setattr(u, "fetch", lambda season: ran.append("pbp"))

    def refused(seasons):
        raise ValueError("refusing the games file")
    monkeypatch.setattr(u, "fetch_schedule", refused)
    monkeypatch.setattr(u, "fetch_forecasts", lambda sched: ran.append(("forecasts", len(sched))))
    monkeypatch.setattr(u, "fetch_injuries", lambda seasons: ran.append("injuries") or {})
    monkeypatch.setattr(u, "fetch_rosters", lambda seasons: ran.append("rosters") or {})
    monkeypatch.setattr(u, "write_status", lambda seasons, weeks=None: ran.append("status"))
    u.main(["2026"])
    assert ran[0] == "pbp" and ran[1][0] == "forecasts" and ran[1][1] > 0  # saved schedule used
    assert ran[2:] == ["injuries", "rosters", "status"]
