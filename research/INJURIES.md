# Do injury reports beyond the QB help? No.

Quant Analyst, 2026-12-27. Code: `research/injuries_test.py`, numbers: `research/injuries_results.json`.

## Short version

Adding the official injury report to the model changes its accuracy by 0.03 points or less, and it
made the model slightly worse on the 2020-2022 tuning years. It doesn't close the gap to the
closing line. **The live model stays as it is, without the extra injury inputs.**

## What was tested

Each week, every player listed Out (counted fully), Doubtful (0.9) or Questionable (0.25) is
weighted by his snap share over his team's previous 4 games, so an injured starter counts about 1
and an injured backup about 0. These are added up by position group: offensive line, WR/TE/RB,
defensive line, linebackers, secondary, and QB. The spread model gets home minus away, and the
total model gets the sum. Final injury reports come out by Friday, before the closing line, so
this uses nothing the market didn't have.

Snap counts start in 2013, so the model is fit on 2014-2019, tuned on 2020-2022, and tested on 2023
onward. The "without" column below is the same model refit on the same years, so the comparison is
fair. About 68% of listed players matched a recent snap count. Most of the rest hadn't played lately,
so they count as 0, which is right.

## Results (average miss in points; lower is better)

| | Line | Without injuries | With injuries |
|---|---|---|---|
| Spreads, tuning 2020-22 | 9.75 | 10.11 | 10.11 |
| Spreads, test 2023-26 | 9.67 | 10.07 | 10.04 |
| Totals, tuning 2020-22 | 10.51 | 10.70 | 10.72 |
| Totals, test 2023-26 | 10.17 | 10.42 | 10.42 |

Against the spread, our side won 48.8% with injuries and 48.4% without (break-even is 52.4%).
Blended with the line, both versions land within 0.04 points of the line itself.

The weights mostly point the right way: a hurt receiver, linebacker or defensive back costs his
team about 0.7 to 1.2 points. The market already prices this in, so it adds nothing on top of the
line.

## Why we're not shipping it

Our rule is that the tuning years decide, and on those years it didn't help. Shipping it would
also mean the app has to download snap counts every day for no measurable gain.
It could still be worth showing injuries on the matchup page as information, without feeding
them into our number.

## What might still help (not tested)

- Opening lines or line movement. Beating the closing line is the hardest test there is.
  Those need a paid odds source.
- Players placed on injured reserve: they drop off the weekly report, so this test misses them
  once their 4-game window ends.
