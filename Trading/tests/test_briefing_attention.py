"""Briefing: only what changed (attention), index/sector figures, retention."""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pandas as pd
import pytest

from tradinglib import briefing as b
from test_briefing import LANG, LOCALES, _payload, dbdir  # noqa: F401  (fixture)


def _att_payload(findings=(), d1=0.5, vol=0.2, near=(), events=(), positions=('AAA', 'BBB')):
    p = _payload(1000.0, findings=findings, positions=positions)
    for pos in p['depots']['own']['positions']:
        pos['d1'], pos['vol'] = d1, vol
    p['trails']['near'] = list(near)
    p['events'] = list(events)
    return p


def _rep(day, payload):
    return {'date': day, 'payload': payload}


def test_first_report_shows_every_issue():
    att = b.attention(_att_payload([('check', 'stop_breached', 'AAA')]), None, '2026-12-02')['own']
    assert [x['ticker'] for x in att['new']] == ['AAA'] and att['quiet'] == ['BBB']
    assert att['state']['AAA'] == {'rules': ['stop_breached'], 'since': '2026-12-02',
                                   'shown': '2026-12-02'}


def test_unchanged_issue_is_quiet_then_reminded_after_five_trading_days():
    f = [('check', 'stop_breached', 'AAA')]
    day1 = _att_payload(f)
    day1['attention'] = b.attention(day1, None, '2026-12-01')            # Tue: shown (new)
    day2 = _att_payload(f)
    att2 = b.attention(day2, _rep('2026-12-01', day1), '2026-12-02')     # Wed: unchanged
    assert att2['own']['new'] == [] and att2['own']['reminder'] == []
    assert 'AAA' in att2['own']['quiet'] and att2['own']['state']['AAA']['since'] == '2026-12-01'
    day2['attention'] = att2
    day3 = _att_payload(f)
    att3 = b.attention(day3, _rep('2026-12-02', day2), '2026-12-08')     # next Tue: 5 trading days
    rem = att3['own']['reminder']
    assert [x['ticker'] for x in rem] == ['AAA'] and rem[0]['since'] == '2026-12-01'
    assert att3['own']['state']['AAA']['shown'] == '2026-12-08'
    att4 = b.attention(day3, _rep('2026-12-02', day2), '2026-12-05')     # only 3 trading days
    assert att4['own']['reminder'] == []


def test_new_rule_move_event_resolved_opened():
    prev = _att_payload([('check', 'stop_breached', 'AAA'), ('note', 'vol_band', 'BBB')])
    prev['attention'] = b.attention(prev, None, '2026-12-01')
    cur = _att_payload([('check', 'stop_breached', 'AAA'), ('check', 'position_weight', 'AAA')],
                       near=['CCC'], positions=('AAA', 'BBB', 'CCC'),
                       events=[{'date': '2026-12-04', 'kind': 'earnings', 'ticker': 'BBB'},
                               {'date': '2026-12-20', 'kind': 'ex_div', 'ticker': 'AAA'}])
    cur['depots']['own']['positions'][1]['d1'] = 4.0       # BBB: 4 % > 2 x 0.2/sqrt(252) = 2.5 %
    att = b.attention(cur, _rep('2026-12-01', prev), '2026-12-02')['own']
    new = {x['ticker']: {r['code'] for r in x['reasons']} for x in att['new']}
    assert new == {'AAA': {'position_weight'}, 'BBB': {'move', 'event'},
                   'CCC': {'opened', 'trail_near'}}
    assert att['resolved'] == [{'ticker': 'BBB', 'rules': ['vol_band']}]


def test_move_limit():
    assert b._move_limit({'vol': 0.2}) == pytest.approx(2 * 0.2 / 252 ** 0.5 * 100)
    assert b._move_limit({'vol': 0.05}) == b.MOVE_FLOOR
    assert b._move_limit({'vol': None}) == b.MOVE_FALLBACK


def test_daily_push_names_only_changes_but_keeps_counts():
    p = _att_payload([('check', 'stop_breached', 'AAA')])
    p['trails']['breached'] = ['AAA', 'OLD1', 'OLD2']
    p['attention'] = {'own': {'new': [{'ticker': 'AAA', 'reasons': [{'code': 'stop_breached'}]}],
                              'reminder': [{'ticker': 'OLD1'}], 'resolved': [], 'quiet': ['OLD2']},
                      'multi': {}}
    _, text = b.build_push({'date': '2026-12-02', 'kind': 'daily', 'payload': p}, LANG)
    assert 'Stops: 3 gerissen, 0 nah – neu: AAA' in text
    assert 'Neu/geändert: AAA (Stop gerissen)' in text and 'Erinnerung: OLD1' in text
    assert 'OLD2' not in text
    p['attention'] = {'own': {'new': [], 'reminder': [], 'resolved': [], 'quiet': ['AAA']}}
    _, text = b.build_push({'date': '2026-12-02', 'kind': 'daily', 'payload': p}, LANG)
    assert 'Keine wichtigen Veränderungen im Depot.' in text


def test_weekly_push_and_payload_show_everything(dbdir, monkeypatch):
    monkeypatch.setattr(b, 'collect', lambda *a, **k: _att_payload([('check', 'stop_breached', 'AAA')]))
    rep = b.run('kurt', kind='weekly', today='2026-12-05', ai=False, notify=False)
    assert rep['payload']['attention'] is None
    assert 'Stops: 1 gerissen, 0 nah: AAA' in rep['push_text']


def test_index_figures():
    idx = pd.bdate_range('2025-01-01', periods=300)
    s = pd.Series(range(100, 400), index=idx, dtype=float)
    f = b.index_figures(pd.DataFrame({'Close': s}))
    assert f['close'] == 399.0 and f['d1'] == pytest.approx((399 / 398 - 1) * 100)
    prev_year_last = s[s.index.year == 2025].iloc[-1]
    assert f['ytd'] == pytest.approx((399 / prev_year_last - 1) * 100)
    assert f['from_high'] == 0.0 and f['vs_sma200'] > 0
    assert b.index_figures(pd.DataFrame()) is None


def test_index_line_in_push():
    p = _payload()
    p['indices'] = [{'ticker': '^GDAXI', 'name': 'DAX', 'd1': 0.4, 'd5': 1.5},
                    {'ticker': '^SPX', 'name': 'S&P 500', 'd1': -0.2, 'd5': 0.8}]
    _, text = b.build_push({'date': '2026-12-02', 'kind': 'daily', 'payload': p}, LANG)
    assert 'Indizes: DAX +0.4 %, S&P 500 -0.2 %' in text
    _, text = b.build_push({'date': '2026-12-05', 'kind': 'weekly', 'payload': p}, LANG)
    assert 'Indizes: DAX +1.5 %, S&P 500 +0.8 %' in text


def test_sector_table_weights():
    sectors = {k: [{'sector': 'Technology', 'etf': 'XLK', 'ret': 2.0}] for k in ('1d', '1w', '1m', '3m')}
    depots = {'own': {'total': 200.0, 'positions': [
        {'ticker': 'A', 'sector': 'Technology', 'value': 150.0},
        {'ticker': 'B', 'sector': 'Energy', 'value': 50.0}]}}
    rows = {r['sector']: r for r in b.sector_table(sectors, depots)}
    assert rows['Technology']['w_own'] == 75.0 and rows['Energy']['w_own'] == 25.0
    assert rows['Technology']['1d'] == 2.0 and rows['Utilities']['w_own'] == 0.0
    assert rows['Technology']['w_multi'] is None


def test_prune_keeps_weekly_and_recent_daily(dbdir):
    for day in ('2026-11-02', '2026-11-03', '2026-11-16', '2026-11-30', '2026-12-01'):
        b.save({'date': day, 'kind': 'daily', 'created': 'x', 'payload': {}})
    b.save({'date': '2026-11-07', 'kind': 'weekly', 'created': 'x', 'payload': {}})
    n = b.prune('database', '2026-12-02')
    left = set(map(tuple, b.archive()[['date', 'kind']].values))
    # 02./03.11. covered by the weekly report of 07.11.; 16.11. has none -> kept
    assert n == 2 and ('2026-11-07', 'weekly') in left and ('2026-11-16', 'daily') in left
    assert ('2026-11-02', 'daily') not in left and ('2026-12-01', 'daily') in left


def test_all_page_and_push_keys_exist():
    src = ''.join((Path(b.__file__).parent / f).read_text(encoding='utf-8')
                  for f in ('briefing.py', 'briefing_page.py'))
    keys = set(re.findall(r"['\"](brief\.[a-z_0-9]+)['\"]", src))
    keys |= {f'brief.r_{r}' for r in ('stop_breached', 'trail_near', 'opened', 'vol_band', 'risk_share',
                                       'position_weight', 'sell_signal', 'surprise', 'quality_flags')}
    keys |= {f'brief.month_{m}' for m in range(1, 13)} | {f'brief.wd_{d}' for d in range(7)}
    keys |= {f'brief.src_{s}' for s in b.SOURCES} | {f'brief.kind_{k}' for k in b.KINDS}
    keys |= {f'brief.win_{w}' for w in b.SECTOR_WINDOWS}
    keys.discard('brief.r_')
    for lang in ('de', 'en'):
        d = json.loads((LOCALES / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in d)
        assert not missing, (lang, missing)


def test_event_counts_only_when_it_enters_the_window():
    ev = [{'date': '2026-12-04', 'kind': 'earnings', 'ticker': 'BBB'}]
    prev = _att_payload(events=ev)
    att = b.attention(_att_payload(events=ev), _rep('2026-12-01', prev), '2026-12-02')['own']
    assert att['new'] == []                       # already within the window yesterday
    prev_far = _att_payload(events=ev)
    att = b.attention(_att_payload(events=ev), _rep('2026-11-27', prev_far), '2026-12-02')['own']
    assert [x['ticker'] for x in att['new']] == ['BBB']   # 04.12. was outside 27.11. + 3 days
