"""recompute_sim_rows /stale: which simulation rows count as stale."""
import sqlite3

import recompute_sim_rows as rsr


def _setup(tmp_path):
    sim = tmp_path / "asset_simulation_.db"
    with sqlite3.connect(sim) as c:
        c.execute("CREATE TABLE asset_simulation (ticker TEXT, Date TEXT, close REAL)")
        c.executemany("INSERT INTO asset_simulation VALUES (?,?,?)", [
            ("AAPL", "2025-12-30 00:00:00", 90.0),   # before /since -> ignored
            ("AAPL", "2026-11-25 00:00:00", 100.0),  # matches
            ("AAPL", "2026-11-26 00:00:00", 101.0),  # intraday close -> stale
            ("AAPL", "2026-11-27 00:00:00", 102.0),  # no day_data row -> ignored
            ("NODATA", "2026-11-26 00:00:00", 5.0),  # no yf file -> ignored
        ])
    with sqlite3.connect(tmp_path / "yf_AAPL.db") as c:
        c.execute("CREATE TABLE day_data (Date TEXT, Close REAL)")
        c.executemany("INSERT INTO day_data VALUES (?,?)", [
            ("2025-12-30 00:00:00", 95.0),
            ("2026-11-25 00:00:00", 100.02),          # within tolerance
            ("2026-11-26 00:00:00", 102.5),
        ])
    return str(sim)


def test_stale_plan_finds_only_differing_days(tmp_path):
    sim = _setup(tmp_path)
    assert rsr.stale_plan(sim, str(tmp_path), "2026-01-01") == {"AAPL": {"2026-11-26"}}


def test_stale_plan_respects_ticker_filter(tmp_path):
    sim = _setup(tmp_path)
    assert rsr.stale_plan(sim, str(tmp_path), "2026-01-01", only={"MSFT"}) == {}
