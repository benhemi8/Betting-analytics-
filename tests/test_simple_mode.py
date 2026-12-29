"""Simple mode (the default) and Advanced mode: one cookie, no account, plain words in Simple."""
import re

import pytest

import app as webapp
import plain


@pytest.fixture(autouse=True)
def simple_mode_on(monkeypatch):
    """Simple mode is hidden on the site for now (settings.SIMPLE_MODE_ENABLED); these tests switch it on."""
    monkeypatch.setattr(webapp.settings, "SIMPLE_MODE_ENABLED", True)


@pytest.fixture
def client():
    return webapp.app.test_client()


def set_cookie_header(resp):
    return [v for k, v in resp.headers.items() if k == "Set-Cookie"]


def visible_text(html):
    html = re.sub(r"<script.*?</script>|<style.*?</style>|<head>.*?</head>", " ", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", html)


# --- the switch ---

def test_simple_is_the_default_and_the_switch_is_on_every_page(client):
    for path in ("/", "/teams", "/team/KC", "/matchup?home=KC&away=DEN", "/players", "/trends", "/record"):
        html = client.get(path).data.decode()
        assert 'class="viewswitch"' in html, path
        assert re.search(r'value="simple"\s+aria-pressed="true"', html), path


def test_switching_sets_a_host_only_cookie_and_returns_to_the_page(client):
    r = client.post("/view", data={"view": "advanced", "next": "/team/KC?season=2026"})
    assert r.status_code == 303 and r.headers["Location"].endswith("/team/KC?season=2026")
    (c,) = set_cookie_header(r)
    assert c.startswith("view=advanced;")
    for part in ("HttpOnly", "SameSite=Lax", "Path=/", "Max-Age="):
        assert part in c
    assert "Domain" not in c
    html = client.get("/").data.decode()
    assert re.search(r'value="advanced"\s+aria-pressed="true"', html)
    assert 'class="slate"' in html or "season is over" in html


def test_unknown_mode_changes_nothing_and_next_stays_on_site(client):
    r = client.post("/view", data={"view": "expert", "next": "//evil.example/"})
    assert not set_cookie_header(r)
    assert "evil" not in r.headers["Location"]


def test_a_bad_cookie_falls_back_to_simple(client):
    client.set_cookie("view", "<script>")
    assert 'class="s30"' in client.get("/matchup?home=KC&away=DEN").data.decode()


# --- Simple pages ---

def test_simple_matchup_leads_with_30_seconds_and_hides_jargon(client):
    html = client.get("/matchup?home=KC&away=DEN").data.decode()
    assert "In 30 seconds" in html and "Where the game is decided" in html and "The two teams" in html
    text = visible_text(html)
    for word in ("EPA", "Edge to", "Favors", "lean", "Stat by stat", "By down and distance"):
        assert not re.search(rf"\b{word}\b", text), word
    assert "Switch to Advanced" in html


def test_advanced_matchup_is_unchanged(client):
    client.set_cookie("view", "advanced")
    html = client.get("/matchup?home=KC&away=DEN").data.decode()
    assert "Stat by stat" in html and "In 30 seconds" not in html


def test_simple_this_week_has_plain_cards(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.data.decode()
    if "games left" in html:
        assert 'class="sg-list"' in html and 'class="slate"' not in html
        assert "What do &#34;favored&#34; and &#34;total&#34; mean?" in html or 'What do "favored" and "total" mean?' in html
    assert "EPA" not in visible_text(html)


def test_simple_team_page(client):
    html = client.get("/team/KC").data.decode()
    assert "in plain words" in html and "Key players" in html and "Last games" in html
    assert "EPA" not in visible_text(html)
    assert "Make this my team" in html  # the shared top block, favorite button included


# --- the wording ---

def test_favored_reads_from_the_books_side():
    assert plain.favored("DEN", "KC", 3) == "Broncos favored by 3 points"
    assert plain.favored("DEN", "KC", -2.5) == "Chiefs favored by 2.5 points"
    assert plain.favored("DEN", "KC", 1) == "Broncos favored by 1 point"
    assert plain.favored("DEN", "KC", 0).startswith("No favorite")
    assert plain.favored("DEN", "KC", None) is None and plain.favored("DEN", "KC", float("nan")) is None


@pytest.mark.parametrize("rank,word", [(1, "Top 5"), (5, "Top 5"), (6, "Above average"), (12, "Above average"),
                                       (13, "Middle"), (20, "Middle"), (21, "Below average"), (27, "Below average"),
                                       (28, "Bottom 5"), (32, "Bottom 5"), (None, "Not ranked yet")])
def test_rank_tags(rank, word):
    assert plain.rank_word(rank) == word


def test_chance_is_said_as_n_in_10_from_the_likelier_side():
    assert plain.chance(0.71, "DEN", "KC") == "Our model gives the Broncos about a 7 in 10 chance to win"
    assert plain.chance(0.29, "DEN", "KC") == "Our model gives the Chiefs about a 7 in 10 chance to win"
    assert "coin flip" in plain.chance(0.52, "DEN", "KC")


def test_likely_score_never_shows_a_tie_the_model_does_not_predict():
    assert plain.likely_score("DEN", "KC", 21.4, 20.6) == "Broncos 22, Chiefs 21"
    assert plain.likely_score("DEN", "KC", 17.2, 24.0) == "Chiefs 24, Broncos 17"


def test_edge_uses_football_words_not_betting_words():
    k = dict(label="Passing game", off="KC", deff="DEN", off_rank=3, def_rank=29, gap=26)
    e = plain.edge(k)
    assert e["sentence"] == "The Chiefs are top 5 at passing; the Broncos are bottom 5 at stopping the pass."
    assert e["stronger"] == "Chiefs"
    assert plain.story("DEN", "KC", 3, [k]).startswith("Broncos favored by 3 points. The Chiefs are top 5")
    assert not plain.story("DEN", "KC", 3, [k], with_line=False).startswith("Broncos favored")


def test_best_and_worst_do_not_overlap():
    items = [dict(key=f"off_ppg", label="x", rank=r) for r in (1, 2, 3, 4)]
    best, worst = plain.best_and_worst(items)
    assert [i["rank"] for i in best] == [1, 2, 3] and [i["rank"] for i in worst] == [4]


def test_simple_insights_and_players_have_no_epa(client):
    pid = None
    for path in ("/trends", "/defense", "/players", "/weather", "/positions"):
        r = client.get(path)
        assert r.status_code == 200, path
        text = visible_text(r.data.decode())
        assert not re.search(r"\bEPA\b", text), path
        if path == "/players":
            m = re.search(r'href="/player/([^"?]+)', r.data.decode())
            pid = m.group(1) if m else None
    if pid:
        assert "EPA" not in visible_text(client.get(f"/player/{pid}").data.decode())
    defense = visible_text(client.get("/defense").data.decode())
    assert "exploitable" not in defense and "yards a carry" in defense


def test_advanced_insights_keep_every_number(client):
    client.set_cookie("view", "advanced")
    assert "Rank over time" in client.get("/trends").data.decode()
    assert "Where defenses give up the most" in client.get("/defense").data.decode()
    assert "Pass yds" in client.get("/players").data.decode()


@pytest.mark.parametrize("p,words", [(0.71, "about a 7 in 10"), (0.8, "about an 8 in 10"), (0.84, "about an 8 in 10"),
                                     (0.9, "about a 9 in 10"), (0.95, "better than a 9 in 10"),
                                     (0.99, "better than a 9 in 10"), (0.03, "less than a 1 in 10")])
def test_in_ten_reads_naturally_and_never_sounds_certain(p, words):
    assert plain.in_ten(p) == words
    assert "10 in 10" not in plain.chance(0.97, "DEN", "KC")


def test_simple_players_sort_by_number_not_by_text(client):
    html = client.get("/players").data.decode()
    yards = re.findall(r'<td class="num" data-v="(\d+)"><b>([\d,]+)</b></td>', html)
    assert yards and all(int(v) == int(shown.replace(",", "")) for v, shown in yards)


def test_simple_pages_only_script_what_they_show(client):
    trends = client.get("/trends").data.decode()
    assert "rkMetric" not in trends  # the rank-over-time chart and its script are Advanced only
    defense = client.get("/defense").data.decode()
    assert 'id="defChart"' not in defense and "getElementById('defChart'))" in defense


def test_hidden_simple_mode_shows_advanced_to_everyone(client, monkeypatch):
    monkeypatch.setattr(webapp.settings, "SIMPLE_MODE_ENABLED", False)
    client.set_cookie("view", "simple")  # a cookie saved while Simple was on is ignored
    for path in ("/", "/team/KC", "/matchup?home=KC&away=DEN", "/trends"):
        html = client.get(path).data.decode()
        assert 'class="viewswitch"' not in html and 'class="s30"' not in html, path
    assert "Stat by stat" in client.get("/matchup?home=KC&away=DEN").data.decode()
    assert client.post("/view", data={"view": "simple"}).status_code == 404
