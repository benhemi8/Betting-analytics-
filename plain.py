"""Plain-English wording for Simple mode.

Simple mode is the default view. It says what the numbers mean in everyday words, for someone who
doesn't read stat tables: who the book favors and by how much, how many points it expects, how good a
unit is ("one of the best" instead of "#4 in EPA per dropback"). Every function here is pure, so the
wording can be tested without a request.

The same rule as the rest of the site applies: never word anything as a bet to make. Our model did not
beat the book's closing line in testing, so it is described as background, never as a pick.
"""
import nfl_stats as ns

POSITIONS = {"QB": "quarterback", "RB": "running back", "FB": "fullback", "WR": "receiver", "TE": "tight end",
             "K": "kicker", "P": "punter", "LS": "long snapper", "OL": "lineman", "T": "tackle", "G": "guard",
             "C": "center", "DL": "defensive lineman", "DE": "defensive end", "DT": "defensive tackle",
             "NT": "nose tackle", "LB": "linebacker", "ILB": "linebacker", "OLB": "linebacker", "MLB": "linebacker",
             "DB": "defensive back", "CB": "cornerback", "S": "safety", "FS": "safety", "SS": "safety"}

# What each matchup in schedule.matchup_keys is good at, as "the Chiefs are top 5 at ...", offense then defense.
DOING = {
    "Passing game": ("passing", "stopping the pass"),
    "Running game": ("running the ball", "stopping the run"),
    "3rd downs": ("converting 3rd downs", "getting stops on 3rd down"),
    "Red zone": ("scoring touchdowns near the goal line", "keeping teams out of the end zone"),
    "Pass protection vs pass rush": ("protecting the quarterback", "getting to the quarterback"),
    "Ball security vs takeaways": ("holding on to the ball", "forcing turnovers"),
}

# The same units as short names, for headings.
UNITS = {
    "Passing game": ("passing game", "pass defense"),
    "Running game": ("running game", "run defense"),
    "3rd downs": ("3rd-down offense", "3rd-down defense"),
    "Red zone": ("scoring near the goal line", "goal-line defense"),
    "Pass protection vs pass rush": ("pass protection", "pass rush"),
    "Ball security vs takeaways": ("ball security", "takeaways"),
}


def nick(abbr):
    """'Broncos' for DEN, '49ers' for SF: the word people use for a team."""
    name = ns.TEAMS.get(abbr, (abbr,))[0] or abbr
    return name.split()[-1]


def position(code):
    return POSITIONS.get(str(code).upper(), str(code))


def points(x):
    """'3 points', '2.5 points', '1 point'."""
    x = abs(float(x))
    return f"{x:g} point{'' if x == 1 else 's'}"


def _band(rank, n=32):
    """0 = top 5, 1 = above average, 2 = middle, 3 = below average, 4 = bottom 5 (None when unranked)."""
    try:
        rank = int(rank)
    except (TypeError, ValueError):
        return None
    if rank <= 5:
        return 0
    if rank > n - 5:
        return 4
    if rank <= round(n * 3 / 8):   # 6-12 of 32
        return 1
    if rank <= round(n * 5 / 8):   # 13-20 of 32
        return 2
    return 3


TAGS = ("Top 5", "Above average", "Middle", "Below average", "Bottom 5")
PHRASES = ("are top 5", "are above average", "are middle of the pack", "are below average", "are bottom 5")


def rank_word(rank, n=32):
    """A league rank as a short tag: 'Top 5', 'Middle', 'Bottom 5'. 1 is best."""
    b = _band(rank, n)
    return "Not ranked yet" if b is None else TAGS[b]


def rank_phrase(rank, n=32):
    b = _band(rank, n)
    return "aren't ranked yet" if b is None else PHRASES[b]


def rank_tone(rank, n=32):
    """'good', 'mid' or 'bad', for colouring the tags."""
    b = _band(rank, n)
    return "mid" if b is None else ("good", "good", "mid", "bad", "bad")[b]


def in_ten(p):
    """0.71 -> 'about 7 in 10'. Plainer than a percentage for most people."""
    p = float(p)
    if p >= 0.95:  # "10 in 10" would sound certain; nothing in football is
        return "better than a 9 in 10"
    if p <= 0.05:
        return "less than a 1 in 10"
    k = round(10 * p)
    if k == 5:
        return "about an even"
    return f"about {'an' if k == 8 else 'a'} {k} in 10"


def favored(home, away, spread):
    """The book's spread as a sentence. spread > 0 means the home team gives that many points.

    Returns None when there is no line yet."""
    if spread is None or spread != spread:  # None or NaN
        return None
    if spread == 0:
        return "No favorite: the book has it even"
    team = home if spread > 0 else away
    return f"{nick(team)} favored by {points(spread)}"


def expected_points(total):
    if total is None or total != total:
        return None
    return f"about {round(float(total)):d} points in all"


def chance(p_home, home, away):
    """Our model's win chance as a sentence, from the more likely winner's side."""
    if p_home is None or p_home != p_home:
        return None
    p = float(p_home)
    if round(10 * p) == 5:
        return "Our model has it close to a coin flip"
    team, p = (home, p) if p > 0.5 else (away, 1 - p)
    return f"Our model gives the {nick(team)} {in_ten(p)} chance to win"


def edge(k, n=32):
    """One of schedule.matchup_keys as plain words: the offense, the defense it faces and which side looks
    stronger. Football words ("stronger side"), never betting words ("edge", "favors")."""
    off_unit, def_unit = UNITS.get(k["label"], (k["label"].lower(), k["label"].lower()))
    off_doing, def_doing = DOING.get(k["label"], (off_unit, def_unit))
    stronger = k["off"] if k["off_rank"] < k["def_rank"] else k["deff"] if k["off_rank"] > k["def_rank"] else None
    return dict(
        title=f"{nick(k['off'])} {off_unit} vs {nick(k['deff'])} {def_unit}",
        off=f"{nick(k['off'])} {off_unit}", off_word=rank_word(k["off_rank"], n), off_tone=rank_tone(k["off_rank"], n),
        deff=f"{nick(k['deff'])} {def_unit}", def_word=rank_word(k["def_rank"], n), def_tone=rank_tone(k["def_rank"], n),
        stronger=nick(stronger) if stronger else None, stronger_abbr=stronger,
        sentence=(f"The {nick(k['off'])} {rank_phrase(k['off_rank'], n)} at {off_doing}; "
                  f"the {nick(k['deff'])} {rank_phrase(k['def_rank'], n)} at {def_doing}."),
    )


def story(home, away, spread, keys, n=32, with_line=True):
    """One or two sentences that sum up a game: who the book favors and the biggest mismatch.

    with_line=False leaves out the book's line (the matchup page says it on the next line)."""
    bits = []
    fav = favored(home, away, spread) if with_line else None
    if fav:
        bits.append(fav + ".")
    if keys:
        bits.append(edge(keys[0], n)["sentence"])
    return " ".join(bits)


def quick_read(home, away, spread, total, keys, injuries, n=32, scheduled=True, played=False):
    """The three lines at the top of a matchup: the book's line, the biggest mismatch and key players out.

    injuries is {team: nfl injury rows, or None when there is no report}, rows marked key=True for a
    team's leading passer, rusher or receiver who is out or doubtful."""
    fav = favored(home, away, spread)
    if fav:
        if played:
            fav = "Before the game: " + fav
        line = fav + "."
        if total is not None and total == total:
            line += f" The book's total is {points(total)}."
    elif not scheduled:
        line = "This isn't a game on the schedule, so there's no book line."
    else:
        line = "No book line posted yet."

    # Without a game there is no report to speak of: the latest one could be weeks old.
    teams = [t for t in (away, home) if t in injuries] if scheduled else []
    out = [injury_line(p, t) for t in teams for p in (injuries[t] or []) if p.get("key")]
    missing = [nick(t) for t in teams if injuries[t] is None]
    # An empty list is a report with practice notes only: nobody has a game status, which isn't "healthy".
    pending = [nick(t) for t in teams if injuries[t] is not None and not injuries[t]]
    said = ["; ".join(out) + "."] if out else []
    if teams and not (out or missing or pending):
        said.append("No leading passer, rusher or receiver is listed out or doubtful.")
    if missing:
        said.append(f"No injury report yet for the {' or the '.join(missing)}.")
    if pending:
        said.append(f"No game statuses yet for the {' or the '.join(pending)}.")
    players = " ".join(said)

    rows = [("Line", line)]
    if keys:
        rows.append(("Biggest mismatch", edge(keys[0], n)["sentence"]))
    if players:
        rows.append(("Key players", players))
    return rows


def likely_score(home, away, home_pts, away_pts):
    """'Most likely around Broncos 24, Chiefs 20', winner first, whole points (never a tie unless it is one)."""
    h, a = float(home_pts), float(away_pts)
    rh, ra = round(h), round(a)
    if rh == ra and h != a:  # whole points would show a tie the model doesn't predict
        rh, ra = (rh + 1, ra) if h > a else (rh, ra + 1)
    pairs = sorted([(rh, home), (ra, away)], key=lambda x: -x[0])
    return f"{nick(pairs[0][1])} {pairs[0][0]}, {nick(pairs[1][1])} {pairs[1][0]}"


def form(results, last=5):
    """A team's last few results, oldest first, as 'W', 'L' or 'T'."""
    return [str(r.get("result", ""))[:1] for r in sorted(results, key=lambda r: r["week"])[-last:]]


def injury_line(p, team):
    """'Patrick Mahomes, Chiefs quarterback, is out'."""
    return f"{p['name']}, {nick(team)} {position(p['pos'])}, is {str(p['status']).lower()}"


def weather(wx):
    """Game-day weather in a few words, or None when there's nothing worth saying."""
    if not wx:
        return None
    if wx.get("condition") == "Indoors":
        return "Indoors, so weather won't matter"
    temp, wind = wx.get("temp"), wx.get("wind")
    if temp is None:
        return None
    try:
        temp, wind = float(temp), float(wind or 0)
    except (TypeError, ValueError):
        return None
    bits = [f"{temp:.0f}°F"]
    if wind >= 15:
        bits.append(f"windy ({wind:.0f} mph)")
    cond = wx.get("condition", "")
    if cond.startswith("Rain"):
        bits.append("rain likely")
    elif cond.startswith("Snow"):
        bits.append("snow likely")
    lead = "Forecast" if wx.get("forecast") else "Usually"
    return f"{lead}: {', '.join(bits)}"


# Each team stat (nfl_stats.METRICS key) as what the team does, for "Best at" and "Needs work" lists.
STAT_DOING = {
    "off_ppg": "scoring points", "off_ypg": "gaining yards", "off_pass_epa": "passing", "off_rush_epa": "running the ball",
    "off_third": "converting 3rd downs", "off_rz": "scoring touchdowns near the goal line",
    "off_to_pg": "holding on to the ball", "off_sacks_pg": "protecting the quarterback",
    "def_ppg": "keeping opponents off the scoreboard", "def_ypg": "limiting yards", "def_pass_epa": "stopping the pass",
    "def_rush_epa": "stopping the run", "def_third": "getting stops on 3rd down",
    "def_rz": "keeping teams out of the end zone", "def_to_pg": "forcing turnovers", "def_sacks_pg": "sacking the quarterback",
}


def best_and_worst(items, k=3):
    """From nfl_stats.strengths_weaknesses(...)["all"]: the k best-ranked and k worst-ranked things a team does,
    as dicts with a plain 'doing' phrase. Nothing shows up in both lists."""
    ranked = sorted((i for i in items if i.get("rank") == i.get("rank") and i.get("rank") is not None),
                    key=lambda i: int(i["rank"]))
    ranked = [dict(i, doing=STAT_DOING.get(i["key"], i["label"].lower())) for i in ranked]
    best = ranked[:k]
    worst = [i for i in reversed(ranked[-k:]) if i not in best]
    return best, worst
