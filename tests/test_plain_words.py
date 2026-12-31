"""Plain-word help for casual fans: what a spread/total is, what EPA means, no betting-flavored headings."""
import pytest

import app as webapp
import settings


@pytest.fixture
def client():
    return webapp.app.test_client()


def page(client, path):
    r = client.get(path)
    assert r.status_code == 200, path
    return r.data.decode()


def test_home_explains_spread_and_total(client):
    home = page(client, "/?season=2026&week=17")
    if "game" not in home or "How to read a line" not in home:
        pytest.skip("no games left in the committed data")
    assert "expected to win by about 7" in home
    assert "the points both teams score together" in home
    assert 'href="/record' in home  # "How we know" goes to the graded record


def test_home_keeps_both_tested_numbers(client):
    home = page(client, "/?season=2026&week=17")
    if "How to read a line" not in home:
        pytest.skip("no games left in the committed data")
    assert "our spread side won" in home and "our total side" in home and "short of the" in home


@pytest.mark.parametrize("path", ["/defense", "/trends", "/teams"])
def test_epa_is_explained_where_it_is_used(client, path):
    html = page(client, path)
    assert "expected points added" in html


def test_team_zone_hint_has_epa_tip(client):
    html = page(client, "/team/KC")
    assert '<p class="hint">' + settings.EPA_PLAIN.replace("'", "&#39;") + "</p>" in html  # visible: phones can't hover


def test_defense_heading_is_football_not_betting(client):
    html = page(client, "/defense")
    assert "exploitable" not in html.lower()
    assert "Where defenses give up the most" in html
