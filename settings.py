"""Settings that product decisions may change. Keep them here so each lives in one place."""

# Product name, shown in the top bar and page titles. Benjamin picked it on 2026-12-27 (first "Linework", then "Linework Analytics").
BRAND = "Linework Analytics"

# How the model did against closing lines on games it never saw (2023 through 2026 week 16).
# Source: research/RESULTS.md from the Quant Analyst's backtest. Update these when the test is re-run.
MODEL_TEST = dict(
    games=1085,
    seasons="2023 to 2026",
    spread_win=48.3,   # % of games where our side of the spread beat the line (pushes dropped)
    total_win=49.7,    # same for over/under
    break_even=52.4,   # % needed to profit at -110
)

# Injury statuses that earn the yellow highlight when they hit one of a team's key players
# (its leading passer, rusher and receiver this season).
KEY_INJURY_STATUSES = ("Out", "Doubtful")
