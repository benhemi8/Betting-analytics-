"""A blank line in the source must never erase a line we already have. Run: python -m pytest tests"""
import pandas as pd
import pytest

import update_data as u

NOW = "2026-12-27T21:00:00Z"


def _source(**overrides):
    row = dict(game_id="2026_17_KC_LAC", season=2026, game_type="REG", spread_line=None, away_spread_odds=None,
               home_spread_odds=None, total_line=None, over_odds=None, under_odds=None, away_moneyline=None,
               home_moneyline=None)
    row.update(overrides)
    return pd.DataFrame([row])


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    data, snaps = tmp_path / "data", tmp_path / "snaps"
    data.mkdir()
    snaps.mkdir()
    monkeypatch.setattr(u, "DATA_DIR", str(data))
    monkeypatch.setattr(u, "SNAPSHOT_DIR", str(snaps))
    return data, snaps


def _save_history(data, **cols):
    pd.DataFrame([dict(game_id="2026_17_KC_LAC", **cols)]).to_csv(data / "lines_history.csv.gz", index=False)


def test_blank_source_keeps_last_known_line_and_its_time(dirs):
    data, _ = dirs
    _save_history(data, spread_line=-7.5, away_spread_odds=-110, home_spread_odds=-110,
                  spread_seen_utc="2026-12-27T16:00:00Z", total_line=45.5, over_odds=-110, under_odds=-110,
                  total_seen_utc="2026-12-27T16:00:00Z")
    g = u.keep_known_lines(_source(), now=NOW)
    r = g.iloc[0]
    assert r["spread_line"] == -7.5 and r["home_spread_odds"] == -110
    assert r["spread_seen_utc"] == "2026-12-27T16:00:00Z"  # old time kept, so the app can tell it's old
    assert r["total_line"] == 45.5
    assert pd.isna(r["home_moneyline"]) and pd.isna(r["moneyline_seen_utc"])  # never had one: nothing invented


def test_fresh_source_line_wins_and_is_stamped_now(dirs):
    data, _ = dirs
    _save_history(data, spread_line=-7.5, away_spread_odds=-110, home_spread_odds=-110,
                  spread_seen_utc="2026-12-27T16:00:00Z")
    g = u.keep_known_lines(_source(spread_line=-6.5, away_spread_odds=-105, home_spread_odds=-115), now=NOW)
    r = g.iloc[0]
    assert r["spread_line"] == -6.5 and r["away_spread_odds"] == -105
    assert r["spread_seen_utc"] == NOW


def test_group_is_never_mixed_across_sightings(dirs):
    data, _ = dirs
    _save_history(data, spread_line=-7.5, away_spread_odds=-110, home_spread_odds=-110,
                  spread_seen_utc="2026-12-27T16:00:00Z")
    # Source has a new spread but no prices: take the new spread with blank prices, not old prices.
    r = u.keep_known_lines(_source(spread_line=-6.5), now=NOW).iloc[0]
    assert r["spread_line"] == -6.5 and pd.isna(r["away_spread_odds"])


def test_snapshot_restores_lines_missing_everywhere_else(dirs):
    _, snaps = dirs
    pd.DataFrame([dict(game_id="2026_17_KC_LAC", spread_line=-7.5, away_spread_odds=-110, home_spread_odds=-110,
                       total_line=45.5, over_odds=-110, under_odds=-110, away_moneyline=-439, home_moneyline=343,
                       seen_utc="2026-12-27T16:03:29Z")]).to_csv(snaps / "s.csv", index=False)
    r = u.keep_known_lines(_source(), now=NOW).iloc[0]
    assert r["home_moneyline"] == 343 and r["moneyline_seen_utc"] == "2026-12-27T16:03:29Z"


def test_newer_saved_line_beats_older_snapshot(dirs):
    data, snaps = dirs
    _save_history(data, spread_line=-6.0, away_spread_odds=-110, home_spread_odds=-110,
                  spread_seen_utc="2026-12-27T18:00:00Z")
    pd.DataFrame([dict(game_id="2026_17_KC_LAC", spread_line=-7.5, away_spread_odds=-110, home_spread_odds=-110,
                       seen_utc="2026-12-27T16:03:29Z")]).to_csv(snaps / "s.csv", index=False)
    r = u.keep_known_lines(_source(), now=NOW).iloc[0]
    assert r["spread_line"] == -6.0 and r["spread_seen_utc"] == "2026-12-27T18:00:00Z"


def test_no_saved_lines_at_all(dirs):
    r = u.keep_known_lines(_source(total_line=44.0), now=NOW).iloc[0]
    assert r["total_line"] == 44.0 and r["total_seen_utc"] == NOW and pd.isna(r["spread_line"])


def test_repeated_rows_never_show_a_game_twice(dirs):
    data, snaps = dirs
    row = dict(game_id="2026_17_KC_LAC", spread_line=-7.5, away_spread_odds=-110, home_spread_odds=-110,
               total_line=45.5, over_odds=-110, under_odds=-110, away_moneyline=-439, home_moneyline=343,
               seen_utc="2026-12-27T16:03:29Z")
    pd.DataFrame([row, row]).to_csv(snaps / "s.csv", index=False)  # same game listed twice
    pd.DataFrame([row]).to_csv(snaps / "t.csv", index=False)       # and again in another snapshot
    _save_history(data, spread_line=-7.5, away_spread_odds=-110, home_spread_odds=-110,
                  spread_seen_utc="2026-12-27T16:03:29Z")
    assert u._known_lines()["game_id"].tolist() == ["2026_17_KC_LAC"]
    g = u.keep_known_lines(_source(), now=NOW)
    assert len(g) == 1
    r = g.iloc[0]
    assert r["spread_line"] == -7.5 and r["total_line"] == 45.5 and r["home_moneyline"] == 343
