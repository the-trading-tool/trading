"""Open positions on the dashboard: realised curve vs open ones, and why they are open."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tradinglib import open_positions_explain as ope

LOCALES = Path(__file__).resolve().parent.parent / 'locales'


def _sim(ticker, closes, start='2026-01-01', atc=None):
    idx = pd.bdate_range(start=start, periods=len(closes))
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame({'ticker': ticker, 'Date': idx.strftime('%Y-%m-%d %H:%M:%S'),
                         'close': c, 'High': c * 1.01, 'Low': c * 0.99,
                         'atc_top_high': atc if atc is not None else c.max() * 1.2,
                         'rsi': 50.0})


def _open(ticker, strategy='S', index='^X', buy='2026-01-05', gain=-10.0):
    return {'ticker': ticker, 'longName': ticker, 'Strategy': strategy, 'stockIndex': index,
            'buyDate': f'{buy} 00:00:00', 'gain': gain, 'gainPct': gain / 10,
            'sellDate': '2026-02-27 00:00:00', 'sellVolume': np.nan}


TR = {'S': {'^X': {'sell': '(close>=atc_top_high)\n(rsi>=72)', 'min_hold_days': 2}}}


def test_exit_settings_resolution():
    s = ope.exit_settings({'sell': 'x', 'stop_loss': 8}, global_stop=10)
    assert s['stop_loss'] == 8.0
    s = ope.exit_settings({'sell': 'x'}, global_stop=10)
    assert s['stop_loss'] == 10.0 and ope.has_protection(s)
    s = ope.exit_settings({'sell': 'x', 'stop_loss': 0}, global_stop=10)
    assert s['stop_loss'] == 0.0 and not ope.has_protection(s)
    s = ope.exit_settings({'sell': 'x', 'signal_window': 3}, default_window=1)
    assert s['window'] == 3
    assert not ope.has_exit_rule(ope.exit_settings({}))


def test_falling_position_never_met_with_line_values():
    sim = _sim('AAA', np.linspace(100, 60, 40))
    res = ope.explain(pd.DataFrame([_open('AAA')]), TR, sim)
    r = res.iloc[0]
    assert r['reason'] == 'never_met' and r['hits'] == 0
    first, second = r['lines']
    assert first['met'] is False and first['lhs'] == 'close' and first['op'] == '>='
    assert first['lhs_val'] == 60.0 and first['rhs_val'] == 120.0
    assert first['gap_pct'] == 100.0                 # close has to double
    assert second['lhs'] == 'rsi' and second['gap_pct'] is None   # no price gap for rsi


def test_rule_met_after_buy_is_flagged_and_min_hold_respected():
    closes = [100.0] * 30
    sim = _sim('BBB', closes, atc=np.where(np.arange(30) == 20, 90.0, 200.0))
    sim['rsi'] = np.where(np.arange(30) == 20, 80.0, 50.0)
    res = ope.explain(pd.DataFrame([_open('BBB')]), TR, sim)
    r = res.iloc[0]
    assert r['reason'] == 'rule_met' and r['hits'] == 1
    assert r['first_hit'] == pd.Timestamp(sim['Date'].iloc[20])
    # a hit inside the minimum holding period does not count
    tr = {'S': {'^X': {'sell': TR['S']['^X']['sell'], 'min_hold_days': 60}}}
    assert ope.explain(pd.DataFrame([_open('BBB')]), tr, sim).iloc[0]['reason'] == 'never_met'


def test_hit_before_buy_does_not_count():
    sim = _sim('CCC', [100.0] * 30, atc=np.where(np.arange(30) == 1, 90.0, 200.0))
    sim['rsi'] = 80.0
    res = ope.explain(pd.DataFrame([_open('CCC', buy='2026-01-05')]), TR, sim)
    assert res.iloc[0]['reason'] == 'never_met'


def test_rolling_rhs_is_evaluated():
    tr = {'S': {'^X': {'sell': '(close>=High.rolling(21).max())'}}}
    sim = _sim('DDD', np.linspace(100, 80, 40))
    line = ope.explain(pd.DataFrame([_open('DDD')]), tr, sim).iloc[0]['lines'][0]
    assert line['rhs'] == 'High.rolling(21).max()'
    assert line['rhs_val'] == sim['High'].iloc[-21:].max()
    assert line['met'] is False and line['gap_pct'] > 0


def test_no_data_and_no_rule():
    df = pd.DataFrame([_open('ZZZ'), _open('AAA', strategy='T')])
    res = ope.explain(df, TR, _sim('AAA', [1.0] * 5)).set_index('ticker')
    assert res.loc['ZZZ', 'reason'] == 'no_data'
    assert res.loc['AAA', 'reason'] == 'no_rule'      # strategy T has no config


def test_gain_curve_keeps_open_positions_apart():
    rows = [
        {'sellDate': '2026-01-10', 'gain': 100.0, 'sellVolume': 1.0},
        {'sellDate': '2026-01-10', 'gain': 50.0, 'sellVolume': 1.0},
        {'sellDate': '2026-02-01', 'gain': -30.0, 'sellVolume': 1.0},
        {'sellDate': '2026-03-01', 'gain': -200.0, 'sellVolume': np.nan},
        {'sellDate': '2026-03-01', 'gain': 20.0, 'sellVolume': np.nan},
    ]
    realised, info = ope.gain_curve(pd.DataFrame(rows))
    assert realised['cum'].tolist() == [150.0, 120.0]
    assert info == {'n': 2, 'realised': 120.0, 'gain': -180.0, 'n_loss': 1,
                    'date': pd.Timestamp('2026-03-01')}


def test_locale_keys_exist_in_both_languages():
    src = (Path(ope.__file__).parent / 'backtest_widgets.py').read_text(encoding='utf-8')
    import re
    keys = set(re.findall(r"t\('(banner\.(?:gain|open)_[a-z_]+)'", src))
    keys |= {f'banner.open_reason_{r}' for r in ope.REASONS}
    assert len(keys) > 20
    for lang in ('de', 'en'):
        d = json.loads((LOCALES / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in d)
        assert not missing, (lang, missing)
