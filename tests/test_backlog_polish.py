"""Product Lead backlog: what-it-is line, favicon and link preview, tappable game rows, trend colors, full names."""
import re

import pandas as pd

import nfl_stats as ns
import settings
from app import app


def page(path, view=None):
    c = app.test_client()
    if view:
        c.set_cookie("view", view)
    r = c.get(path)
    assert r.status_code == 200
    return r.data.decode()


def test_home_says_what_the_site_is():
    html = page("/")
    assert '<p class="what">' in html
    assert "next to the book&#39;s line" in html


def test_link_preview_tags_are_absolute():
    html = page("/team/KC")
    assert settings.SITE_URL.startswith("https://")
    assert f'<meta property="og:image" content="{settings.SITE_URL}/static/og.png">' in html
    assert f'<meta property="og:url" content="{settings.SITE_URL}/team/KC">' in html
    assert re.search(r'<meta property="og:title" content="Kansas City Chiefs', html)
    assert '<meta name="twitter:card" content="summary_large_image">' in html
    assert '<meta name="description" content="NFL team' in html


def test_favicon_files_are_served():
    c = app.test_client()
    assert c.get("/favicon.ico").status_code == 200
    for f in ("favicon.svg", "apple-touch-icon.png", "og.png"):
        assert c.get(f"/static/{f}").status_code == 200
    assert 'rel="icon"' in page("/")


def test_game_rows_show_they_open_the_matchup():
    html = page("/")
    assert html.count('class="go"') >= 1


def test_trend_chart_uses_fixed_palette():
    html = page("/trends", view="advanced")  # the trend chart is Advanced only
    assert "PALETTE" in html and "visible(data.colors" not in html


def test_spaced_initials():
    assert ns.spaced("J.Love") == "J. Love"
    assert ns.spaced("Ja.Chase") == "Ja. Chase"
    assert ns.spaced("C.J. Stroud") == "C.J. Stroud"


def test_full_names_from_roster_with_fallback(monkeypatch):
    monkeypatch.setattr(ns, "roster_names", lambda season: {"00-1": "Jordan Love"})
    df = pd.DataFrame({"passer_player_name": ["J.Love", "T.Taylor"], "passer_player_id": ["00-1", "00-9"],
                       "sack_player_name": ["D.Stills", None]})
    out = ns.full_names(df, 2026)
    assert list(out["passer_player_name"]) == ["Jordan Love", "T. Taylor"]
    assert out["sack_player_name"].iloc[0] == "D. Stills"
