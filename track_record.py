"""Live track record: our numbers and the book's line, saved before kickoff and graded after.

    python track_record.py            # snapshot games not yet started, then grade finished ones
    python track_record.py --summary  # print the record so far

Rules
- A game is saved only until 10 minutes before its listed kickoff. A game that has already started
  and was never saved is skipped, never backfilled.
- Until then, each run replaces that game's saved row with fresh numbers, so the row ends up as
  the last one taken before kickoff. From then on, the saved numbers are never changed again.
- Once the final score is in, the grading columns are filled in. Grading only adds columns; it
  never touches the saved numbers.
- Our pick is the side of the saved line our number falls on. A game where our number equals the
  line has no pick. A result landing exactly on the line is a push.
- Each saved line carries the time the source last showed it (spread_seen_utc, total_seen_utc, when
  update_data.py provides them). A line last seen more than 24 hours before it was saved is kept and
  graded, but summary() reports it apart from the record, never as a current line.

The file is nfl-app-state/track_record.csv beside the app folder, not inside it, because
releases and rollbacks replace the app folder (see PATH below). It is the only record of what we said
before kickoff, so it is kept out of git and must never be deleted or rebuilt from scratch.

Safety: every save writes a temp file, checks it, keeps a dated copy of the old file in
nfl-app-state/track_record_backups/, then swaps the new file in. A save never drops a saved game.
If the file is damaged, missing while dated copies exist, or has lost games its newest copy has,
the run stops, writes nothing, and logs why to nfl-app-state/track_record_problems.log (exit code 2).
Only one run works at a time; a run that waits more than 10 minutes for another gives up, writes
nothing and logs it (exit code 3), so the daily refresh never hangs.
"""
import argparse
import contextlib
import fcntl
import sys
import time
import datetime
import hashlib
import os
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import line_model as lm

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
# Where the live file lives. Releases and rollbacks swap the whole app folder, data/ included, so the
# file sits outside it, in nfl-app-state/ beside the app folder (the same rule as visits.py). On
# PythonAnywhere that is /home/benjimeier/nfl-app-state/track_record.csv, and the release copy
# (nfl-app-next) resolves to the same file. NFL_APP_STATE overrides the folder; TRACK_RECORD_PATH
# overrides the file (tests, one-off runs).
LEGACY_PATH = os.path.join(DATA_DIR, "track_record.csv")


def _resolve_path():
    if os.environ.get("TRACK_RECORD_PATH"):
        return os.environ["TRACK_RECORD_PATH"]
    state = os.environ.get("NFL_APP_STATE") or os.path.join(os.path.dirname(HERE), "nfl-app-state")
    return os.path.join(state, "track_record.csv")


PATH = _resolve_path()
EASTERN = ZoneInfo("America/New_York")
# A saved line the source last showed more than this long before we saved it was kept after the source
# blanked it (see update_data.py). Those games are graded, but reported apart from the main record.
STALE_LINE = datetime.timedelta(hours=24)
# Stop saving a little before the listed kickoff, in case a game starts early or the schedule lags.
CUTOFF = datetime.timedelta(minutes=10)

SAVED = ["game_id", "season", "week", "kickoff_utc", "saved_utc", "model_version", "home", "away",
         "spread_line", "spread_seen_utc", "total_line", "total_seen_utc", "our_margin", "our_total", "home_win_prob", "blend_margin", "blend_total",
         "spread_pick", "total_pick"]
GRADED = ["final_margin", "final_total", "spread_result", "total_result", "graded_utc"]
COLUMNS = SAVED + GRADED


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def model_version():
    """Short hash of the model code and weights, so a change to the model shows in every row after it."""
    h = hashlib.sha256()
    for name in ("line_model.py", "line_model.json"):
        with open(os.path.join(HERE, name), "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:10]


def kickoffs():
    """game_id -> kickoff time in UTC, from schedule.csv (gameday and gametime are US Eastern)."""
    s = pd.read_csv(os.path.join(DATA_DIR, "schedule.csv"), usecols=["game_id", "gameday", "gametime"])
    out = {}
    for r in s.itertuples():
        try:
            local = datetime.datetime.strptime(f"{r.gameday} {r.gametime}", "%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            continue  # no kickoff time yet: can't prove it hasn't started, so don't save it
        out[r.game_id] = local.replace(tzinfo=EASTERN).astimezone(datetime.timezone.utc)
    return out


def adopt_legacy_file():
    """First run with the state folder: copy an existing data/track_record.csv there (never overwrite,
    and never once dated copies exist: then a missing file is a loss to look at, not a first run)."""
    if PATH != LEGACY_PATH and not os.path.exists(PATH) and os.path.exists(LEGACY_PATH) and not backups():
        import shutil
        os.makedirs(os.path.dirname(PATH) or ".", exist_ok=True)
        shutil.copy2(LEGACY_PATH, PATH)
        return True
    return False


class TrackRecordDamaged(Exception):
    """The saved file can't be trusted. Nothing is written until a person looks at it."""


REQUIRED = ["game_id", "kickoff_utc", "saved_utc", "spread_line", "total_line", "our_margin", "our_total"]
TEXT_COLS = ["game_id", "kickoff_utc", "saved_utc", "spread_seen_utc", "total_seen_utc", "model_version", "home",
             "away", "spread_pick", "total_pick", "spread_result", "total_result", "graded_utc"]


def backup_dir():
    return os.path.join(os.path.dirname(PATH) or ".", "track_record_backups")


def problems_log():
    return os.path.join(os.path.dirname(PATH) or ".", "track_record_problems.log")


def backups():
    """Dated copies, oldest first."""
    folder = backup_dir()
    if not os.path.isdir(folder):
        return []
    return sorted(os.path.join(folder, f) for f in os.listdir(folder)
                  if f.startswith("track_record-") and f.endswith(".csv"))


def _read(path):
    """Read and check a saved file. Raises TrackRecordDamaged if it can't be trusted."""
    if os.path.getsize(path) == 0:
        raise TrackRecordDamaged(f"{path} is empty")
    try:
        d = pd.read_csv(path, dtype={c: object for c in TEXT_COLS})
    except Exception as e:  # noqa: BLE001 - any parse failure means the file is damaged
        raise TrackRecordDamaged(f"{path} can't be read: {e}") from e
    missing = [c for c in REQUIRED if c not in d.columns]
    if missing:
        raise TrackRecordDamaged(f"{path} is missing columns {missing}")
    if d["game_id"].isna().any() or d["game_id"].duplicated().any():
        raise TrackRecordDamaged(f"{path} has blank or repeated game_ids")
    for c, blank_ok in (("kickoff_utc", True), ("saved_utc", False)):
        # A blank kickoff can come from a file edited or made outside this script (our saves never
        # write one). It stays readable; such a row is re-saved only once the schedule lists a kickoff
        # still in the future. A time that is there but can't be read is damage.
        present = d[c].notna() & (d[c].astype(str).str.strip() != "")
        bad = pd.to_datetime(d[c].where(present), utc=True, errors="coerce", format="ISO8601").isna() & present
        if bad.any() or (not blank_ok and not present.all()):
            raise TrackRecordDamaged(f"{path} has unreadable times in {c}")
    for c in ("our_margin", "our_total"):
        if pd.to_numeric(d[c], errors="coerce").isna().any():
            raise TrackRecordDamaged(f"{path} has unreadable numbers in {c}")
    return d.reindex(columns=COLUMNS)   # files saved before a column was added get it, blank


def load():
    """The saved record. A missing file is a new, empty record only if no dated copy exists either;
    otherwise the file was lost and that's an error, never a fresh start."""
    copies = backups()
    if not os.path.exists(PATH):
        if copies:
            raise TrackRecordDamaged(f"{PATH} is missing but dated copies exist (newest {copies[-1]})")
        return pd.DataFrame(columns=COLUMNS)
    d = _read(PATH)
    if copies:
        try:
            last = set(_read(copies[-1])["game_id"])
        except TrackRecordDamaged:
            last = set()   # a bad copy doesn't make the live file bad; the live file passed its checks
        lost = last - set(d["game_id"])
        if lost:
            raise TrackRecordDamaged(f"{PATH} has lost {len(lost)} games that {copies[-1]} has, e.g. {sorted(lost)[:3]}")
    return d


def _fsync_dir(folder):
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def save(d, now=None):
    """Write the record safely: never drop a saved game, write a temp file, check it, keep a dated
    copy of the old file, then swap the new one in whole."""
    folder = os.path.dirname(PATH) or "."
    os.makedirs(folder, exist_ok=True)
    before = load()                                   # raises if the current file is damaged
    dropped = set(before["game_id"]) - set(d["game_id"])
    if dropped:
        raise TrackRecordDamaged(f"refusing to save: the new record would drop {sorted(dropped)[:3]}")
    tmp = PATH + ".tmp"
    with open(tmp, "w", newline="") as f:
        d.reindex(columns=COLUMNS).sort_values(["kickoff_utc", "game_id"]).to_csv(f, index=False)
        f.flush()
        os.fsync(f.fileno())
    _read(tmp)                                        # the new file must pass the same checks
    if os.path.exists(PATH):
        os.makedirs(backup_dir(), exist_ok=True)
        stamp = (now or _now()).strftime("%Y%m%dT%H%M%SZ")
        copy = os.path.join(backup_dir(), f"track_record-{stamp}.csv")
        import shutil
        shutil.copy2(PATH, copy)
        _fsync_dir(backup_dir())
    os.replace(tmp, PATH)                             # never leave a half-written file behind
    _fsync_dir(folder)


def _pick(ours, line, sides):
    if pd.isna(ours) or pd.isna(line) or ours == line:
        return None
    return sides[0] if ours > line else sides[1]


def snapshot(now=None, pbp=None, games=None):
    """Save our numbers for every game that hasn't kicked off yet. Returns the game_ids saved."""
    now = now or _now()
    cutoff = now + CUTOFF
    ko = kickoffs()
    if pbp is None or games is None:
        pbp, games = lm._app_inputs()
    upcoming = games[games["result"].isna() & games["game_id"].map(lambda g: g in ko and ko[g] > cutoff)]
    if upcoming.empty:
        return []
    d = load()
    frozen = set(d.loc[pd.to_datetime(d["kickoff_utc"], utc=True) <= cutoff, "game_id"]) if len(d) else set()
    version, rows = model_version(), []
    # When the source last showed each line. An older time means the line was kept after the source blanked it.
    seen = games.set_index("game_id").reindex(columns=["spread_seen_utc", "total_seen_utc"])
    for (season, week), _ in upcoming.groupby(["season", "week"]):
        for p in lm.week_predictions(int(season), int(week), pbp, games):
            gid = p["game_id"]
            if gid not in set(upcoming["game_id"]) or gid in frozen:
                continue
            rows.append(dict(game_id=gid, season=int(season), week=int(week), kickoff_utc=_iso(ko[gid]),
                             saved_utc=_iso(now), model_version=version, home=p["home"], away=p["away"],
                             spread_line=p.get("spread_line"), total_line=p.get("total_line"),
                             spread_seen_utc=seen.at[gid, "spread_seen_utc"] if gid in seen.index else None,
                             total_seen_utc=seen.at[gid, "total_seen_utc"] if gid in seen.index else None,
                             our_margin=round(p["margin"], 2), our_total=round(p["total"], 2),
                             home_win_prob=round(p["home_win_prob"], 3),
                             blend_margin=round(p["blend_margin"], 2) if "blend_margin" in p else None,
                             blend_total=round(p["blend_total"], 2) if "blend_total" in p else None,
                             # picks use the saved (rounded) numbers, so a shown tie is never a pick
                             spread_pick=_pick(round(p["margin"], 2), p.get("spread_line"), ("home", "away")),
                             total_pick=_pick(round(p["total"], 2), p.get("total_line"), ("over", "under"))))
    if not rows:
        return []
    new = pd.DataFrame(rows)
    keep = d[~d["game_id"].isin(new["game_id"])] if len(d) else d
    save(pd.concat([keep, new], ignore_index=True).reindex(columns=COLUMNS), now=now)
    return list(new["game_id"])


def _grade(pick, actual, line, sides):
    if pd.isna(pick) or pd.isna(actual) or pd.isna(line):
        return None
    if actual == line:
        return "push"
    return "win" if (actual > line) == (pick == sides[0]) else "loss"


def grade(now=None, games=None):
    """Fill in final scores and win/loss/push for saved games that are now final. Returns game_ids graded."""
    now = now or _now()
    d = load()
    if d.empty:
        return []
    if games is None:
        games = lm._app_inputs()[1]
    finals = games.set_index("game_id")[["result", "total"]].dropna()
    todo = d["final_margin"].isna() & d["game_id"].isin(finals.index)
    for i in d.index[todo]:
        f = finals.loc[d.at[i, "game_id"]]
        d.at[i, "final_margin"], d.at[i, "final_total"] = float(f["result"]), float(f["total"])
        d.at[i, "spread_result"] = _grade(d.at[i, "spread_pick"], f["result"], d.at[i, "spread_line"], ("home", "away"))
        d.at[i, "total_result"] = _grade(d.at[i, "total_pick"], f["total"], d.at[i, "total_line"], ("over", "under"))
        d.at[i, "graded_utc"] = _iso(now)
    if todo.any():
        save(d, now=now)
    return list(d.loc[todo, "game_id"])


def stale_line(d, kind):
    """True where the saved line had last been seen more than STALE_LINE before we saved it.
    Rows without a seen time (saved before lines carried one) count as current."""
    seen = pd.to_datetime(d[f"{kind}_seen_utc"], utc=True, errors="coerce")
    saved = pd.to_datetime(d["saved_utc"], utc=True, errors="coerce")
    return (saved - seen > STALE_LINE).fillna(False).astype(bool)


def _tally(g, res, ours, line, final):
    r = g[res].value_counts() if len(g) else pd.Series(dtype=int)
    w, l, p = int(r.get("win", 0)), int(r.get("loss", 0)), int(r.get("push", 0))
    return dict(graded=len(g), wins=w, losses=l, pushes=p,
                win_pct=round(100 * w / (w + l), 1) if w + l else None,
                our_avg_miss=round(float((g[final] - g[ours]).abs().mean()), 2) if len(g) else None,
                line_avg_miss=round(float((g[final] - g[line]).abs().mean()), 2) if len(g) else None)


def summary(d=None):
    """Wins, losses and pushes so far, for spreads and totals, plus average miss vs the line's.

    Games saved on an old line (stale_line) are left out of the main record and shown, with their own
    wins and losses, under <kind>_on_old_lines, so a line the source had dropped is never passed off
    as current and nothing is hidden."""
    d = load() if d is None else d
    out = {}
    for kind, res, ours, line, final in (("spread", "spread_result", "our_margin", "spread_line", "final_margin"),
                                         ("total", "total_result", "our_total", "total_line", "final_total")):
        g = d[d[final].notna()] if len(d) else d
        old = stale_line(g, kind) if len(g) else pd.Series(dtype=bool)
        out[kind] = _tally(g[~old] if len(g) else g, res, ours, line, final)
        out[f"{kind}_on_old_lines"] = _tally(g[old] if len(g) else g, res, ours, line, final)
    return out


def _log_problem(msg):
    line = f"{_iso(_now())} {msg}"
    print(f"TRACK RECORD NOT UPDATED: {msg}", file=sys.stderr)
    try:
        os.makedirs(os.path.dirname(problems_log()) or ".", exist_ok=True)
        with open(problems_log(), "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.summary:
            print(summary())
            return 0
        if adopt_legacy_file():
            print(f"track record: copied {LEGACY_PATH} to {PATH}")
        print(f"track record file: {PATH}")
        with _lock():
            saved = snapshot()
            graded = grade()
    except TrackRecordBusy as e:
        # Give up rather than hang the daily refresh. Nothing was read or written by this run.
        _log_problem(f"{e}. This run gave up and wrote nothing; the next run will try again.")
        return 3
    except TrackRecordDamaged as e:
        # Stop: don't overwrite it and don't start an empty record. refresh.sh carries on regardless.
        _log_problem(f"{e}. Nothing was written. Restore from {backup_dir()} after checking.")
        return 2
    print(f"track record: saved {len(saved)} upcoming games, graded {len(graded)} finished games")
    return 0


# How long a run waits for another run to finish before giving up. A run normally takes under a
# minute, so waiting longer means the other run is stuck, and refresh.sh must not hang behind it.
LOCK_TIMEOUT = 10 * 60   # seconds
LOCK_POLL = 5            # seconds between tries


class TrackRecordBusy(Exception):
    """Another run held the lock for longer than LOCK_TIMEOUT."""


@contextlib.contextmanager
def _lock(timeout=None, poll=None):
    """One run at a time (the daily refresh and any extra scheduled run could overlap).

    Waits up to LOCK_TIMEOUT for another run, then raises TrackRecordBusy. The lock is held by the
    open file, so a run that crashes or is killed releases it straight away."""
    timeout = LOCK_TIMEOUT if timeout is None else timeout
    poll = LOCK_POLL if poll is None else poll
    os.makedirs(os.path.dirname(PATH) or ".", exist_ok=True)
    with open(PATH + ".lock", "w") as f:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TrackRecordBusy(f"another run has held {PATH}.lock for over {timeout:.0f} seconds")
                time.sleep(min(poll, max(0.0, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


if __name__ == "__main__":
    sys.exit(main())
