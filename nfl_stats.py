"""All the NFL number crunching. Reads the slim play-by-play files in data/."""
import glob
import os
import re
from functools import lru_cache

import pandas as pd

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

TEAMS = {
    "ARI": ("Arizona Cardinals", "#97233F"), "ATL": ("Atlanta Falcons", "#A71930"),
    "BAL": ("Baltimore Ravens", "#241773"), "BUF": ("Buffalo Bills", "#00338D"),
    "CAR": ("Carolina Panthers", "#0085CA"), "CHI": ("Chicago Bears", "#0B162A"),
    "CIN": ("Cincinnati Bengals", "#FB4F14"), "CLE": ("Cleveland Browns", "#311D00"),
    "DAL": ("Dallas Cowboys", "#003594"), "DEN": ("Denver Broncos", "#FB4F14"),
    "DET": ("Detroit Lions", "#0076B6"), "GB": ("Green Bay Packers", "#203731"),
    "HOU": ("Houston Texans", "#03202F"), "IND": ("Indianapolis Colts", "#002C5F"),
    "JAX": ("Jacksonville Jaguars", "#006778"), "KC": ("Kansas City Chiefs", "#E31837"),
    "LA": ("Los Angeles Rams", "#003594"), "LAC": ("Los Angeles Chargers", "#0080C6"),
    "LV": ("Las Vegas Raiders", "#000000"), "MIA": ("Miami Dolphins", "#008E97"),
    "MIN": ("Minnesota Vikings", "#4F2683"), "NE": ("New England Patriots", "#002244"),
    "NO": ("New Orleans Saints", "#9F8958"), "NYG": ("New York Giants", "#0B2265"),
    "NYJ": ("New York Jets", "#125740"), "PHI": ("Philadelphia Eagles", "#004C54"),
    "PIT": ("Pittsburgh Steelers", "#FFB612"), "SEA": ("Seattle Seahawks", "#002244"),
    "SF": ("San Francisco 49ers", "#AA0000"), "TB": ("Tampa Bay Buccaneers", "#D50A0A"),
    "TEN": ("Tennessee Titans", "#4B92DB"), "WAS": ("Washington Commanders", "#5A1414"),
}

DIVISIONS = {
    "AFC East": ["BUF", "MIA", "NE", "NYJ"], "AFC North": ["BAL", "CIN", "CLE", "PIT"],
    "AFC South": ["HOU", "IND", "JAX", "TEN"], "AFC West": ["DEN", "KC", "LV", "LAC"],
    "NFC East": ["DAL", "NYG", "PHI", "WAS"], "NFC North": ["CHI", "DET", "GB", "MIN"],
    "NFC South": ["ATL", "CAR", "NO", "TB"], "NFC West": ["ARI", "LA", "SF", "SEA"],
}

WEATHER_ORDER = ["Indoors", "Hot (80°F+)", "Mild (41-79°F)", "Cold (40°F or less)",
                 "Windy (15+ mph)", "Rain", "Snow"]

# (key, label, side, higher_is_better, format)
METRICS = [
    ("off_ppg", "Points scored per game", "Offense", True, "{:.1f}"),
    ("off_ypg", "Total yards per game", "Offense", True, "{:.1f}"),
    ("off_pass_epa", "Passing efficiency (EPA/dropback)", "Offense", True, "{:+.3f}"),
    ("off_rush_epa", "Rushing efficiency (EPA/rush)", "Offense", True, "{:+.3f}"),
    ("off_third", "3rd down conversion %", "Offense", True, "{:.1%}"),
    ("off_rz", "Red zone TD %", "Offense", True, "{:.1%}"),
    ("off_to_pg", "Turnovers per game", "Offense", False, "{:.2f}"),
    ("off_sacks_pg", "Sacks allowed per game", "Offense", False, "{:.2f}"),
    ("def_ppg", "Points allowed per game", "Defense", False, "{:.1f}"),
    ("def_ypg", "Yards allowed per game", "Defense", False, "{:.1f}"),
    ("def_pass_epa", "Pass defense (EPA/dropback allowed)", "Defense", False, "{:+.3f}"),
    ("def_rush_epa", "Run defense (EPA/rush allowed)", "Defense", False, "{:+.3f}"),
    ("def_third", "3rd down % allowed", "Defense", False, "{:.1%}"),
    ("def_rz", "Red zone TD % allowed", "Defense", False, "{:.1%}"),
    ("def_to_pg", "Takeaways per game", "Defense", True, "{:.2f}"),
    ("def_sacks_pg", "Sacks per game", "Defense", True, "{:.2f}"),
]


def fmt_value(v, spec):
    try:
        return "-" if v is None or pd.isna(v) else spec.format(v)
    except (ValueError, TypeError):
        return "-"


def data_status():
    """When the data was last refreshed (UTC) and the latest week of the newest season."""
    import datetime
    import json
    seasons = available_seasons()
    path = os.path.join(DATA_DIR, "status.json")
    updated = None
    if os.path.exists(path):
        try:
            with open(path) as f:
                updated = datetime.datetime.strptime(json.load(f)["updated_utc"], "%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, KeyError, OSError):
            updated = None
    if updated is None and seasons:
        mtime = os.path.getmtime(os.path.join(DATA_DIR, f"pbp_{seasons[0]}.csv.gz"))
        updated = datetime.datetime.fromtimestamp(mtime, datetime.timezone.utc).replace(tzinfo=None)
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    in_season = now.month in (9, 10, 11, 12, 1, 2)
    age_days = (now - updated).total_seconds() / 86400 if updated else None
    eastern = None
    if updated:
        try:
            from zoneinfo import ZoneInfo
            eastern = updated.replace(tzinfo=datetime.timezone.utc).astimezone(ZoneInfo("America/New_York"))
        except Exception:  # no time zone database: Eastern standard time is close enough for a label
            eastern = updated - datetime.timedelta(hours=5)
    return dict(season=seasons[0] if seasons else None, week=last_week(seasons[0]) if seasons else None,
                updated=eastern.strftime("%b %-d, %-I:%M %p ET") if eastern else "unknown",
                stale=bool(in_season and age_days is not None and age_days > 3))


def available_seasons():
    files = glob.glob(os.path.join(DATA_DIR, "pbp_*.csv.gz"))
    return sorted((int(re.search(r"pbp_(\d{4})", f).group(1)) for f in files), reverse=True)


@lru_cache(maxsize=4)
def load_pbp(season):
    df = pd.read_csv(os.path.join(DATA_DIR, f"pbp_{season}.csv.gz"), low_memory=False)
    if "season_type" in df.columns:
        df = df[df["season_type"] == "REG"]
    return full_names(df, season)


# Play-by-play names are short ("J.Love"). Where a play carries the player's id, use the full name from that
# season's roster (data/rosters.csv.gz); otherwise, or with no roster, at least add the space ("J. Love").
NAME_ID_COLUMNS = [("passer_player_name", "passer_player_id"), ("rusher_player_name", "rusher_player_id"),
                   ("receiver_player_name", "receiver_player_id"), ("td_player_name", "td_player_id")]
SHORT_NAME_COLUMNS = ["sack_player_name", "half_sack_1_player_name", "half_sack_2_player_name",
                      "interception_player_name"]


def roster_names(season):
    """gsis_id -> full name for one season ({} when there is no roster file or it can't be read)."""
    path = os.path.join(DATA_DIR, "rosters.csv.gz")
    try:
        r = pd.read_csv(path, usecols=["season", "gsis_id", "full_name"])
    except (OSError, ValueError):
        return {}
    r = r[(r["season"] == season) & r["gsis_id"].notna() & r["full_name"].notna()]
    return r.drop_duplicates("gsis_id", keep="last").set_index("gsis_id")["full_name"].to_dict()


def spaced(name):
    """'J.Love' -> 'J. Love'; leaves anything else alone."""
    return re.sub(r"^([A-Z][a-z]?)\.(?=[A-Z][a-z])", r"\1. ", name) if isinstance(name, str) else name


def full_names(df, season):
    names = roster_names(season)
    df = df.copy()
    for name_col, id_col in NAME_ID_COLUMNS:
        if name_col not in df.columns:
            continue
        short = df[name_col].map(spaced)
        df[name_col] = df[id_col].map(names).fillna(short) if id_col in df.columns and names else short
    for col in SHORT_NAME_COLUMNS:
        if col in df.columns:
            df[col] = df[col].map(spaced)
    return df


def weather_bucket(row):
    roof = str(row["roof"]).lower()
    if roof in ("dome", "closed"):
        return "Indoors"
    text = str(row["weather"]).lower()
    temp, wind = row["temp"], row["wind"]
    if pd.isna(temp):
        m = re.search(r"temp:\s*(-?\d+)", text)
        temp = float(m.group(1)) if m else None
    if pd.isna(wind):
        m = re.search(r"wind:\D*?(\d+)\s*mph", text)
        wind = float(m.group(1)) if m else None
    if "snow" in text or "flurr" in text:
        return "Snow"
    if any(w in text for w in ("rain", "shower", "drizzle", "storm")) and "chance" not in text:
        return "Rain"
    if wind is not None and wind >= 15:
        return "Windy (15+ mph)"
    if temp is not None and temp <= 40:
        return "Cold (40°F or less)"
    if temp is not None and temp >= 80:
        return "Hot (80°F+)"
    return "Mild (41-79°F)"


def describe_weather(row):
    if str(row["roof"]).lower() in ("dome", "closed"):
        return f"{str(row['roof']).title()} roof"
    return str(row["weather"]) if pd.notna(row["weather"]) else "Unknown"


@lru_cache(maxsize=4)
def games(season):
    """One row per team per game: score, result, yards and weather."""
    df = load_pbp(season)
    g = df.groupby("game_id").agg(
        week=("week", "first"), date=("game_date", "first"), home=("home_team", "first"),
        away=("away_team", "first"), home_score=("home_score", "first"), away_score=("away_score", "first"),
        weather=("weather", "first"), temp=("temp", "first"), wind=("wind", "first"), roof=("roof", "first"),
    ).reset_index()
    g["condition"] = g.apply(weather_bucket, axis=1)
    g["weather_desc"] = g.apply(describe_weather, axis=1)

    plays = df[df["play_type"].isin(["pass", "run"])]
    yards = plays.groupby(["game_id", "posteam"]).agg(
        yards=("yards_gained", "sum"), plays=("yards_gained", "size"), epa=("epa", "mean"),
    ).reset_index()

    rows = []
    for side, opp in (("home", "away"), ("away", "home")):
        t = g.rename(columns={side: "team", opp: "opponent",
                              f"{side}_score": "pf", f"{opp}_score": "pa"})
        t["is_home"] = side == "home"
        rows.append(t[["game_id", "week", "date", "team", "opponent", "pf", "pa", "is_home",
                       "condition", "weather_desc", "temp", "wind"]])
    tg = pd.concat(rows, ignore_index=True)
    tg["result"] = tg.apply(lambda r: "W" if r.pf > r.pa else ("L" if r.pf < r.pa else "T"), axis=1)
    tg = tg.merge(yards, left_on=["game_id", "team"], right_on=["game_id", "posteam"], how="left")
    tg = tg.drop(columns="posteam")
    tg["ypp"] = tg["yards"] / tg["plays"]
    return tg.sort_values(["team", "week"]).reset_index(drop=True)


def _side_stats(df, team_col):
    """Per-team stats with the team on `team_col` (posteam = offense, defteam = defense)."""
    plays = df[df["play_type"].isin(["pass", "run"])]
    by = plays.groupby(team_col)
    out = pd.DataFrame({
        "yards": by["yards_gained"].sum(),
        "pass_epa": plays[plays["pass"] == 1].groupby(team_col)["epa"].mean(),
        "rush_epa": plays[plays["rush"] == 1].groupby(team_col)["epa"].mean(),
        "success": by["success"].mean(),
        "pass_yards": df.groupby(team_col)["passing_yards"].sum(),
        "rush_yards": df.groupby(team_col)["rushing_yards"].sum(),
        "sacks": df.groupby(team_col)["sack"].sum(),
        "turnovers": df.groupby(team_col)["interception"].sum() + df.groupby(team_col)["fumble_lost"].sum(),
    })
    third = df[df["down"] == 3]
    conv = third.groupby(team_col)["third_down_converted"].sum()
    fail = third.groupby(team_col)["third_down_failed"].sum()
    out["third"] = conv / (conv + fail)

    drives = df.dropna(subset=["fixed_drive", "posteam"]).groupby(
        ["game_id", "posteam", "fixed_drive"]).agg(
        defteam=("defteam", "first"), min_yl=("yardline_100", "min"), result=("fixed_drive_result", "first"))
    drives = drives.reset_index()
    rz = drives[drives["min_yl"] <= 20]
    out["rz"] = rz.groupby(team_col)["result"].apply(lambda s: (s == "Touchdown").mean())
    return out


def _schedule_stamp():
    path = os.path.join(DATA_DIR, "schedule.csv")
    return os.path.getmtime(path) if os.path.exists(path) else 0


@lru_cache(maxsize=2)
def _schedule_finals(_stamp):
    """Regular-season games with a final score in data/schedule.csv (scores land within minutes)."""
    path = os.path.join(DATA_DIR, "schedule.csv")
    if not os.path.exists(path):
        return pd.DataFrame(columns=["game_id", "season", "home_team", "away_team", "home_score", "away_score"])
    s = pd.read_csv(path, usecols=["game_id", "season", "game_type", "home_team", "away_team",
                                   "home_score", "away_score"])
    return s[(s["game_type"] == "REG") & s["home_score"].notna() & s["away_score"].notna()]


def team_table(season):
    """team_table_stats, with wins, losses and ties also counting games that have a final
    score in the schedule but are not in the play-by-play yet. Stats stay play-by-play only."""
    return _team_table_with_finals(season, _schedule_stamp())


@lru_cache(maxsize=4)
def _team_table_with_finals(season, stamp):
    t = team_table_stats(season)
    f = _schedule_finals(stamp)
    f = f[(f["season"] == season) & ~f["game_id"].isin(set(games(season)["game_id"]))]
    if f.empty:
        return t
    t = t.copy()
    for g in f.itertuples():
        for team, pf, pa in ((g.home_team, g.home_score, g.away_score), (g.away_team, g.away_score, g.home_score)):
            if team in t.index:
                col = "wins" if pf > pa else "losses" if pf < pa else "ties"
                t.loc[team, col] += 1
    return t


@lru_cache(maxsize=4)
def team_table_stats(season):
    """League-wide table: one row per team with every metric plus its rank (1 = best)."""
    df = load_pbp(season)
    tg = games(season)
    rec = tg.groupby("team").agg(
        gp=("game_id", "size"), wins=("result", lambda s: (s == "W").sum()),
        losses=("result", lambda s: (s == "L").sum()), ties=("result", lambda s: (s == "T").sum()),
        pf=("pf", "sum"), pa=("pa", "sum"))
    off = _side_stats(df, "posteam").add_prefix("off_")
    dfn = _side_stats(df, "defteam").add_prefix("def_")
    t = rec.join(off).join(dfn)
    t = t[t.index.isin(TEAMS)]
    t["off_ppg"] = t["pf"] / t["gp"]
    t["def_ppg"] = t["pa"] / t["gp"]
    for side in ("off", "def"):
        t[f"{side}_ypg"] = t[f"{side}_yards"] / t["gp"]
        t[f"{side}_pass_ypg"] = t[f"{side}_pass_yards"] / t["gp"]
        t[f"{side}_rush_ypg"] = t[f"{side}_rush_yards"] / t["gp"]
        t[f"{side}_to_pg"] = t[f"{side}_turnovers"] / t["gp"]
        t[f"{side}_sacks_pg"] = t[f"{side}_sacks"] / t["gp"]

    tds = touchdowns_by_team(season)
    t = t.join(tds[["total_td", "pass_td", "rush_td", "other_td"]]).fillna({"total_td": 0})

    for key, _, _, higher, _ in METRICS:
        t[f"{key}_rank"] = t[key].rank(ascending=not higher, method="min").astype("Int64")
    t["name"] = [TEAMS[a][0] for a in t.index]
    t["color"] = [TEAMS[a][1] for a in t.index]
    return t.sort_values("name")


@lru_cache(maxsize=4)
def touchdowns_by_team(season):
    df = load_pbp(season)
    td = df[(df["touchdown"] == 1) & df["td_team"].notna()].copy()
    td["kind"] = "other"
    td.loc[(td["pass_touchdown"] == 1) & (td["td_team"] == td["posteam"]), "kind"] = "pass"
    td.loc[(td["rush_touchdown"] == 1) & (td["td_team"] == td["posteam"]), "kind"] = "rush"
    c = td.groupby(["td_team", "kind"]).size().unstack(fill_value=0)
    for k in ("pass", "rush", "other"):
        if k not in c:
            c[k] = 0
    c = c.rename(columns={"pass": "pass_td", "rush": "rush_td", "other": "other_td"})
    c["total_td"] = c[["pass_td", "rush_td", "other_td"]].sum(axis=1)
    return c


def td_by_week(season, team):
    df = load_pbp(season)
    td = df[(df["touchdown"] == 1) & (df["td_team"] == team)]
    weeks = sorted(games(season).query("team == @team")["week"].unique())
    counts = td.groupby("week").size()
    return [{"week": int(w), "tds": int(counts.get(w, 0))} for w in weeks]


def _top(df, group_cols, agg, sort, n):
    if df.empty:
        return []
    out = df.groupby(group_cols).agg(**agg).reset_index().sort_values(sort, ascending=False).head(n)
    return out.to_dict("records")


def top_performers(season, team, n=5):
    df = load_pbp(season)
    off = df[df["posteam"] == team]
    passers = _top(off[off["pass_attempt"] == 1].dropna(subset=["passer_player_name"]),
                   ["passer_player_id", "passer_player_name"],
                   dict(att=("pass_attempt", "sum"), cmp=("complete_pass", "sum"),
                        yards=("passing_yards", "sum"), td=("pass_touchdown", "sum"),
                        ints=("interception", "sum"), epa=("epa", "mean")), "yards", 3)
    rushers = _top(off[off["rush"] == 1].dropna(subset=["rusher_player_name"]),
                   ["rusher_player_id", "rusher_player_name"],
                   dict(car=("rush", "sum"), yards=("rushing_yards", "sum"),
                        td=("rush_touchdown", "sum")), "yards", n)
    receivers = _top(off[off["pass_attempt"] == 1].dropna(subset=["receiver_player_name"]),
                     ["receiver_player_id", "receiver_player_name"],
                     dict(tgt=("pass_attempt", "sum"), rec=("complete_pass", "sum"),
                          yards=("receiving_yards", "sum"), td=("pass_touchdown", "sum")), "yards", n)

    dfn = df[df["defteam"] == team]
    sacks = pd.concat([
        dfn["sack_player_name"].dropna().to_frame("player").assign(v=1.0),
        dfn["half_sack_1_player_name"].dropna().to_frame("player").assign(v=0.5),
        dfn["half_sack_2_player_name"].dropna().to_frame("player").assign(v=0.5),
    ])
    sack_leaders = (sacks.groupby("player")["v"].sum().sort_values(ascending=False).head(n)
                    .reset_index().rename(columns={"v": "sacks"}).to_dict("records")) if len(sacks) else []
    int_leaders = (dfn["interception_player_name"].dropna().value_counts().head(n)
                   .rename_axis("player").reset_index(name="ints").to_dict("records"))

    scorers = (df[(df["td_team"] == team)].dropna(subset=["td_player_name"])
               .groupby("td_player_name").size().sort_values(ascending=False).head(n)
               .rename_axis("player").reset_index(name="tds").to_dict("records"))
    return dict(passers=passers, rushers=rushers, receivers=receivers,
                sacks=sack_leaders, ints=int_leaders, scorers=scorers)


def strengths_weaknesses(season, team):
    t = team_table(season)
    row = t.loc[team]
    n = len(t)
    items = []
    for key, label, side, higher, fmt in METRICS:
        rank = row[f"{key}_rank"]
        if pd.isna(row[key]) or pd.isna(rank):
            continue
        items.append(dict(key=key, label=label, side=side, value=fmt.format(row[key]),
                          league=fmt.format(t[key].mean()), rank=int(rank), of=n))
    # Bottom third of the league counts as a weakness; always show at least the 3 worst areas.
    by_rank = sorted(items, key=lambda i: -i["rank"])
    weak = [i for i in by_rank if i["rank"] > n * 0.66] or by_rank[:3]
    if len(weak) < 3:
        weak = by_rank[:3]
    strong = sorted([i for i in items if i["rank"] <= n * 0.33], key=lambda i: i["rank"])[:6]
    return dict(weak=weak, strong=strong, all=items)


def weather_splits(seasons, team=None):
    return [dict(r) for r in _weather_splits(tuple(seasons), team)]


@lru_cache(maxsize=256)
def _weather_splits(seasons, team):
    tg = pd.concat([games(s).assign(season=s) for s in seasons], ignore_index=True)
    if team:
        tg = tg[tg["team"] == team]
    g = tg.groupby("condition").agg(
        games=("game_id", "size"), wins=("result", lambda s: (s == "W").sum()),
        losses=("result", lambda s: (s == "L").sum()), ppg=("pf", "mean"),
        papg=("pa", "mean"), ypp=("ypp", "mean"), epa=("epa", "mean"))
    if team is None:
        # League view counts each game once; points per team-game.
        g["games"] = g["games"] // 2
    g = g.reindex([c for c in WEATHER_ORDER if c in g.index]).reset_index()
    return g.to_dict("records")


def league_leaders(season, n=10):
    df = load_pbp(season)

    def lead(name_col, val_col, mask, label):
        s = df[mask].groupby([name_col, "posteam"])[val_col].sum().sort_values(ascending=False).head(n)
        return [dict(player=p, team=tm, value=int(v)) for (p, tm), v in s.items()]

    return {
        "Passing yards": lead("passer_player_name", "passing_yards", df["pass_attempt"] == 1, "yds"),
        "Rushing yards": lead("rusher_player_name", "rushing_yards", df["rush"] == 1, "yds"),
        "Receiving yards": lead("receiver_player_name", "receiving_yards", df["pass_attempt"] == 1, "yds"),
        "Total touchdowns": [
            dict(player=p, team=tm, value=int(v)) for (p, tm), v in
            df[df["touchdown"] == 1].dropna(subset=["td_player_name"])
            .groupby(["td_player_name", "td_team"]).size().sort_values(ascending=False).head(n).items()],
    }


def last_week(season):
    return int(load_pbp(season)["week"].max())


# ---------- Players ----------

@lru_cache(maxsize=4)
def player_games(season):
    """One row per player per game with passing, rushing and receiving totals."""
    df = load_pbp(season)
    meta = games(season)[["game_id", "team", "week", "opponent", "condition", "result", "pf", "pa"]]
    parts = []
    p = df[df["pass_attempt"] == 1].dropna(subset=["passer_player_id"])
    parts.append(p.groupby(["passer_player_id", "game_id", "posteam"]).agg(
        name=("passer_player_name", "first"), att=("pass_attempt", "sum"), cmp=("complete_pass", "sum"),
        pass_yds=("passing_yards", "sum"), pass_td=("pass_touchdown", "sum"), ints=("interception", "sum"),
        sacked=("sack", "sum"), pass_epa=("epa", "sum")).rename_axis(["player_id", "game_id", "team"]))
    r = df[df["rush"] == 1].dropna(subset=["rusher_player_id"])
    parts.append(r.groupby(["rusher_player_id", "game_id", "posteam"]).agg(
        name=("rusher_player_name", "first"), car=("rush", "sum"), rush_yds=("rushing_yards", "sum"),
        rush_td=("rush_touchdown", "sum"), rush_epa=("epa", "sum")).rename_axis(["player_id", "game_id", "team"]))
    c = df[df["pass_attempt"] == 1].dropna(subset=["receiver_player_id"])
    parts.append(c.groupby(["receiver_player_id", "game_id", "posteam"]).agg(
        name=("receiver_player_name", "first"), tgt=("pass_attempt", "sum"), rec=("complete_pass", "sum"),
        rec_yds=("receiving_yards", "sum"), rec_td=("pass_touchdown", "sum"),
        rec_epa=("epa", "sum")).rename_axis(["player_id", "game_id", "team"]))
    names = pd.concat([x["name"] for x in parts]).groupby(level=[0, 1, 2]).first()
    out = pd.concat([x.drop(columns="name") for x in parts], axis=1)
    out = out.groupby(level=[0, 1, 2]).sum(min_count=1).fillna(0)
    out["name"] = names
    out = out.reset_index().merge(meta, on=["game_id", "team"], how="left")
    out["scrim_yds"] = out["pass_yds"] + out["rush_yds"] + out["rec_yds"]
    out["tds"] = out["pass_td"] + out["rush_td"] + out["rec_td"]
    return out.sort_values(["player_id", "week"]).reset_index(drop=True)


def _role(r):
    if r["att"] >= max(10, r["car"] + r["tgt"]):
        return "Passer"
    if r["car"] >= r["tgt"]:
        return "Runner"
    return "Receiver"


@lru_cache(maxsize=4)
def player_table(season):
    """Season totals per player (only players with real usage), with a main role."""
    pg = player_games(season)
    num = ["att", "cmp", "pass_yds", "pass_td", "ints", "sacked", "pass_epa", "car", "rush_yds", "rush_td",
           "rush_epa", "tgt", "rec", "rec_yds", "rec_td", "rec_epa", "scrim_yds", "tds"]
    t = pg.groupby("player_id")[num].sum()
    t["games"] = pg.groupby("player_id")["game_id"].nunique()
    last = pg.sort_values("week").groupby("player_id").last()
    t["name"], t["team"] = last["name"], last["team"]
    t = t[(t["att"] >= 5) | (t["car"] >= 5) | (t["tgt"] >= 5)]
    t["role"] = t.apply(_role, axis=1)
    t["main_yds"] = t.apply(lambda r: r["pass_yds"] if r["role"] == "Passer" else
                            r["rush_yds"] if r["role"] == "Runner" else r["rec_yds"], axis=1)
    for col, by in (("pass_yds", "Passer"), ("rush_yds", "Runner"), ("rec_yds", "Receiver")):
        t[f"{col}_rank"] = t[col].rank(ascending=False, method="min").astype(int)
    return t.sort_values("scrim_yds", ascending=False)


def player_seasons(player_id):
    return [s for s in available_seasons() if player_id in player_table(s).index]


def player_weather(player_id):
    """Per-game production by weather across every season on file."""
    rows = []
    for s in available_seasons():
        pg = player_games(s)
        rows.append(pg[pg["player_id"] == player_id])
    pg = pd.concat(rows) if rows else pd.DataFrame()
    if pg.empty:
        return []
    g = pg.groupby("condition").agg(games=("game_id", "size"), yds=("scrim_yds", "mean"),
                                    pass_yds=("pass_yds", "mean"), rush_yds=("rush_yds", "mean"),
                                    rec_yds=("rec_yds", "mean"), tds=("tds", "mean"))
    return g.reindex([c for c in WEATHER_ORDER if c in g.index]).reset_index().to_dict("records")


# ---------- Defense ----------

@lru_cache(maxsize=4)
def defense_table(season):
    """What each defense gives up: against the run, the pass, and in the red zone."""
    df = load_pbp(season)
    t = team_table(season)
    plays = df[df["play_type"].isin(["pass", "run"])]
    runs, drop = plays[plays["rush"] == 1], plays[plays["pass"] == 1]
    att = df[df["pass_attempt"] == 1]
    d = pd.DataFrame(index=t.index)
    d["gp"], d["ppg"], d["ypg"] = t["gp"], t["def_ppg"], t["def_ypg"]
    d["rush_ypg"] = runs.groupby("defteam")["yards_gained"].sum() / d["gp"]
    d["ypc"] = runs.groupby("defteam")["yards_gained"].mean()
    d["rush_epa"] = runs.groupby("defteam")["epa"].mean()
    d["rush_success"] = runs.groupby("defteam")["success"].mean()
    d["pass_ypg"] = drop.groupby("defteam")["yards_gained"].sum() / d["gp"]
    d["ypd"] = drop.groupby("defteam")["yards_gained"].mean()
    d["cmp_pct"] = att.groupby("defteam")["complete_pass"].mean()
    d["pass_epa"] = drop.groupby("defteam")["epa"].mean()
    d["explosive_pg"] = plays[plays["yards_gained"] >= 20].groupby("defteam").size() / d["gp"]
    d["sacks_pg"] = t["def_sacks_pg"]
    d["takeaways_pg"] = t["def_to_pg"]
    d["third"] = t["def_third"]
    d["rz"] = t["def_rz"]
    rz_plays = plays[plays["yardline_100"] <= 20]
    d["rz_rush_epa"] = rz_plays[rz_plays["rush"] == 1].groupby("defteam")["epa"].mean()
    d["rz_pass_epa"] = rz_plays[rz_plays["pass"] == 1].groupby("defteam")["epa"].mean()
    d["rush_td"] = df[(df["rush_touchdown"] == 1)].groupby("defteam").size()
    d["pass_td"] = df[(df["pass_touchdown"] == 1)].groupby("defteam").size()
    d = d.fillna({"rush_td": 0, "pass_td": 0, "explosive_pg": 0})
    d = d.join(drive_stats(season))
    z = zone_stats(season)
    for key, kind, zones in WEAK_SPOT_GROUPS:
        sub = z[(z["kind"] == kind) & z["zone"].isin(zones)]
        d[key] = sub.groupby("defteam")["epa_sum"].sum() / sub.groupby("defteam")["n"].sum()
    for key, *_ in DEF_METRICS:
        higher_better = key in DEF_HIGHER_BETTER
        d[f"{key}_rank"] = d[key].rank(ascending=not higher_better, method="min").astype("Int64")
    d["name"] = [TEAMS[a][0] for a in d.index]
    d["color"] = [TEAMS[a][1] for a in d.index]
    return d


# (key, label, group, format)  rank 1 = best defense
DEF_METRICS = [
    ("ppg", "Points allowed / game", "Overall", "{:.1f}"),
    ("ypg", "Yards allowed / game", "Overall", "{:.1f}"),
    ("explosive_pg", "Plays of 20+ yards allowed / game", "Overall", "{:.2f}"),
    ("rush_ypg", "Rushing yards allowed / game", "Run", "{:.1f}"),
    ("ypc", "Yards per carry allowed", "Run", "{:.2f}"),
    ("rush_epa", "EPA per rush allowed", "Run", "{:+.3f}"),
    ("rush_success", "Run success rate allowed", "Run", "{:.1%}"),
    ("pass_ypg", "Passing yards allowed / game", "Pass", "{:.1f}"),
    ("ypd", "Yards per dropback allowed", "Pass", "{:.2f}"),
    ("cmp_pct", "Completion % allowed", "Pass", "{:.1%}"),
    ("pass_epa", "EPA per dropback allowed", "Pass", "{:+.3f}"),
    ("sacks_pg", "Sacks / game", "Pass", "{:.2f}"),
    ("takeaways_pg", "Takeaways / game", "Pass", "{:.2f}"),
    ("rz", "Red zone TD % allowed", "Red zone", "{:.1%}"),
    ("rz_rush_epa", "Red zone EPA per rush allowed", "Red zone", "{:+.3f}"),
    ("rz_pass_epa", "Red zone EPA per pass allowed", "Red zone", "{:+.3f}"),
    ("third", "3rd down % allowed", "Red zone", "{:.1%}"),
    ("pts_per_drive", "Points allowed per drive", "Drives", "{:.2f}"),
    ("yds_per_drive", "Yards allowed per drive", "Drives", "{:.1f}"),
    ("three_out_pct", "Three-and-out %", "Drives", "{:.1%}"),
    ("score_pct", "Drives ending in a score %", "Drives", "{:.1%}"),
    ("takeaway_drive_pct", "Drives ending in a takeaway %", "Drives", "{:.1%}"),
    ("start_own", "Opponent's average start (own yard line)", "Drives", "{:.1f}"),
    ("deep_pass_epa", "Deep passes (15+ air yards): EPA allowed", "Weak spots", "{:+.3f}"),
    ("short_pass_epa", "Short passes: EPA allowed", "Weak spots", "{:+.3f}"),
    ("outside_run_epa", "Outside runs (end): EPA allowed", "Weak spots", "{:+.3f}"),
    ("inside_run_epa", "Inside runs (guard, middle): EPA allowed", "Weak spots", "{:+.3f}"),
]
DEF_HIGHER_BETTER = {"sacks_pg", "takeaways_pg", "three_out_pct", "takeaway_drive_pct"}

DRIVE_RESULTS = ["Touchdown", "Field goal", "Missed field goal", "Punt", "Turnover", "Turnover on downs",
                 "End of half", "Opp touchdown", "Safety"]


@lru_cache(maxsize=4)
def drive_list(season):
    """One row per offensive drive: who was on defense, how it started and ended."""
    df = load_pbp(season).dropna(subset=["fixed_drive", "posteam", "defteam"])
    real = df[df["play_type"].isin(["pass", "run", "punt", "field_goal", "qb_kneel", "qb_spike"])]
    keys = ["game_id", "posteam", "fixed_drive"]
    dr = real.groupby(keys).agg(defteam=("defteam", "first"), week=("week", "first"),
                                result=("fixed_drive_result", "first"), start=("yardline_100", "first"))
    off = real[real["play_type"].isin(["pass", "run"])]
    dr = dr.join(off.groupby(keys).agg(plays=("yards_gained", "size"), yards=("yards_gained", "sum"),
                                       first_downs=("first_down", "sum")))
    dr = dr.fillna({"plays": 0, "yards": 0, "first_downs": 0}).reset_index()
    dr["points"] = dr["result"].map({"Touchdown": 7, "Field goal": 3}).fillna(0)
    dr["three_out"] = (dr["result"] == "Punt") & (dr["first_downs"] == 0)
    return dr


@lru_cache(maxsize=4)
def drive_stats(season):
    dr = drive_list(season)
    gp = team_table(season)["gp"]
    by = dr.groupby("defteam")
    out = pd.DataFrame({
        "drives": by.size(),
        "pts_per_drive": by["points"].mean(),
        "yds_per_drive": by["yards"].mean(),
        "three_out_pct": by["three_out"].mean(),
        "score_pct": by["result"].apply(lambda r: r.isin(["Touchdown", "Field goal"]).mean()),
        "takeaway_drive_pct": by["result"].apply(lambda r: (r == "Turnover").mean()),
        "start_own": 100 - by["start"].mean(),
    })
    out["drives_pg"] = out["drives"] / gp
    mix = dr.groupby(["defteam", "result"]).size().unstack(fill_value=0)
    mix = mix.div(mix.sum(axis=1), axis=0)
    for r in DRIVE_RESULTS:
        out[f"res_{r}"] = mix[r] if r in mix else 0.0
    return out


def team_drive_mix(season, team):
    """How opponents' drives end against this defense, next to the league-wide mix."""
    dr = drive_list(season)
    lg = dr["result"].value_counts(normalize=True)
    mine = dr[dr["defteam"] == team]["result"].value_counts(normalize=True)
    rows = [dict(result=r, team=float(mine.get(r, 0.0)), league=float(lg.get(r, 0.0)),
                 stop=r not in ("Touchdown", "Field goal"))
            for r in DRIVE_RESULTS if lg.get(r, 0.0) >= 0.005 or mine.get(r, 0.0) > 0]
    return rows


PASS_ZONES = [(length, loc) for length in ("deep", "short") for loc in ("left", "middle", "right")]
RUN_ZONES = [("left", "end"), ("left", "tackle"), ("left", "guard"), ("middle", None),
             ("right", "guard"), ("right", "tackle"), ("right", "end")]
WEAK_SPOT_GROUPS = [  # (column, kind, zone names)
    ("deep_pass_epa", "pass", ["Deep left", "Deep middle", "Deep right"]),
    ("short_pass_epa", "pass", ["Short left", "Short middle", "Short right"]),
    ("outside_run_epa", "run", ["Left end", "Right end"]),
    ("inside_run_epa", "run", ["Left guard", "Middle", "Right guard"]),
]


def _zone_name(a, b):
    return f"{a} {b}".capitalize() if b else a.capitalize()


@lru_cache(maxsize=4)
def zone_stats(season):
    """Every defense against each pass depth and side, and each run gap.

    Left and right are from the offense's point of view. Columns: defteam, kind, zone, n, epa_sum,
    epa, yds, success, cmp (passes), plus league rank of EPA allowed in that zone (1 = best defense).
    """
    df = load_pbp(season)
    plays = df[df["play_type"].isin(["pass", "run"])]
    passes = plays[(plays["pass"] == 1) & plays["pass_length"].notna() & plays["pass_location"].notna()].copy()
    passes["zone"] = [_zone_name(a, b) for a, b in zip(passes["pass_length"], passes["pass_location"])]
    passes["kind"] = "pass"
    runs = plays[(plays["rush"] == 1) & plays["run_location"].notna()].copy()
    runs["zone"] = [_zone_name(a, b if isinstance(b, str) else None) for a, b in zip(runs["run_location"], runs["run_gap"])]
    runs["kind"] = "run"
    both = pd.concat([passes, runs], ignore_index=True)
    z = both.groupby(["defteam", "kind", "zone"]).agg(
        n=("epa", "size"), epa_sum=("epa", "sum"), epa=("epa", "mean"), yds=("yards_gained", "mean"),
        success=("success", "mean"), cmp=("complete_pass", "mean")).reset_index()
    z = z[z["defteam"].isin(TEAMS)]
    z["rank"] = z.groupby(["kind", "zone"])["epa"].rank(method="min").astype(int)
    return z


def zone_order():
    return ([_zone_name(*p) for p in PASS_ZONES], [_zone_name(*r) for r in RUN_ZONES])


def team_zones(season, team):
    z = zone_stats(season)
    sums = z.groupby(["kind", "zone"])[["epa_sum", "n"]].sum()
    lg = sums["epa_sum"] / sums["n"]
    mine = {(r["kind"], r["zone"]): r for r in z[z["defteam"] == team].to_dict("records")}
    pass_names, run_names = zone_order()
    def row(kind, name):
        r = mine.get((kind, name))
        return {"n": 0, **(r or {}), "zone": name, "league": float(lg.get((kind, name), float("nan")))}
    return dict(passing=[row("pass", n) for n in pass_names], running=[row("run", n) for n in run_names],
                n_teams=z["defteam"].nunique())


def exploitable_spots(season, n=10, min_plays=8, shrink=15):
    """Team-and-zone combinations where a defense gives up the most EPA per play above the league
    average for that zone. Small samples are pulled toward average so a few big plays don't dominate."""
    z = zone_stats(season)
    sums = z.groupby(["kind", "zone"])[["epa_sum", "n"]].sum()
    lg = (sums["epa_sum"] / sums["n"]).rename("league").reset_index()
    z = z.merge(lg, on=["kind", "zone"])
    z = z[z["n"] >= min_plays].copy()
    z["excess"] = (z["epa"] - z["league"]) * z["n"] / (z["n"] + shrink)
    return z.sort_values("excess", ascending=False).head(n).to_dict("records")


# ---------- Trends ----------

OPP_SHRINK_PLAYS = 200  # an opponent's quality counts fully only after a few games (~60 plays a game)


@lru_cache(maxsize=4)
def game_trends(season):
    """Per team-game offense and defense efficiency, raw and adjusted for the opponent faced.

    Defense numbers are the opponent's offense that day. The opponent adjustment takes away how good
    that opponent is on the other side of the ball, measured on its other games only.
    """
    df = load_pbp(season)
    plays = df[df["play_type"].isin(["pass", "run"])].dropna(subset=["epa"])
    keys = ["game_id", "posteam"]
    side = plays.groupby(keys).agg(plays=("epa", "size"), epa_sum=("epa", "sum"), yards=("yards_gained", "sum"))
    side = side.join(plays[plays["pass"] == 1].groupby(keys).agg(pass_n=("epa", "size"), pass_sum=("epa", "sum")))
    side = side.join(plays[plays["rush"] == 1].groupby(keys).agg(rush_n=("epa", "size"), rush_sum=("epa", "sum")))
    side = side.fillna(0).reset_index().rename(columns={"posteam": "team"})

    g = games(season)[["game_id", "week", "team", "opponent", "pf", "pa", "result"]]
    g = g.merge(side, on=["game_id", "team"], how="left")
    opp = side.rename(columns={c: f"d_{c}" for c in side.columns if c not in ("game_id", "team")})
    g = g.merge(opp.rename(columns={"team": "opponent"}), on=["game_id", "opponent"], how="left")

    g["off_epa"] = g["epa_sum"] / g["plays"]
    g["def_epa"] = g["d_epa_sum"] / g["d_plays"]
    g["ypp"] = g["yards"] / g["plays"]
    g["ypp_allowed"] = g["d_yards"] / g["d_plays"]
    g["off_pass_epa"] = g["pass_sum"] / g["pass_n"]
    g["off_rush_epa"] = g["rush_sum"] / g["rush_n"]
    g["def_pass_epa"] = g["d_pass_sum"] / g["d_pass_n"]
    g["def_rush_epa"] = g["d_rush_sum"] / g["d_rush_n"]

    league = g["epa_sum"].sum() / g["plays"].sum()
    tot = g.groupby("team")[["plays", "epa_sum", "d_plays", "d_epa_sum"]].sum()
    o = tot.reindex(g["opponent"]).reset_index(drop=True)
    # Opponent's defense on its other games (it allowed this team's epa_sum here), shrunk toward average.
    n_def = (o["d_plays"] - g["plays"]).clip(lower=0)
    q_def = ((o["d_epa_sum"] - g["epa_sum"]) / n_def.where(n_def > 0)).fillna(league)
    q_def = league + (q_def - league) * n_def / (n_def + OPP_SHRINK_PLAYS)
    n_off = (o["plays"] - g["d_plays"]).clip(lower=0)
    q_off = ((o["epa_sum"] - g["d_epa_sum"]) / n_off.where(n_off > 0)).fillna(league)
    q_off = league + (q_off - league) * n_off / (n_off + OPP_SHRINK_PLAYS)
    g["opp_def_q"], g["opp_off_q"] = q_def.values, q_off.values
    g["adj_off_epa"] = g["off_epa"] - (g["opp_def_q"] - league)
    g["adj_def_epa"] = g["def_epa"] - (g["opp_off_q"] - league)
    g["adj_net_epa"] = g["adj_off_epa"] - g["adj_def_epa"]
    g["opp_strength"] = g["opp_off_q"] - g["opp_def_q"]  # opponent's net EPA per play on its other games
    return g.sort_values(["team", "week"]).reset_index(drop=True)


TREND_METRICS = [  # (key, label, higher_is_better, format)
    ("pf", "Points scored", True, "{:.1f}"),
    ("pa", "Points allowed", False, "{:.1f}"),
    ("ypp", "Yards per play", True, "{:.2f}"),
    ("ypp_allowed", "Yards per play allowed", False, "{:.2f}"),
    ("off_epa", "Offense EPA per play", True, "{:+.3f}"),
    ("def_epa", "Defense EPA per play allowed", False, "{:+.3f}"),
    ("adj_off_epa", "Offense EPA, opponent-adjusted", True, "{:+.3f}"),
    ("adj_def_epa", "Defense EPA, opponent-adjusted", False, "{:+.3f}"),
    ("opp_strength", "Opponent strength (net EPA)", None, "{:+.3f}"),
]


def team_trend(season, team, last=3):
    g = game_trends(season).query("team == @team")
    recent = g.tail(last)
    rows = []
    for key, label, higher, spec in TREND_METRICS:
        season_avg, recent_avg = g[key].mean(), recent[key].mean()
        delta = recent_avg - season_avg
        shown = fmt_value(delta, spec.replace("{:", "{:+") if "+" not in spec else spec)
        flat = higher is None or pd.isna(delta) or not shown.strip("+-0.")  # rounds to zero: no colour
        rows.append(dict(key=key, label=label, season=fmt_value(season_avg, spec),
                         recent=fmt_value(recent_avg, spec), delta=shown,
                         better=None if flat else (delta > 0) == higher))
    return dict(rows=rows, games=g.to_dict("records"), n=len(recent), enough=len(g) > last)


def league_trends(season, last=3, adjusted=True):
    g = game_trends(season)
    off, dfn = ("adj_off_epa", "adj_def_epa") if adjusted else ("off_epa", "def_epa")
    out = []
    for team, tg in g.groupby("team"):
        if team not in TEAMS:
            continue
        r = tg.tail(last)
        net_season = (tg[off] - tg[dfn]).mean()
        net_recent = (r[off] - r[dfn]).mean()
        out.append(dict(team=team, name=TEAMS[team][0], color=TEAMS[team][1], games=len(tg),
                        form="".join(r["result"]), pf=r["pf"].mean(), pa=r["pa"].mean(),
                        pf_d=r["pf"].mean() - tg["pf"].mean(), pa_d=r["pa"].mean() - tg["pa"].mean(),
                        off_d=r[off].mean() - tg[off].mean(), def_d=r[dfn].mean() - tg[dfn].mean(),
                        net=net_recent, net_d=net_recent - net_season,
                        sos=r["opp_strength"].mean(), sos_d=r["opp_strength"].mean() - tg["opp_strength"].mean()))
    return sorted(out, key=lambda x: -x["net_d"])


# key: (label, numerator column, denominator column or None for per game, higher is better, format)
RANK_METRICS = {
    "adj_net_epa": ("Net EPA per play, opponent-adjusted", None, None, True, "{:+.3f}"),
    "adj_off_epa": ("Offense EPA per play, opponent-adjusted", "adj_off_sum", "plays", True, "{:+.3f}"),
    "adj_def_epa": ("Defense EPA per play allowed, opponent-adjusted", "adj_def_sum", "d_plays", False, "{:+.3f}"),
    "off_epa": ("Offense EPA per play", "epa_sum", "plays", True, "{:+.3f}"),
    "def_epa": ("Defense EPA per play allowed", "d_epa_sum", "d_plays", False, "{:+.3f}"),
    "off_pass_epa": ("Passing offense EPA per dropback", "pass_sum", "pass_n", True, "{:+.3f}"),
    "off_rush_epa": ("Rushing offense EPA per rush", "rush_sum", "rush_n", True, "{:+.3f}"),
    "def_pass_epa": ("Pass defense EPA per dropback allowed", "d_pass_sum", "d_pass_n", False, "{:+.3f}"),
    "def_rush_epa": ("Run defense EPA per rush allowed", "d_rush_sum", "d_rush_n", False, "{:+.3f}"),
    "pf": ("Points scored per game", "pf", None, True, "{:.1f}"),
    "pa": ("Points allowed per game", "pa", None, False, "{:.1f}"),
    "ypp": ("Yards per play", "yards", "plays", True, "{:.2f}"),
    "ypp_allowed": ("Yards per play allowed", "d_yards", "d_plays", False, "{:.2f}"),
}


@lru_cache(maxsize=64)
def rank_history(season, metric, window):
    """Each team's value and league rank after every week: season to date, or over its last `window` games."""
    label, num, den, higher, spec = RANK_METRICS[metric]
    g = game_trends(season).copy()
    g["adj_off_sum"] = g["adj_off_epa"] * g["plays"]
    g["adj_def_sum"] = g["adj_def_epa"] * g["d_plays"]
    weeks = sorted(int(w) for w in g["week"].unique())

    def value(rows):
        if rows.empty:
            return None
        if metric == "adj_net_epa":
            v = rows["adj_off_sum"].sum() / rows["plays"].sum() - rows["adj_def_sum"].sum() / rows["d_plays"].sum()
        elif den is None:
            v = rows[num].mean()
        else:
            v = rows[num].sum() / rows[den].sum()
        return None if pd.isna(v) else float(v)

    by_team = {t: tg.sort_values("week") for t, tg in g.groupby("team") if t in TEAMS}
    values = {t: [] for t in by_team}
    for w in weeks:
        for t, tg in by_team.items():
            played = tg[tg["week"] <= w]
            values[t].append(value(played if window == 0 else played.tail(window)))
    ranks = {t: [] for t in by_team}
    for i in range(len(weeks)):
        col = sorted((v[i], t) for t, v in values.items() if v[i] is not None)
        if higher:
            col.reverse()
        pos = {t: n + 1 for n, (_, t) in enumerate(col)}
        for t in by_team:
            ranks[t].append(pos.get(t))
    return dict(label=label, higher=higher, fmt=spec, weeks=weeks,
                teams={t: dict(values=values[t], ranks=ranks[t]) for t in by_team})
