"""The yards-allowed-by-position page and the team page's position table."""
import re

import pandas as pd
import pytest

import allowed_by_position as abp
import app as webapp


@pytest.fixture
def client():
    c = webapp.app.test_client()
    c.set_cookie("view", "advanced")  # these check the full stat tables, which only Advanced shows
    return c


def fake_table():
    rows = []
    for i, team in enumerate(["KC", "DEN", "LV", "LAC"]):
        for g in abp.GROUPS:
            r = dict(team=team, group=g, games=14)
            for s in abp.PER_GAME:
                r[s] = 10.0 * (i + 1)
                r[f"{s}_total"] = 140 * (i + 1)
                r[f"{s}_rank"] = i + 1
                r[f"league_{s}"] = 25.0
            rows.append(r)
    return pd.DataFrame(rows)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(abp, "allowed", lambda season: fake_table())


@pytest.mark.parametrize("group", ["RB", "WR", "TE", "te", "nonsense"])
def test_every_group_loads(client, fake, group):
    r = client.get(f"/positions?group={group}")
    assert r.status_code == 200
    assert "Every defense against" in r.data.decode()


def test_most_allowed_first_with_league_row(client, fake):
    html = client.get("/positions?group=WR").data.decode()
    table = html.split("Every defense against")[1]
    order = re.findall(r"#defense\"><span class=\"chip\"[^>]*></span>(\w+)</a>", table)
    assert order == ["LAC", "LV", "DEN", "KC"]  # 40, 30, 20, 10 yards a game
    assert "League" in table and "25.0" in table
    assert "Gives up the most" in html and "Gives up the least" in html


def test_bad_group_falls_back_to_receivers(client, fake):
    html = client.get("/positions?group=QB").data.decode()
    assert "against wide receivers" in html


def test_no_roster_says_so(client, monkeypatch):
    monkeypatch.setattr(abp, "allowed", lambda season: pd.DataFrame())
    html = client.get("/positions").data.decode()
    assert "aren't available yet" in html


def test_damaged_data_says_so(client, monkeypatch):
    def boom(season):
        raise KeyError("receiver_player_id")
    monkeypatch.setattr(abp, "allowed", boom)
    r = client.get("/positions")
    assert r.status_code == 200 and "aren't available yet" in r.data.decode()
    assert client.get("/team/KC").status_code == 200  # the team page just leaves the table out


def test_team_page_shows_the_three_groups(client, fake):
    html = client.get("/team/KC").data.decode()
    block = html.split("What they allow by position")[1].split("</table>")[0]
    for label in ("Running backs", "Wide receivers", "Tight ends"):
        assert label in block


def test_team_page_without_data_leaves_the_table_out(client, monkeypatch):
    monkeypatch.setattr(abp, "allowed", lambda season: pd.DataFrame())
    html = client.get("/team/KC").data.decode()
    assert "What they allow by position" not in html


def test_footnote_matches_the_touchdown_rule(client, fake):
    html = client.get("/positions").data.decode()
    assert "A touchdown counts for the player who scored it." not in html
    assert "can be missed" in html


def test_matchup_shows_each_offense_against_the_other_defense(client, fake):
    html = client.get("/matchup?away=KC&home=DEN").data.decode()
    block = html.split(">By position<")[1].split("Every defense is on")[0]
    assert "When KC has the ball" in block and "DEN allows" in block
    assert "When DEN has the ball" in block and "KC allows" in block
    assert block.count("Running backs") == 2 and block.count("Tight ends") == 2


def test_matchup_without_position_data_leaves_it_out(client, monkeypatch):
    monkeypatch.setattr(abp, "allowed", lambda season: pd.DataFrame())
    r = client.get("/matchup?away=KC&home=DEN")
    assert r.status_code == 200 and ">By position<" not in r.data.decode()
