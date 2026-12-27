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

Bigger disagreements were no better than a coin flip. The 42% at 4+ points is 70 of 164 bets
(95% range about 35% to 51%, and at 5+ points it is back to 49%), too few to say the market knows
something we don't. It is no reason to bet against the model either.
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
- For games not played yet, nflverse leaves roof, temperature and wind blank. The model then
  treats a retractable roof (ARI, ATL, DAL, HOU, IND) as closed and takes temperature and wind
  from the forecast in `data/forecast.json`, or 55°F and 8 mph when there is no forecast. The
  backtest used recorded conditions, so the record above is for that, not for forecasts.
- The QB flag uses the listed starter, which is known shortly before kickoff, not days ahead.
- Half-life (150 days) and season carry (0.6) were first picked on 2020-2022 with a
  garbage-time-filtered EPA, which the app's data can't compute. `research/tune.py` reruns that grid
  with the plain EPA the code uses now (`research/tuning.json`): 150 days / 0.85 and 250 / 0.6 come
  out best on 2020-2022, and 150 / 0.6 is about 0.02 points behind them. We kept 150 / 0.6. The
  test years are not used in tuning.
- The spread used for home win chances (12.96 points) is measured on 2020-2022, not the test years.
- The app only keeps 2025-2026 play-by-play, so early-season 2027 ratings will lean on one fewer
  season than the backtest did.

## Player props

Not built yet. We can project player yards and touchdowns from the play-by-play we have, but we
can't test them against prop lines without a prop odds source, and none is free. The Odds API's
free tier covers main markets only. Props need a paid plan, which is Benjamin's call.
