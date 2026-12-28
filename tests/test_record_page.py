"""The Track record page: empty, saved-but-ungraded, graded, and old-line games kept apart."""
import pandas as pd
import pytest

import app as webapp
import track_record as tr


def row(gid, kickoff, home="KC", away="SF", spread=-2.5, total=47.5, ours=-0.2, our_total=50.4, **extra):
    r = dict(game_id=gid, season=2026, week=16, kickoff_utc=kickoff, saved_utc="2026-12-27T20:54:06Z",
             model_version="t", home=home, away=away, spread_line=spread, total_line=total,
             our_margin=ours, our_total=our_total, home_win_prob=0.5,
             spread_pick="home" if ours > spread else "away", total_pick="over" if our_total > total else "under")
    r.update(extra)
    return r


@pytest.fixture
def page(tmp_path, monkeypatch):
    path = tmp_path / "track_record.csv"
    monkeypatch.setattr(tr, "PATH", str(path))
    client = webapp.app.test_client()

    def get(rows=None):
        if rows is not None:
            pd.DataFrame(rows).reindex(columns=tr.COLUMNS).to_csv(path, index=False)
        r = client.get("/record")
        assert r.status_code == 200
        return r.data.decode()
    return get


def test_no_file_yet(page):
    html = page()
    assert "No games have been saved yet" in html
    assert "48.3%" in html and "49.7%" in html  # the tested record is still shown, on its own


def test_saved_but_not_graded_says_when_results_come(page, monkeypatch):
    monkeypatch.setattr(webapp, "_utcnow", lambda: pd.Timestamp("2026-12-28T03:00:00Z"))  # before the grading refresh
    html = page([row("2026_16_SF_KC", "2026-12-27T21:25:00Z")])
    assert "No games graded yet" in html
    # 4:25 PM ET kickoff is graded by the 10:00 UTC refresh the next morning, 5 AM Eastern
    assert "Monday, December 28 at 5 AM ET" in html
    assert "Pending" in html and "SF -2.5" in html


def test_graded_games_count_and_old_lines_kept_apart(page):
    graded = dict(final_margin=-3.0, final_total=51.0, graded_utc="2026-12-28T10:00:00Z")
    html = page([
        row("a", "2026-12-27T18:00:00Z", spread_result="win", total_result="win", **graded),
        row("b", "2026-12-27T21:25:00Z", spread_result="loss", total_result="push", **graded),
        row("c", "2026-12-27T22:00:00Z", spread_result="win", total_result="loss",
            spread_seen_utc="2026-12-25T10:00:00Z", total_seen_utc="2026-12-25T10:00:00Z", **graded),
    ])
    live, old = html.split("Saved on old lines")
    assert "1-1-0" in live and "1-0-1" in live  # spreads, totals: the old-line game is not in them
    assert "can't yet tell skill from luck" in live
    assert "Spreads <span class=\"nw\">1-0-0</span>" in old
    assert "No games graded yet" not in html


def test_rounded_tie_with_a_saved_side_gets_a_note(page):
    # TEN at LV: saved 2.5 against a 2.5 line, but the unrounded 2.498 put it on TEN's side
    html = page([row("2026_16_TEN_LV", "2026-12-27T21:05:00Z", home="LV", away="TEN", spread=2.5, ours=2.5,
                     total=52.5, our_total=53.05, spread_pick="away")])
    assert "Our spread was just under the line before rounding." in html
    assert "Our total was" not in html


# A damaged file must never take the page down (QA, PR 17).
CANT_READ = "can't be read right now"


@pytest.fixture
def raw(tmp_path, monkeypatch):
    path = tmp_path / "track_record.csv"
    monkeypatch.setattr(tr, "PATH", str(path))
    client = webapp.app.test_client()

    def get(content):
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        r = client.get("/record")
        assert r.status_code == 200
        return r.data.decode()
    return get


def test_garbage_bytes(raw):
    assert CANT_READ in raw(bytes(range(256)) * 4)


def test_empty_file(raw):
    assert CANT_READ in raw(b"")


def test_missing_columns(raw):
    assert CANT_READ in raw("game_id,week\n2026_16_SF_KC,16\n")


def test_text_where_a_number_belongs(raw):
    good = pd.DataFrame([row("2026_16_SF_KC", "2026-12-27T21:25:00Z")]).reindex(columns=tr.COLUMNS)
    good["week"] = "2026-12-27"
    assert CANT_READ in raw(good.to_csv(index=False))


def test_blank_kickoff_has_no_first_game(raw):
    blank = pd.DataFrame([row("2026_16_SF_KC", None)]).reindex(columns=tr.COLUMNS)
    html = raw(blank.to_csv(index=False))
    assert CANT_READ not in html
    assert "No games graded yet" in html and "The first game kicks off" not in html
    assert "Kickoff not listed" in html
