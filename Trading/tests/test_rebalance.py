"""Rebalancing proposal: target weights, limits, bans and cash neutrality."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd
import pytest

from tradinglib import rebalance as rb
from tradinglib.portfolio_review import THRESHOLDS, Finding

PROFILE = {'name': 'balanced', 'target_position_vol': 0.25}
WIDE = {**THRESHOLDS, 'position_pct': 100, 'sector_pct': 100, 'currency_pct': 100}


def _closes(vols, n=200):
    """Alternating returns give an exact volatility; a phase shift keeps them apart."""
    idx = pd.bdate_range(end='2026-12-02', periods=n)
    out = {}
    for i, (t, v) in enumerate(vols.items()):
        r = np.random.default_rng(i).choice([-1.0, 1.0], n) * v / np.sqrt(252)
        out[t] = pd.Series(100 * np.cumprod(1 + r), index=idx)
    return out


def _pos(rows):
    df = pd.DataFrame(rows, columns=['ticker', 'positionValue', 'shares', 'sector', 'currency'])
    df['longName'], df['gainPct'] = df['ticker'], 25.0
    df['weight'] = df['positionValue'] / df['positionValue'].sum() * 100
    return df


def _even(tickers, value=1000.0, shares=100):
    return _pos([(t, value, shares, f'S{i}', 'EUR') for i, t in enumerate(tickers)])


def _by(res):
    return {x['ticker']: x for x in res['trades']}


def test_balanced_depot_needs_no_trades():
    t = ['A', 'B', 'C', 'D']
    res = rb.propose(_even(t), _closes(dict.fromkeys(t, 0.25)), [], PROFILE, WIDE)
    assert res['trades'] == [] and res['cash'] == 0


def test_lively_is_cut_calm_is_bought_and_paid_from_the_sells():
    t = ['WILD', 'A', 'B', 'CALM']
    res = rb.propose(_even(t), _closes({'WILD': 0.5, 'A': 0.25, 'B': 0.25, 'CALM': 0.125}),
                     [], PROFILE, WIDE)
    tr = _by(res)
    assert tr['WILD']['side'] == 'sell' and tr['WILD']['reason'] == 'risk'
    assert tr['CALM']['side'] == 'buy'
    assert 0 < res['buy'] <= res['sell'] and res['cash'] == pytest.approx(res['sell'] - res['buy'])
    assert all(x['shares'] == int(x['shares']) for x in res['trades'])
    assert res['after']['vol'] < res['before']['vol']
    assert tr['WILD']['realised'] == pytest.approx(tr['WILD']['value'] * (1 - 1 / 1.25))


def test_open_warning_is_never_bought():
    t = ['WILD', 'A', 'B', 'CALM']
    vols = {'WILD': 0.5, 'A': 0.25, 'B': 0.25, 'CALM': 0.125}
    for rule in rb.NO_BUY_RULES:
        res = rb.propose(_even(t), _closes(vols), [Finding('check', rule, 'CALM')], PROFILE, WIDE)
        assert 'CALM' not in _by(res) and res['cash'] > 0


def test_bad_price_data_is_left_alone():
    t = ['WILD', 'A', 'B', 'C']
    vols = {'WILD': 0.9, 'A': 0.25, 'B': 0.25, 'C': 0.25}
    res = rb.propose(_even(t), _closes(vols), [Finding('data', 'price_gap', 'WILD')], PROFILE, WIDE)
    assert 'WILD' not in _by(res) and res['n_no_touch'] == 1
    closes = _closes(vols)
    closes['WILD'] = closes['WILD'].tail(3)                 # too short for a volatility
    assert 'WILD' not in _by(rb.propose(_even(t), closes, [], PROFILE, WIDE))


def test_position_limit_sells_even_inside_the_band():
    t = list('ABCDEF')
    pos = _pos([('A', 2100.0, 210, 'S0', 'EUR')] + [(x, 1580.0, 158, f'S{x}', 'EUR') for x in t[1:]])
    res = rb.propose(pos, _closes({'A': 0.125, **dict.fromkeys(t[1:], 0.25)}), [], PROFILE,
                     {**WIDE, 'position_pct': 20})
    assert _by(res)['A']['side'] == 'sell' and _by(res)['A']['reason'] == 'position'
    assert _by(res)['A']['new_weight'] <= 20.1


def test_sector_limit_and_home_currency_exempt():
    t = list('ABCDE')
    pos = _pos([(x, 1000.0, 1000, 'Tech' if x in 'ABC' else f'S{x}', 'EUR') for x in t])
    closes = _closes(dict.fromkeys(t, 0.25))
    res = rb.propose(pos, closes, [], PROFILE, {**WIDE, 'sector_pct': 35})
    tech = sum(x['new_weight'] for x in res['trades'] if x['ticker'] in 'ABC')
    assert tech <= 35.3 and all(x['reason'] == 'sector' for x in res['trades'] if x['side'] == 'sell')
    # 100 % EUR is no currency risk for a EUR depot, but it is for a USD one
    th = {**WIDE, 'currency_pct': 60}
    assert rb.propose(pos, closes, [], PROFILE, th, home_currency='EUR')['trades'] == []
    # ... unless the review option applies the limit to the home currency as well
    lim = rb.propose(pos, closes, [], PROFILE, {**th, 'home_currency_limit': True}, home_currency='EUR')
    assert lim['trades'] and all(x['reason'] == 'currency' for x in lim['trades'])
    assert lim['home_exempt'] is False
    usd = rb.propose(pos, closes, [], PROFILE, th, home_currency='USD')
    assert usd['trades'] and all(x['reason'] == 'currency' for x in usd['trades'])


def test_never_sells_more_than_held_and_empty_inputs():
    t = ['WILD', 'A', 'B', 'CALM']
    pos = _even(t)
    res = rb.propose(pos, _closes({'WILD': 2.0, 'A': 0.1, 'B': 0.1, 'CALM': 0.1}), [], PROFILE, WIDE)
    held = pos.set_index('ticker')['shares']
    assert all(x['shares'] <= held[x['ticker']] for x in res['trades'] if x['side'] == 'sell')
    assert rb.propose(pd.DataFrame(), {}, [], PROFILE, WIDE)['trades'] == []
    assert rb.propose(pos, {}, [], {}, WIDE)['trades'] == []


def test_reason_texts_exist():
    for lang in ('de', 'en'):
        d = json.loads((Path(rb.__file__).resolve().parent.parent / 'locales' / f'{lang}.json')
                       .read_text(encoding='utf-8'))
        for r in ('risk', 'position', 'sector', 'currency', 'underweight'):
            assert f'brief.reb_r_{r}' in d
        assert 'brief.reb_side_sell' in d and 'brief.reb_side_buy' in d


def test_weekly_push_and_page_show_the_proposal(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_briefing import LANG, _payload
    from tradinglib import briefing as b
    monkeypatch.setenv('TradingDB', str(tmp_path))
    t = ['WILD', 'A', 'B', 'CALM']
    p = _payload(findings=[('check', 'stop_breached', 'AAA')])
    p['depots']['own']['rebalance'] = rb.propose(
        _even(t), _closes({'WILD': 0.5, 'A': 0.25, 'B': 0.25, 'CALM': 0.125}), [], PROFILE, WIDE)
    _, weekly = b.build_push({'date': '2026-12-05', 'kind': 'weekly', 'payload': p}, LANG)
    _, daily = b.build_push({'date': '2026-12-04', 'kind': 'daily', 'payload': p}, LANG)
    assert 'Rebalancing: 1 Verkäufe' in weekly and 'Rebalancing' not in daily
    assert 'REBALANCING-VORSCHLAG' in b.build_prompt({'date': '2026-12-05', 'kind': 'weekly', 'payload': p})
    b.save({'date': '2026-12-05', 'kind': 'weekly', 'created': 'x', 'payload': p})
    script = tmp_path / 'app.py'
    script.write_text('from tradinglib import i18n, briefing_page\ni18n.load_language("de")\n'
                      'briefing_page.render("kurt", "database", date="2026-12-05", kind="weekly")\n',
                      encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception
    assert any('Rebalancing-Vorschlag' in e.label for e in at.expander)
    assert any('unter ihrem Trailing Stop' in w.value for w in at.warning)
