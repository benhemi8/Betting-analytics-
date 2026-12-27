"""Checks for stats allowed by position and the roster download. Run: pytest"""

import pandas as pd
import pytest

import allowed_by_position as a
import update_data as u


def _play(defteam, game, kind, player, yards, complete=1, td=0, down=1, play_type=None, sack=0, scorer=None):
    rec = kind == "pass"
    scorer = scorer or (player if td else None)
    return dict(game_id=game, defteam=defteam, posteam="OPP", touchdown=int(bool(td)), td_team="OPP" if td else None, play_type=play_type or kind, down=down, sack=sack,
                pass_attempt=int(rec), complete_pass=complete if rec else 0, rush=int(not rec),
                receiver_player_id=player if rec else None, rusher_player_id=None if rec else player,
                receiving_yards=yards if rec and complete else None, rushing_yards=None if rec else yards,
                pass_touchdown=td if rec else 0, rush_touchdown=0 if rec else td, td_player_id=scorer)


@pytest.fixture
def data(monkeypatch):
    plays = pd.DataFrame([
        _play("KC", "g1", "pass", "te1", 20, td=1),
        _play("KC", "g1", "pass", "te1", 0, complete=0),
        _play("KC", "g1", "run", "rb1", 7),
        _play("KC", "g2", "run", "fb1", 3, td=1),                 # fullback counts as a running back
        _play("KC", "g2", "pass", "wr1", 15),
        _play("KC", "g2", "pass", "wr1", 40, play_type="no_play"),  # wiped out by a penalty
        _play("KC", "g2", "pass", "wr1", 2, down=None),            # two-point try
        _play("BUF", "g1", "pass", "wr1", 10),
    ])
    roster = pd.DataFrame(dict(season=2026, gsis_id=["te1", "rb1", "fb1", "wr1"], position=["TE", "RB", "FB", "WR"]))
    a.allowed.cache_clear()
    monkeypatch.setattr(a, "load_pbp", lambda season: plays)
    monkeypatch.setattr(a, "_rosters", lambda stamp: roster)
    yield
    a.allowed.cache_clear()


def test_per_game_totals_and_groups(data):
    kc = a.team_allowed(2026, "KC")
    assert kc["TE"]["games"] == 2
    assert kc["TE"]["targets_total"] == 2 and kc["TE"]["catches_total"] == 1
    assert kc["TE"]["rec_yards"] == 10 and kc["TE"]["tds_total"] == 1
    assert kc["RB"]["rush_yards_total"] == 10 and kc["RB"]["tds_total"] == 1 and kc["RB"]["rush_att"] == 1
    assert kc["WR"]["rec_yards_total"] == 15  # penalty play and two-point try left out


def test_every_defense_gets_every_group_and_ranks(data):
    t = a.allowed(2026)
    assert len(t) == 32 * 3
    wr = t[t["group"] == "WR"].set_index("team")
    assert wr.loc["BUF", "rec_yards"] == 10 and wr.loc["KC", "rec_yards"] == 7.5
    assert wr.loc["KC", "rec_yards_rank"] < wr.loc["BUF", "rec_yards_rank"]  # 1 = allows the least


class _Resp:
    def __init__(self, text, status=200):
        self.content, self.status_code = text.encode(), status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _roster_csv(season, n):
    return pd.DataFrame(dict(season=season, gsis_id=[f"p{i}" for i in range(n)], full_name="x", team="KC",
                             position="WR", depth_chart_position="WR")).to_csv(index=False)


@pytest.fixture
def rosters_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(u, "DATA_DIR", str(tmp_path))
    return tmp_path


def test_failed_roster_download_keeps_what_we_have(rosters_dir, monkeypatch):
    monkeypatch.setattr(u.requests, "get", lambda url, timeout: _Resp(_roster_csv(int(url[-8:-4]), 1500)))
    assert u.fetch_rosters([2025, 2026]) == {2025: "new", 2026: "new"}
    before = pd.read_csv(rosters_dir / "rosters.csv.gz")

    def flaky(url, timeout):
        if "2026" in url:
            return _Resp("", 500)               # server error
        return _Resp(_roster_csv(2025, 10))     # suspiciously short file
    monkeypatch.setattr(u.requests, "get", flaky)
    assert u.fetch_rosters([2025, 2026]) == {2025: "kept", 2026: "kept"}
    after = pd.read_csv(rosters_dir / "rosters.csv.gz")
    assert len(after) == len(before) == 3000


def test_roster_download_failing_with_nothing_saved_writes_nothing(rosters_dir, monkeypatch):
    def down(url, timeout):
        raise ConnectionError("offline")
    monkeypatch.setattr(u.requests, "get", down)
    assert u.fetch_rosters([2026]) == {2026: "missing"}
    assert not (rosters_dir / "rosters.csv.gz").exists()


def test_no_roster_means_no_numbers_not_zeros(data, monkeypatch):
    monkeypatch.setattr(a, "_rosters", lambda stamp: pd.DataFrame(columns=["season", "gsis_id", "position"]))
    assert a.allowed(2026).empty and a.team_allowed(2026, "KC") == {}


def test_touchdown_after_a_lateral_or_teammate_recovery_counts_for_the_scorer(data, monkeypatch):
    plays = pd.DataFrame([
        _play("ARI", "g9", "pass", "te1", 12, td=1, scorer="wr1"),  # TE catches, laterals to WR who scores
        _play("ARI", "g9", "run", "rb1", 3, td=1, scorer="te1"),    # RB fumbles, TE recovers in the end zone
        dict(_play("ARI", "g9", "pass", "wr1", 0, complete=0), touchdown=1, td_team="ARI", td_player_id="cb1"),
    ])  # last one: pick-six by the defense, not a touchdown allowed
    monkeypatch.setattr(a, "load_pbp", lambda season: plays)
    a.allowed.cache_clear()
    ari = a.team_allowed(2026, "ARI")
    assert ari["WR"]["tds_total"] == 1 and ari["TE"]["tds_total"] == 1 and ari["RB"]["tds_total"] == 0
    assert ari["TE"]["rec_yards_total"] == 12 and ari["WR"]["rec_yards_total"] == 0  # lateral yards not counted


def test_corrupt_saved_roster_file_does_not_stop_the_refresh(rosters_dir, monkeypatch):
    (rosters_dir / "rosters.csv.gz").write_bytes(b"not a gzip file")
    monkeypatch.setattr(u.requests, "get", lambda url, timeout: _Resp(_roster_csv(int(url[-8:-4]), 1500)))
    assert u.fetch_rosters([2025, 2026]) == {2025: "new", 2026: "new"}
    assert len(pd.read_csv(rosters_dir / "rosters.csv.gz")) == 3000


def test_corrupt_saved_roster_file_and_failed_download_leave_the_file_alone(rosters_dir, monkeypatch):
    (rosters_dir / "rosters.csv.gz").write_bytes(b"not a gzip file")
    def down(url, timeout):
        raise ConnectionError("offline")
    monkeypatch.setattr(u.requests, "get", down)
    assert u.fetch_rosters([2026]) == {2026: "missing"}
    assert (rosters_dir / "rosters.csv.gz").read_bytes() == b"not a gzip file"


def test_renamed_roster_positions_mean_not_available(monkeypatch):
    """If the roster's position names change (e.g. "WR" -> "Wide Receiver"), show nothing rather than zeros."""
    import pandas as pd
    import allowed_by_position as abp
    abp.allowed.cache_clear()
    real = abp._rosters

    def renamed(stamp):
        r = real(stamp).copy()
        r["position"] = r["position"].replace({"WR": "Wide Receiver", "TE": "Tight End", "RB": "Running Back"})
        return r
    monkeypatch.setattr(abp, "_rosters", renamed)
    try:
        assert abp.allowed(2026).empty
        assert abp.team_allowed(2026, "KC") == {}
    finally:
        abp.allowed.cache_clear()


def test_skill_share_is_high_on_real_data():
    import allowed_by_position as abp
    from nfl_stats import load_pbp
    share = abp.skill_share(abp.player_plays(load_pbp(2026), 2026))
    assert share > abp.MIN_SKILL_SHARE


def test_renaming_only_fullbacks_means_not_available(data, monkeypatch):
    """Fullbacks are too few for the share guard, so a rename of just "FB" must be caught on its own."""
    renamed = pd.DataFrame(dict(season=2026, gsis_id=["te1", "rb1", "fb1", "wr1"],
                                position=["TE", "RB", "Fullback", "WR"]))
    monkeypatch.setattr(a, "_rosters", lambda stamp: renamed)
    a.allowed.cache_clear()
    assert a.allowed(2026).empty and a.team_allowed(2026, "KC") == {}


def test_known_non_skill_positions_do_not_block(data, monkeypatch):
    roster = pd.DataFrame(dict(season=2026, gsis_id=["te1", "rb1", "fb1", "wr1", "qb1"],
                               position=["TE", "RB", "FB", "WR", "QB"]))
    plays = pd.concat([a.load_pbp(2026), pd.DataFrame([_play("KC", "g1", "run", "qb1", 5)])], ignore_index=True)
    monkeypatch.setattr(a, "_rosters", lambda stamp: roster)
    monkeypatch.setattr(a, "load_pbp", lambda season: plays)
    a.allowed.cache_clear()
    kc = a.team_allowed(2026, "KC")
    assert kc["RB"]["rush_yards_total"] == 10  # QB scramble ignored, fullback still counted
