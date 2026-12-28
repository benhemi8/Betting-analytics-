"""Step 3 of the terminal: every page uses the dark palette, and the line panel never says a bare 'None'."""
import pytest

import app as webapp

PAGES = ["/", "/teams", "/team/DET", "/players", "/trends", "/defense", "/positions", "/weather", "/record",
         "/eagle-eye", "/matchup?home=DET&away=NYG"]


@pytest.mark.parametrize("path", PAGES)
def test_every_page_is_dark(path):
    r = webapp.app.test_client().get(path)
    assert r.status_code == 200
    html = r.data.decode()
    assert '<body class="term">' in html
    assert '<meta name="theme-color" content="#15251d">' in html


def test_line_panel_says_not_posted_instead_of_none(monkeypatch):
    html = webapp.app.test_client().get("/matchup?home=LAC&away=LA&swap=1").data.decode()
    line = html.split('id="t-line"')[1].split('id="t-sim"')[0]
    assert ">None<" not in line
    if "<table class=\"book\">" in line:
        assert "Not posted yet" in line


def test_field_key_says_the_rank_is_not_by_yards():
    html = webapp.app.test_client().get("/matchup?home=DET&away=NYG").data.decode()
    assert "expected points allowed per play" in html and "can differ from yards" in html


def test_week_strip_never_says_none():
    html = webapp.app.test_client().get("/matchup?home=LA&away=SEA&season=2026").data.decode()
    if 'class="tape"' in html:
        strip = html.split('class="tape"')[1].split("</nav>")[0]
        assert "None" not in strip
