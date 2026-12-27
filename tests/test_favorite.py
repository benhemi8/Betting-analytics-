"""Favorite team: remembered with one server-set cookie, no account."""
import pytest

import app as webapp


@pytest.fixture
def client():
    return webapp.app.test_client()


def set_cookie_header(resp):
    return [v for k, v in resp.headers.items() if k == "Set-Cookie"]


def test_saving_sets_a_host_only_cookie_and_goes_back(client):
    r = client.post("/favorite", data={"team": "kc", "next": "/team/KC?season=2026"})
    assert r.status_code == 303 and r.headers["Location"].endswith("/team/KC?season=2026")
    (c,) = set_cookie_header(r)
    assert c.startswith("fav_team=KC;")
    for part in ("HttpOnly", "SameSite=Lax", "Path=/", "Max-Age="):
        assert part in c
    assert "Domain" not in c  # host-only, so it works on www.lineworka.com and the PythonAnywhere address alike
    assert "Secure" not in c  # plain http here


def test_secure_behind_https_proxy(client):
    r = client.post("/favorite", data={"team": "DEN"}, headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in set_cookie_header(r)[0]


@pytest.mark.parametrize("bad", ["//evil.example/x", "https://evil.example/", "javascript:alert(1)", "/\\evil.example"])
def test_next_must_be_a_same_site_path(client, bad):
    r = client.post("/favorite", data={"team": "KC", "next": bad})
    assert r.headers["Location"] in ("/", "/games") or r.headers["Location"].endswith(("/", "/games"))
    assert "evil" not in r.headers["Location"]


def test_removing_clears_the_cookie(client):
    client.post("/favorite", data={"team": "KC"})
    r = client.post("/favorite", data={"team": ""})
    c = set_cookie_header(r)[0]
    assert c.startswith("fav_team=;") and ("Max-Age=0" in c or "Expires=Thu, 01 Jan 1970" in c)
    assert "Your team:" not in client.get("/").data.decode()


def test_home_shows_your_team_first(client):
    client.post("/favorite", data={"team": "KC"})
    html = client.get("/").data.decode()
    assert "Your team: Kansas City Chiefs" in html
    if 'id="slate"' in html:
        assert html.index("Your team:") < html.index('id="slate"')


def test_team_page_buttons(client):
    html = client.get("/team/KC").data.decode()
    assert "Make this my team" in html and "Your team</span>" not in html
    client.post("/favorite", data={"team": "KC"})
    html = client.get("/team/KC").data.decode()
    assert "Your team</span>" in html and ">Remove</button>" in html
    assert "Make this my team instead" in client.get("/team/DEN").data.decode()


def test_junk_cookie_is_ignored(client):
    client.set_cookie("fav_team", "<script>")
    html = client.get("/").data.decode()
    assert "Your team:" not in html and "<script>" not in html.split("<body")[1].split("<script")[0]


def test_matchup_opens_your_teams_game(client):
    client.post("/favorite", data={"team": "KC"})
    html = client.get("/matchup").data.decode()
    assert "KC" in html.split("<title>")[1].split("</title>")[0]


def test_pages_vary_by_cookie(client):
    r = client.get("/")
    assert "Cookie" in r.headers.get("Vary", "")
    assert "private" in r.headers.get("Cache-Control", "")


BAD_NEXT = ["/\t/evil.com", "/\n/evil.com", "/\r\n/x", "/\r/evil.com", "/ /evil.com", "/\x00/evil.com",
            "/\x7f/evil.com", "\t//evil.com", "//evil.com", "/\\evil.com", "https://evil.com", "javascript:alert(1)",
            "///evil.com", "////evil.com", "/\\/evil.com"]


def test_safe_next_refuses_whitespace_and_control_tricks():
    _safe_next = webapp._safe_next
    for bad in BAD_NEXT:
        assert _safe_next(bad, "/") == "/", repr(bad)
    assert _safe_next("/team/KC", "/") == "/team/KC"
    assert _safe_next("/matchup?away=KC&home=SF", "/") == "/matchup?away=KC&home=SF"


def test_favorite_post_never_redirects_offsite_or_errors():
    c = webapp.app.test_client()
    for bad in BAD_NEXT:
        r = c.post("/favorite", data={"team": "KC", "next": bad})
        assert r.status_code == 303, repr(bad)
        assert r.headers["Location"] in ("/", "http://localhost/"), (bad, r.headers["Location"])
