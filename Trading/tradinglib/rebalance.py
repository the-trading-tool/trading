"""Rule-based rebalancing proposal for one depot (pure, no Streamlit, no orders).

Target weight of a position = equal slot x ``risk_profile.position_weight`` (calm
assets more, lively ones less, clamped to [1/2, 2]), normalised over the depot,
then cut to the limits of the portfolio review (position, sector, currency).

Deliberate choices:
* Volatility over 90 days, not the 21 of the review: a monthly figure jumps and
  would produce trades every week.
* No trade inside the band (25 % of the target weight) or below the minimum size,
  unless a limit is exceeded.
* The system currency is exempt from the currency limit -- it is no currency risk --
  unless the review option ``home_currency_limit`` is on.
* Never buy more of a position with an open warning (breached stop, sell signal,
  two negative earnings surprises). Positions with broken price data are left alone.
* Buys are paid from the sells only; what is left over stays cash.

This regulates risk. Our own measurement of profile sizing (2026-09-13) found no
better return per unit of risk, so the proposal must not be sold as a return edge.
Stops are a separate rule: a breached stop calls for the whole position, which is
shown next to the proposal but not mixed into it.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

VOL_DAYS = 90
BAND = 0.25                 # relative distance to the target weight that is tolerated
MIN_TRADE = 100.0           # system currency
MIN_TRADE_PCT = 0.5         # ... or this share of the depot, whichever is larger
NO_BUY_RULES = ('stop_breached', 'sell_signal', 'surprise')
NO_TOUCH_RULES = ('price_gap', 'stale', 'no_prices', 'no_value')


def target_weights(pos: pd.DataFrame, profile: dict, thresholds: dict,
                   no_buy: set, no_touch: set, home_currency: str) -> pd.DataFrame:
    """Target weight (%) per ticker plus the limit that cut it ('' = none).

    *pos* is indexed by ticker with ``weight`` (%), ``vol90`` (annualised),
    ``sector`` and ``currency``.
    """
    from tradinglib import risk_profile as rp
    cur = pos['weight'].astype(float)
    free = [t for t in pos.index if t not in no_touch]
    out = pd.DataFrame({'target': cur, 'limit': ''}, index=pos.index)
    if not free:
        return out
    # position_weight() expects the stored unit (21-bar std in percent)
    stored = pos.loc[free, 'vol90'].astype(float) * 100 / math.sqrt(252 / 21)
    mult = rp.position_weight(stored, profile)
    budget = 100.0 - cur[[t for t in pos.index if t in no_touch]].sum()
    out.loc[free, 'target'] = (mult / mult.sum() * budget).astype(float)

    cap = float(thresholds['position_pct'])
    over = [t for t in free if out.at[t, 'target'] > cap]
    out.loc[over, 'target'] = cap
    out.loc[over, 'limit'] = 'position'
    blocked = [t for t in free if t in no_buy]
    out.loc[blocked, 'target'] = np.minimum(out.loc[blocked, 'target'], cur[blocked])

    # map, not Series.replace: replace() with a dict crashes under copy-on-write
    ccy = pos['currency'].map(lambda c: {'GBp': 'GBP', 'GBX': 'GBP'}.get(c, c))
    home = '' if thresholds.get('home_currency_limit') else home_currency
    groups = [('sector', pos['sector'], float(thresholds['sector_pct']), {'Other', ''}),
              ('currency', ccy, float(thresholds['currency_pct']), {'?', '', home})]
    for name, labels, limit, skip in groups:
        for label in labels.unique():
            if label in skip:
                continue
            members = labels.index[labels == label]
            movable = [t for t in members if t in free]
            fixed = out.loc[[t for t in members if t not in free], 'target'].sum()
            total = out.loc[movable, 'target'].sum()
            room = max(limit - fixed, 0.0)
            if movable and total > room + 1e-9:
                out.loc[movable, 'target'] *= room / total
                out.loc[movable, 'limit'] = name
    return out


def _depot_risk(weights: pd.Series, returns: pd.DataFrame) -> dict:
    """Annualised volatility of the whole depot (cash = 0) and the largest risk share."""
    from tradinglib.portfolio_review import _risk_split
    share, vol, _ = _risk_split(weights, returns)
    invested = float(weights.sum()) / 100.0
    return {'vol': None if not np.isfinite(vol) else vol * invested,
            'max_share': None if share.empty else float(share.max()),
            'max_ticker': '' if share.empty else str(share.idxmax())}


def propose(positions: pd.DataFrame, closes: dict, findings, profile: dict,
            thresholds: dict, home_currency: str = 'EUR', whole_shares: bool = True) -> dict:
    """Trades that bring *positions* back to the risk targets.

    positions  ``Review.positions`` (ticker, longName, shares, positionValue, gainPct,
               sector, currency, weight)
    closes     {ticker: close series}
    findings   ``Review.findings``
    Returns ``trades`` (sells first), ``sell``/``buy``/``cash`` sums, ``before``/``after``
    risk figures and the counts of blocked and untouched positions.
    """
    empty = {'trades': [], 'sell': 0.0, 'buy': 0.0, 'cash': 0.0, 'n_no_buy': 0,
             'n_no_touch': 0, 'before': {}, 'after': {}, 'realised': 0.0,
             'home_exempt': not thresholds.get('home_currency_limit')}
    if positions is None or positions.empty or not profile:
        return empty
    from tradinglib.portfolio_review import COV_DAYS, _ann_vol, _returns
    pos = positions.set_index('ticker', drop=False).copy()
    pos['positionValue'] = pd.to_numeric(pos['positionValue'], errors='coerce').fillna(0.0)
    pos['shares'] = pd.to_numeric(pos['shares'], errors='coerce').fillna(0.0)
    total = float(pos['positionValue'].sum())
    if total <= 0:
        return empty
    rules: dict = {}
    for f in findings or []:
        if f.ticker:
            rules.setdefault(f.ticker, set()).add(f.rule)
    pos['vol90'] = [_ann_vol(closes.get(t, pd.Series(dtype=float)), VOL_DAYS) for t in pos.index]
    no_touch = {t for t in pos.index if rules.get(t, set()) & set(NO_TOUCH_RULES)
                or pos.at[t, 'positionValue'] <= 0 or pos.at[t, 'shares'] <= 0
                or not np.isfinite(pos.at[t, 'vol90'])}
    no_buy = {t for t in pos.index if rules.get(t, set()) & set(NO_BUY_RULES)}
    tgt = target_weights(pos, profile, thresholds, no_buy, no_touch, home_currency)

    min_trade = max(MIN_TRADE, total * MIN_TRADE_PCT / 100)
    trades, new_value = [], pos['positionValue'].copy()

    def add(t, side, shares, reason):
        price = pos.at[t, 'positionValue'] / pos.at[t, 'shares']
        value = shares * price
        sign = -1 if side == 'sell' else 1
        new_value[t] += sign * value
        gain = pd.to_numeric(pos.at[t, 'gainPct'], errors='coerce')
        realised = (value - value / (1 + gain / 100)
                    if side == 'sell' and pd.notna(gain) and gain > -100 else None)
        trades.append({'ticker': t, 'name': pos.at[t, 'longName'] or t, 'side': side,
                       'shares': shares, 'price': price, 'value': value,
                       'weight': float(pos.at[t, 'weight']), 'target': float(tgt.at[t, 'target']),
                       'new_weight': float(new_value[t] / total * 100), 'reason': reason,
                       'vol': float(pos.at[t, 'vol90']), 'realised': realised,
                       'stop_breached': 'stop_breached' in rules.get(t, set())})

    def amount(t, gap):
        price = pos.at[t, 'positionValue'] / pos.at[t, 'shares']
        n = gap / price
        return float(math.floor(n + 1e-9)) if whole_shares else round(n, 4)

    for t in pos.index:
        if t in no_touch:
            continue
        w, target = float(pos.at[t, 'weight']), float(tgt.at[t, 'target'])
        limit = tgt.at[t, 'limit'] or ('position' if w > float(thresholds['position_pct']) else '')
        gap = (w - target) / 100 * total
        # a limit cut counts as such only when the position really has to shrink
        if gap <= 0 or (not limit and (w - target) <= BAND * target) or gap < min_trade:
            continue
        n = min(amount(t, gap), pos.at[t, 'shares'])
        if n > 0:
            add(t, 'sell', n, limit or 'risk')
    sold = sum(x['value'] for x in trades)

    budget = sold
    wanted = sorted(((float(tgt.at[t, 'target'] - pos.at[t, 'weight']) / 100 * total, t)
                     for t in pos.index if t not in no_touch and t not in no_buy), reverse=True)
    for gap, t in wanted:
        target = float(tgt.at[t, 'target'])
        if gap < min_trade or (target - pos.at[t, 'weight']) <= BAND * target:
            continue
        n = amount(t, min(gap, budget))
        price = pos.at[t, 'positionValue'] / pos.at[t, 'shares']
        if n <= 0 or n * price < min_trade:
            continue
        add(t, 'buy', n, 'underweight')
        budget -= n * price
    bought = sum(x['value'] for x in trades if x['side'] == 'buy')

    returns = _returns({t: closes[t] for t in pos.index if t in closes}, COV_DAYS)
    trades.sort(key=lambda x: (x['side'] != 'sell', -x['value']))
    return {'trades': trades, 'sell': sold, 'buy': bought, 'cash': sold - bought,
            'realised': float(sum(x['realised'] or 0.0 for x in trades)),
            'n_no_buy': len(no_buy - no_touch), 'n_no_touch': len(no_touch),
            'home_exempt': empty['home_exempt'],
            'before': _depot_risk(pos['weight'].astype(float), returns),
            'after': _depot_risk(new_value / total * 100, returns)}
