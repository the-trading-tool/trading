"""Sector comparison: figures, peer ranks, valuation rules, page and summary filter."""
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd
import pytest

from tradinglib import sector_compare as sc

ROOT = Path(sc.__file__).resolve().parent.parent
END = '2026-12-02'


def _series(total, vol=0.01, n=280, end=END, seed=0):
    """Random walk with an exact total growth over the whole window."""
    r = np.random.default_rng(seed).normal(0, vol, n)
    r += (np.log(1 + total) - r.sum()) / n
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range(end=end, periods=n))


def _prices(folder, ticker, s):
    con = sqlite3.connect(folder / f'yf_{ticker}.db')
    con.execute('CREATE TABLE day_data (Date TEXT PRIMARY KEY, Close REAL, Volume INTEGER)')
    con.executemany('INSERT INTO day_data VALUES (?, ?, 1000)',
                    [(f'{d:%Y-%m-%d} 00:00:00', float(v)) for d, v in s.items()])
    con.commit()
    con.close()


@pytest.fixture
def db(tmp_path):
    """Ten technology and six utility stocks in ^T, one outsider, one ETF, one broken each."""
    info, member = [], []
    for i in range(10):
        tk = f'T{i}'
        _prices(tmp_path, tk, _series(0.1 * i - 0.3, 0.01 + 0.002 * i, seed=i))
        info.append((tk, f'Tech {i}', 'Technology', 'Software', 'EQUITY', 'EUR', 'EUR',
                     1e9 * (i + 1), 10.0 + i, 5.0 + i, 1.0 + i))
        member.append(tk)
    for i in range(6):
        tk = f'U{i}'
        _prices(tmp_path, tk, _series(0.02 * i, 0.005, seed=20 + i))
        info.append((tk, f'Util {i}', 'Utilities', 'Power', 'EQUITY', 'EUR', 'EUR', 1e9, 12.0, 8.0, 1.5))
        member.append(tk)
    _prices(tmp_path, 'OUT', _series(5.0, 0.01, seed=40))
    info.append(('OUT', 'Outsider', 'Technology', 'Software', 'EQUITY', 'EUR', 'USD', 5e9, 9.0, 1.0, 99.0))
    info.append(('FUND', 'An ETF', '', '', 'ETF', 'EUR', 'EUR', None, None, None, None))
    _prices(tmp_path, 'OLD', _series(0.1, end='2026-09-01', seed=41))
    split = _series(0.1, seed=42)
    split.iloc[:-60] *= 4
    _prices(tmp_path, 'GAP', split)
    _prices(tmp_path, 'NEW', _series(0.1, n=30, seed=43))
    for tk in ('OLD', 'GAP', 'NEW', 'NONE'):
        info.append((tk, tk, 'Technology', '', 'EQUITY', 'EUR', 'EUR', 1e9, 10.0, 5.0, 1.0))
        member.append(tk)
    con = sqlite3.connect(tmp_path / 'asset_info.db')
    con.execute('CREATE TABLE asset_info (ticker, longName, sector, industry, quoteType, currency, '
                'financialCurrency, marketCap, forwardPE, enterpriseToEbitda, priceToBook)')
    con.executemany(f"INSERT INTO asset_info VALUES ({','.join('?' * 11)})", info)
    con.commit()
    con.close()
    con = sqlite3.connect(tmp_path / 'yf_tickers.db')
    con.execute('CREATE TABLE stocks (id INTEGER, Ticker TEXT)')
    con.execute('CREATE TABLE indices (id INTEGER, name TEXT)')
    con.execute('CREATE TABLE stock_indices (stock_id INTEGER, index_id INTEGER)')
    con.executemany('INSERT INTO indices VALUES (?, ?)', [(1, '^T'), (2, 'ETP'), (3, '^EMPTY')])
    for i, tk in enumerate(member):
        con.execute('INSERT INTO stocks VALUES (?, ?)', (i, tk))
        con.execute('INSERT INTO stock_indices VALUES (?, 1)', (i,))
    con.commit()
    con.close()
    return tmp_path


def _load(db, extra=()):
    return sc.load(['^T'], extra, str(db), 'EUR', workers=2)


def test_only_real_indices_are_offered(db):
    assert sc.indices(str(db)) == ['^EMPTY', '^T']
    assert sc.members(['^EMPTY'], str(db)) == [] and 'T3' in sc.members(['^T', '^EMPTY'], str(db))


def test_unusable_stocks_are_flagged_and_left_out(db):
    f = _load(db, ['FUND'])
    assert 'FUND' not in f.index
    assert f['issue'].loc[['OLD', 'GAP', 'NEW', 'NONE']].tolist() == ['stale', 'gap', 'short', 'no_prices']
    assert (f['issue'] == '').sum() == 16
    assert not {'OLD', 'GAP', 'NEW', 'NONE'} & set(sc.compare(f, 'Technology').index)


def test_price_figures():
    s = _series(0.2, seed=1)
    r = sc.price_figures(s)
    past = s[s.index <= s.index[-1] - pd.DateOffset(months=6)].iloc[-1]
    assert r['ret_6m'] == pytest.approx((s.iloc[-1] / past - 1) * 100)
    tail = s.tail(sc.RISK_BARS + 1)
    assert r['vol'] == pytest.approx(tail.pct_change().std() * np.sqrt(252) * 100)
    assert r['dd'] == pytest.approx((tail / tail.cummax() - 1).min() * 100)
    # a currency that doubles doubles the final value; FX days before the first rate drop out
    fx = pd.Series(np.linspace(1, 2, len(s)), index=s.index)
    d = sc.price_figures(s, fx)
    assert d['ret_12m'] > r['ret_12m'] + 50
    assert sc.price_figures(s, fx.tail(30))['issue'] == 'short'


def test_held_outsider_is_ranked_but_does_not_move_the_median(db):
    a, b = sc.compare(_load(db), 'Technology', '12m'), sc.compare(_load(db, ['OUT']), 'Technology', '12m')
    assert 'OUT' not in a.index and b.index[0] == 'OUT'
    assert a.attrs == b.attrs and a.attrs['n_peers'] == 10
    assert b.at['OUT', 'p_ret'] == 100 and not b.at['OUT', 'member']
    pd.testing.assert_series_equal(a['p_ret'], b['p_ret'].drop('OUT'))
    # reports in USD, trades in EUR: only the forward P/E counts, which is not enough
    assert np.isnan(b.at['OUT', 'pb']) and np.isnan(b.at['OUT', 'valuation'])


def test_excess_is_against_the_sector_median(db):
    g = sc.compare(_load(db), 'Technology', '12m')
    assert g['excess'].median() == pytest.approx(0, abs=1e-9)
    assert g['p_ret'].is_monotonic_decreasing and g['p_ret'].mean() == pytest.approx(50)


def test_valuation_rules():
    g = pd.DataFrame({'fwd_pe': [5, 10, 15, 20, 25, -3.0], 'ev_ebitda': [2, 4, 6, 8, 10, -1.0],
                      'pb': [1, 2, 3, 4, 5, 6.0], 'member': True}, index=list('abcdef'))
    v = sc.valuation(g)
    assert v['a'] < v['c'] < v['e'] and v['f'] == v.max()           # expected loss = expensive
    g['ev_ebitda'] = [10, 8, 6, 4, 2, 1.0]
    fin, other = sc.valuation(g, sc.FINANCIAL), sc.valuation(g, 'Energy')
    assert fin['a'] < other['a']                                    # EV/EBITDA ignored for financials
    g['pb'] = np.nan
    assert sc.valuation(g, sc.FINANCIAL).isna().all()               # one figure is not enough


def test_small_groups_give_nothing():
    assert sc.percentile(pd.Series([1.0]), pd.Series([1.0, 2, 3, 4])).isna().all()
    assert sc.compare(pd.DataFrame(), 'X').empty and sc.overview(pd.DataFrame()).empty


def test_overview_and_held_table(db):
    f = _load(db, ['OUT'])
    ov = sc.overview(f, '12m', ['T1', 'OUT', 'U2']).set_index('name')
    assert ov.loc['Technology', ['n', 'held']].tolist() == [10, 2] and ov.at['Utilities', 'held'] == 1
    h = sc.held_table(f, ['T1', 'OUT', 'U2', 'FUND'], '12m')
    assert set(h.index) == {'T1', 'OUT', 'U2'} and h['p_ret'].is_monotonic_increasing


def test_trail_is_causal():
    """The figures of 1/3 months ago equal a run on the series cut off at that day."""
    s = _series(0.4, 0.015, n=345, seed=7)
    full = sc.price_figures(s)
    for m in sc.TRAIL:
        then = sc.price_figures(s[s.index <= s.index[-1] - pd.DateOffset(months=m)])
        for c in [f'ret_{p}' for p in sc.PERIODS] + ['vol']:
            assert full[f'{c}_b{m}'] == pytest.approx(then[c]), (c, m)


def test_trail_does_not_cross_an_old_price_break():
    s = _series(0.1, n=345, seed=8)
    k = s.index.searchsorted(s.index[-1] - pd.DateOffset(months=14))
    s.iloc[:k] *= 4                                       # split 14 months ago
    r = sc.price_figures(s)
    assert r['issue'] == '' and np.isfinite(r['ret_12m'])
    assert np.isnan(r['ret_12m_b3']) and np.isfinite(r['ret_6m_b3']) and np.isfinite(r['ret_12m_b1'])


def test_traded_jump_is_kept_but_data_errors_are_not():
    s = _series(0.1, n=345, seed=9)
    k = len(s) - 80
    vol = pd.Series(1000.0, index=s.index)
    up = s.copy()
    up.iloc[k:] *= 2.8                                    # like MRNA 2026-08-19
    assert sc.price_figures(up, volume=vol)['issue'] == 'gap'          # nobody traded it
    assert sc.price_figures(up)['issue'] == 'gap'                      # no volume known
    vol.iloc[k] = 39000.0
    r = sc.price_figures(up, volume=vol)
    assert r['issue'] == '' and r['ret_6m'] > 100
    bad = s.copy()                                        # wrong price with volume, undone next day
    bad.iloc[k] *= 0.07
    vol.iloc[k + 1] = 5e6
    assert sc.price_figures(bad, volume=vol)['issue'] == 'gap'


def test_trail_excess_uses_the_median_of_that_time(db):
    f = _load(db, ['OUT'])
    g = sc.compare(f, 'Technology', '3m')
    peers = g[g['member']]
    for m in sc.TRAIL:
        assert peers[f'excess_b{m}'].median() == pytest.approx(0, abs=1e-9)
        assert g.at['T1', f'excess_b{m}'] == pytest.approx(
            g.at['T1', f'ret_3m_b{m}'] - peers[f'ret_3m_b{m}'].median())


def test_industry_comparison_and_fallback(db):
    f = _load(db, ['OUT'])
    f.loc[['T0', 'T1', 'T2'], 'industry'] = 'Chips'       # too few peers
    ov = sc.overview(f, '6m', ['T0'], 'industry')
    assert set(ov['name']) == {'Software', 'Power'}
    assert ov.set_index('name').loc['Software', ['n', 'sector']].tolist() == [7, 'Technology']
    h = sc.held_table(f, ['T0', 'T5', 'U1'], '6m', 'industry')
    assert h['group'].to_dict() == {'T0': 'Technology', 'T5': 'Software', 'U1': 'Power'}


def test_load_never_writes(db):
    before = {p.name: p.read_bytes() for p in db.iterdir()}
    _load(db, ['MISSING'])
    assert before == {p.name: p.read_bytes() for p in db.iterdir()}


def test_figure_labels_and_rings(db):
    from tradinglib import sector_compare_page as page
    g = sc.compare(_load(db, ['OUT']), 'Technology')
    fig = page.figure(g, 'vol', 'valuation', {'T1': ['own']})
    m = fig.data[0].marker
    i = list(fig.data[0].text).index('<b>T1</b>')
    assert m.line.width[i] == 3 and sum(w == 3 for w in m.line.width) == 1
    assert fig.data[0].y[i] == pytest.approx(g.at['T1', 'excess']) and len(fig.data[0].x) == 11
    assert list(m.size) == sorted(m.size, reverse=True)             # small circles drawn last
    assert len(page.figure(g, 'valuation', 'quality', {}).data[0].x) == 10      # OUT has no rank
    # trail: below the circles, ends in the circle, not on the valuation axis
    f2 = page.figure(g, 'vol', 'valuation', {}, trail=['T1'], marked=['T1'])
    assert [d.mode for d in f2.data] == ['lines', 'markers+text', 'markers+text']
    assert list(f2.data[1].text) == ['3M', '1M']
    assert page.figure(g, 'vol', 'valuation', {}, trail=tuple(g.index)).data[1].mode == 'markers'
    assert list(f2.data[0].x[:3]) == pytest.approx([g.at['T1', c] for c in ('vol_b3', 'vol_b1', 'vol')])
    assert list(f2.data[0].y[:3]) == pytest.approx([g.at['T1', c] for c in ('excess_b3', 'excess_b1', 'excess')])
    assert len(page.figure(g, 'valuation', 'vol', {}, trail=['T1']).data) == 1
    big = pd.concat([g] * 6)
    big.index = [f'X{k}' for k in range(len(big))]
    assert len(page.labelled(big, ['X30'])) < 25 and 'X30' in page.labelled(big, ['X30'])


def test_ev_ebitda_view(db):
    from tradinglib import sector_compare_page as page
    g = sc.compare(_load(db, ['OUT']), 'Technology')
    g.loc['T2', 'ev_ebitda'] = -4.0                                  # negative EBITDA: no statement
    shown = page.plottable(g, 'ev')
    assert 'T2' not in shown.index and 'OUT' not in shown.index and len(shown) == 9
    fig = page.figure(g, 'ev', 'ret', {}, trail=['T1'])
    assert len(fig.data) == 1 and fig.layout.yaxis.type == 'log'     # no trail without history
    assert sorted(fig.data[0].y) == sorted(shown['ev_ebitda'])
    assert fig.layout.shapes[0].y0 == shown.loc[shown['member'], 'ev_ebitda'].median()
    i = list(fig.data[0].text).index(shown['p_ret'].idxmax())
    assert fig.data[0].marker.color[i] == min(fig.data[0].marker.color)   # strongest = blue end
    assert page.plottable(g.assign(sector=sc.FINANCIAL), 'ev').empty


def test_debt_view(db):
    con = sqlite3.connect(db / 'asset_info.db')
    con.execute('CREATE TABLE quality_scores (ticker, quality_score, quality_flags, net_debt_ebitda)')
    con.executemany('INSERT INTO quality_scores VALUES (?, 60, "", ?)',
                    [(f'T{i}', v) for i, v in enumerate([0.0, 1, 2, 3, 4, 5, 6, 1e9, None, 9])])
    con.commit()
    con.close()
    from tradinglib import sector_compare_page as page
    g = sc.compare(_load(db), 'Technology')
    assert g.at['T0', 'debt'] == 0 and g.loc[['T7', 'T8'], 'debt'].isna().all()   # 1e9: debt without EBITDA
    fig = page.figure(g, 'debt', 'ret', {}, trail=['T1'])
    assert len(fig.data) == 1 and len(fig.data[0].x) == 8 and fig.layout.yaxis.type == 'log'
    assert 'debt' in page._rows(g, {}).columns


def _app(tmp_path, body):
    script = tmp_path / 'app.py'
    script.write_text('from tradinglib import i18n\ni18n.load_language("de")\n' + body, encoding='utf-8')
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(script), default_timeout=90)


def test_page_renders_switches_and_hands_over(db, monkeypatch):
    monkeypatch.setenv('TradingDB', str(db))
    at = _app(db, 'from tradinglib import sector_compare_page as p\n'
                  'p._held = lambda s: {"T1": ["own"], "FUND": ["own"]}\n'
                  f'p.default_indices = lambda u, o: ["^T"]\np.render("x", {str(db)!r}, "EUR")\n').run()
    assert not at.exception, at.exception
    assert at.selectbox(key='sc_sector').options == ['Technology', 'Utilities']
    at.selectbox(key='sc_sector').select('Utilities').run()
    at.radio(key='sc_mode').set_value('valuation').run()
    # the labels of a keyed widget must not change: each axis has its own colour widget
    assert at.radio(key='sc_color_valuation').value == 'vol'
    at.radio(key='sc_color_valuation').set_value('quality').run()
    at.radio(key='sc_mode').set_value('ev').run()
    assert not at.exception and at.radio(key='sc_color_ev').value == 'quality'
    at.radio(key='sc_mode').set_value('debt').run()
    assert not at.exception, at.exception
    at.radio(key='sc_mode').set_value('vol').run()
    assert at.radio(key='sc_color_vol').value == 'quality'
    assert at.radio(key='sc_color_vol').options == ['Bewertung', 'Qualität']
    at.radio(key='sc_period').set_value('1m').run()
    assert not at.exception, at.exception
    assert at.selectbox(key='sc_sector').value == 'Utilities'
    assert any('FUND' in c.value for c in at.caption)
    for mode in ('all', 'off', 'pick'):
        at.radio(key='sc_trail').set_value(mode).run()
        assert not at.exception, (mode, at.exception)
    at.radio(key='sc_by').set_value('industry').run()
    assert not at.exception, at.exception
    assert at.selectbox(key='sc_industry').options == ['Power', 'Software']
    at.radio(key='sc_by').set_value('sector').run()
    at.selectbox(key='sc_sector').select('Utilities').run()
    at.button(key='sc_charts').click().run()
    assert at.session_state['_summary_preset']['label'] == 'Utilities'
    assert len(at.session_state['_summary_preset']['tickers']) == 6
    assert at.session_state['_nav_params'] == {'summary': 'true'}


def test_summary_sector_filter(db, monkeypatch):
    monkeypatch.setenv('TradingDB', str(db))
    import ast
    src = (ROOT / 'asset_analyzer.py').read_text(encoding='utf-8')
    fn = next(n for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.FunctionDef) and n.name == '_summary_sector_filter')
    fn.decorator_list = []
    at = _app(db, 'import streamlit as st\nfrom tradinglib.i18n import t\n' + ast.unparse(fn)
              + '\nst.text(_summary_sector_filter("T1, U1, T2, FUND"))\n').run()
    assert not at.exception, at.exception
    assert at.text[0].value == 'T1, U1, T2, FUND'
    at.selectbox(key='summary_sector').select('Technology').run()
    assert at.text[0].value == 'T1, T2'
    at.selectbox(key='summary_sector').select('').run()
    assert at.text[0].value == 'FUND'


def test_page_picks_up_a_changed_core_module():
    """The state after a hot reload: module gone from sys.modules, package attribute still old."""
    import subprocess
    code = ("import sys, tradinglib; import tradinglib.sector_compare as old; "
            "del sys.modules['tradinglib.sector_compare']; "
            "import tradinglib.sector_compare_page as page; assert page.sc is not old")
    r = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]


def test_texts_and_wiring():
    page = (ROOT / 'tradinglib' / 'sector_compare_page.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"""['"](sc\.[a-z0-9_]+)['"]""", page))
    keys -= {k for k in keys if k.endswith('_')}
    keys |= {f'sc.p_{p}' for p in sc.PERIODS} | {f'sc.issue_{i}' for i in sc.ISSUES}
    keys |= {f'sc.color_{c}' for c in ('vol', 'valuation', 'quality', 'ret')}
    keys |= {f'sc.axis_{a}' for a in ('vol', 'valuation', 'excess', 'ev_ebitda')}
    keys |= {f'sc.mode_{v}' for v in ('vol', 'valuation', 'ev', 'debt')} | {'sc.axis_debt'}
    keys |= {'sc.sector', 'sc.industry', 'sc.overview_sector', 'sc.overview_industry'}
    keys |= {f'sc.trail_{m}' for m in ('off', 'pick', 'all')}
    keys |= {'nav.sector_compare', 'page.sector_compare', 'summary.sector', 'summary.preset'}
    for lang in ('de', 'en'):
        d = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not keys - set(d), (lang, keys - set(d))
    from tradinglib import app_edition, system_config
    assert system_config.DEFAULT_SIDEBAR_ITEMS['sector_compare']
    assert 'sector_compare' in system_config.SIDEBAR_ITEM_LABEL_KEYS
    assert app_edition.active_route({'sector_compare': 'true'}) == 'sector_compare'
    assert (ROOT / 'HELP' / 'sector_compare_page.html').exists()
