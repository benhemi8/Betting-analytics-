"""Checks for the live track record: save before kickoff only, never change after, grade correctly."""
import datetime
import os

import pandas as pd
import pytest

import track_record as tr

UTC = datetime.timezone.utc
KO = {"g1": datetime.datetime(2026, 12, 27, 18, 0, tzinfo=UTC),    # 1 PM Eastern
      "g2": datetime.datetime(2026, 12, 28, 1, 20, tzinfo=UTC)}    # 8:20 PM Eastern


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(tr, "PATH", str(tmp_path / "track_record.csv"))
    monkeypatch.setattr(tr, "LEGACY_PATH", str(tmp_path / "no-legacy" / "track_record.csv"))
    monkeypatch.setattr(tr, "kickoffs", lambda: KO)
    monkeypatch.setattr(tr, "model_version", lambda: "test")
    state = {"margin": {"g1": 5.0, "g2": -1.0}}

    def fake_week(season, week, pbp, games):
        return [dict(game_id=g, home="H" + g, away="A" + g, spread_line=3.0, total_line=44.0,
                     margin=state["margin"][g], total=44.0 if g == "g2" else 47.0, home_win_prob=0.6,
                     blend_margin=3.2, blend_total=44.5) for g in ("g1", "g2")]
    monkeypatch.setattr(tr.lm, "week_predictions", fake_week)
    return state


def games(results=None):
    results = results or {}
    return pd.DataFrame([dict(game_id=g, season=2026, week=16, result=results.get(g, (None, None))[0],
                              total=results.get(g, (None, None))[1]) for g in ("g1", "g2")])


def at(h, m=0):
    return datetime.datetime(2026, 12, 27, h, m, tzinfo=UTC)


def test_saves_only_games_that_have_not_started(env):
    assert sorted(tr.snapshot(now=at(19), pbp=pd.DataFrame(), games=games())) == ["g2"]   # g1 already started
    d = tr.load()
    assert list(d.game_id) == ["g2"] and d.loc[0, "spread_pick"] == "away" and d.loc[0, "saved_utc"] == "2026-12-27T19:00:00Z"


def test_rows_refresh_until_kickoff_then_freeze(env):
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    env["margin"]["g1"] = 1.0                       # model changes its mind before kickoff: row updates
    tr.snapshot(now=at(12), pbp=pd.DataFrame(), games=games())
    d = tr.load().set_index("game_id")
    assert d.loc["g1", "our_margin"] == 1.0 and d.loc["g1", "saved_utc"] == "2026-12-27T12:00:00Z"
    env["margin"]["g1"] = 9.0                       # after kickoff: row must not change
    tr.snapshot(now=at(18, 30), pbp=pd.DataFrame(), games=games())
    d = tr.load().set_index("game_id")
    assert d.loc["g1", "our_margin"] == 1.0 and d.loc["g1", "saved_utc"] == "2026-12-27T12:00:00Z"


def test_grading(env):
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())   # g1: home -3 pick home, over; g2: no total pick
    graded = tr.grade(now=at(23), games=games({"g1": (7.0, 44.0), "g2": (3.0, 50.0)}))
    d = tr.load().set_index("game_id")
    assert sorted(graded) == ["g1", "g2"]
    assert d.loc["g1", "spread_result"] == "win"        # home by 7 covers 3
    assert d.loc["g1", "total_result"] == "push"         # 44 on a 44 line
    assert d.loc["g2", "spread_result"] == "push"        # 3 on a 3 line
    assert pd.isna(d.loc["g2", "total_pick"]) and pd.isna(d.loc["g2", "total_result"])  # ours == line: no pick
    s = tr.summary()
    assert s["spread"]["wins"] == 1 and s["spread"]["pushes"] == 1 and s["total"]["pushes"] == 1
    # grading again changes nothing
    before = tr.load()
    assert tr.grade(now=at(23, 30), games=games({"g1": (7.0, 44.0), "g2": (3.0, 50.0)})) == []
    pd.testing.assert_frame_equal(before, tr.load())


def test_loss(env):
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    tr.grade(now=at(23), games=games({"g1": (-3.0, 30.0)}))
    d = tr.load().set_index("game_id")
    assert d.loc["g1", "spread_result"] == "loss" and d.loc["g1", "total_result"] == "loss"
    assert pd.isna(d.loc["g2", "final_margin"])


def test_file_lives_in_state_folder_outside_the_app(tmp_path, monkeypatch):
    import os
    monkeypatch.delenv("TRACK_RECORD_PATH", raising=False)
    monkeypatch.delenv("NFL_APP_STATE", raising=False)
    app_dir = os.path.dirname(os.path.abspath(tr.__file__))
    assert tr._resolve_path() == os.path.join(os.path.dirname(app_dir), "nfl-app-state", "track_record.csv")
    monkeypatch.setenv("NFL_APP_STATE", str(tmp_path / "state"))
    assert tr._resolve_path() == str(tmp_path / "state" / "track_record.csv")
    monkeypatch.setenv("TRACK_RECORD_PATH", str(tmp_path / "x.csv"))
    assert tr._resolve_path() == str(tmp_path / "x.csv")  # explicit file wins


def test_old_data_file_is_copied_once_never_overwritten(tmp_path, monkeypatch):
    old, new = tmp_path / "old.csv", tmp_path / "state" / "track_record.csv"
    new.parent.mkdir()
    old.write_text("game_id\nold\n")
    monkeypatch.setattr(tr, "LEGACY_PATH", str(old))
    monkeypatch.setattr(tr, "PATH", str(new))
    assert tr.adopt_legacy_file() and new.read_text() == "game_id\nold\n"
    new.write_text("game_id\nnewer\n")
    assert not tr.adopt_legacy_file() and new.read_text() == "game_id\nnewer\n"


def test_saved_file_survives_a_swap_of_the_app_and_data_folder(tmp_path, monkeypatch):
    """Releases move ~/nfl-app (data/ included) aside and put another copy in; rollbacks do the same."""
    import shutil
    home = tmp_path / "home"
    app = home / "nfl-app"
    (app / "data").mkdir(parents=True)
    (home / "nfl-app-state").mkdir()
    monkeypatch.delenv("TRACK_RECORD_PATH", raising=False)
    monkeypatch.setenv("NFL_APP_STATE", str(home / "nfl-app-state"))
    monkeypatch.setattr(tr, "LEGACY_PATH", str(app / "data" / "track_record.csv"))
    monkeypatch.setattr(tr, "PATH", tr._resolve_path())
    monkeypatch.setattr(tr, "kickoffs", lambda: KO)
    monkeypatch.setattr(tr, "model_version", lambda: "test")
    monkeypatch.setattr(tr.lm, "week_predictions", lambda *a: [dict(
        game_id="g2", home="H", away="A", spread_line=3.0, total_line=44.0, margin=5.0, total=47.0,
        home_win_prob=0.6, blend_margin=3.2, blend_total=44.5)])
    old_copy = home / "nfl-app-backups" / "before-release"
    shutil.copytree(app, old_copy)                      # backup taken before any rows exist
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    saved = (home / "nfl-app-state" / "track_record.csv").read_text()
    assert "g2" in saved and not (app / "data" / "track_record.csv").exists()
    shutil.rmtree(app)                                  # rollback: the old app folder comes back
    shutil.move(str(old_copy), str(app))
    assert (home / "nfl-app-state" / "track_record.csv").read_text() == saved
    assert list(tr.load().game_id) == ["g2"]


def test_rounded_tie_is_no_pick(env):
    env["margin"]["g1"] = 3.001                          # shows as 3.0 on a 3.0 line
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    assert pd.isna(tr.load().set_index("game_id").loc["g1", "spread_pick"])


def test_stops_saving_ten_minutes_before_kickoff(env):
    tr.snapshot(now=at(17, 49), pbp=pd.DataFrame(), games=games())   # 11 minutes before g1
    env["margin"]["g1"] = 9.0
    tr.snapshot(now=at(17, 51), pbp=pd.DataFrame(), games=games())   # 9 minutes before: frozen
    assert tr.load().set_index("game_id").loc["g1", "our_margin"] == 5.0


def test_line_seen_time_is_saved_and_old_lines_are_kept_out_of_the_record(env):
    g = games()
    g["spread_seen_utc"] = ["2026-12-27T09:55:00Z", "2026-12-25T10:00:00Z"]   # g2's spread is 2 days old
    g["total_seen_utc"] = ["2026-12-27T09:55:00Z", "2026-12-27T09:55:00Z"]
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=g)
    d = tr.load().set_index("game_id")
    assert d.loc["g2", "spread_seen_utc"] == "2026-12-25T10:00:00Z"
    tr.grade(now=at(23), games=games({"g1": (7.0, 50.0), "g2": (-7.0, 50.0)}))
    s = tr.summary()
    assert s["spread"]["graded"] == 1                                       # g2 graded, but not in the main record
    assert s["spread_on_old_lines"]["graded"] == 1 and s["spread_on_old_lines"]["wins"] == 1   # shown apart
    assert s["total"]["graded"] == 2 and s["total_on_old_lines"]["graded"] == 0
    assert tr.load().set_index("game_id").loc["g2", "spread_result"] == "win"  # still graded, never hidden


def test_works_without_seen_times_and_with_old_files(env, tmp_path):
    # lines without seen columns (before the line-keeping change) and a file saved before the columns existed
    pd.DataFrame([dict(game_id="g1", season=2026, week=16, kickoff_utc="2026-12-27T18:00:00Z",
                       saved_utc="2026-12-27T09:00:00Z", spread_line=3.0, total_line=44.0, our_margin=5.0,
                       our_total=47.0, spread_pick="home")]
                 ).to_csv(tr.PATH, index=False)
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    d = tr.load()
    assert list(d.columns) == tr.COLUMNS and d["spread_seen_utc"].isna().all()
    tr.grade(now=at(23), games=games({"g1": (7.0, 50.0)}))
    assert tr.summary()["spread"]["wins"] == 1


# ---------- safe saving ----------

@pytest.fixture
def live(env, monkeypatch):
    """env plus main() wired to fake inputs at 10:00 UTC."""
    monkeypatch.setattr(tr, "_now", lambda: at(10))
    monkeypatch.setattr(tr.lm, "_app_inputs", lambda: (pd.DataFrame(), games()))
    return env


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


def test_save_keeps_a_dated_copy_and_leaves_no_temp_file(live):
    assert tr.main([]) == 0
    first = _bytes(tr.PATH)
    assert tr.backups() == []                         # nothing to copy on the very first save
    live["margin"]["g1"] = 1.0
    tr.snapshot(now=at(11), pbp=pd.DataFrame(), games=games())
    copies = tr.backups()
    assert len(copies) == 1 and copies[0].endswith("track_record-20261227T110000Z.csv")
    assert _bytes(copies[0]) == first                 # the copy is the file as it was before this save
    assert not os.path.exists(tr.PATH + ".tmp")


@pytest.mark.parametrize("content", [b"", b"\x00\x01garbage\xff", b"game_id,kickoff_utc\ng1,notatime\n",
                                     b"just,some,words\n1,2,3\n"])
def test_damaged_file_stops_the_run_and_is_left_untouched(live, content):
    with open(tr.PATH, "wb") as f:
        f.write(content)
    assert tr.main([]) == 2                           # stops, doesn't raise
    assert _bytes(tr.PATH) == content                 # not overwritten, not replaced by an empty record
    assert tr.backups() == []
    with open(tr.problems_log()) as f:
        assert "Nothing was written" in f.read()


def test_missing_file_with_dated_copies_is_not_restarted_empty(live):
    tr.main([])
    tr.snapshot(now=at(11), pbp=pd.DataFrame(), games=games())   # makes a dated copy
    os.remove(tr.PATH)
    assert tr.main([]) == 2
    assert not os.path.exists(tr.PATH)                # no fresh empty record


def test_file_that_lost_games_its_copy_has_is_damaged(live):
    tr.main([])
    tr.snapshot(now=at(11), pbp=pd.DataFrame(), games=games())
    d = tr.load()
    d[d.game_id != "g2"].to_csv(tr.PATH, index=False)          # someone/something dropped g2
    damaged = _bytes(tr.PATH)
    assert tr.main([]) == 2 and _bytes(tr.PATH) == damaged


def test_save_never_drops_a_saved_game(live):
    tr.main([])
    with pytest.raises(tr.TrackRecordDamaged):
        tr.save(tr.load().iloc[:1])
    assert set(tr.load().game_id) == {"g1", "g2"}


def test_failed_write_leaves_the_old_file(live, monkeypatch):
    tr.main([])
    before = _bytes(tr.PATH)

    def boom(self, *a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(pd.DataFrame, "to_csv", boom)
    with pytest.raises(OSError):
        tr.snapshot(now=at(11), pbp=pd.DataFrame(), games=games())
    assert _bytes(tr.PATH) == before


def test_daily_refresh_carries_on_when_the_track_record_stops():
    with open(os.path.join(os.path.dirname(os.path.abspath(tr.__file__)), "refresh.sh")) as f:
        lines = [l for l in f if "track_record.py" in l and not l.lstrip().startswith("#")]
    assert lines and all("||" in l for l in lines)    # a non-zero exit never ends refresh.sh


def test_old_data_file_is_not_used_to_paper_over_a_lost_file(live, tmp_path, monkeypatch):
    tr.main([])
    tr.snapshot(now=at(11), pbp=pd.DataFrame(), games=games())   # dated copy exists now
    legacy = tmp_path / "legacy.csv"
    legacy.write_text(open(tr.PATH).read())
    monkeypatch.setattr(tr, "LEGACY_PATH", str(legacy))
    os.remove(tr.PATH)
    assert tr.main([]) == 2 and not os.path.exists(tr.PATH)


def test_blank_kickoff_is_readable_but_a_garbled_one_is_damage(live):
    tr.main([])
    d = tr.load()
    d.loc[d.game_id == "g1", "kickoff_utc"] = None
    d.to_csv(tr.PATH, index=False)
    assert len(tr.load()) == 2                         # blank kickoff: still a valid file
    d.loc[d.game_id == "g1", "kickoff_utc"] = "next sunday"
    d.to_csv(tr.PATH, index=False)
    with pytest.raises(tr.TrackRecordDamaged):
        tr.load()


def test_blank_kickoff_row_is_not_overwritten_after_the_game_starts(live):
    tr.snapshot(now=at(10), pbp=pd.DataFrame(), games=games())
    d = tr.load()
    d.loc[d.game_id == "g1", "kickoff_utc"] = None
    d.to_csv(tr.PATH, index=False)
    live["margin"]["g1"] = 9.0
    tr.snapshot(now=at(18, 30), pbp=pd.DataFrame(), games=games())   # schedule says g1 started at 18:00
    assert tr.load().set_index("game_id").loc["g1", "our_margin"] == 5.0


# ---------- lock time limit ----------

def _hold_lock_in_another_process(path, seconds):
    """Hold the lock from a separate process, the way a stuck run would."""
    import subprocess
    import sys
    import time
    code = ("import fcntl,sys,time; f=open(sys.argv[1],'w'); fcntl.flock(f, fcntl.LOCK_EX); "
            "print('locked', flush=True); time.sleep(float(sys.argv[2]))")
    p = subprocess.Popen([sys.executable, "-c", code, path + ".lock", str(seconds)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "locked"
    return p


def test_lock_gives_up_after_the_time_limit(live, monkeypatch):
    import time
    monkeypatch.setattr(tr, "LOCK_TIMEOUT", 0.6)
    monkeypatch.setattr(tr, "LOCK_POLL", 0.1)
    holder = _hold_lock_in_another_process(tr.PATH, 30)
    try:
        start = time.monotonic()
        assert tr.main([]) == 3                       # gave up, didn't hang
        assert 0.5 <= time.monotonic() - start < 5
        assert not os.path.exists(tr.PATH)            # wrote nothing
        with open(tr.problems_log()) as f:
            assert "gave up and wrote nothing" in f.read()
    finally:
        holder.kill()
        holder.wait()


def test_lock_waits_for_a_run_that_finishes_in_time(live, monkeypatch):
    monkeypatch.setattr(tr, "LOCK_TIMEOUT", 10)
    monkeypatch.setattr(tr, "LOCK_POLL", 0.1)
    holder = _hold_lock_in_another_process(tr.PATH, 0.5)
    try:
        assert tr.main([]) == 0 and set(tr.load().game_id) == {"g1", "g2"}
    finally:
        holder.wait()


def test_lock_from_a_killed_run_is_released(live):
    holder = _hold_lock_in_another_process(tr.PATH, 30)
    holder.kill()
    holder.wait()
    with tr._lock(timeout=1, poll=0.1):               # a dead run never blocks the next one
        pass


def test_default_lock_limit_is_ten_minutes():
    assert tr.LOCK_TIMEOUT == 600
