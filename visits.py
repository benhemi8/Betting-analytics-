"""A small private visit counter: page views per day, by page and by where the visitor came from.

Nothing personal is kept. No IP address, user agent, cookie or full referring URL is stored, only
running totals keyed by (day, page, source). There's no outside service, and nothing is shown
on the site. Read the numbers from a console:

    python visits.py              # last 7 days
    python visits.py --days 30
    python visits.py --json       # same figures as JSON, for reports

Source is the utm_source tag when a link carries one (?utm_source=tiktok), otherwise the site the
visitor clicked through from (tiktok, google, instagram, ...), "direct" when there is none, and
"internal" for clicks from one of our own pages, and "other" for anything not on the known list
(KNOWN_SOURCES). Entries are views that did not come from our own pages, so they are roughly visits.

The file lives in nfl-app-state/ next to the app folder, so releases and rollbacks don't touch it.
"""
import argparse
import datetime
import json
import os
import re
import sqlite3
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

# Kept outside the app folder (next to it, in nfl-app-state/), because releases and rollbacks swap the
# whole app folder, data/ included. On PythonAnywhere this is /home/benjimeier/nfl-app-state/visits.sqlite3.
# The app and its release copy (nfl-app-next) sit in the same parent folder, so both use the same file.
STATE_DIR = os.environ.get("NFL_APP_STATE") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "nfl-app-state")
DB_PATH = os.environ.get("VISITS_DB") or os.path.join(STATE_DIR, "visits.sqlite3")
TZ = ZoneInfo("America/New_York")  # days run midnight to midnight Eastern

# Referring sites folded into one name. Anything else is kept as its bare host name.
SOURCE_NAMES = {
    "tiktok.com": "tiktok", "instagram.com": "instagram", "facebook.com": "facebook", "fb.com": "facebook",
    "fb.me": "facebook", "t.co": "x", "twitter.com": "x", "x.com": "x", "reddit.com": "reddit",
    "youtube.com": "youtube", "youtu.be": "youtube", "snapchat.com": "snapchat", "threads.net": "threads",
    "linkedin.com": "linkedin", "lnkd.in": "linkedin", "discord.com": "discord", "discord.gg": "discord",
}
SEARCH_ENGINES = ("google", "bing", "duckduckgo", "yahoo", "ecosia", "brave")
# The only source names ever stored, besides direct, internal and other. A utm_source tag or referring
# site that isn't one of these is stored as "other", so free text from a link never lands in the file.
KNOWN_SOURCES = frozenset(SOURCE_NAMES.values()) | frozenset(SEARCH_ENGINES)
# How long a page waits for the counter file if something else has it locked. Past this the view is
# skipped rather than slowing the page down.
PAGE_LOCK_WAIT = 0.2
# Requests that aren't people: crawlers, link previews, our own release checks and warm-ups.
NOT_A_PERSON = re.compile(r"bot|crawl|spider|slurp|preview|facebookexternalhit|curl|wget|python-requests|"
                          r"werkzeug|httpx|go-http|headless|uptime|monitor", re.I)

_SCHEMA = """CREATE TABLE IF NOT EXISTS views (
    day TEXT NOT NULL, page TEXT NOT NULL, source TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, page, source))"""


def _connect(path=None, timeout=5):
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path, timeout=timeout)
    con.execute(_SCHEMA)
    return con


def _clean(text, limit=40):
    return re.sub(r"[^a-z0-9._-]", "", str(text).lower())[:limit]


def source_of(utm_source, referrer, own_host):
    """Where a view came from, as a short name. Never the full referring URL."""
    if utm_source and _clean(utm_source):
        tag = _clean(utm_source)
        return tag if tag in KNOWN_SOURCES else "other"
    if not referrer:
        return "direct"
    host = (urlsplit(referrer).hostname or "").lower()
    if not host:
        return "direct"
    if own_host and host == own_host.split(":")[0].lower():
        return "internal"
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    for i in range(len(parts) - 1):  # vm.tiktok.com -> tiktok.com, l.facebook.com -> facebook.com
        if ".".join(parts[i:]) in SOURCE_NAMES:
            return SOURCE_NAMES[".".join(parts[i:])]
    for engine in SEARCH_ENGINES:
        if engine in parts:
            return engine
    return "other"


def is_person(user_agent):
    return bool(user_agent) and not NOT_A_PERSON.search(user_agent)


def record(page, source, when=None, path=None):
    """Add one view. Errors are swallowed: counting must never break a page."""
    day = (when or datetime.datetime.now(TZ)).astimezone(TZ).date().isoformat()
    try:
        con = _connect(path, timeout=PAGE_LOCK_WAIT)
        with con:
            con.execute("INSERT INTO views (day, page, source, views) VALUES (?, ?, ?, 1) "
                        "ON CONFLICT (day, page, source) DO UPDATE SET views = views + 1",
                        (day, page[:120], source[:60]))
        con.close()
    except (sqlite3.Error, OSError):  # locked, unwritable or damaged file: skip this view
        pass


def init_app(app):
    """Count each successful page view served by the Flask app."""
    from flask import request

    @app.after_request
    def _count(response):
        try:
            if (request.method == "GET" and response.status_code == 200 and request.url_rule is not None
                    and request.endpoint not in ("static",) and not request.path.startswith("/api/")
                    and response.mimetype == "text/html" and request.headers.get("Purpose") != "prefetch"
                    and request.headers.get("Sec-Purpose", "").find("prefetch") < 0
                    and is_person(request.headers.get("User-Agent", ""))):
                record(request.path, source_of(request.args.get("utm_source"), request.referrer, request.host))
        except Exception:  # noqa: BLE001 - never let the counter break a response
            pass
        return response

    return app


def summary(days=7, path=None, today=None):
    """Totals for the last `days` days (today included): per day, per source and per page."""
    today = today or datetime.datetime.now(TZ).date()
    start = (today - datetime.timedelta(days=days - 1)).isoformat()
    con = _connect(path)
    rows = con.execute("SELECT day, page, source, views FROM views WHERE day >= ? ORDER BY day", (start,)).fetchall()
    con.close()
    by_day, by_source, by_page = {}, {}, {}
    for day, page, source, n in rows:
        d = by_day.setdefault(day, dict(views=0, entries=0))
        d["views"] += n
        if source != "internal":
            d["entries"] += n
            by_source[source] = by_source.get(source, 0) + n
        by_page[page] = by_page.get(page, 0) + n
    order = lambda m: dict(sorted(m.items(), key=lambda kv: (-kv[1], kv[0])))  # noqa: E731
    return dict(since=start, through=today.isoformat(), by_day=by_day,
                entries_by_source=order(by_source), views_by_page=order(by_page))


def _print(s, top=15):
    print(f"Visits {s['since']} to {s['through']} (Eastern)\n")
    print(f"{'Day':<12}{'Entries':>8}{'Views':>8}")
    for day, d in s["by_day"].items():
        print(f"{day:<12}{d['entries']:>8}{d['views']:>8}")
    if not s["by_day"]:
        print("(no visits yet)")
    print("\nEntries by source")
    for k, v in s["entries_by_source"].items():
        print(f"  {k:<30}{v:>6}")
    print("\nTop pages (views)")
    for k, v in list(s["views_by_page"].items())[:top]:
        print(f"  {k:<30}{v:>6}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    s = summary(a.days)
    json.dump(s, sys.stdout, indent=1) if a.json else _print(s)
