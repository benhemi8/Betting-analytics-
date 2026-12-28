"""The matchup numbers read consistently: the score agrees with the win chance, there's no
"difference from the book" column, and the Record page says its line is the one we saved."""
import math

import pytest

import app as webapp
import track_record as tr


def pred(margin, total=49.6):
    return dict(margin=margin, total=total, p_home=0.5 * (1 + math.erf(margin / (12.96 * math.sqrt(2)))),
                spread_line=-1.5, total_line=47.5)


GAME = dict(home_team="KC", away_team="SF", spread_line=-1.5, total_line=47.5)


def test_close_game_no_longer_shows_a_tie_next_to_51_percent():
    # SF by 0.2: rounded to whole points this was "SF 25, KC 25" beside "SF wins 51%".
    lv = webapp.line_view(GAME, pred(-0.2))
    assert lv["away_pts"] > lv["home_pts"]
    assert round(100 * (1 - lv["p_home"])) == 51
    assert (lv["away_pts"], lv["home_pts"]) == (24.9, 24.7)


@pytest.mark.parametrize("margin", [x / 20 for x in range(-200, 201)])
def test_shown_score_never_favors_the_other_team(margin):
    lv = webapp.line_view(GAME, pred(margin, total=44.3))
    ph = round(100 * lv["p_home"])
    if lv["home_pts"] > lv["away_pts"]:
        assert ph >= 50
    elif lv["home_pts"] < lv["away_pts"]:
        assert ph <= 50
    # the score and our spread are the same prediction
    assert abs((lv["home_pts"] - lv["away_pts"]) - margin) <= 0.1 + 1e-9


@pytest.fixture
def client():
    c = webapp.app.test_client()
    c.set_cookie("view", "advanced")  # these check the full stat tables, which only Advanced shows
    return c


def test_matchup_page_has_no_difference_column(client):
    r = client.get("/matchup?home=KC&away=SF")
    assert r.status_code == 200
    html = r.data.decode()
    assert "Difference" not in html and 'class="diff"' not in html
    assert "rounded" not in html.split('class="book"')[1].split("</table>")[0]


def test_record_page_labels_the_saved_line_and_explains_it(tmp_path, monkeypatch, client):
    import pandas as pd
    path = tmp_path / "track_record.csv"
    monkeypatch.setattr(tr, "PATH", str(path))
    pd.DataFrame([dict(game_id="2026_16_SF_KC", season=2026, week=16, kickoff_utc="2026-12-27T21:25:00Z",
                       saved_utc="2026-12-27T20:54:06Z", model_version="t", home="KC", away="SF",
                       spread_line=-2.5, total_line=47.5, our_margin=-0.2, our_total=50.4, home_win_prob=0.5,
                       spread_pick="home", total_pick="over")]).reindex(columns=tr.COLUMNS).to_csv(path, index=False)
    html = client.get("/record").data.decode()
    assert html.count("Line when saved") >= 2 and "Saved at" in html
    assert "can differ from the line on the game pages" in html
    assert "3:54 PM" in html                          # the time the line was saved is on the row
