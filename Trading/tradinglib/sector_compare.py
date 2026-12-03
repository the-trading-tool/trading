"""Sector comparison: performance of each stock against risk and valuation in its sector.

Describes where a stock stands among its peers; it is not a signal. Our own
measurement (sector leaders with a fixed holding period) found no edge.

How the figures are built:

* **Peer group** = stocks of the same sector (or industry) inside the chosen indices. Held
  positions outside those indices can be added (``extra``): they are shown and
  ranked, but do not move the medians.
* **Return** over 1/3/6/12 calendar months, minus the sector median. **Risk** =
  annualised volatility of the last 126 daily returns, plus the deepest drawdown of
  that window. Both in the system currency, otherwise a USD and an EUR stock would
  not be comparable.
* **Valuation** = mean percentile of forward P/E, EV/EBITDA and price/book inside the
  peer group (0 = cheap, 100 = expensive), from the weekly ``asset_info`` snapshot.
  At least two of the figures are required. EV/EBITDA is left out for financials. An
  expected loss ranks as most expensive. Price/book and EV/EBITDA are ignored when
  the stock trades in another currency than it reports in (Yahoo mixes the two: TSM
  shows a P/B of 68).
* **Trail** = return against the median of that time and volatility as of one and three
  months ago, from prices up to that day. The peer group is today's membership.
  There is no valuation trail: the stored figures start in 08/2026.
* Stocks with stale prices, a price break (split artefact) or too little history are
  left out and counted by reason instead of distorting the medians.

All database access is read-only. No Streamlit here.
"""
from __future__ import annotations

import logging
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

PERIODS = {'1m': 1, '3m': 3, '6m': 6, '12m': 12}
DEFAULT_INDICES = ('^GDAXI', '^MDAXI', '^SDAXI', '^SPX')
RISK_BARS = 126
MIN_BARS = 64               # fewer daily closes than this: no volatility, left out
STALE_DAYS = 7              # last close this far behind the newest one
MIN_PEERS = 5
NO_EBITDA = 1e6             # quality_scores marks 'debt without EBITDA' far above this
COARSE_PEERS = 10           # below this the percentiles are coarse
TRADING_DAYS = 252
TRAIL = (1, 3)              # months back for the trail
_ROWS = 345                 # daily bars: 12 months of return as of 3 months ago
FINANCIAL = 'Financial Services'
VALUATION = ('fwd_pe', 'ev_ebitda', 'pb')
ISSUES = ('no_prices', 'short', 'stale', 'gap')

_INFO = {'ticker': 'ticker', 'longName': 'name', 'sector': 'sector', 'industry': 'industry',
         'quoteType': 'quote_type', 'currency': 'currency', 'financialCurrency': 'report_ccy',
         'marketCap': 'market_cap', 'forwardPE': 'fwd_pe', 'enterpriseToEbitda': 'ev_ebitda',
         'priceToBook': 'pb', 'timestamp': 'info_date'}


def _path(name: str, db_path: str) -> str:
    if db_path and os.path.isabs(db_path):
        return os.path.join(db_path, name)
    from tradinglib.tools import Tools
    return Tools().get_path(path=db_path, file_name=name)


def _read(name: str, db_path: str, sql: str, params=()) -> pd.DataFrame:
    """Read-only query; an empty frame when the file or table is missing."""
    path = _path(name, db_path)
    if not os.path.exists(path):
        return pd.DataFrame()
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        return pd.read_sql_query(sql, con, params=params)
    except Exception:
        logger.debug('sector_compare: query on %s failed', name, exc_info=True)
        return pd.DataFrame()
    finally:
        con.close()


# ---------------------------------------------------------------------------
# universe and master data
# ---------------------------------------------------------------------------

def indices(db_path: str = 'database') -> list[str]:
    """Selectable stock indices (names starting with '^')."""
    df = _read('yf_tickers.db', db_path, 'SELECT DISTINCT name FROM indices')
    return sorted(n for n in df.get('name', []) if str(n).startswith('^'))


def members(names, db_path: str = 'database') -> list[str]:
    names = [n for n in names if n]
    if not names:
        return []
    df = _read('yf_tickers.db', db_path,
               'SELECT DISTINCT s.Ticker AS ticker FROM stocks s '
               'JOIN stock_indices si ON si.stock_id = s.id JOIN indices i ON i.id = si.index_id '
               f"WHERE i.name IN ({','.join('?' * len(names))})", tuple(names))
    return sorted(str(x) for x in df.get('ticker', []) if x)


def _chunked(name: str, db_path: str, sql: str, tickers: list[str]) -> pd.DataFrame:
    parts = []
    for i in range(0, len(tickers), 500):
        chunk = tickers[i:i + 500]
        parts.append(_read(name, db_path, sql.format(ph=','.join('?' * len(chunk))), tuple(chunk)))
    parts = [p for p in parts if not p.empty]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def sector_of(tickers, db_path: str = 'database') -> dict[str, str]:
    """{ticker: sector} for the tickers that have one."""
    df = _chunked('asset_info.db', db_path,
                  "SELECT ticker, sector FROM asset_info WHERE ticker IN ({ph}) AND sector <> ''",
                  sorted(set(tickers)))
    return dict(zip(df['ticker'], df['sector'])) if not df.empty else {}


def _info(tickers: list[str], db_path: str) -> pd.DataFrame:
    have = set(_read('asset_info.db', db_path, 'PRAGMA table_info(asset_info)').get('name', []))
    if 'ticker' not in have:
        return pd.DataFrame()
    sel = ', '.join(f'{c} AS {a}' if c in have else f'NULL AS {a}' for c, a in _INFO.items())
    df = _chunked('asset_info.db', db_path,
                  f'SELECT {sel} FROM asset_info WHERE ticker IN ({{ph}})', tickers)
    if df.empty:
        return df
    df = df.drop_duplicates('ticker').set_index('ticker')
    df = df[(df['quote_type'] == 'EQUITY') & df['sector'].fillna('').astype(str).ne('')].copy()
    for c in ('market_cap',) + VALUATION:
        # "Infinity" is a stored text value here
        df[c] = pd.to_numeric(df[c], errors='coerce').replace([np.inf, -np.inf], np.nan)
    q = _chunked('asset_info.db', db_path,
                 'SELECT ticker, quality_score, quality_flags, net_debt_ebitda FROM quality_scores WHERE ticker IN ({ph})',
                 list(df.index))
    if q.empty:
        return df.assign(quality=np.nan, flags='', debt=np.nan)
    q = q.drop_duplicates('ticker').set_index('ticker')
    df['quality'] = pd.to_numeric(q['quality_score'], errors='coerce').reindex(df.index)
    # 0 = net cash; debt without positive EBITDA is stored as a huge number: no ratio
    debt = pd.to_numeric(q['net_debt_ebitda'], errors='coerce')
    df['debt'] = debt.where(debt < NO_EBITDA).reindex(df.index)
    df['flags'] = q['quality_flags'].reindex(df.index).fillna('').astype(str)
    return df


# ---------------------------------------------------------------------------
# price figures
# ---------------------------------------------------------------------------

def _closes(ticker: str, db_path: str) -> tuple[pd.Series, pd.Series]:
    """(close, volume) of the last daily bars, aligned; empty series without data."""
    df = _read(f'yf_{ticker}.db', db_path,
               'SELECT substr(Date, 1, 10) AS d, Close, Volume FROM day_data WHERE Close IS NOT NULL '
               f'ORDER BY Date DESC LIMIT {_ROWS}')
    if df.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    f = pd.DataFrame({c: pd.to_numeric(df[c], errors='coerce').to_numpy(dtype=float) for c in ('Close', 'Volume')},
                     index=pd.to_datetime(df['d'], format='%Y-%m-%d', errors='coerce'))
    f = f[f.index.notna() & (f['Close'] > 0)]
    f = f[~f.index.duplicated()].sort_index()
    return f['Close'], f['Volume']


def _figures_at(idx, v, end: int, clean: int, suffix: str = '') -> dict:
    """Returns and volatility as of bar *end*; nothing reaches back before bar *clean*."""
    out = {}
    for p, months in PERIODS.items():
        k = idx.searchsorted(idx[end] - pd.DateOffset(months=months), 'right') - 1
        out[f'ret_{p}{suffix}'] = float(v[end] / v[k] - 1) * 100 if k >= clean else np.nan
    tail = v[max(clean, end - RISK_BARS):end + 1]
    ok = len(tail) >= MIN_BARS
    out[f'vol{suffix}'] = (float(np.std(tail[1:] / tail[:-1] - 1, ddof=1) * np.sqrt(TRADING_DAYS)) * 100
                           if ok else np.nan)
    if not suffix:
        out['dd'] = float((tail / np.maximum.accumulate(tail) - 1).min()) * 100 if ok else np.nan
    return out


def price_figures(close: pd.Series, fx: pd.Series | None = None,
                  volume: pd.Series | None = None) -> dict:
    """Returns, volatility and drawdown of one close series (*fx* = system ccy per unit).

    ``_b1``/``_b3`` hold the same figures as of one and three months ago, calculated
    from the prices up to that day only. With *volume* a jump that was really traded
    (``data_quality.is_real_move``) is no price break. numpy instead of pandas: this runs for every
    member of the chosen indices.
    """
    from tradinglib import data_quality as dq
    suffixes = [''] + [f'_b{m}' for m in TRAIL]
    out = {f'ret_{p}{x}': np.nan for p in PERIODS for x in suffixes}
    out.update({f'vol{x}': np.nan for x in suffixes})
    out.update(dd=np.nan, last=pd.NaT, issue='')
    if close.empty:
        return {**out, 'issue': 'no_prices'}
    idx, v = close.index, close.to_numpy(dtype=float)
    out['last'] = idx[-1]
    if len(v) < MIN_BARS:
        return {**out, 'issue': 'short'}
    # price breaks, judged on the listing currency: within the last year the stock is
    # left out, an older one only limits how far the trail may look back
    ratio = v[1:] / v[:-1]
    breaks = np.flatnonzero((ratio < dq._GAP_LO) | (ratio > dq._GAP_HI)) + 1
    if breaks.size and volume is not None:
        vol = volume.to_numpy(dtype=float)
        breaks = np.array([k for k in breaks if not dq.is_real_move(v, vol, k)], dtype=int)
    if breaks.size and idx[breaks[-1]] >= idx[-1] - pd.DateOffset(months=12):
        return {**out, 'issue': 'gap'}
    clean = int(breaks[-1]) if breaks.size else 0
    if fx is not None and len(fx):
        at = fx.index.searchsorted(idx, 'right') - 1
        ok = at >= 0
        idx, v = idx[ok], v[ok] * fx.to_numpy(dtype=float)[at[ok]]
        clean = max(clean - int((~ok).sum()), 0)
        if len(v) < MIN_BARS:
            return {**out, 'issue': 'short'}
    out.update(_figures_at(idx, v, len(v) - 1, clean))
    for m in TRAIL:
        end = idx.searchsorted(idx[-1] - pd.DateOffset(months=m), 'right') - 1
        if end >= 0:
            out.update(_figures_at(idx, v, end, clean, f'_b{m}'))
    return out


def load(index_names, extra=(), db_path: str = 'database', system_currency: str = 'EUR',
         workers: int = 8) -> pd.DataFrame:
    """One row per stock of the chosen indices plus *extra* (``member`` = in an index)."""
    from tradinglib import fx_history
    from tradinglib.utils import DataUtils
    inside = set(members(index_names, db_path))
    info = _info(sorted(inside | {str(t) for t in extra}), db_path)
    if info.empty:
        return pd.DataFrame()
    home = DataUtils.normalize_currency(system_currency)[0]
    rates, missing = {}, set()
    for c in info['currency'].dropna().unique():
        major = DataUtils.normalize_currency(c)[0]
        # major unit on both sides: pence vs pound is a fixed factor, no return effect
        rates[c] = None if major == home else fx_history.per_unit(major, home, db_path)
        if rates[c] is not None:
            rates[c] = rates[c].dropna().sort_index()
        if major != home and rates[c] is None:
            missing.add(c)
    tickers = list(info.index)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        closes = list(ex.map(lambda tk: _closes(tk, db_path), tickers))
    figs = pd.DataFrame([price_figures(s, rates.get(info.at[tk, 'currency']), vol)
                         for tk, (s, vol) in zip(tickers, closes)], index=tickers)
    df = info.join(figs)
    newest = df['last'].max()
    if pd.notna(newest):
        old = df['last'].notna() & (df['last'] < newest - pd.Timedelta(days=STALE_DAYS))
        df.loc[old, 'issue'] = 'stale'
    df['member'] = df.index.isin(inside)
    df['fx_missing'] = df['currency'].isin(missing)
    factor = df['currency'].map(lambda c: float(rates[c].iloc[-1]) if rates.get(c) is not None else 1.0)
    df['market_cap'] = df['market_cap'] * factor          # Yahoo reports it in the major unit
    df.loc[df['fx_missing'], 'market_cap'] = np.nan
    major = df['currency'].map(lambda c: DataUtils.normalize_currency(c)[0])
    other = df['report_ccy'].fillna('').ne('') & (major != df['report_ccy'])
    df.loc[other, ['ev_ebitda', 'pb']] = np.nan
    return df


# ---------------------------------------------------------------------------
# comparison
# ---------------------------------------------------------------------------

def percentile(values: pd.Series, peers: pd.Series) -> pd.Series:
    """Mid-rank percentile (0..100) of each value among *peers*."""
    ref = np.sort(peers.dropna().to_numpy(dtype=float))
    if len(ref) < MIN_PEERS:
        return pd.Series(np.nan, index=values.index)
    v = values.to_numpy(dtype=float)
    pos = (np.searchsorted(ref, v, 'left') + np.searchsorted(ref, v, 'right')) / 2
    return pd.Series(np.where(np.isfinite(v), pos / len(ref) * 100, np.nan), index=values.index)


def valuation(group: pd.DataFrame, sector: str = '') -> pd.Series:
    """Mean valuation percentile inside the group, 0 = cheap, 100 = expensive."""
    ranks = []
    for c in VALUATION:
        if c == 'ev_ebitda' and sector == FINANCIAL:
            continue
        v = group[c].astype(float)
        if c == 'fwd_pe':
            v = v.where(v.isna() | (v > 0), 1e9)          # expected loss: most expensive
        else:
            v = v.where(v > 0)                            # negative EBITDA or equity: no statement
        ranks.append(percentile(v, v[group['member']]))
    r = pd.concat(ranks, axis=1)
    return r.mean(axis=1).where(r.notna().sum(axis=1) >= 2)


def compare(frame: pd.DataFrame, name: str, period: str = '6m', by: str = 'sector') -> pd.DataFrame:
    """The stocks of one group (*by* sector or industry) and their place among the peers.

    Columns added: ``ret``, ``excess`` (pp against the sector median), ``valuation``
    and the percentiles ``p_ret`` (100 = strongest), ``p_vol`` (100 = liveliest),
    ``excess_b1``/``excess_b3`` = excess return as of 1/3 months ago.
    ``attrs``: median_ret, median_vol, n_peers.
    """
    if frame.empty:
        return pd.DataFrame()
    g = frame[(frame[by] == name) & (frame['issue'] == '')].copy()
    g['ret'] = g[f'ret_{period}']
    g = g.dropna(subset=['ret', 'vol'])
    peers = g[g['member']]
    if len(peers) < MIN_PEERS:
        return pd.DataFrame()
    med = float(peers['ret'].median())
    g['excess'] = g['ret'] - med
    for m in TRAIL:
        then = g[f'ret_{period}_b{m}'].where(g[f'vol_b{m}'].notna())
        ref = then[g['member']].dropna()
        g[f'excess_b{m}'] = then - ref.median() if len(ref) >= MIN_PEERS else np.nan
    g['valuation'] = valuation(g, g['sector'].iloc[0])
    g['p_ret'] = percentile(g['ret'], peers['ret'])
    g['p_vol'] = percentile(g['vol'], peers['vol'])
    g = g.sort_values('excess', ascending=False)
    g.attrs = {'median_ret': med, 'median_vol': float(peers['vol'].median()), 'n_peers': len(peers)}
    return g


def overview(frame: pd.DataFrame, period: str = '6m', held=(), by: str = 'sector') -> pd.DataFrame:
    """One row per sector or industry (``name``): medians over the index members."""
    rows = []
    for name in sorted(x for x in frame[by].dropna().unique() if x) if not frame.empty else []:
        g = compare(frame, name, period, by)
        if g.empty:
            continue
        p = g[g['member']]
        pe = p['fwd_pe'].where(p['fwd_pe'] > 0)
        rows.append({'name': name, 'sector': g['sector'].iloc[0], 'n': len(p),
                     'ret': g.attrs['median_ret'], 'up': float((p['ret'] > 0).mean() * 100),
                     'vol': g.attrs['median_vol'],
                     'fwd_pe': float(pe.median()) if pe.notna().sum() >= MIN_PEERS else np.nan,
                     'quality': float(p['quality'].median()), 'held': int(g.index.isin(list(held)).sum())})
    df = pd.DataFrame(rows)
    return df.sort_values('ret', ascending=False).reset_index(drop=True) if not df.empty else df


def held_table(frame: pd.DataFrame, held, period: str = '6m', by: str = 'sector') -> pd.DataFrame:
    """The held stocks with their place among the peers; ``group`` names the comparison.

    By industry a stock whose industry has too few peers falls back to its sector.
    """
    if frame.empty:
        return pd.DataFrame()
    left, parts = frame[frame.index.isin(list(held))], []
    for level in ([by] if by == 'sector' else [by, 'sector']):
        for name in [x for x in left[level].dropna().unique() if x]:
            g = compare(frame, name, period, level)
            if not g.empty:
                parts.append(g[g.index.isin(left.index)].assign(group=name))
        if parts:
            left = left[~left.index.isin(pd.concat(parts).index)]
    return pd.concat(parts).sort_values('p_ret') if parts else pd.DataFrame()
