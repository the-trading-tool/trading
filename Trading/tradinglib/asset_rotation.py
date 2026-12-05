"""Rotation / Spur eines einzelnen Assets — Rechenkern ohne Streamlit.

Zwei Darstellungen, beide als Spur (Weg der letzten N Balken) statt Zeitreihe:

* **RRG gegen einen Vergleichswert** (Index, Sektor-ETF, Markt-ETF):
  JdK RS-Ratio / RS-Momentum mit denselben Formeln wie
  :meth:`tradinglib.sector_rotation.SectorRotation.calc_rrg_coordinates`
  (Woche: EMA 10/40, Tag: EMA 5/20, Momentum jeweils gegen EMA 5).
* **Momentum-Volumen-Spur**: x = Kursaenderung ueber ``roc`` Balken in %,
  y = Volumen gegen den Durchschnitt der ``vol_window`` Balken davor, beide
  leicht geglaettet.

Alles kausal: EWM mit ``adjust=False`` und rollende Fenster sehen nur
Vergangenes; Wochenbalken sind Freitags-Schluesse, eine laufende Woche ist
der letzte Balken (Stand heute). Kurse werden nur lesend aus den lokalen
``yf_<TICKER>.db`` geholt, fehlt eine Reihe, ohne Speichern von Yahoo.

Einordnung, kein Signal: die Spur ist nicht gemessen und nicht Teil der
Buy/Sell-Formeln.
"""
from __future__ import annotations

import logging
import os
import sqlite3

import numpy as np
import pandas as pd

from tradinglib import trend_data as td

logger = logging.getLogger(__name__)

# Parameter je Takt. rrg_* = sector_rotation (Woche) bzw. calc_rrg_coordinates_daily.
FREQ = {
    "W": {"rrg_short": 10, "rrg_long": 40, "rrg_mom": 5, "min_bars": 52,
          "roc": 4, "vol_window": 20, "smooth": 3},
    "D": {"rrg_short": 5, "rrg_long": 20, "rrg_mom": 5, "min_bars": 60,
          "roc": 10, "vol_window": 50, "smooth": 5},
}

QUADRANTS_RRG = ("leading", "weakening", "lagging", "improving")
QUADRANTS_MV = ("up_vol", "up_quiet", "down_quiet", "down_vol")

# Markt-ETF je Handelswaehrung (wie sector_rotation: DEFAULT_BENCHMARK / EU_BENCHMARK)
MARKET_ETF = {"USD": "SPY", "EUR": "EXSA.DE"}

# Vergleiche fuer Indizes. Ein Markt-ETF waere hier sinnlos (SPY gegen ^SPX zeigt nur
# Dividenden und Tracking-Abweichung). Stattdessen: Leitindex der Region, MSCI World,
# dann die uebrigen Indizes. Alle lokal vorhanden; jeder in seiner eigenen Waehrung.
INDEX_NAMES = {
    "^SPX": "S&P 500", "^NDX": "Nasdaq 100", "^DJI": "Dow Jones", "^RUT": "Russell 2000",
    "^GDAXI": "DAX", "^MDAXI": "MDAX", "^SDAXI": "SDAX", "^TECDAX": "TecDAX",
    "^STOXX50E": "Euro Stoxx 50", "^FTSE": "FTSE 100", "^FCHI": "CAC 40", "^IBEX": "IBEX 35",
    "^SSMI": "SMI", "^N225": "Nikkei 225", "^HSI": "Hang Seng", "^KS200": "KOSPI 200",
    "^BVSP": "Bovespa",
}
INDEX_HOME = {
    "^NDX": "^SPX", "^DJI": "^SPX", "^RUT": "^SPX",
    "^MDAXI": "^GDAXI", "^SDAXI": "^GDAXI", "^TECDAX": "^GDAXI",
    "^GDAXI": "^STOXX50E", "^FTSE": "^STOXX50E", "^FCHI": "^STOXX50E",
    "^IBEX": "^STOXX50E", "^SSMI": "^STOXX50E",
}
WORLD_ETF = "EUNL.DE"          # iShares Core MSCI World (EUR), lokal ab 2021


def is_index(ticker: str) -> bool:
    return str(ticker).startswith("^")


def index_label(ticker: str) -> str:
    name = INDEX_NAMES.get(ticker)
    return f"{name} ({ticker})" if name else ticker


# Yahoo-Sektor -> STOXX-600-Sektor-ETF. Nur eindeutige Zuordnungen; "Consumer
# Cyclical" (Autos ist nur ein Teil) und "Real Estate" bleiben bewusst leer.
EU_SECTOR_BY_YAHOO = {
    "Technology": "EXHF.DE",
    "Healthcare": "EXH8.DE",
    "Industrials": "EXH9.DE",
    "Energy": "EXHC.DE",
    "Consumer Defensive": "EXH7.DE",
    "Financial Services": "EXH6.DE",
    "Basic Materials": "EXH3.DE",
    "Utilities": "EXHI.DE",
    "Communication Services": "EXHG.DE",
}


# ── Kurse ─────────────────────────────────────────────────────────────────────

def load_ohlcv(ticker: str) -> pd.DataFrame:
    """Tages-Close und -Volumen (lokal, read-only); sonst Close von Yahoo ohne Volumen."""
    path = os.path.join(td._db_dir(), f"yf_{ticker}.db")
    df = pd.DataFrame()
    if os.path.exists(path):
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            df = pd.read_sql_query(
                "SELECT Date, Close, Volume FROM day_data WHERE Close IS NOT NULL "
                "AND Date >= ? ORDER BY Date", con, params=(td.HISTORY_START,))
        except Exception:
            logger.debug("rotation: day_data %s nicht lesbar", ticker, exc_info=True)
            df = pd.DataFrame()
        finally:
            con.close()
    if not df.empty:
        idx = pd.DatetimeIndex(pd.to_datetime(df["Date"], errors="coerce")).normalize()
        out = pd.DataFrame({"Close": pd.to_numeric(df["Close"], errors="coerce").values,
                            "Volume": pd.to_numeric(df["Volume"], errors="coerce").values},
                           index=idx)
        return _clean(out)
    close = td._remote_close(ticker)
    if close.empty:
        return pd.DataFrame(columns=["Close", "Volume"])
    return pd.DataFrame({"Close": close, "Volume": np.nan})


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df[~df.index.isna()]
    df = df[df["Close"] > 0]
    return df[~df.index.duplicated(keep="last")].sort_index()


def resample(df: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Woche = Freitags-Schluss (Close last, Volumen Summe); Tag unveraendert."""
    if freq == "D" or df.empty:
        return df
    w = pd.DataFrame({"Close": df["Close"].resample("W-FRI").last(),
                      "Volume": df["Volume"].resample("W-FRI").sum(min_count=1)})
    return w.dropna(subset=["Close"])


# ── Vergleichswerte ───────────────────────────────────────────────────────────

def benchmark_candidates(ticker: str, index_name: str | None, sector: str | None,
                         currency: str | None) -> list[tuple[str, str]]:
    """[(Art, Ticker)] in Vorzugsreihenfolge; Art in index/sector/market/world.

    Fuer einen Index selbst: Leitindex der Region, MSCI World, uebrige Indizes —
    kein Sektor- und kein Markt-ETF.
    """
    if is_index(ticker):
        out = []
        if ticker in INDEX_HOME:
            out.append(("index", INDEX_HOME[ticker]))
        out.append(("world", WORLD_ETF))
        out += [("index", i) for i in INDEX_NAMES if i not in (ticker, INDEX_HOME.get(ticker))]
        return out
    cur = (currency or "").upper()
    out: list[tuple[str, str]] = []
    if index_name and is_index(index_name):
        out.append(("index", str(index_name)))
    sec = (sector or "").strip()
    if sec:
        if cur == "USD":
            from tradinglib.sector_stocks import SECTOR_ETF_MAP
            if sec in SECTOR_ETF_MAP:
                out.append(("sector", SECTOR_ETF_MAP[sec]))
        elif cur == "EUR" and sec in EU_SECTOR_BY_YAHOO:
            out.append(("sector", EU_SECTOR_BY_YAHOO[sec]))
    if cur in MARKET_ETF:
        out.append(("market", MARKET_ETF[cur]))
    seen, uniq = {ticker}, []
    for kind, tk in out:
        if tk not in seen:
            seen.add(tk)
            uniq.append((kind, tk))
    return uniq


# ── Rechnungen ────────────────────────────────────────────────────────────────

def rrg_frame(asset: pd.Series, bench: pd.Series, freq: str = "W") -> pd.DataFrame:
    """RS-Ratio / RS-Momentum je Balken (gemeinsame Daten von Asset und Vergleich)."""
    p = FREQ[freq]
    aligned = pd.concat([asset, bench], axis=1, join="inner").dropna()
    if len(aligned) < p["min_bars"]:
        return pd.DataFrame(columns=["x", "y"])
    aligned.columns = ["a", "b"]
    rs = aligned["a"] / aligned["b"]
    ema_s = rs.ewm(span=p["rrg_short"], adjust=False).mean()
    ema_l = rs.ewm(span=p["rrg_long"], adjust=False).mean()
    ratio = 100 + (ema_s / ema_l - 1) * 100
    mom = 100 + (ratio / ratio.ewm(span=p["rrg_mom"], adjust=False).mean() - 1) * 100
    # Einlaufphase der langen EMA abschneiden: davor ist der Wert ein Artefakt des Starts
    out = pd.DataFrame({"x": ratio, "y": mom}).iloc[p["rrg_long"]:]
    return out.dropna()


def mv_frame(df: pd.DataFrame, freq: str = "W") -> pd.DataFrame:
    """x = Kursaenderung ueber ``roc`` Balken (%), y = Volumen / Ø der Balken davor."""
    p = FREQ[freq]
    if df.empty or df["Volume"].fillna(0).le(0).mean() > 0.2:
        return pd.DataFrame(columns=["x", "y"])          # Index/FX ohne Volumen
    close, vol = df["Close"], df["Volume"].where(df["Volume"] > 0)
    roc = close.pct_change(p["roc"]) * 100
    base = vol.rolling(p["vol_window"], min_periods=p["vol_window"] // 2).mean().shift(1)
    ratio = vol / base
    out = pd.DataFrame({"x": roc.ewm(span=p["smooth"], adjust=False).mean(),
                        "y": ratio.ewm(span=p["smooth"], adjust=False).mean()})
    return out.dropna()


def quadrant_rrg(x: float, y: float) -> str:
    if x >= 100:
        return "leading" if y >= 100 else "weakening"
    return "improving" if y >= 100 else "lagging"


def quadrant_mv(x: float, y: float) -> str:
    if x >= 0:
        return "up_vol" if y >= 1 else "up_quiet"
    return "down_vol" if y >= 1 else "down_quiet"


def summarize(frame: pd.DataFrame, kind: str, tail: int) -> dict:
    """Spur (letzte ``tail`` Punkte), aktueller Quadrant, Verweildauer, Richtung."""
    if frame.empty:
        return {"ok": False}
    q = quadrant_rrg if kind == "rrg" else quadrant_mv
    quads = [q(x, y) for x, y in zip(frame["x"], frame["y"])]
    cur = quads[-1]
    stay = 0
    for qq in reversed(quads):
        if qq != cur:
            break
        stay += 1
    tr = frame.iloc[-tail:]
    # Richtung = Mittel der letzten drei Schritte (ein einzelner Schritt rauscht)
    steps = frame[["x", "y"]].diff().iloc[-3:]
    dx, dy = float(steps["x"].mean()), float(steps["y"].mean())
    return {
        "ok": True, "kind": kind, "quadrant": cur, "stay": stay,
        "x": float(frame["x"].iloc[-1]), "y": float(frame["y"].iloc[-1]),
        "dx": dx, "dy": dy, "heading": heading(kind, dx, dy),
        "trail_x": tr["x"].tolist(), "trail_y": tr["y"].tolist(),
        "trail_dates": [d.strftime("%Y-%m-%d") for d in tr.index],
        "trail_quadrants": quads[-len(tr):],
    }


def heading(kind: str, dx: float, dy: float) -> str | None:
    """Quadrant, auf den die Spur zulaeuft (Richtung der letzten Schritte)."""
    if np.isnan(dx) or np.isnan(dy) or (dx == 0 and dy == 0):
        return None
    if kind == "rrg":
        return quadrant_rrg(100 + dx, 100 + dy)
    return quadrant_mv(dx, 1 + dy)


def compute(ticker: str, benchmark: str | None, freq: str = "W", tail: int = 12) -> dict:
    """Beide Spuren fuer ``ticker``; ``benchmark`` None -> nur Momentum-Volumen."""
    a = resample(load_ohlcv(ticker), freq)
    res = {"ticker": ticker, "benchmark": benchmark, "freq": freq,
           "last_date": a.index[-1].strftime("%Y-%m-%d") if not a.empty else None}
    if benchmark:
        b = resample(load_ohlcv(benchmark), freq)
        res["rrg"] = summarize(rrg_frame(a["Close"] if not a.empty else pd.Series(dtype=float),
                                         b["Close"] if not b.empty else pd.Series(dtype=float),
                                         freq), "rrg", tail)
        res["bench_last_date"] = b.index[-1].strftime("%Y-%m-%d") if not b.empty else None
    else:
        res["rrg"] = {"ok": False}
    res["mv"] = summarize(mv_frame(a, freq), "mv", tail)
    return res
