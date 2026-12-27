# Spread and total model: test results

Quant Analyst, 2026-12-27. Code: `line_model.py`; rebuild with `python research/backtest.py PBP_DIR`.
Every number below is on games the model never saw while being fit or tuned.

## Short version

**The model does not beat the closing line.** Not for spreads, not for totals. When our number
disagrees with the line, betting our side would have lost money in 2023-2026. Use it as a
second opinion and a way to explain a game, not as a source of picks.

## Setup

- History: nflverse play-by-play and closing lines, 2010-2026 (4,368 games).
- Fit on 2011-2019, tuned on 2020-2022, final weights fit on 2011-2022, tested on 2023 through
  2026 week 16 (1,085 games). The weights in `line_model.json` have never seen a 2023+ game.
- Each prediction uses only games played before that week's first kickoff.
- Inputs: opponent-adjusted points, EPA per play, success rate, pass and run EPA (recent games
  weighted more), home field, neutral site, rest, division game, wind and cold, and a flag when a
  team starts a different QB than its usual one.
- Grading: the line is the consensus closing line. A pick wins if it beats the line, pushes are
  dropped, and a bet at -110 needs 52.4% to break even.

## Spreads (2023-2026, 1,085 games)

| | Average miss (points) |
|---|---|
| Closing line | 9.67 |
| Our model | 10.08 |
| Our model blended with the line | 9.71 |

| Bet our side when we disagree by at least | Bets | Won | Profit per $100 at -110 |
|---|---|---|---|
| 0 points (every game) | 1,059 | 48.3% | -$7.90 |
| 2 points | 474 | 47.0% | -$10.20 |
| 4 points | 162 | 42.0% | -$19.90 |

Bigger disagreements did worse, not better: when we strongly disagree with the market, the market
usually knows something we don't (injuries beyond the QB, weather updates, news).
Picking straight-up winners: model 64.1%, line favorite 67.8%. By season, the line was more
accurate every year (2023, 2024, 2025, 2026).

## Totals (2023-2026, 1,085 games)

| | Average miss (points) |
|---|---|
| Closing line | 10.17 |
| Our model | 10.47 |
| Our model blended with the line | 10.22 |

| Bet our side when we disagree by at least | Bets | Won | Profit per $100 at -110 |
|---|---|---|---|
| 0 points | 1,078 | 49.7% | -$5.10 |
| 2 points | 562 | 50.7% | -$3.20 |
| 4 points | 184 | 43.5% | -$17.00 |

2025 totals came out at 54.7% on every game, but 2023 was 45.2% and 2026 is 47.4%, so that is
noise, not an edge.

## What this means for the app

- Showing "our number" next to the line is fine, with this track record beside it.
- Don't label any game a "value bet" from this model. Nothing here supports it.
- The blended number (mostly the line, about 20% ours for spreads and 40% for totals) is the best
  fair-line estimate we have, and it is almost exactly the line.
- The model's real use is explaining a line: which team rates better on a per-play basis, and
  whether a QB change or wind is moving the number.

## Known limits

- Closing lines are the hardest target. Beating opening lines is a different question, but we
  don't have opening lines (they need a paid odds source).
- Injuries beyond the starting QB are not in the model yet. The weekly injury reports are now in
  `data/injuries.csv.gz`; adding them is the next test.
- The QB flag uses the listed starter, which is known shortly before kickoff, not days ahead.
- Half-life and season carry were picked on 2020-2022 using a garbage-time-filtered EPA. The app
  version uses plain EPA because the app's data has no win probability column; on the test years
  the difference was under 0.05 points of average miss.
- The app only keeps 2025-2026 play-by-play, so early-season 2027 ratings will lean on one fewer
  season than the backtest did.

## Player props

Not built yet. We can project player yards and touchdowns from the play-by-play we have, but we
can't test them against prop lines without a prop odds source, and none is free. The Odds API's
free tier covers main markets only. Props need a paid plan, which is Benjamin's call.
