"""Step 3 of the terminal: every page uses the dark palette, and the line panel never says a bare 'None'."""
import re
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


def _contrast(a, b):
    def lum(c):
        c = [x / 255 for x in c]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_field_zone_text_reads_at_every_rank():
    import gameview as gv
    marker, panel, dark, light = (243, 220, 69), (28, 48, 39), (20, 35, 27), (233, 237, 229)
    for rank in range(1, 33):
        a = gv.heat(rank)
        bg = tuple(round(marker[i] * a + panel[i] * (1 - a)) for i in range(3))
        assert _contrast(bg, dark if rank > 18 else light) >= 4.5, rank


def test_light_team_colours_get_dark_badge_letters():
    html = webapp.app.test_client().get("/teams").data.decode()
    assert 'style="--team: #FFB612; --team-ink: #14231b"' in html      # Steelers gold
    assert re.search(r'--team: #0B162A; --team-ink: #fff', html)        # Bears navy keeps white


def _lum(h):
    h = h.lstrip("#")
    h = "".join(c * 2 for c in h) if len(h) == 3 else h
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a, b):
    a, b = _lum(a), _lum(b)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def test_team_ink_picks_the_clearer_of_our_dark_ink_and_white():
    import nfl_stats as ns
    with webapp.app.test_request_context():
        ctx = {}
        for proc in webapp.app.template_context_processors[None]:
            ctx.update(proc())
    for team, (_, color) in ns.TEAMS.items():
        ink = ctx["team_ink"](color)
        other = "#fff" if ink == "#14231b" else "#14231b"
        assert _ratio(color, ink) >= _ratio(color, other), team
    assert ctx["team_ink"](ns.TEAMS["LAC"][1]) == "#fff"   # was dark at 3.81:1 against pure black
