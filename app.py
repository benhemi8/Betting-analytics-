"""NFL Team Analytics - Flask app (PythonAnywhere-ready)."""
import pandas as pd
from flask import Flask, abort, jsonify, redirect, render_template, request, url_for

import nfl_stats as ns
import schedule as sc

app = Flask(__name__)


def pick_season():
    seasons = ns.available_seasons()
    if not seasons:
        abort(500, "No data found. Run: python update_data.py")
    try:
        season = int(request.args.get("season", seasons[0]))
    except ValueError:
        season = seasons[0]
    return (season if season in seasons else seasons[0]), seasons


@app.context_processor
def helpers():
    def fmt(v, spec="{:.1f}"):
        try:
            return spec.format(v)
        except (ValueError, TypeError):
            return "-"
    def rank_cls(rank, n=32):
        try:
            rank = int(rank)
        except (ValueError, TypeError):
            return "mid"
        return "good" if rank <= n / 3 else "bad" if rank > n * 2 / 3 else "mid"

    def initials(name):
        parts = [p for p in str(name).replace(".", " ").split() if p]
        return "".join(p[0] for p in parts[:2]).upper()

    def team_color(abbr):
        return ns.TEAMS.get(abbr, ("", "#555"))[1]

    return dict(fmt=fmt, TEAMS=ns.TEAMS, rank_cls=rank_cls, initials=initials, team_color=team_color,
                COND_ICONS=COND_ICONS, kickoff=sc.kickoff_label, week_label=sc.week_label,
                week_short=sc.week_short, status=ns.data_status())


COND_ICONS = {"Indoors": "🏟️", "Hot (80°F+)": "☀️", "Mild (41-79°F)": "🌤️", "Cold (40°F or less)": "🥶",
              "Windy (15+ mph)": "💨", "Rain": "🌧️", "Snow": "🌨️"}


def best_worst(rows):
    """Best and worst weather condition by win rate (ties broken by points scored)."""
    played = [r for r in rows if r["games"]]
    if len(played) < 2:
        return None, None
    key = lambda r: (r["wins"] / r["games"], r["ppg"])
    best, worst = max(played, key=key), min(played, key=key)
    if best["wins"] / best["games"] == worst["wins"] / worst["games"]:
        return None, None  # same win rate everywhere, so no real best or worst
    return best["condition"], worst["condition"]


@app.route("/")
def index():
    season, seasons = pick_season()
    t = ns.team_table(season)
    table = t.reset_index().to_dict("records")
    divisions = {}
    for div, teams in ns.DIVISIONS.items():
        rows = [dict(t.loc[x].to_dict(), team=x) for x in teams if x in t.index]
        rows.sort(key=lambda r: ((r["wins"] + 0.5 * r["ties"]) / max(r["gp"], 1), r["pf"] - r["pa"]), reverse=True)
        divisions[div] = rows
    return render_template("index.html", season=season, seasons=seasons, table=table, divisions=divisions,
                           leaders=ns.league_leaders(season, n=5), week=ns.last_week(season), active="teams")


@app.route("/team/<abbr>")
def team(abbr):
    abbr = abbr.upper()
    if abbr not in ns.TEAMS:
        abort(404)
    season, seasons = pick_season()
    t = ns.team_table(season)
    if abbr not in t.index:
        abort(404)
    row = t.loc[abbr].to_dict()
    log = ns.games(season).query("team == @abbr").to_dict("records")
    multi = [s for s in seasons if s <= season][:2]
    weather_now = ns.weather_splits([season], abbr)
    weather_multi = ns.weather_splits(multi, abbr) if len(multi) > 1 else None
    return render_template(
        "team.html", abbr=abbr, season=season, seasons=seasons, row=row, n_teams=len(t),
        sw=ns.strengths_weaknesses(season, abbr), top=ns.top_performers(season, abbr),
        td_weeks=ns.td_by_week(season, abbr), log=log,
        weather_now=weather_now, weather_multi=weather_multi,
        bw_now=best_worst(weather_now), bw_multi=best_worst(weather_multi or []), active="teams",
        multi_label=" + ".join(str(s) for s in sorted(multi)), week=ns.last_week(season),
        trend=ns.team_trend(season, abbr), next_game=_next_game(season, abbr), **_team_defense(season, abbr))


def _team_defense(season, abbr):
    d = ns.defense_table(season)
    groups = {}
    for key, label, group, spec in ns.DEF_METRICS:
        groups.setdefault(group, []).append((key, label, spec))
    return dict(dfn=d.loc[abbr].to_dict() if abbr in d.index else None, def_groups=groups, n_def=len(d),
                zones=ns.team_zones(season, abbr), drive_mix=ns.team_drive_mix(season, abbr))


def _next_game(season, abbr):
    for w in sc.upcoming_weeks(season)[:1]:
        for g in sc.week_games(season, w):
            if abbr in (g["home_team"], g["away_team"]):
                return g
    return None


def _tally(rows, key):
    return sum(1 for r in rows if r["edge"] == key)


@app.route("/compare")
def compare():
    """Old address: the comparison now lives on the matchup page."""
    args = {k: v for k, v in request.args.items() if k in ("season",)}
    if request.args.get("a"):
        args["away"] = request.args["a"]
    if request.args.get("b"):
        args["home"] = request.args["b"]
    return redirect(url_for("matchup", **args) + "#stats", code=301)


def _side_by_side(season, a, b):
    """Stat-by-stat comparison of two teams (a on the left, b on the right)."""
    t = ns.team_table(season)
    ra, rb = t.loc[a].to_dict(), t.loc[b].to_dict()

    def stat_row(key, label, side, higher, spec, rank=True):
        va, vb = ra.get(key), rb.get(key)
        edge = None
        if va is not None and vb is not None and va == va and vb == vb and va != vb:
            edge = "a" if (va > vb) == higher else "b"
        row = dict(label=label, side=side, a=ns.fmt_value(va, spec), b=ns.fmt_value(vb, spec), edge=edge)
        if rank:
            row["a_rank"], row["b_rank"] = ra.get(f"{key}_rank"), rb.get(f"{key}_rank")
        return row

    rows = [stat_row(k, label, side, higher, spec) for k, label, side, higher, spec in ns.METRICS]
    extra = [
        stat_row("total_td", "Total touchdowns", "Scoring", True, "{:.0f}", rank=False),
        stat_row("pass_td", "Passing touchdowns", "Scoring", True, "{:.0f}", rank=False),
        stat_row("rush_td", "Rushing touchdowns", "Scoring", True, "{:.0f}", rank=False),
        stat_row("off_pass_ypg", "Passing yards per game", "Offense", True, "{:.1f}", rank=False),
        stat_row("off_rush_ypg", "Rushing yards per game", "Offense", True, "{:.1f}", rank=False),
    ]
    g = ns.games(season)
    wa = {r["condition"]: r for r in ns.weather_splits([season], a)}
    wb = {r["condition"]: r for r in ns.weather_splits([season], b)}
    return dict(rows=rows, extra=extra, edges=dict(a=_tally(rows, "a"), b=_tally(rows, "b")),
                h2h=g.query("team == @a and opponent == @b").to_dict("records"),
                weekly={x: g.query("team == @x")[["week", "pf", "result", "opponent"]].to_dict("records") for x in (a, b)},
                wa=wa, wb=wb, conds=[c for c in ns.WEATHER_ORDER if c in wa or c in wb],
                top_a=ns.top_performers(season, a), top_b=ns.top_performers(season, b))


def _game_card(season, g):
    wx = sc.game_weather(g)
    neutral = g.get("location") == "Neutral"
    pred = None
    t = ns.team_table(season)
    if g["home_team"] in t.index and g["away_team"] in t.index:
        pred = sc.predict(season, g["home_team"], g["away_team"], wx["condition"], neutral)
    return dict(g=g, wx=wx, pred=pred, neutral=neutral,
                home=t.loc[g["home_team"]].to_dict() if g["home_team"] in t.index else None,
                away=t.loc[g["away_team"]].to_dict() if g["away_team"] in t.index else None)


@app.route("/games")
def games():
    season, seasons = pick_season()
    weeks = sc.upcoming_weeks(season)
    common = dict(season=season, seasons=seasons, data_week=ns.last_week(season), active="games")
    if not weeks:
        return render_template("games.html", weeks=[], cards=[], week=None, **common)
    try:
        week = int(request.args.get("week", weeks[0]))
    except ValueError:
        week = weeks[0]
    week = week if week in weeks else weeks[0]
    cards = [_game_card(season, g) for g in sc.week_games(season, week) if pd.isna(g["home_score"])]
    return render_template("games.html", weeks=weeks[:6], week=week, cards=cards, **common)


@app.route("/upcoming")
def upcoming():
    return redirect(url_for("games", **request.args), code=301)


CONDITION_CHOICES = ns.WEATHER_ORDER


@app.route("/matchup")
def matchup():
    season, seasons = pick_season()
    t = ns.team_table(season)
    home = request.args.get("home", "").upper()
    away = request.args.get("away", "").upper()
    if away in t.index and (home not in t.index or home == away):
        # Only one team picked: use its next game, or the best other team.
        g = _next_game(season, away)
        home, away = (g["home_team"], g["away_team"]) if g else (
            t.drop(index=away).sort_values(["wins", "off_ppg"], ascending=False).index[0], away)
    if home not in t.index or away not in t.index or home == away:
        g = next(iter(sc.week_games(season, (sc.upcoming_weeks(season) or [0])[0])), None)
        home, away = (g["home_team"], g["away_team"]) if g else (t.index[0], t.index[1])
    game = sc.find_game(season, home, away)
    if game and game["home_team"] != home and "swap" not in request.args:
        home, away = game["home_team"], game["away_team"]  # use the real venue when they're scheduled
    if game and game["home_team"] != home:
        game = None
    auto_wx = sc.game_weather(game) if game else None
    cond = request.args.get("cond", "auto")
    if cond not in CONDITION_CHOICES:
        cond = "auto"
    condition = auto_wx["condition"] if cond == "auto" and auto_wx else (cond if cond != "auto" else "Mild (41-79°F)")
    neutral = request.args.get("neutral") == "1" or bool(game and game.get("location") == "Neutral")
    pred = sc.predict(season, home, away, condition, neutral)
    return render_template("matchup.html", season=season, seasons=seasons, home=home, away=away, game=game,
                           auto_wx=auto_wx, cond=cond, condition=condition, conditions=CONDITION_CHOICES,
                           pred=pred, rh=t.loc[home].to_dict(), ra=t.loc[away].to_dict(),
                           keys=sc.matchup_keys(season, home, away), n_teams=len(t), neutral=neutral,
                           week=ns.last_week(season), active="games", **_side_by_side(season, away, home))


@app.route("/predict")
def predict():
    """Old address: predictions now live on the matchup page."""
    return redirect(url_for("matchup", **request.args), code=301)


@app.route("/players")
def players():
    season, seasons = pick_season()
    pt = ns.player_table(season).reset_index()
    rows = pt.to_dict("records")
    leaders = {
        "Passing yards": pt.sort_values("pass_yds", ascending=False).head(10).to_dict("records"),
        "Rushing yards": pt.sort_values("rush_yds", ascending=False).head(10).to_dict("records"),
        "Receiving yards": pt.sort_values("rec_yds", ascending=False).head(10).to_dict("records"),
        "Touchdowns": pt.sort_values("tds", ascending=False).head(10).to_dict("records"),
    }
    keys = {"Passing yards": "pass_yds", "Rushing yards": "rush_yds", "Receiving yards": "rec_yds", "Touchdowns": "tds"}
    return render_template("players.html", season=season, seasons=seasons, rows=rows, leaders=leaders,
                           keys=keys, week=ns.last_week(season), active="players")


@app.route("/player/<pid>")
def player(pid):
    seasons = ns.available_seasons()
    have = ns.player_seasons(pid)
    if not have:
        abort(404)
    try:
        season = int(request.args.get("season", have[0]))
    except ValueError:
        season = have[0]
    if season not in have:
        season = have[0]
    pt = ns.player_table(season)
    p = pt.loc[pid].to_dict()
    log = ns.player_games(season).query("player_id == @pid").to_dict("records")
    return render_template("player.html", season=season, seasons=have, pid=pid, p=p, log=log,
                           n_players=len(pt), weather=ns.player_weather(pid), active="players")


@app.route("/defense")
def defense():
    season, seasons = pick_season()
    d = ns.defense_table(season)
    focus = request.args.get("team", "").upper()
    if focus in d.index:  # one team's defense now lives on its team page
        return redirect(url_for("team", abbr=focus, season=season) + "#defense")
    groups = {}
    for key, label, group, spec in ns.DEF_METRICS:
        groups.setdefault(group, []).append((key, label, spec))
    return render_template("defense.html", season=season, seasons=seasons, d=d.reset_index().to_dict("records"),
                           groups=groups, metrics=ns.DEF_METRICS, n_teams=len(d),
                           spots=ns.exploitable_spots(season), week=ns.last_week(season),
                           active="insights", sub="defense")


@app.route("/insights")
def insights():
    return redirect(url_for("trends", **request.args))


@app.route("/trends")
def trends():
    season, seasons = pick_season()
    adjusted = request.args.get("adj", "1") != "0"
    rows = ns.league_trends(season, adjusted=adjusted)
    team = request.args.get("team", "").upper()
    picked = [team] if team in ns.TEAMS else []
    picked += [r["team"] for r in rows[:2] + rows[-1:] if r["team"] not in picked][:3 - len(picked)]
    metrics = [(k, v[0]) for k, v in ns.RANK_METRICS.items()]
    return render_template("trends.html", season=season, seasons=seasons, rows=rows, adjusted=adjusted,
                           picked=picked, metrics=metrics, week=ns.last_week(season), active="insights", sub="trends")


@app.route("/api/rank-history")
def rank_history():
    season, _ = pick_season()
    metric = request.args.get("metric", "adj_net_epa")
    if metric not in ns.RANK_METRICS:
        abort(404)
    try:
        window = int(request.args.get("window", 0))
    except ValueError:
        window = 0
    window = window if window in (0, 3, 5) else 0
    out = dict(ns.rank_history(season, metric, window))
    out["colors"] = {t: ns.TEAMS[t][1] for t in out["teams"]}
    return jsonify(out)

@app.route("/weather")
def weather():
    seasons = ns.available_seasons()
    choice = request.args.get("season", "all")
    picked = seasons if choice == "all" else [int(choice)] if choice.isdigit() and int(choice) in seasons else seasons
    label = "All seasons (" + ", ".join(str(s) for s in sorted(picked)) + ")" if len(picked) > 1 else str(picked[0])
    team_rows = []
    for abbr in sorted(ns.TEAMS, key=lambda a: ns.TEAMS[a][0]):
        splits = {r["condition"]: r for r in ns.weather_splits(picked, abbr)}
        team_rows.append(dict(abbr=abbr, splits=splits))
    return render_template("weather.html", seasons=seasons, choice=choice, label=label,
                           league=ns.weather_splits(picked), team_rows=team_rows,
                           conditions=ns.WEATHER_ORDER, season=seasons[0], active="insights", sub="weather")


@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", message="That page or team doesn't exist."), 404


if __name__ == "__main__":
    app.run(debug=True)
