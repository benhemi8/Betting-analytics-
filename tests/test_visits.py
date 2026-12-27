"""Checks for the private visit counter. Run: python -m pytest"""
import datetime
import sqlite3

import pytest
from flask import Flask

import visits

BROWSER = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"


@pytest.mark.parametrize("utm, ref, expected", [
    ("TikTok", "https://www.google.com/", "tiktok"),          # a utm tag wins
    (None, None, "direct"),
    (None, "", "direct"),
    (None, "https://vm.tiktok.com/ZMabc123/", "tiktok"),
    (None, "https://www.tiktok.com/@someone/video/1", "tiktok"),
    (None, "https://l.facebook.com/l.php?u=x", "facebook"),
    (None, "https://t.co/abc", "x"),
    (None, "https://www.google.co.uk/", "google"),
    (None, "https://duckduckgo.com/", "duckduckgo"),
    (None, "https://site.test/games", "internal"),
    (None, "https://news.example.org/story?id=5", "other"),   # unknown sites aren't stored by name
    ("john.smith@gmail.com", None, "other"),                  # nor is free text in a utm tag
    ("newsletter", None, "other"),
])
def test_source_of(utm, ref, expected):
    assert visits.source_of(utm, ref, "site.test") == expected


def test_only_people_count():
    assert visits.is_person(BROWSER)
    for ua in ("", "curl/8.5.0", "Werkzeug/3.0", "Googlebot/2.1", "facebookexternalhit/1.1",
               "python-requests/2.31"):
        assert not visits.is_person(ua)


@pytest.fixture
def counted_app(tmp_path, monkeypatch):
    db = tmp_path / "visits.sqlite3"
    monkeypatch.setattr(visits, "DB_PATH", str(db))
    app = Flask(__name__)

    @app.route("/")
    def home():
        return "<p>home</p>"

    @app.route("/team/<abbr>")
    def team(abbr):
        return "<p>team</p>"

    @app.route("/api/thing")
    def api():
        return {"ok": True}

    visits.init_app(app)
    return app.test_client(), db


def test_counts_pages_and_sources(counted_app):
    client, db = counted_app
    h = {"User-Agent": BROWSER}
    client.get("/?utm_source=tiktok", headers=h)
    client.get("/", headers={**h, "Referer": "https://vm.tiktok.com/x/"})
    client.get("/team/KC", headers={**h, "Referer": "http://localhost/"})   # internal click
    client.get("/", headers=h)                                               # direct
    client.get("/api/thing", headers=h)                                      # JSON: not counted
    client.get("/missing", headers=h)                                        # 404: not counted
    client.get("/")                                                          # test client UA: not counted
    client.get("/", headers={"User-Agent": "Googlebot/2.1"})                # crawler: not counted

    s = visits.summary(days=1)
    (day, totals), = s["by_day"].items()
    assert totals == dict(views=4, entries=3)
    assert s["entries_by_source"] == {"tiktok": 2, "direct": 1}
    assert s["views_by_page"] == {"/": 3, "/team/KC": 1}


def test_nothing_personal_is_stored(counted_app):
    client, db = counted_app
    client.get("/?utm_source=tiktok&email=a@b.c", headers={"User-Agent": BROWSER,
                                                           "Referer": "https://www.tiktok.com/@me?id=99"})
    con = sqlite3.connect(db)
    cols = [r[1] for r in con.execute("PRAGMA table_info(views)")]
    rows = con.execute("SELECT * FROM views").fetchall()
    assert cols == ["day", "page", "source", "views"]
    assert rows[0][1:] == ("/", "tiktok", 1)  # no query string, no referring URL, no IP


def test_days_are_eastern(tmp_path):
    db = str(tmp_path / "v.sqlite3")
    late = datetime.datetime(2026, 12, 28, 3, 30, tzinfo=datetime.timezone.utc)  # 10:30 PM on the 27th in New York
    visits.record("/", "direct", when=late, path=db)
    s = visits.summary(days=1, path=db, today=datetime.date(2026, 12, 27))
    assert list(s["by_day"]) == ["2026-12-27"]


def test_broken_database_never_breaks_a_page(counted_app, monkeypatch, tmp_path):
    client, _ = counted_app
    (tmp_path / "dir").mkdir()
    monkeypatch.setattr(visits, "DB_PATH", str(tmp_path / "dir"))  # a folder, so sqlite can't open it
    assert client.get("/", headers={"User-Agent": BROWSER}).status_code == 200


def test_default_file_is_outside_the_app_folder():
    """Releases and rollbacks swap the whole app folder, so the counts must live beside it."""
    import os
    app_dir = os.path.dirname(os.path.abspath(visits.__file__))
    assert not os.path.abspath(visits.DB_PATH).startswith(app_dir + os.sep)
    assert os.path.basename(os.path.dirname(visits.DB_PATH)) == "nfl-app-state"


def test_locked_file_is_skipped_quickly(counted_app):
    import time
    client, db = counted_app
    client.get("/", headers={"User-Agent": BROWSER})        # creates the file
    holder = sqlite3.connect(db)
    holder.execute("BEGIN EXCLUSIVE")                        # someone else is writing
    try:
        t = time.perf_counter()
        assert client.get("/", headers={"User-Agent": BROWSER}).status_code == 200
        assert time.perf_counter() - t < 0.6
    finally:
        holder.rollback()
        holder.close()
    assert visits.summary(days=1)["views_by_page"] == {"/": 1}  # the locked view was skipped
