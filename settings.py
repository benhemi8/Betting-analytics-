"""Settings that product decisions may change. Keep them here so each lives in one place."""

# Product name, shown in the top bar and page titles. Benjamin picked it on 2026-12-27 (first "Linework", then "Linework Analytics").
BRAND = "Linework Analytics"

# The public address, for link previews (og:url, og:image). The site is served there through the Cloudflare Worker.
SITE_URL = "https://www.lineworka.com"

# One plain line on what the site is: the home page says it first, and link previews and search results use it.
EPA_PLAIN = ("EPA means expected points added: how many points one play adds to what the offense can expect to score. "
             "Above 0 helps the offense, below 0 helps the defense.")
DESCRIPTION = "NFL team and player numbers for every game this week, next to the book's line."

# How the model did against closing lines on games it never saw (2023 through 2026 week 16).
# Source: research/RESULTS.md from the Quant Analyst's backtest. Update these when the test is re-run.
MODEL_TEST = dict(
    games=1085,
    seasons="2023 to 2026",
    spread_win=48.3,   # % of games where our side of the spread beat the line (pushes dropped)
    total_win=49.7,    # same for over/under
    break_even=52.4,   # % needed to profit at -110
)

# Simple mode (plain-words pages, templates/simple/ and plain.py) is built but hidden for now: Benjamin asked on
# 2026-12-28 to hide it while the designer works out directions. With this off, everyone sees Advanced, the
# top-bar switch is gone and any saved "view" cookie is ignored. Set True to bring it back.
SIMPLE_MODE_ENABLED = False

# Injury statuses that earn the yellow highlight when they hit one of a team's key players
# (its leading passer, rusher and receiver this season).
KEY_INJURY_STATUSES = ("Out", "Doubtful")
