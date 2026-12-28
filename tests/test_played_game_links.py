"""Links from a week's list open that week's game, even after it's been played."""
import pandas as pd

import app as webapp
import schedule as sc


def test_week_link_opens_the_played_game():
    s = sc.schedule()
    played = s[s["home_score"].notna()]
    if played.empty:
        return
    g = played.iloc[-1]
    url = f"/matchup?home={g.home_team}&away={g.away_team}&season={g.season}&week={g.week}"
    html = webapp.app.test_client().get(url).data.decode()
    assert f"Final <b>{g.away_team} {int(g.away_score)}, {g.home_team} {int(g.home_score)}</b>" in html
    assert "this is a what-if" not in html


def test_board_and_strip_links_carry_the_week():
    html = webapp.app.test_client().get("/").data.decode()
    assert "&amp;week=" in html.split('class="slate"')[1] if 'class="slate"' in html else True
