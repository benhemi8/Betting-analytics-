"""The game terminal at the top of the matchup page: field map, who gets the ball, line, Eagle Eye."""
import re

import pytest

import app as webapp
import gameview as gv
import nfl_stats as ns


@pytest.fixture
def client():
    return webapp.app.test_client()


def any_two_teams():
    with webapp.app.test_request_context("/"):
        s, _ = webapp.pick_season()
    t = ns.team_table(s)
    return s, t.index[0], t.index[1]


def test_offense_map_has_every_zone_and_honest_shares():
    s, a, b = any_two_teams()
    m = gv.offense_map(s, a, b)
    assert len(m["passing"]) == 6 and len(m["running"]) == 7
    assert sum(c["share"] for c in m["passing"]) <= 1.0 + 1e-9
    assert sum(c["vol"] for c in m["passing"]) == m["throws"]
    for c in m["passing"] + m["running"]:
        assert c["rank"] is None or 1 <= c["rank"] <= m["n_teams"]
        counts = [p["n"] for p in c["players"]]
        assert counts == sorted(counts, reverse=True) and len(counts) <= 4
        assert sum(counts) <= c["vol"]


def test_pick_zone_uses_the_asked_zone_else_the_softest_used_one():
    cells = [dict(zone="A", rank=30, vol=3), dict(zone="B", rank=25, vol=40), dict(zone="C", rank=2, vol=90)]
    assert gv.pick_zone(cells)["zone"] == "B"           # A is softer but barely used
    assert gv.pick_zone(cells, "C")["zone"] == "C"
    assert gv.pick_zone(cells, "<script>")["zone"] == "B"


def test_books_win_chance_takes_out_the_vig():
    assert gv.implied_home(-289, 236) == pytest.approx(0.714, abs=0.001)
    assert gv.implied_home(None, 120) is None
    assert gv.implied_home(float("nan"), 120) is None
    assert gv.heat(1) < gv.heat(16) < gv.heat(32) <= 0.95 and gv.heat(None) == 0


def test_terminal_page_shows_every_panel_and_labels_gaps_honestly(client):
    s, a, b = any_two_teams()
    html = client.get(f"/matchup?home={a}&away={b}").data.decode()
    for part in ('id="t-field"', 'id="t-drill"', 'id="t-line"', 'id="t-sim"', 'id="t-inj"', 'id="t-form"',
                 "Line movement isn't tracked", "Player props", "not connected", "Background, not a pick"):
        assert part in html, part
    assert 'class="term"' in html
    for banned in ("Edge to", "Favors", "Lean", "Best bet", "Lock"):
        assert not re.search(rf"\b{banned}\b", html), banned


def test_ball_and_zone_come_from_the_address_and_bad_values_fall_back(client):
    s, a, b = any_two_teams()
    html = client.get(f"/matchup?home={a}&away={b}&ball={b}&pz=Deep+left&rz=Middle").data.decode()
    assert re.search(r'class="on" aria-current="true" data-live>When the [^<]+ have the ball', html)
    assert '<h2>Deep left <small>' in html and "Middle runs</h2>" in html
    bad = client.get(f"/matchup?home={a}&away={b}&ball=ZZZ&pz=%3Cscript%3E").data.decode()
    assert re.search(rf'class="on" aria-current="true" data-live>When the {ns.TEAMS[a][0].split(" ")[-1]} have', bad)
    assert "<script>" not in bad.split('id="t-drill"')[1].split("</h2>")[0]


def test_injured_leader_gets_a_note_naming_the_next_targets(client, monkeypatch):
    s, a, b = any_two_teams()
    m = gv.offense_map(s, a, b)
    z = gv.pick_zone(m["passing"])
    if len(z["players"]) < 2:
        pytest.skip("not enough targets in this zone")
    lead = z["players"][0]["name"]
    monkeypatch.setattr(webapp, "injury_list", lambda season, team, week: (
        [dict(name=lead, pos="WR", status="Questionable", role=None, key=False, injury="Ribs")] if team == a else []))
    html = client.get(f"/matchup?home={a}&away={b}&ball={a}").data.decode()
    drill = html.split('id="t-drill"')[1].split('id="t-line"')[0]
    assert '<span class="mk">Questionable</span>' in drill
    assert f"{lead} is listed questionable. Of the other throws here, " in drill
    assert "Not listed" in drill


def test_players_without_a_report_say_so_instead_of_active(client, monkeypatch):
    s, a, b = any_two_teams()
    monkeypatch.setattr(webapp, "injury_list", lambda season, team, week: None)
    html = client.get(f"/matchup?home={a}&away={b}").data.decode()
    drill = html.split('id="t-drill"')[1].split('id="t-line"')[0]
    assert "Active" not in drill
    if "<tbody>" in drill:
        assert "No report yet" in drill
