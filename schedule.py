"""Schedule, game-day weather (forecast or typical) and the game predictor."""
import datetime
import json
import math
import os
from functools import lru_cache

import pandas as pd

import nfl_stats as ns
from venues import RETRACTABLE

DATA_DIR = ns.DATA_DIR
HOME_FIELD = 2.0      # points; modern NFL home edge
SCORE_SD = 13.5       # spread of real results around a prediction, in points
SHRINK_GAMES = 4      # early in a season, lean on last season until a team has ~4 games


def _mtime(name):
    path = os.path.join(DATA_DIR, name)
    return os.path.getmtime(path) if os.path.exists(path) else 0


@lru_cache(maxsize=2)
def _schedule(_stamp):
    path = os.path.join(DATA_DIR, "schedule.csv")
    if not os.path.exists(path):
        return pd.DataFrame()
    return pd.read_csv(path)  # regular season and any playoff games already set


def schedule():
    return _schedule(_mtime("schedule.csv"))


@lru_cache(maxsize=2)
def _forecasts(_stamp):
    path = os.path.join(DATA_DIR, "forecast.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


@lru_cache(maxsize=2)
def _climate(_stamp):
    path = os.path.join(DATA_DIR, "stadium_climate.csv")
    return pd.read_csv(path) if os.path.exists(path) else pd.DataFrame()


GAME_LENGTH = datetime.timedelta(hours=4)  # a game is over well within 4 hours of kickoff


def kickoff_time(row):
    """Kickoff as a timezone-aware Eastern datetime, or None when the schedule has no time."""
    from zoneinfo import ZoneInfo
    try:
        d = datetime.datetime.strptime(f"{row['gameday']} {row['gametime']}", "%Y-%m-%d %H:%M")
    except (ValueError, TypeError, KeyError):
        return None
    return d.replace(tzinfo=ZoneInfo("America/New_York"))


def game_state(row, now=None):
    """Where a game stands, judged by the clock because scores only arrive with the daily refresh.

    "final" (score in), "in_progress" (kicked off under 4 hours ago, no score yet),
    "score_pending" (should be over, score not in yet) or "upcoming".
    A game with no kickoff time counts as upcoming until its day has passed.
    """
    import pandas as pd
    if not pd.isna(row.get("home_score")):
        return "final"
    now = now or datetime.datetime.now(datetime.timezone.utc)
    ko = kickoff_time(row)
    if ko is None:
        from zoneinfo import ZoneInfo
        today = now.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
        return "score_pending" if str(row.get("gameday", "")) < today else "upcoming"
    if now < ko:
        return "upcoming"
    return "in_progress" if now < ko + GAME_LENGTH else "score_pending"


BEFORE_KICKOFF = datetime.timedelta(minutes=30)
AFTER_KICKOFF = datetime.timedelta(hours=5)  # a game plus the time nflverse takes to post the final score


def in_game_window(games, now=None):
    """True from 30 minutes before any of these games' kickoffs until 5 hours after it (scores may change)."""
    import pandas as pd
    now = now or datetime.datetime.now(datetime.timezone.utc)
    rows = games.to_dict("records") if isinstance(games, pd.DataFrame) else list(games)
    for r in rows:
        ko = kickoff_time(r)
        if ko is not None and ko - BEFORE_KICKOFF <= now <= ko + AFTER_KICKOFF:
            return True
    return False


STATE_LABELS = {"final": "Final", "in_progress": "In progress", "score_pending": "Final, score pending"}


def kickoff_label(row):
    try:
        d = datetime.datetime.strptime(f"{row['gameday']} {row['gametime']}", "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return str(row.get("gameday", ""))
    return d.strftime("%a %b %-d · %-I:%M %p ET")


def game_weather(row):
    """Weather for a scheduled game: live forecast if we have one, else the stadium's typical weather that month."""
    sid, roof = row.get("stadium_id"), str(row.get("roof"))
    if roof == "dome":
        return dict(condition="Indoors", label="Dome", source="Indoor stadium", forecast=False)
    if sid in RETRACTABLE or roof == "closed":
        return dict(condition="Indoors", label="Retractable roof, likely closed", source="Indoor stadium",
                    forecast=False)
    fc = _forecasts(_mtime("forecast.json")).get(row.get("game_id"))
    if fc:
        text = f"{fc.get('text', '')} {'(%s%% chance of rain)' % fc['precip'] if fc.get('precip') else ''}".strip()
        cond = bucket(fc.get("temp"), fc.get("wind"), fc.get("text", ""), fc.get("precip"))
        return dict(condition=cond, label=f"{fc.get('temp')}°F, wind {fc.get('wind')} mph, {text}",
                    source=f"Forecast from {fc['source']}, {fc['fetched']}", forecast=True,
                    temp=fc.get("temp"), wind=fc.get("wind"))
    clim = _climate(_mtime("stadium_climate.csv"))
    try:
        month = int(str(row.get("gameday"))[5:7])
    except ValueError:
        month = None
    if len(clim) and month:
        m = clim[(clim["stadium_id"] == sid) & (clim["month"] == month)]
        if len(m):
            t, w = float(m["temp"].iloc[0]), float(m["wind"].iloc[0])
            return dict(condition=bucket(t, w, "", None), forecast=False, temp=t, wind=w,
                        label=f"Typically about {t:.0f}°F, wind {w:.0f} mph",
                        source=f"No forecast yet; typical for this stadium in {datetime.date(2000, month, 1):%B}")
    return dict(condition="Mild (41-79°F)", label="Unknown", source="No forecast or history for this stadium",
                forecast=False)


def bucket(temp, wind, text, precip):
    text = str(text).lower()
    wet = precip is None or precip >= 50
    if ("snow" in text or "flurr" in text) and wet:
        return "Snow"
    if any(w in text for w in ("rain", "shower", "drizzle", "storm", "thunder")) and wet:
        return "Rain"
    if wind is not None and wind >= 15:
        return "Windy (15+ mph)"
    if temp is not None and temp <= 40:
        return "Cold (40°F or less)"
    if temp is not None and temp >= 80:
        return "Hot (80°F+)"
    return "Mild (41-79°F)"


ROUNDS = {19: "Wild Card round", 20: "Divisional round", 21: "Conference championships", 22: "Super Bowl"}


def week_label(week):
    try:
        week = int(week)
    except (TypeError, ValueError):
        return str(week)
    return ROUNDS.get(week, f"Week {week}")


def week_short(week):
    return {19: "Wild Card", 20: "Divisional", 21: "Conference", 22: "Super Bowl"}.get(int(week), f"Week {int(week)}")


def upcoming_weeks(season):
    s = schedule()
    s = s[s["season"] == season]
    open_weeks = sorted(s[s["home_score"].isna()]["week"].unique())
    return [int(w) for w in open_weeks]


def _with_book_lines(rows):
    """Fill blank lines on unplayed games from saved Odds API lines (nflverse always wins when it has one)."""
    import odds_lines  # here, not at the top: odds_lines imports live_scores, which imports this module
    saved = odds_lines.load()
    return [odds_lines.fill(r, saved) for r in rows] if saved else rows


def week_games(season, week):
    s = schedule()
    return _with_book_lines(s[(s["season"] == season) & (s["week"] == week)].to_dict("records"))


def find_game(season, home, away):
    """Next unplayed game between these teams (either way round), if scheduled."""
    s = schedule()
    if s.empty:
        return None
    m = s[(s["season"] == season) & s["home_score"].isna() &
          (((s["home_team"] == home) & (s["away_team"] == away)) |
           ((s["home_team"] == away) & (s["away_team"] == home)))]
    return _with_book_lines([m.sort_values("week").iloc[0].to_dict()])[0] if len(m) else None


def last_game(season, home, away):
    """The latest played game between these teams (either way round), if they've met."""
    s = schedule()
    if s.empty:
        return None
    m = s[(s["season"] == season) & s["home_score"].notna() &
          (((s["home_team"] == home) & (s["away_team"] == away)) |
           ((s["home_team"] == away) & (s["away_team"] == home)))]
    return m.sort_values("week").iloc[-1].to_dict() if len(m) else None


# ---------- Predictor ----------

def _ratings(season):
    """Points above/below league average, scored and allowed, shrunk toward last season early on."""
    t = ns.team_table(season)
    league = float(t["pf"].sum() / t["gp"].sum())
    off = t["off_ppg"] - league
    dfn = t["def_ppg"] - league
    prev = season - 1
    if prev in ns.available_seasons():
        p = ns.team_table(prev)
        pl = float(p["pf"].sum() / p["gp"].sum())
        prior_off = (0.5 * (p["off_ppg"] - pl)).reindex(t.index).fillna(0)
        prior_def = (0.5 * (p["def_ppg"] - pl)).reindex(t.index).fillna(0)
    else:
        prior_off = prior_def = pd.Series(0.0, index=t.index)
    w = t["gp"] / (t["gp"] + SHRINK_GAMES)
    return league, w * off + (1 - w) * prior_off, w * dfn + (1 - w) * prior_def


def weather_effect(seasons, team, condition):
    """Extra points a team tends to score in a condition: league-wide effect plus a damped team effect."""
    league_all = ns.weather_splits(seasons)
    tot_g = sum(r["games"] for r in league_all) or 1
    overall = sum(r["ppg"] * r["games"] for r in league_all) / tot_g
    lg = next((r for r in league_all if r["condition"] == condition), None)
    effect = 0.0
    if lg:
        effect += (lg["ppg"] - overall) * lg["games"] / (lg["games"] + 20)
    team_rows = ns.weather_splits(seasons, team)
    tg = sum(r["games"] for r in team_rows) or 1
    t_over = sum(r["ppg"] * r["games"] for r in team_rows) / tg
    tr = next((r for r in team_rows if r["condition"] == condition), None)
    if tr and lg:
        effect += 0.5 * ((tr["ppg"] - t_over) - (lg["ppg"] - overall)) * tr["games"] / (tr["games"] + 6)
    return effect


def predict(season, home, away, condition, neutral=False):
    league, off, dfn = _ratings(season)
    seasons = [s for s in ns.available_seasons() if s <= season][:2]
    hfa = 0 if neutral else HOME_FIELD / 2
    parts = {}
    for team, opp, sign in ((home, away, 1), (away, home, -1)):
        wx = weather_effect(seasons, team, condition)
        parts[team] = dict(base=league, offense=float(off[team]), defense=float(dfn[opp]),
                           home=hfa * sign, weather=wx)
        parts[team]["total"] = max(3.0, sum(parts[team].values()))
    margin = parts[home]["total"] - parts[away]["total"]
    p_home = 0.5 * (1 + math.erf(margin / (SCORE_SD * math.sqrt(2))))
    return dict(home=home, away=away, parts=parts, margin=margin, p_home=p_home,
                home_pts=round(parts[home]["total"]), away_pts=round(parts[away]["total"]),
                condition=condition, neutral=neutral, league=league)


def matchup_keys(season, a, b, n=4):
    """The biggest gaps between one team's offense and the other's defense, by league rank."""
    t = ns.team_table(season)
    pairs = [("off_pass_epa", "def_pass_epa", "Passing game"), ("off_rush_epa", "def_rush_epa", "Running game"),
             ("off_third", "def_third", "3rd downs"), ("off_rz", "def_rz", "Red zone"),
             ("off_sacks_pg", "def_sacks_pg", "Pass protection vs pass rush"),
             ("off_to_pg", "def_to_pg", "Ball security vs takeaways")]
    keys = []
    for o, d, label in pairs:
        for x, y in ((a, b), (b, a)):
            ro, rd = t.loc[x, f"{o}_rank"], t.loc[y, f"{d}_rank"]
            if pd.isna(ro) or pd.isna(rd):
                continue
            gap = int(rd) - int(ro)   # positive: offense is ranked better than the defense it faces
            keys.append(dict(label=label, off=x, deff=y, off_rank=int(ro), def_rank=int(rd), gap=gap))
    keys.sort(key=lambda k: -abs(k["gap"]))
    half = n // 2  # show both sides of the ball: each team's offense gets its biggest matchups
    picked = [k for k in keys if k["off"] == a][:half] + [k for k in keys if k["off"] == b][:half]
    return sorted(picked, key=lambda k: -abs(k["gap"]))
