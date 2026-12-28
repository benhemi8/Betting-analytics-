"""Eagle Eye: seeded 10,000-run simulations for prime-time games, frozen before kickoff."""
import datetime
import hashlib
import json

import pandas as pd
import pytest

import app as webapp
import eagle_eye as ee
import track_record as tr

UTC = datetime.timezone.utc


def sched(*rows):
    cols = ["game_id", "season", "week", "gameday", "gametime", "away_team", "home_team"]
    return pd.DataFrame(rows, columns=cols)


SCHED = sched(("2026_16_JAX_DAL", 2026, 16, "2026-12-27", "20:20", "JAX", "DAL"),
              ("2026_16_SF_KC", 2026, 16, "2026-12-27", "16:25", "SF", "KC"),
              ("2026_16_NYG_DET", 2026, 16, "2026-12-28", "20:15", "NYG", "DET"),
              ("2026_16_HOU_PHI", 2026, 16, "2026-12-24", "20:15", "HOU", "PHI"),
              ("2026_17_KC_LAC", 2026, 17, "2027-01-02", "20:00", "KC", "LAC"))


def fake_week(season, week, pbp, games):
    out = []
    for g in ee.prime_time_games(SCHED):
        if (g["season"], g["week"]) == (season, week):
            out.append(dict(game_id=g["game_id"], home=g["home"], away=g["away"], margin=games.get("m", 2.5),
                            total=47.0, spread_line=3.0, total_line=46.5))
    return out


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(ee.lm, "week_predictions", fake_week)
    path = str(tmp_path / "eagle_eye.json")

    def run(now, m=2.5):
        return ee.update(now=now, sched=SCHED, pbp="x", games={"m": m}, path=path)
    return run, path


def test_prime_time_is_7pm_eastern_or_later():
    ids = [g["game_id"] for g in ee.prime_time_games(SCHED)]
    assert "2026_16_SF_KC" not in ids  # 4:25 PM game
    assert {"2026_16_JAX_DAL", "2026_16_NYG_DET", "2026_16_HOU_PHI", "2026_17_KC_LAC"} <= set(ids)
    jd = [g for g in ee.prime_time_games(SCHED) if g["game_id"] == "2026_16_JAX_DAL"][0]
    assert jd["kickoff_utc"] == datetime.datetime(2026, 12, 28, 1, 20, tzinfo=UTC)


def test_same_seed_same_result_and_10000_runs():
    a = ee.simulate(-6.2, 54.5, seed=42)
    b = ee.simulate(-6.2, 54.5, seed=42)
    assert a == b and a["runs"] == 10_000
    assert ee.simulate(-6.2, 54.5, seed=43) != a
    assert ee.seed_for("g", "v", 1.0, 2.0) == ee.seed_for("g", "v", 1.0, 2.0)
    assert ee.seed_for("g", "v", 1.0, 2.0) != ee.seed_for("g", "v", 1.01, 2.0)


def test_simulation_centres_on_our_numbers():
    r = ee.simulate(-6.2, 54.5, seed=1)
    assert abs(r["sim_margin"] - -6.2) < 0.5 and abs(r["sim_total"] - 54.5) < 0.6
    assert r["sim_spread"] == -6.0 or r["sim_spread"] == -6.5   # same sign as the book's spread_line
    assert r["away_win"] > r["home_win"]
    assert abs(r["home_win"] + r["away_win"] - 100) < 0.2  # ties split as overtime
    assert abs(sum(r["margin_buckets"].values()) - 100) < 0.3
    lo, mid, hi = r["home_score"]
    assert 0 <= lo <= mid <= hi


def test_saves_upcoming_and_skips_far_and_started(setup):
    run, path = setup
    now = datetime.datetime(2026, 12, 28, 0, 20, tzinfo=UTC)
    written = run(now)
    assert set(written) == {"2026_16_JAX_DAL", "2026_16_NYG_DET", "2026_17_KC_LAC"}  # HOU_PHI kicked off
    rec = ee.load(path)["2026_16_JAX_DAL"]
    assert rec["runs"] == 10_000 and rec["seed"] == ee.seed_for(rec["game_id"], rec["model_version"], 2.5, 47.0)


def test_frozen_game_is_never_rewritten(setup):
    run, path = setup
    run(datetime.datetime(2026, 12, 28, 0, 20, tzinfo=UTC))
    before = ee.load(path)["2026_16_JAX_DAL"]
    # 9 minutes before kickoff, with different model numbers: JAX_DAL is frozen, the Monday game reruns.
    written = run(datetime.datetime(2026, 12, 28, 1, 11, tzinfo=UTC), m=-9.0)
    assert "2026_16_JAX_DAL" not in written and "2026_16_NYG_DET" in written
    assert ee.load(path)["2026_16_JAX_DAL"] == before
    assert ee.load(path)["2026_16_NYG_DET"]["our_margin"] == -9.0
    # still untouched after kickoff
    run(datetime.datetime(2026, 12, 28, 4, 0, tzinfo=UTC), m=5.0)
    assert ee.load(path)["2026_16_JAX_DAL"] == before


def test_refreshes_until_freeze(setup):
    run, path = setup
    run(datetime.datetime(2026, 12, 28, 0, 20, tzinfo=UTC))
    run(datetime.datetime(2026, 12, 28, 1, 5, tzinfo=UTC), m=-1.0)  # 15 min before: still open
    assert ee.load(path)["2026_16_JAX_DAL"]["our_margin"] == -1.0


def test_never_touches_track_record(setup, tmp_path, monkeypatch):
    rec_path = tmp_path / "track_record.csv"
    rec_path.write_text("game_id,kickoff_utc\nx,2026-12-27T18:00:00Z\n")
    monkeypatch.setattr(tr, "PATH", str(rec_path))
    digest = hashlib.sha256(rec_path.read_bytes()).hexdigest()
    run, path = setup
    run(datetime.datetime(2026, 12, 28, 0, 20, tzinfo=UTC))
    assert hashlib.sha256(rec_path.read_bytes()).hexdigest() == digest
    assert path != str(rec_path)


def test_damaged_file_raises_and_is_not_overwritten(setup):
    run, path = setup
    with open(path, "w") as f:
        f.write("{not json")
    with pytest.raises(ValueError):
        run(datetime.datetime(2026, 12, 28, 0, 20, tzinfo=UTC))
    assert open(path).read() == "{not json"


def test_page_shows_runs_and_the_plain_line(setup, monkeypatch):
    run, path = setup
    run(datetime.datetime(2026, 12, 28, 0, 20, tzinfo=UTC))
    monkeypatch.setattr(ee, "PATH", path)
    monkeypatch.setattr(ee, "_now", lambda: datetime.datetime(2026, 12, 28, 0, 30, tzinfo=UTC))
    html = webapp.app.test_client().get("/eagle-eye").data.decode()
    assert "Eagle Eye" in html and "10,000" in html
    assert "did not beat the betting line" in html and "not picks" in html
    assert "JAX" in html and "DAL" in html
    for word in ("lock", "value bet", "edge", "best bet"):
        assert word not in html.lower().replace("block", "")
    assert 'aria-current="page">Eagle Eye' in html
    text = html.split("<main", 1)[1]
    for tag in ('data-seed="', 'data-model="'):
        text = text.replace(tag, "")
    assert "Seed " not in text and ", model " not in text


def test_page_with_damaged_file_still_loads(tmp_path, monkeypatch):
    bad = tmp_path / "eagle_eye.json"
    bad.write_text("{oops")
    monkeypatch.setattr(ee, "PATH", str(bad))
    r = webapp.app.test_client().get("/eagle-eye")
    assert r.status_code == 200 and "can't be read" in r.data.decode()
