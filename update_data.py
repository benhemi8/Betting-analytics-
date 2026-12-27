"""Download nflverse play-by-play data and save a slim, compressed copy for the app.

Usage:
    python update_data.py            # current season (and last season if missing)
    python update_data.py 2025 2026  # specific seasons

It also saves the season schedule (data/schedule.csv), typical game-day weather for
every stadium (data/stadium_climate.csv), kickoff forecasts for the next week of
games (data/forecast.json), closing betting lines for every game since 1999
(data/lines_history.csv.gz) and the official weekly injury reports (data/injuries.csv.gz).

A line the source has blanked is never erased: the last known spread, total and prices are kept with
the time the source last showed them (spread_seen_utc, total_seen_utc, moneyline_seen_utc). Lines saved by
hand in line_snapshots/ fill gaps the same way; they are never estimates.

The app only reads the small files in data/, so run this wherever you have
internet access (your own computer, or PythonAnywhere) and upload the resulting files.
"""
import datetime
import io
import json
import os
import sys

import pandas as pd
import requests

from venues import INTERNATIONAL, STADIUMS

URL = "https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_{season}.parquet"
SCHEDULE_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
SCHEDULE_KEEP = ["game_id", "season", "game_type", "week", "gameday", "weekday", "gametime", "away_team",
                 "home_team", "away_score", "home_score", "location", "roof", "stadium", "stadium_id",
                 "spread_line", "total_line", "div_game",
                 # Closing betting lines (one consensus line per game). spread_line is the home team's
                 # expected margin: positive means the home team is favored. Odds are American style.
                 "away_moneyline", "home_moneyline", "away_spread_odds", "home_spread_odds",
                 "over_odds", "under_odds", "away_rest", "home_rest", "away_qb_name", "home_qb_name"]
LINES_KEEP = ["game_id", "season", "game_type", "week", "gameday", "away_team", "home_team", "away_score",
              "home_score", "result", "total", "overtime", "location", "roof", "surface", "temp", "wind",
              "div_game", "away_rest", "home_rest", "spread_line", "away_spread_odds", "home_spread_odds",
              "total_line", "over_odds", "under_odds", "away_moneyline", "home_moneyline",
              "away_qb_name", "home_qb_name"]
# Betting lines come in three groups. A group is taken whole from one place, so a spread is never paired with
# another day's prices. Each group gets a "<group>_seen_utc" column: the last time the source showed it.
LINE_GROUPS = {
    "spread": ["spread_line", "away_spread_odds", "home_spread_odds"],
    "total": ["total_line", "over_odds", "under_odds"],
    "moneyline": ["away_moneyline", "home_moneyline"],
}
LINE_SEEN = [f"{k}_seen_utc" for k in LINE_GROUPS]
SNAPSHOT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "line_snapshots")
ROSTER_URL = "https://github.com/nflverse/nflverse-data/releases/download/rosters/roster_{season}.csv"
ROSTER_KEEP = ["season", "gsis_id", "full_name", "team", "position", "depth_chart_position"]
ROSTER_MIN_ROWS = 1000  # a real season roster has ~3,000 players; fewer means a broken download
INJURY_URL = "https://github.com/nflverse/nflverse-data/releases/download/injuries/injuries_{season}.csv"
INJURY_KEEP = ["season", "game_type", "team", "week", "gsis_id", "position", "full_name",
               "report_primary_injury", "report_status", "practice_primary_injury", "practice_status",
               "date_modified"]
USER_AGENT = "nfl-team-analytics (personal project)"
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

KEEP = [
    "game_id", "season", "season_type", "week", "game_date", "home_team", "away_team", "home_score", "away_score",
    "posteam", "defteam", "play_type", "pass", "rush", "qb_scramble", "yards_gained", "epa", "success",
    "complete_pass", "pass_attempt", "passing_yards", "rushing_yards", "receiving_yards",
    "passer_player_id", "passer_player_name", "rusher_player_id", "rusher_player_name",
    "receiver_player_id", "receiver_player_name",
    "touchdown", "pass_touchdown", "rush_touchdown", "return_touchdown", "td_team",
    "td_player_id", "td_player_name", "interception", "fumble_lost", "sack",
    "sack_player_name", "half_sack_1_player_name", "half_sack_2_player_name", "interception_player_name",
    "down", "third_down_converted", "third_down_failed", "yardline_100", "fixed_drive", "fixed_drive_result",
    "first_down", "air_yards", "pass_length", "pass_location", "run_location", "run_gap",
    "weather", "temp", "wind", "roof",
    # Game situation, for splits by down and distance, quarter and score, and the garbage-time filter.
    "ydstogo", "qtr", "score_differential", "wp", "half_seconds_remaining",
]


def current_season(today=None):
    today = today or datetime.date.today()
    # NFL seasons start in September; Jan-Aug games belong to the previous season.
    return today.year if today.month >= 9 else today.year - 1


def fetch(season):
    print(f"Downloading {season} play-by-play...")
    resp = requests.get(URL.format(season=season), timeout=120)
    resp.raise_for_status()
    df = pd.read_parquet(io.BytesIO(resp.content))
    df = df[[c for c in KEEP if c in df.columns]]
    if "wp" in df.columns:
        df["wp"] = df["wp"].round(3)  # 3 decimals is plenty for a garbage-time cutoff and keeps the file small
    out = os.path.join(DATA_DIR, f"pbp_{season}.csv.gz")
    df.to_csv(out, index=False, compression="gzip")
    print(f"  saved {len(df):,} plays through week {int(df['week'].max())} -> {out}")


SCHEDULE_TYPES = ["REG", "WC", "DIV", "CON", "SB"]  # regular season plus playoff games once they're set
SCHEDULE_MIN_ROWS = 5000  # the real games file has every game since 1999 (7,500+ rows)


MAX_LOST_GAMES = 5  # nflverse sometimes moves (new id) or drops a game; a cut-off file loses hundreds


def _looks_cut_off(text):
    """True if the file doesn't end with a complete row (a transfer cut in the middle of a line)."""
    if not text.endswith("\n"):
        return True
    import csv
    lines = text.rstrip("\r\n").splitlines()
    if len(lines) < 2:
        return True
    head, last = next(csv.reader([lines[0]])), next(csv.reader([lines[-1]]))
    return len(last) != len(head)


def download_games():
    """The nflverse games file (scores, kickoff times, betting lines) as a DataFrame.

    Raises if the download fails or the file looks wrong, so a caller never writes a bad file.
    A few games may move (new id) or disappear between downloads; more than MAX_LOST_GAMES means a bad file.
    """
    resp = requests.get(SCHEDULE_URL, timeout=120)
    resp.raise_for_status()
    text = resp.content.decode("utf-8", errors="replace")
    if _looks_cut_off(text):
        raise ValueError("games file ends in the middle of a row; refusing a cut-off download")
    g = pd.read_csv(io.StringIO(text))
    missing = {"game_id", "season", "game_type", "home_score", "spread_line"} - set(g.columns)
    if missing or len(g) < SCHEDULE_MIN_ROWS or g["game_id"].duplicated().any():
        raise ValueError(f"games file looks wrong: {len(g)} rows, missing {sorted(missing)}")
    problems = []
    path = os.path.join(DATA_DIR, "lines_history.csv.gz")
    if os.path.exists(path):
        try:
            known = set(pd.read_csv(path, usecols=["game_id"])["game_id"])
        except Exception:  # noqa: BLE001 - an unreadable saved file can't be compared
            known = set()
        lost = known - set(g["game_id"])
        if len(lost) > MAX_LOST_GAMES:
            problems.append(f"{len(lost)} games we already have are missing (e.g. {sorted(lost)[-1]})")
    sched_path = os.path.join(DATA_DIR, "schedule.csv")
    if os.path.exists(sched_path):
        try:
            saved = pd.read_csv(sched_path, usecols=["game_id", "season", "game_type", "home_score"])
        except Exception:  # noqa: BLE001 - unreadable: nothing to compare with
            saved = pd.DataFrame(columns=["game_id", "season", "game_type", "home_score"])
        have = saved[saved["game_type"].isin(SCHEDULE_TYPES)].groupby("season").size()
        new = g[g["game_type"].isin(SCHEDULE_TYPES)].groupby("season").size()
        short = {int(k): (int(new.get(k, 0)), int(v)) for k, v in have.items() if v - new.get(k, 0) > MAX_LOST_GAMES}
        if short:
            problems.append(f"seasons with far fewer games than saved (new, saved): {short}")
        unscored = set(saved.dropna(subset=["home_score"])["game_id"]) - set(g.loc[g["home_score"].notna(), "game_id"])
        if len(unscored) > MAX_LOST_GAMES:
            problems.append(f"{len(unscored)} saved final scores are gone")
    if problems:
        raise ValueError("refusing the games file: " + "; ".join(problems))
    return g


def _write_atomic(df, name, **kw):
    """Write data/<name> in one step (temp file, then rename), so a reader never sees half a file."""
    path = os.path.join(DATA_DIR, name)
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False, **kw)
    os.replace(tmp, path)


def write_schedule_files(g, seasons):
    """Save schedule.csv and lines_history.csv.gz from a downloaded games file. Known lines are kept.

    Returns the schedule rows written.
    """
    g = keep_known_lines(g)
    sched = g[g["season"].isin(seasons) & g["game_type"].isin(SCHEDULE_TYPES)][SCHEDULE_KEEP + LINE_SEEN]
    lines = g[g["game_type"].isin(SCHEDULE_TYPES)][[c for c in LINES_KEEP + LINE_SEEN if c in g.columns]]
    _write_atomic(sched, "schedule.csv")
    _write_atomic(lines, "lines_history.csv.gz", compression="gzip")
    print(f"  saved {len(sched)} games; closing lines for {lines['spread_line'].notna().sum():,} games "
          f"since {lines['season'].min()}")
    return sched


def fetch_schedule(seasons):
    """Season schedule plus typical weather per stadium and month (from every past game's game-day reading)."""
    print("Downloading schedule...")
    g = download_games()
    sched = write_schedule_files(g, seasons)
    past = g.dropna(subset=["temp"]).copy()
    past["month"] = pd.to_datetime(past["gameday"]).dt.month
    climate = past.groupby(["stadium_id", "month"]).agg(
        temp=("temp", "median"), wind=("wind", "median"), games=("game_id", "size")).reset_index()
    _write_atomic(climate, "stadium_climate.csv")
    return sched


def _known_lines():
    """Lines we already have: the last saved lines_history, then any saved snapshots in line_snapshots/.

    Returns one row per game_id with the line columns and <group>_seen_utc. The newest sighting of each
    group wins. Rows from an old lines_history with no seen time keep a blank time (unknown).
    """
    frames = []
    path = os.path.join(DATA_DIR, "lines_history.csv.gz")
    if os.path.exists(path):
        frames.append(pd.read_csv(path))
    if os.path.isdir(SNAPSHOT_DIR):
        for name in sorted(os.listdir(SNAPSHOT_DIR)):
            if name.endswith(".csv"):
                snap = pd.read_csv(os.path.join(SNAPSHOT_DIR, name))
                for seen in LINE_SEEN:  # a snapshot has one seen_utc for the whole row
                    snap[seen] = snap["seen_utc"]
                frames.append(snap.drop(columns="seen_utc"))
    if not frames:
        return pd.DataFrame(columns=["game_id"])
    out = None
    for group, cols in LINE_GROUPS.items():
        seen = f"{group}_seen_utc"
        parts = [f.reindex(columns=["game_id", *cols, seen]) for f in frames]
        d = pd.concat(parts, ignore_index=True).dropna(subset=[cols[0]])
        # Newest sighting first; a blank time counts as oldest. Later frames win ties (snapshots are newer).
        d["_order"] = range(len(d))
        d = d.sort_values([seen, "_order"], ascending=[False, False], na_position="last")
        d = d.drop_duplicates("game_id").drop(columns="_order").set_index("game_id")
        out = d if out is None else out.join(d, how="outer")
    return out.reset_index()


def keep_known_lines(g, now=None):
    """Never let a blank in the source erase a line we already have.

    For each game and line group: if the source has the line, take it and stamp it as seen now.
    If the source is blank, keep the last known line and its seen time. Nothing is ever estimated.
    """
    now = now or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    known = _known_lines().set_index("game_id")
    g = g.copy()
    restored = 0
    for group, cols in LINE_GROUPS.items():
        seen = f"{group}_seen_utc"
        for c in cols:
            if c not in g.columns:
                g[c] = pd.NA
        has = g[cols[0]].notna()
        g[seen] = None
        g.loc[has, seen] = now
        if known.empty or cols[0] not in known.columns:
            continue
        k = known.reindex(g["game_id"])
        fill = ~has.to_numpy() & k[cols[0]].notna().to_numpy()
        for c in cols + [seen]:
            g.loc[fill, c] = k[c].to_numpy()[fill]
        restored += int(fill.sum())
    if restored:
        print(f"  kept {restored} last-known line groups the source had blanked")
    return g


def fetch_injuries(seasons):
    """Official weekly NFL injury reports (game status + practice participation), via nflverse.

    A season with no reports yet (404) is skipped. Returns the latest report week per season.
    """
    print("Downloading injury reports...")
    frames, weeks = [], {}
    for season in seasons:
        resp = requests.get(INJURY_URL.format(season=season), timeout=120)
        if resp.status_code == 404:
            print(f"  no injury reports for {season} yet")
            continue
        resp.raise_for_status()
        d = pd.read_csv(io.BytesIO(resp.content))
        d = d[[c for c in INJURY_KEEP if c in d.columns]]
        frames.append(d)
        weeks[str(season)] = int(d["week"].max())
    if frames:
        inj = pd.concat(frames, ignore_index=True)
        inj.to_csv(os.path.join(DATA_DIR, "injuries.csv.gz"), index=False, compression="gzip")
        print(f"  saved {len(inj):,} injury report rows, latest weeks {weeks}")
    return weeks


def fetch_rosters(seasons):
    """Player positions per season (nflverse rosters) -> data/rosters.csv.gz, for stats allowed by position.

    A season whose download fails or looks wrong keeps the rows we already had for it, so a bad
    refresh never empties the file. The file is replaced in one step, never left half-written.
    Returns {season: "new" | "kept" | "missing"}.
    """
    print("Downloading rosters...")
    path = os.path.join(DATA_DIR, "rosters.csv.gz")
    old = pd.DataFrame(columns=ROSTER_KEEP)
    if os.path.exists(path):
        try:
            old = pd.read_csv(path)
            if "season" not in old.columns:
                raise ValueError("no season column")
        except Exception as e:  # noqa: BLE001 - a damaged saved file must not stop the refresh
            print(f"  saved roster file is unreadable ({e}); rebuilding it from fresh downloads only")
            old = pd.DataFrame(columns=ROSTER_KEEP)
    frames, result = [], {}
    for season in seasons:
        try:
            resp = requests.get(ROSTER_URL.format(season=season), timeout=120)
            resp.raise_for_status()
            d = pd.read_csv(io.BytesIO(resp.content))
            missing = set(ROSTER_KEEP) - set(d.columns)
            if missing or len(d) < ROSTER_MIN_ROWS:
                raise ValueError(f"{len(d)} rows, missing columns {sorted(missing)}")
            d = d[ROSTER_KEEP].dropna(subset=["gsis_id"]).drop_duplicates(["season", "gsis_id"], keep="last")
            frames.append(d)
            result[season] = "new"
        except Exception as e:  # noqa: BLE001 - keep what we have
            prev = old[old["season"] == season]
            print(f"  roster {season} download failed ({e}); keeping {len(prev)} saved rows")
            frames.append(prev)
            result[season] = "kept" if len(prev) else "missing"
    others = old[~old["season"].isin(seasons)]  # seasons not refreshed this time stay as they were
    out = pd.concat([others, *frames], ignore_index=True)
    if out.empty:
        return result
    tmp = path + ".tmp"
    out.sort_values(["season", "gsis_id"]).to_csv(tmp, index=False, compression="gzip")
    os.replace(tmp, path)
    print(f"  saved {len(out):,} roster rows {result}")
    return result


def kickoff_utc(row):
    from zoneinfo import ZoneInfo
    local = datetime.datetime.strptime(f"{row['gameday']} {row['gametime']}", "%Y-%m-%d %H:%M")
    return local.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(datetime.timezone.utc)


def _nws(lat, lon, when):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/geo+json"}
    pts = requests.get(f"https://api.weather.gov/points/{lat},{lon}", headers=headers, timeout=30)
    pts.raise_for_status()
    hourly = requests.get(pts.json()["properties"]["forecastHourly"], headers=headers, timeout=30)
    hourly.raise_for_status()
    for p in hourly.json()["properties"]["periods"]:
        start = datetime.datetime.fromisoformat(p["startTime"])
        end = datetime.datetime.fromisoformat(p["endTime"])
        if start <= when < end:
            wind = [int(x) for x in str(p.get("windSpeed", "")).replace("mph", "").replace("to", " ").split() if x.isdigit()]
            return dict(temp=p["temperature"], wind=max(wind) if wind else None, text=p["shortForecast"],
                        precip=(p.get("probabilityOfPrecipitation") or {}).get("value"), source="National Weather Service")
    return None


WMO = {0: "Clear", 1: "Mostly Clear", 2: "Partly Cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog", 51: "Drizzle",
       53: "Drizzle", 55: "Drizzle", 61: "Light Rain", 63: "Rain", 65: "Heavy Rain", 71: "Light Snow",
       73: "Snow", 75: "Heavy Snow", 80: "Rain Showers", 81: "Rain Showers", 82: "Heavy Rain Showers",
       85: "Snow Showers", 86: "Snow Showers", 95: "Thunderstorms", 96: "Thunderstorms", 99: "Thunderstorms"}


def _open_meteo(lat, lon, when):
    resp = requests.get("https://api.open-meteo.com/v1/forecast", timeout=30, params=dict(
        latitude=lat, longitude=lon, hourly="temperature_2m,wind_speed_10m,precipitation_probability,weather_code",
        temperature_unit="fahrenheit", wind_speed_unit="mph", timezone="UTC", forecast_days=16))
    resp.raise_for_status()
    h = resp.json()["hourly"]
    key = when.strftime("%Y-%m-%dT%H:00")
    if key not in h["time"]:
        return None
    i = h["time"].index(key)
    return dict(temp=round(h["temperature_2m"][i]), wind=round(h["wind_speed_10m"][i]),
                text=WMO.get(h["weather_code"][i], ""), precip=h["precipitation_probability"][i], source="Open-Meteo")


def fetch_forecasts(sched, days=8):
    """Kickoff forecast for outdoor games in the next `days` days. Failures are skipped, not fatal."""
    now = datetime.datetime.now(datetime.timezone.utc)
    out = {}
    upcoming = sched[sched["home_score"].isna()]
    for _, row in upcoming.iterrows():
        try:
            when = kickoff_utc(row)
        except (ValueError, TypeError):
            continue
        if not (now - datetime.timedelta(hours=4) <= when <= now + datetime.timedelta(days=days)):
            continue
        if str(row["roof"]) == "dome" or row["stadium_id"] not in STADIUMS:
            continue
        lat, lon = STADIUMS[row["stadium_id"]]
        try:
            fc = (_open_meteo if row["stadium_id"] in INTERNATIONAL else _nws)(lat, lon, when)
            if fc is None and row["stadium_id"] not in INTERNATIONAL:
                fc = _open_meteo(lat, lon, when)
        except Exception as e:  # noqa: BLE001 - a forecast service hiccup should never stop the data refresh
            print(f"  forecast failed for {row['game_id']}: {e}")
            continue
        if fc:
            fc["fetched"] = now.strftime("%Y-%m-%d %H:%M UTC")
            out[row["game_id"]] = fc
    with open(os.path.join(DATA_DIR, "forecast.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(f"  saved forecasts for {len(out)} outdoor games")


def _has_all_columns(path):
    if not os.path.exists(path):
        return False
    have = set(pd.read_csv(path, nrows=0).columns)
    return {"first_down", "air_yards", "pass_location", "run_gap", "ydstogo", "wp"} <= have


def main(argv):
    os.makedirs(DATA_DIR, exist_ok=True)
    import fcntl
    with open(os.path.join(DATA_DIR, ".refresh.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # quick_refresh.py waits while this runs, and the other way round
        _main(argv)


def _main(argv):
    if argv:
        seasons = [int(s) for s in argv]
    else:
        cur = current_season()
        seasons = [cur]
        if not _has_all_columns(os.path.join(DATA_DIR, f"pbp_{cur - 1}.csv.gz")):
            seasons.insert(0, cur - 1)  # missing, or saved before newer columns were added
    for season in seasons:
        fetch(season)
    on_disk = sorted({int(f[4:8]) for f in os.listdir(DATA_DIR) if f.startswith("pbp_")} | set(seasons))
    try:
        sched = fetch_schedule(on_disk)
    except Exception as e:  # noqa: BLE001 - keep the saved schedule and still do the rest of the refresh
        print(f"  schedule download refused or failed, keeping the saved one: {e}")
        path = os.path.join(DATA_DIR, "schedule.csv")
        sched = pd.read_csv(path) if os.path.exists(path) else pd.DataFrame()
    if len(sched):
        fetch_forecasts(sched)
    try:
        injury_weeks = fetch_injuries(on_disk)
    except Exception as e:  # noqa: BLE001 - keep the rest of the refresh even if injuries fail
        print(f"  injury download failed: {e}")
        injury_weeks = None
    fetch_rosters(on_disk)  # never raises: a failed season keeps its saved rows
    write_status(on_disk, injury_weeks)


def write_status(seasons, injury_weeks=None):
    """Record when the data was last refreshed and how far each season goes, for the site footer."""
    info = {}
    for season in seasons:
        path = os.path.join(DATA_DIR, f"pbp_{season}.csv.gz")
        if not os.path.exists(path):
            continue
        d = pd.read_csv(path, usecols=["week", "game_date", "season_type"])
        reg = d[d["season_type"] == "REG"]
        info[str(season)] = dict(week=int(reg["week"].max()) if len(reg) else None,
                                 last_game=str(d["game_date"].max()), plays=int(len(d)))
    status = dict(updated_utc=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  seasons=info)
    if injury_weeks is not None:
        status["injury_report_week"] = injury_weeks
    elif os.path.exists(os.path.join(DATA_DIR, "status.json")):
        with open(os.path.join(DATA_DIR, "status.json")) as f:  # keep the last good value
            old = json.load(f).get("injury_report_week")
        if old:
            status["injury_report_week"] = old
    with open(os.path.join(DATA_DIR, "status.json"), "w") as f:
        json.dump(status, f, indent=1)
    print(f"  status: {status}")


if __name__ == "__main__":
    main(sys.argv[1:])
