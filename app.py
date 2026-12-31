"""Linework Analytics - Flask app (PythonAnywhere-ready)."""
import functools
import hashlib
import json
import os
from urllib.parse import urlsplit

import pandas as pd
from flask import Flask, abort, jsonify, redirect, render_template, request, url_for

import nfl_stats as ns
import market as mk
import live_scores
import our_numbers as our
import plain
import schedule as sc
import settings
import situations as sit
import allowed_by_position as abp
import track_record as tr
import eagle_eye as ee
import gameview as gv
import visits

app = Flask(__name__)
visits.init_app(app)  # private page-view totals in data/visits.sqlite3; read with: python visits.py


@functools.lru_cache(maxsize=None)
def _static_version(filename):
    """Short hash of a static file's contents, worked out once per app start."""
    try:
        with open(os.path.join(app.static_folder, filename), "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()[:10]
    except OSError:
        return None


@app.url_defaults
def _add_static_version(endpoint, values):
    """Static links carry ?v=<hash>, so a phone fetches a changed stylesheet or script at once
    instead of reusing the copy it cached before a release."""
    if endpoint == "static" and "v" not in values:
        version = _static_version(values.get("filename", ""))
        if version:
            values["v"] = version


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

    DARK_INK_LUM = 0.0143

    def team_ink(color):
        """Dark text on light team colors (Steelers gold, Dolphins aqua), white on the rest."""
        try:
            h = str(color).lstrip("#")
            r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        except (ValueError, TypeError):
            return "#fff"
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
        lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
        # Compare against the dark ink actually used (#14231b, luminance about 0.0143), not pure black.
        return "#14231b" if (lum + 0.05) / (DARK_INK_LUM + 0.05) > 1.05 / (lum + 0.05) else "#fff"

    return dict(fmt=fmt, TEAMS=ns.TEAMS, rank_cls=rank_cls, initials=initials, team_color=team_color, team_ink=team_ink,
                COND_ICONS=COND_ICONS, heat=gv.heat, MM_SHORT=MM_SHORT, kickoff=sc.kickoff_label, week_label=sc.week_label,
                week_short=sc.week_short, status=ns.data_status(), BRAND=settings.BRAND, fav=favorite_team(),
                SITE_URL=settings.SITE_URL, DESCRIPTION=settings.DESCRIPTION, EPA_PLAIN=settings.EPA_PLAIN, simple=view_mode() == "simple",
                view=view_mode(), plain=plain, simple_enabled=settings.SIMPLE_MODE_ENABLED)


# Weather conditions are shown as words; the old emoji icons read as decoration.
COND_ICONS = {}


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


# Favorite team, remembered without an account: one cookie holding a team abbreviation, set by the server.
# No Domain attribute, so it belongs only to the host that set it (www.lineworka.com through the Cloudflare
# Worker, or the pythonanywhere.com address). HttpOnly because only the server reads it.
FAV_COOKIE = "fav_team"
FAV_MAX_AGE = 400 * 24 * 3600  # about 13 months, the longest browsers keep a cookie


def favorite_team():
    """The visitor's saved team, or None. Anything that isn't a team abbreviation is ignored."""
    v = (request.cookies.get(FAV_COOKIE) or "").upper()
    return v if v in ns.TEAMS else None


def _safe_next(target, fallback):
    """Only same-site paths, so the form can't be used to send people elsewhere.

    Browsers drop tabs and newlines from URLs ("/\t/evil.com" becomes "//evil.com"), and a newline can't go in a
    header at all, so any control character or space is refused before the path is checked."""
    if (not target or not target.startswith("/") or target.startswith("//") or "\\" in target
            or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in target)):
        return fallback
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or not parts.path.startswith("/") or parts.path.startswith("//"):
        return fallback
    return target


@app.route("/favorite", methods=["POST"])
def favorite():
    team = request.form.get("team", "").upper()
    resp = redirect(_safe_next(request.form.get("next"), url_for("games")), code=303)
    secure = request.is_secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    if team in ns.TEAMS:
        resp.set_cookie(FAV_COOKIE, team, max_age=FAV_MAX_AGE, path="/", secure=secure, httponly=True, samesite="Lax")
    else:  # an empty or unknown team clears it
        resp.delete_cookie(FAV_COOKIE, path="/", secure=secure, httponly=True, samesite="Lax")
    return resp


# Simple or Advanced, remembered like the favorite team: one server-set cookie, no account.
# Simple is the default: plain words for people who don't read stat tables. Advanced is every number.
VIEW_COOKIE = "view"
VIEWS = ("simple", "advanced")


def view_mode():
    if not settings.SIMPLE_MODE_ENABLED:
        return "advanced"
    v = (request.cookies.get(VIEW_COOKIE) or "").lower()
    return v if v in VIEWS else "simple"


def tpl(name):
    """The Simple version of a page's template when the visitor is in Simple mode and one exists."""
    return f"simple/{name}" if view_mode() == "simple" else name


@app.route("/view", methods=["POST"])
def set_view():
    if not settings.SIMPLE_MODE_ENABLED:
        abort(404)
    mode = request.form.get("view", "").lower()
    resp = redirect(_safe_next(request.form.get("next"), url_for("games")), code=303)
    secure = request.is_secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    if mode in VIEWS:
        resp.set_cookie(VIEW_COOKIE, mode, max_age=FAV_MAX_AGE, path="/", secure=secure, httponly=True, samesite="Lax")
    return resp


@app.after_request
def _vary_on_cookie(resp):
    """Pages now differ by the favorite-team cookie, so no shared cache may hand one visitor's page to another."""
    if resp.mimetype == "text/html":
        resp.vary.add("Cookie")
        if "Cache-Control" not in resp.headers:
            resp.headers["Cache-Control"] = "private, max-age=0"
    return resp


@app.route("/favicon.ico")
def favicon():
    """Browsers ask for /favicon.ico on their own, whatever the page links to."""
    return app.send_static_file("favicon.ico")


@app.route("/apple-touch-icon.png")
@app.route("/apple-touch-icon-precomposed.png")
def apple_touch_icon():
    """Some iPhone apps (Messages link previews, older Safari) look for the icon at the root, not the link tag."""
    return app.send_static_file("apple-touch-icon.png")


@app.route("/manifest.webmanifest")
def manifest():
    """Lets phones add the site to the home screen with the Linework icon (iPhone reads apple-touch-icon instead)."""
    data = {
        "name": settings.BRAND,
        "short_name": "Linework",
        "description": settings.DESCRIPTION,
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#F2EDE1",
        "theme_color": "#E9EBE4",
        "icons": [
            {"src": url_for("static", filename="icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": url_for("static", filename="icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": url_for("static", filename="icons/icon-maskable-512.png"), "sizes": "512x512",
             "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = app.response_class(json.dumps(data, indent=2), mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@app.route("/teams")
def index():
    season, seasons = pick_season()
    t = ns.team_table(season)
    table = t.reset_index().to_dict("records")
    divisions = {}
    for div, teams in ns.DIVISIONS.items():
        rows = [dict(t.loc[x].to_dict(), team=x) for x in teams if x in t.index]
        rows.sort(key=lambda r: ((r["wins"] + 0.5 * r["ties"]) / max(r["wins"] + r["losses"] + r["ties"], 1),
                                r["pf"] - r["pa"]), reverse=True)
        divisions[div] = rows
    return render_template("index.html", season=season, seasons=seasons, table=table, best=best_record(table), divisions=divisions,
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
        tpl("team.html"), abbr=abbr, season=season, seasons=seasons, row=row, n_teams=len(t),
        sw=ns.strengths_weaknesses(season, abbr), top=ns.top_performers(season, abbr),
        td_weeks=ns.td_by_week(season, abbr), log=log,
        weather_now=weather_now, weather_multi=weather_multi,
        bw_now=best_worst(weather_now), bw_multi=best_worst(weather_multi or []), active="teams",
        multi_label=" + ".join(str(s) for s in sorted(multi)), week=ns.last_week(season),
        trend=ns.team_trend(season, abbr), next_game=_next_game(season, abbr), **_team_defense(season, abbr),
        **_situations(season, abbr), allowed=_team_allowed(season, abbr))


def _sit_matchups(season, away, home):
    try:
        return [_situation_matchup(season, away, home), _situation_matchup(season, home, away)]
    except (KeyError, ValueError):
        return None


SIT_MIN_PLAYS = 40  # a situation needs this many plays before it can lead the page
SIT_FEW_PLAYS = 20  # below this, a table row is greyed out and marked as a small sample


def _sit_rows(season, team, side):
    """One side's split rows with `gap`: EPA per play against the league, positive when it helps this team."""
    out = {}
    for split, rows in sit.team_splits(season, team, side).items():
        for r in rows:
            r["side"] = side
            r["label"] = ("When " + r["bucket"][0].lower() + r["bucket"][1:]) if split == "score" else \
                ("In the " + r["bucket"]) if split == "quarter" else r["bucket"]
            r["gap"] = None
            if r.get("plays") and pd.notna(r.get("epa")):
                g = r["epa"] - r["league_epa"]
                r["gap"] = g if side == "offense" else -g
        out[split] = rows
    return out


def _situations(season, abbr):
    """The team page's Situations tab: the 3 best and 3 worst spots, then the full tables."""
    try:
        sides = {side: _sit_rows(season, abbr, side) for side in sit.SIDES}
    except (KeyError, ValueError):  # play-by-play from before the situation columns were kept
        return dict(sit_tables=None)
    pool = [r for side in sides.values() for rows in side.values() for r in rows
            if r["gap"] is not None and r["plays"] >= SIT_MIN_PLAYS]
    pool.sort(key=lambda r: r["gap"], reverse=True)
    share = sit.garbage_share(season).get(abbr)
    return dict(sit_tables=sides, sit_best=[r for r in pool[:3] if r["gap"] > 0],
                sit_worst=[r for r in pool[::-1][:3] if r["gap"] < 0], sit_labels=sit.SPLIT_LABELS,
                sit_min=SIT_MIN_PLAYS, sit_few=SIT_FEW_PLAYS, sit_garbage=share, sit_cut=sit.GARBAGE_WP)


def _situation_matchup(season, off, deff, n=3):
    """Down-and-distance spots where one team's offense and the other's defense are furthest from average.

    `edge` is the offense's EPA gap plus the EPA the defense allows over the league: positive favours the offense.
    """
    o = sit.team_splits(season, off, "offense")["down"]
    d = sit.team_splits(season, deff, "defense")["down"]
    rows = []
    for a, b in zip(o, d):
        if min(a.get("plays", 0), b.get("plays", 0)) < 30 or pd.isna(a.get("epa")) or pd.isna(b.get("epa")):
            continue
        rows.append(dict(bucket=a["bucket"], off=a, deff=b, league=a["league_epa"],
                         edge=(a["epa"] - a["league_epa"]) + (b["epa"] - b["league_epa"])))
    rows.sort(key=lambda r: abs(r["edge"]), reverse=True)
    return dict(off_team=off, def_team=deff, rows=rows[:n])


def _team_defense(season, abbr):
    d = ns.defense_table(season)
    groups = {}
    for key, label, group, spec in ns.DEF_METRICS:
        groups.setdefault(group, []).append((key, label, spec))
    return dict(dfn=d.loc[abbr].to_dict() if abbr in d.index else None, def_groups=groups, n_def=len(d),
                zones=ns.team_zones(season, abbr), drive_mix=ns.team_drive_mix(season, abbr))


def _next_game(season, abbr, now=None):
    """The team's next game that hasn't kicked off yet (a game in progress is not "next")."""
    for w in sc.upcoming_weeks(season):
        for g in sc.week_games(season, w):
            if abbr in (g["home_team"], g["away_team"]) and sc.game_state(g, now) == "upcoming":
                return g
    return None


def best_record(table):
    """Teams with the best win rate (a tie counts as half a win), most wins first. Several when level."""
    def rate(r):
        gp = r["wins"] + r["losses"] + r["ties"]
        return (r["wins"] + 0.5 * r["ties"]) / gp if gp else 0.0
    rows = sorted(table, key=lambda r: (-rate(r), -r["wins"], r["team"]))
    if not rows:
        return []
    top = rate(rows[0])
    return [r for r in rows if rate(r) == top]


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


def _started(g, now=None):
    """True once a game has kicked off (or has a score). Scores arrive with the next morning's refresh."""
    return sc.game_state(g, now) != "upcoming"


def _game_card(season, g):
    wx = sc.game_weather(g)
    neutral = g.get("location") == "Neutral"
    pred = None
    t = ns.team_table(season)
    if g["home_team"] in t.index and g["away_team"] in t.index:
        pred = our.week(season, g["week"]).get((g["away_team"], g["home_team"]))
    return dict(g=g, wx=wx, pred=pred, neutral=neutral, lv=line_view(g, pred), done=_started(g), state=sc.game_state(g),
                home=t.loc[g["home_team"]].to_dict() if g["home_team"] in t.index else None,
                away=t.loc[g["away_team"]].to_dict() if g["away_team"] in t.index else None)


def _fmt_spread(team, line):
    """'KC -3', 'SF +2.5' or 'KC Even' from one team's point of view (line < 0 means that team gives points)."""
    if line == 0:
        return f"{team} Even"
    return f"{team} {'+' if line > 0 else '-'}{abs(line):g}"


def line_view(g, pred):
    """The book's spread and total next to ours.

    Our spread and total are the model's numbers to one decimal (what the tested record graded). The
    score is the same prediction to one decimal too: rounded to whole points, a 0.2-point margin showed
    as a tie next to "51%", which read as a contradiction. Rounding is monotonic, so the team with the
    higher shown score is never the one the win chance makes the underdog. We show no "side" to bet
    and no difference from the book: in testing the model did not beat the closing line (see
    settings.MODEL_TEST). gap and tgap stay in the data for tests and tools, not for display.
    """
    if not pred:
        return None
    margin = round(pred["margin"], 1)  # home minus away
    our_total = round(pred["total"], 1)
    home, away = g["home_team"], g["away_team"]
    out = dict(home_pts=round((pred["total"] + pred["margin"]) / 2, 1),
               away_pts=round((pred["total"] - pred["margin"]) / 2, 1), p_home=pred["p_home"],
               ours=_fmt_spread(home if margin > 0 else away, -abs(margin)) if margin else "Even",
               our_total=our_total, book=None, total=None, spread=None, gap=None, tgap=None)
    # The book's line the model was graded against (lines_history), else the schedule's.
    spread = pred.get("spread_line") if pred.get("spread_line") is not None else g.get("spread_line")
    total = pred.get("total_line") if pred.get("total_line") is not None else g.get("total_line")
    if spread is not None and spread == spread:  # NaN check
        out["book"] = _fmt_spread(home if spread > 0 else away, -abs(spread)) if spread else "Even"
        out["spread"] = spread  # home team's view: above 0 means the home team gives points
        out["gap"] = round(abs(margin - spread), 1)
    if total is not None and total == total:
        out["total"] = total
        out["tgap"] = round(abs(our_total - total), 1)
    # Lines nflverse hasn't posted yet, filled from The Odds API (see odds_lines.py): say so and when.
    out["source"] = g.get("line_source")
    out["source_at"] = _et(g["line_fetched_utc"]) if g.get("line_fetched_utc") else None
    return out


def _ml(v):
    """'+236' or '-289' for a moneyline, None when missing."""
    if v is None or v != v:
        return None
    v = int(round(float(v)))
    return f"+{v}" if v > 0 else str(v)


def _terminal(season, game, home, away, pred, injuries):
    """Everything the game terminal (top of the matchup page) shows beyond the old page.

    Query args: ball = the team with the ball (default the home team), pz / rz = the pass zone and run gap
    picked on the field (default the defense's softest spot this offense uses).
    """
    ball = request.args.get("ball", "").upper()
    if ball not in (home, away):
        ball = home
    deff = away if ball == home else home
    fmap = gv.offense_map(season, ball, deff)
    pz = gv.pick_zone(fmap["passing"], request.args.get("pz"))
    rz = gv.pick_zone(fmap["running"], request.args.get("rz"))
    # Who on the field tables is on this week's injury report.
    report = {p["name"]: p for p in (injuries.get(ball) or [])}
    for cell in (pz, rz):
        for p in cell["players"]:
            p["inj"] = report.get(p["name"])
    lead = pz["players"][0] if pz["players"] else None
    backups = [p for p in pz["players"][1:] if not p.get("inj") or p["inj"]["status"] not in ("Out", "Doubtful")][:2]
    g = game or {}
    prices = None
    if game:
        prices = dict(home_ml=_ml(g.get("home_moneyline")), away_ml=_ml(g.get("away_moneyline")),
                      home_spread_odds=_ml(g.get("home_spread_odds")), away_spread_odds=_ml(g.get("away_spread_odds")),
                      over_odds=_ml(g.get("over_odds")), under_odds=_ml(g.get("under_odds")),
                      book_p_home=gv.implied_home(g.get("home_moneyline"), g.get("away_moneyline")))
    sim = None
    if pred:
        gid = g.get("game_id") or f"{season}_whatif_{away}_{home}"
        sim = ee.simulate(float(pred["margin"]), float(pred["total"]),
                          ee.seed_for(gid, ee.model_version(), float(pred["margin"]), float(pred["total"])))
    tape = []
    if game:
        for x in sc.week_games(season, game["week"]):
            tape.append(dict(home=x["home_team"], away=x["away_team"], now=x["game_id"] == game["game_id"],
                             spread=x.get("spread_line"), total=x.get("total_line"), kick=sc.kickoff_label(x),
                             final=None if pd.isna(x.get("home_score")) else (int(x["away_score"]), int(x["home_score"]))))
    return dict(ball=ball, deff=deff, fmap=fmap, pz=pz, rz=rz, lead=lead, backups=backups, prices=prices, sim=sim,
                tape=tape, form={t: gv.form(season, t) for t in (away, home)}, heat=gv.heat)


def _missing_files():
    """Data files the betting pages need that the daily refresh hasn't written yet."""
    return dict(lines=mk.lines().empty, injuries=mk.injuries().empty)


def key_players(season, team):
    """A team's leading passer, rusher and receiver this season, as {gsis id: role}.

    Cached until the play-by-play files change, because top_performers is slow and This week needs
    it for every team on every load.
    """
    return dict(_key_players(season, team, our._stamp()))


@functools.lru_cache(maxsize=128)
def _key_players(season, team, _stamp):
    top = ns.top_performers(season, team)
    out = {}
    for group, id_key, role in (("passers", "passer_player_id", "Leading passer"),
                                ("rushers", "rusher_player_id", "Leading rusher"),
                                ("receivers", "receiver_player_id", "Leading receiver")):
        rows = top.get(group) or []
        if rows and rows[0].get(id_key):
            out.setdefault(rows[0][id_key], role)
    return tuple(out.items())


def injury_list(season, team, week):
    """Players listed Out, Doubtful or Questionable for a week (None if that week has no report yet).

    Each player carries key=True when they are one of the team's leading passer, rusher or receiver
    and their status is in settings.KEY_INJURY_STATUSES.
    """
    if mk.team_injuries(team, season, week, statuses=None).empty:
        return None
    keys = key_players(season, team)
    rows = []
    for r in mk.team_injuries(team, season, week).itertuples():
        role = keys.get(r.gsis_id)
        rows.append(dict(name=r.full_name, pos=r.position, status=r.report_status, role=role,
                         key=bool(role) and r.report_status in settings.KEY_INJURY_STATUSES,
                         injury=r.report_primary_injury if isinstance(r.report_primary_injury, str) else ""))
    return rows


@app.route("/games")
@app.route("/")
def games():
    season, seasons = pick_season()
    weeks = sc.upcoming_weeks(season)
    common = dict(season=season, seasons=seasons, data_week=ns.last_week(season), active="games")
    if not weeks:
        return render_template(tpl("games.html"), weeks=[], cards=[], days={}, left=[], done=[], flagged=[], week=None,
                           reports_out=False, missing=_missing_files(), test=settings.MODEL_TEST, **common)
    try:
        week = int(request.args.get("week", weeks[0]))
    except ValueError:
        week = weeks[0]
    week = week if week in weeks else weeks[0]
    cards = [_game_card(season, g) for g in sc.week_games(season, week)]
    live_now = live_scores.load()  # in-game scores from The Odds API; {} when missing or stale
    for c in cards:
        has_final = not pd.isna(c["g"].get("home_score"))
        c["live"] = None if has_final else live_now.get(c["g"]["game_id"])  # nflverse finals always win
    live_at = max((c["live"]["fetched_utc"] for c in cards if c["live"]), default=None)
    reports = {}  # team -> injury list for this week, or None when that team has no report yet
    for c in cards:  # key players out or doubtful, for the yellow marks
        c["key_out"] = []
        if c["done"]:
            continue
        for t in (c["g"]["away_team"], c["g"]["home_team"]):
            reports[t] = injury_list(season, t, week)
            c["key_out"] += [dict(p, team=t) for p in (reports[t] or []) if p["key"]]
    left = [c for c in cards if not c["done"]]
    days = {}
    for c in left:
        days.setdefault(c["g"]["gameday"], []).append(c)
    live = sc.in_game_window([c["g"] for c in cards])  # pages reload every 5 minutes while games are on
    for c in cards:  # the board's mismatch chips and the books' win chance (Simple's one-line story uses keys too)
        h, a = c["g"]["home_team"], c["g"]["away_team"]
        c["keys"] = sc.matchup_keys(season, a, h) if c["home"] and c["away"] else []
        c["bp"] = gv.implied_home(c["g"].get("home_moneyline"), c["g"].get("away_moneyline"))
    fav = favorite_team()
    fav_card = next((c for c in cards if fav in (c["g"]["home_team"], c["g"]["away_team"])), None) if fav else None
    return render_template(tpl("games.html"), weeks=weeks[:6], week=week, cards=cards, days=days, left=left, live=live, live_at=_et(live_at) if live_at else None,
                           fav_card=fav_card,
                           done=[c for c in cards if c["done"]], flagged=[c for c in left if c["key_out"]],
                           reports_out=any(r is not None for r in reports.values()),
                           missing=_missing_files(), test=settings.MODEL_TEST, **common)


EASTERN = tr.EASTERN


def _et(iso):
    """'Sun Dec 27, 4:05 PM' in Eastern time from a saved UTC timestamp."""
    t = pd.to_datetime(iso, utc=True, errors="coerce")
    if pd.isna(t):
        return None
    t = t.tz_convert(EASTERN)
    return t.strftime("%a %b %-d, %-I:%M %p")


def _utcnow():
    """The current time; tests set it so pages that depend on the clock stay checkable."""
    return pd.Timestamp.now(tz="UTC")


def _first_results(d, now):
    """When the first graded games should show: the 10:00 UTC refresh after the earliest saved game ends."""
    ko = pd.to_datetime(d["kickoff_utc"], utc=True, errors="coerce").dropna()
    if ko.empty:
        return None
    first = ko.min()
    done = first + pd.Timedelta(hours=4)  # a game is over well within 4 hours of kickoff
    run = done.normalize() + pd.Timedelta(hours=10)
    if run < done:
        run += pd.Timedelta(days=1)
    return dict(kickoff=_et(first), run=run.tz_convert(EASTERN), passed=run < now)


def _coin_range(n):
    """The middle 95% of win rates a coin flip lands on over n graded games, in percent."""
    if not n:
        return None
    half = 196 * (0.25 / n) ** 0.5
    return max(0, round(50 - half)), min(100, round(50 + half))


def _record_row(r, old_spread, old_total):
    home, away = r["home"], r["away"]
    def spread(v):
        if v is None or v != v:
            return None
        v = round(float(v), 1)
        return _fmt_spread(home if v > 0 else away, -abs(v)) if v else "Even"
    num = lambda v: None if v is None or v != v else float(v)
    return dict(game_id=r["game_id"], week=int(r["week"]), home=home, away=away, kickoff=_et(r["kickoff_utc"]),
                saved=_et(r["saved_utc"]), book=spread(r["spread_line"]), ours=spread(r["our_margin"]),
                total=num(r["total_line"]), our_total=None if num(r["our_total"]) is None else round(num(r["our_total"]), 1),
                spread_result=r["spread_result"] if isinstance(r["spread_result"], str) else None,
                total_result=r["total_result"] if isinstance(r["total_result"], str) else None,
                graded=pd.notna(r["final_margin"]), no_spread_side=not isinstance(r["spread_pick"], str),
                no_total_side=not isinstance(r["total_pick"], str),
                final=None if pd.isna(r["final_margin"]) else (int(r["final_margin"]), int(r["final_total"])),
                old_spread=bool(old_spread), old_total=bool(old_total),
                notes=_rounding_notes(r))


def _rounding_notes(r):
    """A note where our number shows the same as the line but was saved on one side of it.

    The side is set from the unrounded number, so a game can show 'LV -2.5' twice and still have one."""
    notes = []
    for kind, ours, line, pick, up in (("spread", "our_margin", "spread_line", "spread_pick", "home"),
                                       ("total", "our_total", "total_line", "total_pick", "over")):
        o, l, p = r[ours], r[line], r[pick]
        if isinstance(p, str) and pd.notna(o) and pd.notna(l) and round(float(o), 1) == round(float(l), 1):
            notes.append(f"Our {kind} was just {'over' if p == up else 'under'} the line before rounding.")
    return notes


RECORD_NEEDS = {"game_id", "week", "kickoff_utc", "saved_utc", "home", "away"}


def _read_record():
    """The live file as (frame, rows, old-line rows, summary). Raises if the file is damaged."""
    if os.path.exists(tr.PATH):
        missing = RECORD_NEEDS - set(pd.read_csv(tr.PATH, nrows=0).columns)
        if missing:
            raise ValueError(f"track record file lacks {sorted(missing)}")
    d = tr.load()
    rows, old_rows = [], []
    if len(d):
        d = d.sort_values(["kickoff_utc", "game_id"], na_position="last")
        old_s, old_t = tr.stale_line(d, "spread"), tr.stale_line(d, "total")
        for i, r in d.iterrows():
            row = _record_row(r, old_s[i], old_t[i])
            (old_rows if row["old_spread"] or row["old_total"] else rows).append(row)
    return d, rows, old_rows, (tr.summary(d) if len(d) else None)


@app.route("/record")
def record():
    season, seasons = pick_season()
    now = _utcnow()
    try:
        d, rows, old_rows, summ = _read_record()
    except Exception:  # a damaged or half-written file: say so rather than fail the page
        app.logger.exception("track record file can't be read")
        return render_template("record.html", season=season, seasons=seasons, active="record", read_error=True,
                               test=settings.MODEL_TEST, saved=0, graded=0, weeks={}, old_rows=[], summ=None,
                               first=None, coin={})
    graded = max(summ["spread"]["graded"], summ["total"]["graded"]) if summ else 0
    weeks = {}
    for r in rows:
        weeks.setdefault(r["week"], []).append(r)
    return render_template("record.html", season=season, seasons=seasons, active="record", summ=summ,
                           weeks=weeks, old_rows=old_rows, saved=len(d), graded=graded,
                           first=_first_results(d, now) if len(d) else None, test=settings.MODEL_TEST,
                           coin={k: _coin_range((summ[k]["wins"] + summ[k]["losses"]) if summ else 0)
                                 for k in ("spread", "total")})


EE_KEYS = ("away8", "away4", "away1", "tie", "home1", "home4", "home8")


def _ee_card(r):
    """One Eagle Eye game for the page, with spreads written from a team's point of view."""
    home, away = r["home"], r["away"]

    def spread(v):
        if v is None:
            return None
        return _fmt_spread(home if v > 0 else away, -abs(v)) if v else "Even"
    b = r["margin_buckets"]
    labels = (f"{away} by 8+", f"{away} by 4-7", f"{away} by 1-3", "Tied after 60 min",
              f"{home} by 1-3", f"{home} by 4-7", f"{home} by 8+")
    hit = (r.get("grade") or {}).get("bucket")
    bars = [(lab, b[k], k == hit) for lab, k in zip(labels, EE_KEYS)]
    return dict(r, sim_spread_txt=spread(r["sim_spread"]), book_spread_txt=spread(r.get("spread_line")),
                kickoff=_et(r["kickoff_utc"]) + " ET", saved=_et(r["saved_utc"]) + " ET",
                bars=bars, top=max(v for _, v, _ in bars) or 1)


def _ee_past():
    """Saved runs whose game has kicked off, or an error flag when the file can't be read."""
    try:
        return ee.view()[1], False
    except Exception:  # a damaged file: say so rather than fail the page
        app.logger.exception("eagle eye file can't be read")
        return [], True


@app.route("/eagle-eye")
def eagle_eye_page():
    season, seasons = pick_season()

    def preview(g):
        return our.week(g["season"], g["week"]).get((g["away"], g["home"]))
    try:
        upcoming, past = ee.view(preview=preview if our.available() else None)
        error = False
    except Exception:  # a damaged file: say so rather than fail the page
        app.logger.exception("eagle eye file can't be read")
        upcoming, past, error = [], [], True
    return render_template("eagle_eye.html", season=season, seasons=seasons, active="eagle", tab="next",
                           upcoming=[_ee_card(r) for r in upcoming], n_past=len(past),
                           read_error=error, runs=ee.RUNS, test=settings.MODEL_TEST)


def _pct(a, b):
    return round(100 * a / b) if b else None


@app.route("/eagle-eye/past")
def eagle_eye_past():
    """Past games: the live record (frozen pre-kickoff runs only) and, kept apart, the re-run tests."""
    season, seasons = pick_season()
    past, error = _ee_past()
    rows, tally = ee.ledger(past, ee.finals(sc.schedule()))
    t = ee.tests()
    tested = None
    if t:
        live_ids = {r["game_id"] for r in rows}
        recent = []
        for g in reversed(t["recent"]):
            if g["game_id"] in live_ids:
                continue  # one game, one place: a saved game shows only in the live record
            fav = g["home"] if g["home_win"] > 50 else g["away"] if g["home_win"] < 50 else None  # same rule as the live record
            winner = g["home"] if g["result"] > 0 else g["away"] if g["result"] < 0 else None
            book_fav = (g["home"] if g["spread_line"] > 0 else g["away"]) if g["spread_line"] else None
            recent.append(dict(g, fav=fav, fav_pct=max(g["home_win"], 100 - g["home_win"]), winner=winner,
                               fav_right=None if winner is None or fav is None else fav == winner,
                               book_fav=book_fav, book_right=None if not (winner and book_fav) else book_fav == winner,
                               in_range=g["total_lo"] <= g["total"] <= g["total_hi"]))
        tested = dict(t, fav_pct=_pct(t["fav_won"], t["decided"]), book_pct=_pct(t["book_won"], t["book_games"]),
                      range_pct=_pct(t["in_range"], t["games"]), recent=recent[:12])
    live = dict(tally, fav_pct=_pct(tally["fav_won"], tally["decided"]),
                book_pct=_pct(tally["book_won"], tally["book_games"]),
                range_pct=_pct(tally["in_range"], tally["games"]))
    return render_template("eagle_eye_past.html", season=season, seasons=seasons, active="eagle", tab="past",
                           rows=rows, cards=[_ee_card(r) for r in rows[:12]], live=live, tested=tested, et=_et,
                           read_error=error, runs=ee.RUNS, test=settings.MODEL_TEST)


@app.route("/upcoming")
def upcoming():
    return redirect(url_for("games", **request.args), code=301)


CONDITION_CHOICES = ns.WEATHER_ORDER
# Mismatch names short enough for a chip on the week board.
MM_SHORT = {"Passing game": "pass", "Running game": "run", "3rd downs": "3rd down", "Red zone": "red zone",
            "Pass protection vs pass rush": "protection", "Ball security vs takeaways": "ball security"}


@app.route("/matchup")
def matchup():
    season, seasons = pick_season()
    t = ns.team_table(season)
    home = request.args.get("home", "").upper()
    away = request.args.get("away", "").upper()
    if not home and not away and favorite_team() in t.index:
        away = favorite_team()  # no teams picked: open the visitor's team's next game
    if away in t.index and (home not in t.index or home == away):
        # Only one team picked: use its next game, or the best other team.
        g = _next_game(season, away)
        home, away = (g["home_team"], g["away_team"]) if g else (
            t.drop(index=away).sort_values(["wins", "off_ppg"], ascending=False).index[0], away)
    if home not in t.index or away not in t.index or home == away:
        g = next(iter(sc.week_games(season, (sc.upcoming_weeks(season) or [0])[0])), None)
        home, away = (g["home_team"], g["away_team"]) if g else (t.index[0], t.index[1])
    game = None
    wk = request.args.get("week", type=int)
    if wk:  # a link from a week's list opens that week's game, even one already played
        game = next((g for g in sc.week_games(season, wk) if {g["home_team"], g["away_team"]} == {home, away}), None)
    if game is None:
        game = sc.find_game(season, home, away) or sc.last_game(season, home, away)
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
    pred = our.game(season, home, away, week=game["week"] if game else None, neutral=neutral)
    injuries = {x: injury_list(season, x, int(game["week"]) if game else None) for x in (away, home)}
    lv = line_view(game or dict(home_team=home, away_team=away), pred)
    keys = sc.matchup_keys(season, home, away)
    played = bool(game) and not pd.isna(game.get("home_score"))
    book = lv or (dict(spread=game.get("spread_line"), total=game.get("total_line")) if game else {})
    quick = plain.quick_read(home, away, book.get("spread"), book.get("total"), keys, injuries,
                             n=len(t), scheduled=bool(game), played=played)
    return render_template(tpl("matchup.html"), quick=quick, term=_terminal(season, game, home, away, pred, injuries), season=season, seasons=seasons, home=home, away=away, game=game,
                           auto_wx=auto_wx, cond=cond, condition=condition, conditions=CONDITION_CHOICES,
                           pred=pred, rh=t.loc[home].to_dict(), ra=t.loc[away].to_dict(),
                           keys=keys, n_teams=len(t), neutral=neutral,
                           week=ns.last_week(season), active="games", **_side_by_side(season, away, home),
                           lv=lv,
                           explain=our.explain(pred), sit_mu=_sit_matchups(season, away, home),
                           pos_mu=_pos_matchups(season, away, home),
                           test=settings.MODEL_TEST, missing=_missing_files(),
                           injuries=injuries)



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


POS_COLS = {  # per-game columns for each group, in order; the first is the one the page sorts by
    "RB": ["yards", "rush_yards", "rec_yards", "rush_att", "targets", "tds"],
    "WR": ["yards", "rec_yards", "targets", "catches", "tds"],
    "TE": ["yards", "rec_yards", "targets", "catches", "tds"],
}
POS_SHORT = {"yards": "Yards", "rush_yards": "Rush yds", "rec_yards": "Rec yds", "rush_att": "Carries",
             "targets": "Targets", "catches": "Catches", "tds": "TDs"}


def _allowed_table(season):
    try:
        t = abp.allowed(season)
    except Exception:  # missing or damaged roster or play-by-play columns: the page says so
        app.logger.exception("yards allowed by position can't be computed")
        return None
    return None if t is None or t.empty else t


@app.route("/positions")
def positions_page():
    season, seasons = pick_season()
    group = request.args.get("group", "WR").upper()
    group = group if group in abp.GROUPS else "WR"
    t = _allowed_table(season)
    rows = []
    if t is not None:
        g = t[t["group"] == group].sort_values("yards", ascending=False)
        rows = [dict(r, name=ns.TEAMS.get(r["team"], (r["team"],))[0]) for r in g.to_dict("records")]
    return render_template("positions.html", season=season, seasons=seasons, rows=rows, group=group,
                           groups=abp.GROUP_LABELS, cols=POS_COLS[group], short=POS_SHORT, labels=abp.STAT_LABELS,
                           week=ns.last_week(season), active="insights", sub="positions")


def _team_allowed(season, abbr):
    t = _allowed_table(season)
    if t is None:
        return None
    rows = t[t["team"] == abbr].set_index("group")
    return [dict(rows.loc[g].to_dict(), group=g, label=abp.GROUP_LABELS[g]) for g in abp.GROUPS if g in rows.index] or None



def _pos_matchups(season, away, home):
    """For each offense, what the other defense allows per game to RBs, WRs and TEs. None without data."""
    a, h = _team_allowed(season, away), _team_allowed(season, home)
    if not a or not h:
        return None
    return [dict(off=away, deff=home, rows=h), dict(off=home, deff=away, rows=a)]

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
    for r in rows:  # Simple mode ranks by change in winning margin, which is easier to read than EPA
        r["margin_d"] = r["pf_d"] - r["pa_d"]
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
