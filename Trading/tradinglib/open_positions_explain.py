"""Why are the open positions of a Multi Strategies run still open?

The dashboard books every open position at the last price on the run date, so all
of them land on one x value at the right edge of the total-gain chart. Without an
explanation that looks like a crash on a single day. This module answers, per open
position, the question behind it: which exit rule applies, whether it was ever met
since the buy, and how far each line of the sell formula is from being met today.

Pure functions, no Streamlit. The exit settings are resolved exactly as
``premium/multi_transaction.py`` resolves them (per-index fields, the global
``stop_loss_pct`` as fallback, a referenced saved strategy overriding both).
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from tradinglib import strategy_spec, tools

PRICE_COLUMNS = ('close', 'Open', 'High', 'Low')
_COMPARISON = re.compile(r'^(.+?)(>=|<=|==|!=|>|<)(.+)$', re.S)

REASONS = ('rule_met', 'never_met', 'no_rule', 'no_data')


def _num(value, default=0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return default if np.isnan(out) else out


def exit_settings(cfg: dict, global_stop: float = 0.0, default_window: int = 1) -> dict:
    """Exit rules of one strategy/index entry, resolved like the Multi Strategies engine."""
    cfg = cfg or {}
    spec = cfg.get('_spec')
    if spec:
        s = strategy_spec.normalize(spec)
        return {
            'sell': strategy_spec.sell_formula(s),
            'window': int(s['entry']['window'] or 1),
            'stop_loss': _num(s['costs']['stop_loss']),
            'trailing_stop': _num(s['costs']['trailing_stop']),
            'take_profit': _num(s['costs']['take_profit']),
            'min_hold_days': int(_num(s['costs']['min_hold_days'])),
            'max_hold_days': int(strategy_spec.max_hold_days(s)),
        }
    stop = cfg.get('stop_loss', None)
    return {
        'sell': str(cfg.get('sell') or ''),
        'window': int(_num(cfg.get('signal_window'), 0) or default_window or 1),
        'stop_loss': _num(global_stop) if stop is None else _num(stop),
        'trailing_stop': _num(cfg.get('trailing_stop')),
        'take_profit': max(_num(cfg.get('take_profit')), 0.0),
        'min_hold_days': int(_num(cfg.get('min_hold_days'))),
        'max_hold_days': 0,
    }


def has_exit_rule(settings: dict) -> bool:
    sell = (settings.get('sell') or '').strip()
    return bool(sell) and sell != strategy_spec.NEVER


def has_protection(settings: dict) -> bool:
    """A rule that sells a falling position regardless of the sell formula."""
    return bool(settings.get('stop_loss') or settings.get('trailing_stop')
                or settings.get('max_hold_days'))


def _strip_outer(expr: str) -> str:
    expr = expr.strip()
    while expr.startswith('(') and expr.endswith(')'):
        depth = 0
        for i, ch in enumerate(expr):
            depth += ch == '('
            depth -= ch == ')'
            if depth == 0 and i < len(expr) - 1:
                return expr
        expr = expr[1:-1].strip()
    return expr


def _eval_series(g: pd.DataFrame, expr: str):
    tr = tools.ExpressionEvaluator(g, dataframe_name='g').validate_and_transform(expr)
    return eval(tr, {}, {'g': g})   # noqa: S307 -- same evaluator as the engine


def _last(value):
    if isinstance(value, pd.Series):
        value = value.iloc[-1] if len(value) else np.nan
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(out) else out


def condition_lines(g: pd.DataFrame, sell: str) -> list[dict]:
    """State of every line of *sell* on the last row of one ticker's frame *g*.

    Each entry: ``line``, ``group`` (alternative group, 0-based), ``met`` (bool or
    None when the line cannot be evaluated), and for a plain comparison ``lhs``,
    ``op``, ``rhs`` with their values and ``gap_pct`` -- how far a price on the
    left has to move until the line is met.
    """
    out = []
    if g is None or g.empty or not sell:
        return out
    for gi, group in enumerate(tools.split_alternatives(sell)):
        for line in tools.split_conditions(group):
            item = {'line': line.strip(), 'group': gi, 'met': None}
            try:
                item['met'] = bool(_last(tools.compute_signal_mask(g, line, group_col='')) or 0)
            except Exception:
                pass
            m = _COMPARISON.match(_strip_outer(line))
            if m and '&' not in line and '|' not in line:
                lhs, op, rhs = (p.strip() for p in m.groups())
                item.update(lhs=lhs, op=op, rhs=rhs, lhs_val=None, rhs_val=None, gap_pct=None)
                try:
                    item['lhs_val'] = _last(_eval_series(g, lhs))
                    item['rhs_val'] = _last(_eval_series(g, rhs))
                except Exception:
                    pass
                lv, rv = item['lhs_val'], item['rhs_val']
                if (item['met'] is False and lhs in PRICE_COLUMNS and lv and rv
                        and lv > 0 and rv > 0 and op in ('>=', '>', '<=', '<')):
                    item['gap_pct'] = (rv / lv - 1.0) * 100.0
            out.append(item)
    return out


def _rule_hits(g: pd.DataFrame, settings: dict, buy_date: pd.Timestamp) -> pd.Series:
    """Dates after the buy (and after the minimum hold) on which the sell rule held."""
    mask = tools.compute_signal_mask(g, settings['sell'], group_col='',
                                     window=settings['window'])
    dates = pd.to_datetime(g['Date'])
    after = dates > buy_date
    if settings['min_hold_days']:
        after &= (dates - buy_date).dt.days >= settings['min_hold_days']
    return dates[mask.fillna(False).astype(bool).to_numpy() & after.to_numpy()]


def explain(open_df: pd.DataFrame, transactions: dict, sim: pd.DataFrame,
            global_stop: float = 0.0, default_window: int = 1) -> pd.DataFrame:
    """One row per open position: exit rule, whether it fired, the state of each line.

    *open_df* are the open rows of trades{year}.db (``ticker``, ``Strategy``,
    ``stockIndex``, ``buyDate``, ``gain``, ``gainPct``); *sim* holds the
    asset_simulation rows of those tickers (numeric columns already numeric).
    """
    cols = ['ticker', 'longName', 'Strategy', 'stockIndex', 'buyDate', 'days', 'gainPct',
            'gain', 'reason', 'first_hit', 'hits', 'lines', 'settings', 'last_date']
    if open_df is None or open_df.empty:
        return pd.DataFrame(columns=cols)
    groups = {}
    if sim is not None and not sim.empty and 'ticker' in sim.columns:
        sim = sim.sort_values(['ticker', 'Date'])
        groups = {tk: g.reset_index(drop=True) for tk, g in sim.groupby('ticker')}

    rows = []
    for _, p in open_df.iterrows():
        tk = str(p.get('ticker', ''))
        strat, idx = p.get('Strategy', ''), p.get('stockIndex', '')
        cfg = (transactions or {}).get(strat, {})
        cfg = cfg.get(idx, {}) if isinstance(cfg, dict) else {}
        settings = exit_settings(cfg, global_stop, default_window)
        buy = pd.to_datetime(p.get('buyDate'), errors='coerce')
        g = groups.get(tk)
        row = {'ticker': tk, 'longName': p.get('longName', ''), 'Strategy': strat,
               'stockIndex': idx, 'buyDate': buy, 'gainPct': _num(p.get('gainPct'), np.nan),
               'gain': _num(p.get('gain'), np.nan), 'first_hit': pd.NaT, 'hits': 0,
               'lines': [], 'settings': settings, 'last_date': pd.NaT, 'days': np.nan}
        if g is not None and not g.empty:
            row['last_date'] = pd.to_datetime(g['Date'].iloc[-1])
            if pd.notna(buy):
                row['days'] = (row['last_date'] - buy).days
        if not has_exit_rule(settings):
            row['reason'] = 'no_rule'
        elif g is None or g.empty:
            row['reason'] = 'no_data'
        else:
            try:
                hits = _rule_hits(g, settings, buy)
            except Exception:
                hits = pd.Series(dtype='datetime64[ns]')
            row['hits'] = int(len(hits))
            row['first_hit'] = hits.iloc[0] if len(hits) else pd.NaT
            row['reason'] = 'rule_met' if len(hits) else 'never_met'
            row['lines'] = condition_lines(g, settings['sell'])
        rows.append(row)
    return pd.DataFrame(rows, columns=cols)


def gain_curve(df: pd.DataFrame):
    """Realised cumulative gain by sell date plus the open positions at the right edge.

    Returns ``(realised, open_info)``: *realised* has ``sellDate``/``cum`` (one point
    per sell date of a closed trade); *open_info* has ``n``, ``gain`` (unrealised
    sum), ``n_loss``, ``date`` (valuation date) and ``realised`` (last realised sum).
    """
    if df is None or df.empty or 'gain' not in df.columns:
        return pd.DataFrame(columns=['sellDate', 'cum']), {'n': 0}
    d = df.copy()
    d['gain'] = pd.to_numeric(d['gain'], errors='coerce').fillna(0.0)
    d['sellDate'] = pd.to_datetime(d['sellDate'], errors='coerce')
    open_mask = d['sellVolume'].isna() if 'sellVolume' in d.columns else d['sellDate'].isna()
    closed, opened = d[~open_mask], d[open_mask]
    realised = (closed.dropna(subset=['sellDate']).groupby('sellDate')['gain'].sum()
                .sort_index().cumsum().rename('cum').reset_index())
    last = float(realised['cum'].iloc[-1]) if not realised.empty else 0.0
    info = {'n': int(len(opened)), 'realised': last,
            'gain': float(opened['gain'].sum()),
            'n_loss': int((opened['gain'] < 0).sum()),
            'date': opened['sellDate'].max() if len(opened) else pd.NaT}
    return realised, info
