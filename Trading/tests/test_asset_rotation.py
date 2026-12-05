"""Tests fuer tradinglib.asset_rotation (+ Tab-Seite): Formeln, Kausalitaet, Quadranten,
Vergleichsauswahl, Locale-Vollstaendigkeit, Chart-Aufbau."""
import json
import os

import numpy as np
import pandas as pd
import pytest

from tradinglib import asset_rotation as ar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _weekly(n=150, start="2022-01-07"):
    return pd.date_range(start, periods=n, freq="W-FRI")


def test_rrg_matches_sector_rotation_formula():
    idx = _weekly()
    rng = np.random.default_rng(1)
    a = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.002, 0.03, len(idx)))), idx)
    b = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, len(idx)))), idx)
    got = ar.rrg_frame(a, b, "W")
    rs = a / b
    ratio = 100 + (rs.ewm(span=10, adjust=False).mean() / rs.ewm(span=40, adjust=False).mean() - 1) * 100
    mom = 100 + (ratio / ratio.ewm(span=5, adjust=False).mean() - 1) * 100
    pd.testing.assert_series_equal(got["x"], ratio.iloc[40:], check_names=False)
    pd.testing.assert_series_equal(got["y"], mom.iloc[40:], check_names=False)


def test_rrg_is_causal():
    idx = _weekly(160)
    rng = np.random.default_rng(2)
    a = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.03, len(idx)))), idx)
    b = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, len(idx)))), idx)
    full = ar.rrg_frame(a, b, "W")
    cut = ar.rrg_frame(a.iloc[:120], b.iloc[:120], "W")
    pd.testing.assert_frame_equal(full.loc[cut.index], cut)


def test_outperformer_ends_leading_and_underperformer_lagging():
    idx = _weekly()
    b = pd.Series(100.0, idx)
    up = pd.Series(100 * 1.01 ** np.arange(len(idx)) * (1 + 0.02 * np.arange(len(idx)) / len(idx)), idx)
    s = ar.summarize(ar.rrg_frame(up, b, "W"), "rrg", 12)
    assert s["ok"] and s["x"] > 100
    down = pd.Series(100 * 0.99 ** np.arange(len(idx)) * (1 - 0.02 * np.arange(len(idx)) / len(idx)), idx)
    s = ar.summarize(ar.rrg_frame(down, b, "W"), "rrg", 12)
    assert s["quadrant"] == "lagging"


def test_rrg_too_short_is_empty():
    idx = _weekly(40)
    s = pd.Series(np.linspace(1, 2, 40), idx)
    assert ar.rrg_frame(s, s, "W").empty
    assert ar.summarize(ar.rrg_frame(s, s, "W"), "rrg", 12) == {"ok": False}


def test_quadrants():
    assert ar.quadrant_rrg(101, 101) == "leading"
    assert ar.quadrant_rrg(101, 99) == "weakening"
    assert ar.quadrant_rrg(99, 99) == "lagging"
    assert ar.quadrant_rrg(99, 101) == "improving"
    assert ar.quadrant_mv(2, 1.3) == "up_vol"
    assert ar.quadrant_mv(2, 0.7) == "up_quiet"
    assert ar.quadrant_mv(-2, 0.7) == "down_quiet"
    assert ar.quadrant_mv(-2, 1.3) == "down_vol"
    assert ar.heading("rrg", 0.5, -0.5) == "weakening"
    assert ar.heading("mv", -1.0, 0.1) == "down_vol"
    assert ar.heading("rrg", float("nan"), 1.0) is None


def test_mv_rising_on_volume_and_no_volume():
    idx = _weekly(80)
    close = pd.Series(100 * 1.01 ** np.arange(80), idx)
    vol = pd.Series(np.r_[np.full(60, 1000.0), np.full(20, 3000.0)], idx)
    s = ar.summarize(ar.mv_frame(pd.DataFrame({"Close": close, "Volume": vol}), "W"), "mv", 12)
    assert s["quadrant"] == "up_vol"
    assert s["x"] == pytest.approx((1.01 ** 4 - 1) * 100, rel=1e-6)
    # Index/FX ohne Volumen -> keine Spur
    assert ar.mv_frame(pd.DataFrame({"Close": close, "Volume": 0.0}), "W").empty


def test_summarize_stay_counts_consecutive_bars():
    f = pd.DataFrame({"x": [99, 101, 99, 101, 102, 103], "y": [101] * 6},
                     index=_weekly(6))
    s = ar.summarize(f, "rrg", 4)
    assert s["quadrant"] == "leading" and s["stay"] == 3
    assert len(s["trail_x"]) == 4 and s["trail_dates"][-1] == f.index[-1].strftime("%Y-%m-%d")


def test_resample_weekly_uses_friday_close_and_volume_sum():
    idx = pd.bdate_range("2026-11-02", "2026-11-13")
    df = pd.DataFrame({"Close": np.arange(1.0, 11.0), "Volume": 1.0}, idx)
    w = ar.resample(df, "W")
    assert list(w["Close"]) == [5.0, 10.0] and list(w["Volume"]) == [5.0, 5.0]


def test_benchmark_candidates():
    assert ar.benchmark_candidates("AAPL", "^SPX", "Technology", "USD") == [
        ("index", "^SPX"), ("sector", "XLK"), ("market", "SPY")]
    assert ar.benchmark_candidates("SAP.DE", "^GDAXI", "Technology", "EUR") == [
        ("index", "^GDAXI"), ("sector", "EXHF.DE"), ("market", "EXSA.DE")]
    # kein Index, unbekannter Sektor, eigener Ticker faellt raus
    assert ar.benchmark_candidates("SPY", None, "0", "USD") == []
    assert ar.benchmark_candidates("X.DE", "INDEX", "Consumer Cyclical", "EUR") == [("market", "EXSA.DE")]


def test_index_benchmarks_are_other_indices_not_market_etf():
    spx = ar.benchmark_candidates("^SPX", "INDEX", None, "USD")
    assert spx[0] == ("world", ar.WORLD_ETF)              # kein Leitindex -> zuerst World
    assert ("market", "SPY") not in spx and all(tk != "^SPX" for _k, tk in spx)
    assert {k for k, _ in spx} == {"world", "index"}
    ndx = ar.benchmark_candidates("^NDX", "INDEX", None, "USD")
    assert ndx[:2] == [("index", "^SPX"), ("world", ar.WORLD_ETF)]
    assert [tk for _k, tk in ndx].count("^SPX") == 1      # Leitindex nicht doppelt
    assert ar.benchmark_candidates("^MDAXI", "INDEX", None, "EUR")[0] == ("index", "^GDAXI")
    assert ar.benchmark_candidates("^GDAXI", "INDEX", None, "EUR")[0] == ("index", "^STOXX50E")
    assert len(ndx) == len(ar.INDEX_NAMES)                # alle anderen + World
    assert ar.index_label("^GDAXI") == "DAX (^GDAXI)" and ar.index_label("^XYZ") == "^XYZ"


def _locale(lang):
    with open(os.path.join(ROOT, "locales", f"{lang}.json"), encoding="utf-8") as fh:
        return json.load(fh)


def test_locale_keys_exist_in_both_languages():
    de, en = _locale("de"), _locale("en")
    rot_de = {k for k in de if k.startswith("rot.")}
    assert rot_de == {k for k in en if k.startswith("rot.")}
    needed = {"main.tab_rotation"}
    needed |= {f"rot.q_{q}" for q in ar.QUADRANTS_MV}
    needed |= {f"gr.q_{q}" for q in ar.QUADRANTS_RRG}
    needed |= {f"rot.expl_{q}" for q in ar.QUADRANTS_RRG + ar.QUADRANTS_MV}
    needed |= {f"rot.{p}_{f}" for p in ("unit", "unit1", "freq") for f in ar.FREQ}
    needed |= {f"rot.view_{v}" for v in ("rrg", "mv")}
    needed |= {f"rot.bench_{k}" for k in ("index", "sector", "market", "world")}
    # wortwoertlich benutzte Keys aus der Seite
    import re
    src = open(os.path.join(ROOT, "tradinglib", "asset_rotation_page.py"), encoding="utf-8").read()
    needed |= set(re.findall(r't\("((?:rot|gr|main)\.[a-z0-9_]+)"', src))
    for lang, d in (("de", de), ("en", en)):
        missing = sorted(k for k in needed if k not in d)
        assert not missing, (lang, missing)


@pytest.mark.parametrize("kind", ["rrg", "mv"])
def test_figure_builds(kind):
    from tradinglib import asset_rotation_page as arp
    idx = _weekly(120)
    rng = np.random.default_rng(3)
    a = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.03, 120))), idx)
    if kind == "rrg":
        f = ar.rrg_frame(a, pd.Series(100.0, idx), "W")
    else:
        f = ar.mv_frame(pd.DataFrame({"Close": a, "Volume": rng.uniform(500, 1500, 120)}), "W")
    s = ar.summarize(f, kind, 12)
    fig = arp._figure(s, kind, "W")
    assert len(fig.data) == 3 and len(fig.data[1].x) == 11
    assert arp.arrow(1, 0) == "→" and arp.arrow(-1, -1) == "↙" and arp.arrow(0, 1) == "↑"
    # Hover-Text gerundet, auch beim aktuellen Punkt (Text-Trace)
    for tr in fig.data[1:]:
        for cd in tr.customdata:
            assert len(cd[2].split(".")[1].split()[0]) <= 2


def _render_tab(default_freq):
    """Rendert den Tab per AppTest; Ruckgabe = Wert des Takt-Radios."""
    import streamlit as st

    def app(default_freq):
        from tradinglib import asset_rotation_page as arp
        arp.render("^ROT_TEST", None, default_freq=default_freq)

    from streamlit.testing.v1 import AppTest
    at = AppTest.from_function(app, kwargs={"default_freq": default_freq}).run(timeout=30)
    assert not at.exception
    radios = [r for r in at.radio if r.key and r.key.startswith("_rot_freq")]
    assert len(radios) == 1
    st.cache_data.clear()
    return radios[0].value


@pytest.mark.parametrize("cfg,expected", [("W", "W"), ("D", "D"), (None, "D"), ("x", "D")])
def test_default_freq_from_config(monkeypatch, cfg, expected):
    # keine Kurse laden (weder lokal noch Yahoo)
    monkeypatch.setattr(ar, "load_ohlcv",
                        lambda tk: pd.DataFrame(columns=["Close", "Volume"], dtype=float))
    assert _render_tab(cfg) == expected


def test_hover_values_rounded():
    from tradinglib import asset_rotation_page as arp
    assert arp.hover_values("mv", -2.9324083046568497, 1.0123) == "-2.9 % / 1.01×"
    assert arp.hover_values("rrg", 104.27318, 99.6412) == "RS-Ratio 104.27 / RS-Momentum 99.64"
