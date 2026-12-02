"""Morning briefing: archive, comparison, push text, run flow and page."""
import datetime as dt
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from tradinglib import briefing as b

LOCALES = Path(__file__).resolve().parent.parent / 'locales'
LANG = json.loads((LOCALES / 'de.json').read_text(encoding='utf-8'))


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
        conn.execute("INSERT INTO config VALUES ('_app:asset_viewer_url', '\"http://pi:8080\"')")
    return tmp_path


def _depot(total, findings=(), positions=('AAA',), d1=1.0):
    return {'source': 'own', 'n': len(positions), 'total': total, 'day_abs': 10.0, 'day_pct': d1,
            'week_abs': 20.0, 'week_pct': 2.0, 'profile': 'Ausgewogen',
            'positions': [{'ticker': t, 'name': t, 'value': total / len(positions), 'd1': d1, 'd5': 2.0,
                           'weight': 100 / len(positions), 'gain_pct': 5.0} for t in positions],
            'findings': [{'level': lv, 'rule': r, 'ticker': tk, 'text': f'{tk} {r}'}
                         for lv, r, tk in findings]}


def _payload(total=1000.0, findings=(), sectors=('Energy', 'Tech', 'Health'), verdict='neutral',
             positions=('AAA',)):
    return {'currency': 'EUR', 'language': 'de', 'errors': {},
            'depots': {'own': _depot(total, findings, positions), 'multi': {'source': 'multi', 'n': 0}},
            'trails': {'mult': 2.5, 'rows': [], 'breached': ['AAA'], 'near': [], 'no_price': [],
                       'fx_failed': []},
            'market': {'ticker': '^GDAXI', 'verdict': verdict, 'fg_score': 40.0},
            'sectors': {k: [{'sector': s, 'etf': s, 'ret': 5.0 - i} for i, s in enumerate(sectors)]
                        for k in b.SECTOR_WINDOWS},
            'trend': {'rows': [{'ticker': 'TTT'}], 'n': 1},
            'events': [{'date': '2026-12-05', 'kind': 'earnings', 'ticker': 'AAA', 'name': 'A',
                        'estimate': False, 'agm': False}],
            'news': []}


def test_archive_roundtrip_and_previous(dbdir):
    for day, total in (('2026-11-25', 900.0), ('2026-12-01', 950.0), ('2026-12-02', 1000.0)):
        b.save({'date': day, 'kind': 'daily', 'created': day, 'payload': _payload(total)})
    b.save({'date': '2026-11-28', 'kind': 'weekly', 'created': 'x', 'payload': _payload(1.0)})
    assert b.load('2026-12-02')['payload']['depots']['own']['total'] == 1000.0
    assert b.previous('2026-12-02', 'daily', at_least_days=1)['date'] == '2026-12-01'
    assert b.previous('2026-12-02', 'daily', at_least_days=7)['date'] == '2026-11-25'
    arch = b.archive()
    assert list(arch['date'])[:2] == ['2026-12-02', '2026-12-01'] and 'weekly' in set(arch['kind'])
    assert b.load('2030-01-01') is None


def test_clean_makes_json_safe():
    import numpy as np
    out = b._clean({'a': np.float64('nan'), 'b': np.int64(3), 'c': pd.Timestamp('2026-12-02'),
                    'd': [np.float32(1.5)], 'e': float('inf')})
    assert out == {'a': None, 'b': 3, 'c': '2026-12-02 00:00:00', 'd': [1.5], 'e': None}
    json.dumps(out)


def test_compare_reports_new_and_resolved_findings_sectors_verdict():
    prev = {'date': '2026-12-01', 'payload': _payload(
        900.0, findings=[('check', 'stop_breached', 'AAA'), ('note', 'vol_band', 'BBB')],
        sectors=('Energy', 'Tech', 'Health'), verdict='neutral', positions=('AAA', 'OLD'))}
    cur = _payload(1000.0, findings=[('check', 'stop_breached', 'AAA'), ('check', 'position_weight', 'AAA'),
                                     ('data', 'stale', 'X')],
                   sectors=('Utilities', 'Energy', 'Tech'), verdict='risk_off', positions=('AAA', 'NEW'))
    ch = b.compare(cur, prev)
    own = ch['own']
    assert own['value_abs'] == 100.0 and round(own['value_pct'], 2) == 11.11
    assert [f['rule'] for f in own['new_findings']] == ['position_weight']   # data findings ignored
    assert own['resolved'] == ['vol_band:BBB']
    assert own['opened'] == ['NEW'] and own['closed'] == ['OLD']
    assert ch['sectors']['1m'] == {'in': ['Utilities'], 'out': ['Health']}
    assert ch['verdict'] == {'from': 'neutral', 'to': 'risk_off'}
    assert b.compare(cur, None) == {}


def test_push_is_short_and_has_the_essentials():
    rep = {'date': '2026-12-02', 'kind': 'daily', 'payload': _payload(
        12345.0, findings=[('check', 'position_weight', 'AAA')]), 'ai_text': 'Wort ' * 400}
    title, text = b.build_push(rep, LANG, 'http://x')
    assert title == 'Briefing 02.12.'
    assert len(text) <= b.MAX_PUSH
    assert 'Eigenes Depot (Scalable): 12,345 EUR (+1.0 % Tag)' in text
    assert 'Stops: 1 gerissen, 0 nah: AAA' in text and 'Prüfen: 1' in text
    assert 'Termine: 05.12. AAA' in text and text.rstrip().endswith('…')
    title, _ = b.build_push({**rep, 'kind': 'weekly'}, LANG)
    assert title == 'Wochenbericht KW 49'


def test_prompt_rules():
    rep = {'date': '2026-12-02', 'kind': 'daily',
           'payload': _payload(findings=[('check', 'position_weight', 'AAA')])}
    p = b.build_prompt(rep, 'en')
    assert 'KEINE neuen Kauf' in p and 'Sprache: English' in p
    assert 'keine Prognose' in p and 'kein Kaufsignal' in p
    assert '[check] AAA: AAA position_weight' in p


def test_events_block_window_and_agm_hint(dbdir):
    t0 = dt.datetime(2026, 12, 2)

    def ts(days):
        return (t0 + dt.timedelta(days=days)).timestamp()
    with sqlite3.connect(dbdir / 'asset_info.db') as conn:
        conn.execute('CREATE TABLE asset_info (ticker TEXT, longName TEXT, earningsTimestampStart REAL, '
                     'isEarningsDateEstimate INTEGER, exDividendDate REAL, dividendRate REAL)')
        conn.executemany('INSERT INTO asset_info VALUES (?,?,?,?,?,?)', [
            ('SAP.DE', 'SAP', ts(30), 0, ts(3), 2.2),        # earnings too far, ex-div inside
            ('AAPL', 'Apple', ts(5), 1, ts(-2), 1.0),        # earnings inside (estimate)
            ('XXX', 'X', None, 0, None, None)])
    ev = b.events_block(['SAP.DE', 'AAPL', 'XXX'], 'database', '2026-12-02')
    assert [(e['ticker'], e['kind']) for e in ev] == [('SAP.DE', 'ex_div'), ('AAPL', 'earnings')]
    assert ev[0]['agm'] is True and ev[1]['estimate'] is True


class _AI:
    def __init__(self):
        self.prompts = []

    def run_question(self, q, max_tokens=0):
        self.prompts.append(q)
        return 'Kurzfassung.'


class _Push:
    def __init__(self, ok=True):
        self.data, self.sent, self.ok = {}, [], ok

    def send_notification(self, **kw):
        self.sent.append(kw)
        return self.ok


def test_run_archives_sends_once_and_links_the_page(dbdir, monkeypatch):
    monkeypatch.setattr(b, 'collect', lambda *a, **k: _payload(1000.0))
    ai, push = _AI(), _Push()
    rep = b.run('kurt', today='2026-12-02', ai_client=ai, notifier=push)
    assert rep['sent'] and rep['ai_text'] == 'Kurzfassung.' and len(ai.prompts) == 1
    assert push.sent[0]['url'] == 'http://pi:8080/?briefing=true&date=2026-12-02&kind=daily'
    assert push.sent[0]['title'] == 'Briefing 02.12.'
    stored = b.load('2026-12-02')
    assert stored['sent'] and stored['ai_text'] == 'Kurzfassung.'
    # second run the same day: nothing is computed or sent again
    monkeypatch.setattr(b, 'collect', lambda *a, **k: pytest.fail('recomputed'))
    b.run('kurt', today='2026-12-02', ai_client=ai, notifier=push)
    assert len(push.sent) == 1


def test_run_dry_and_failed_push_stay_unsent(dbdir, monkeypatch):
    monkeypatch.setattr(b, 'collect', lambda *a, **k: _payload(1000.0))
    b.run('kurt', today='2026-12-03', ai=False, notify=False)
    assert b.load('2026-12-03')['sent'] is False
    push = _Push(ok=False)
    b.run('kurt', today='2026-12-03', ai=False, notifier=push)
    assert len(push.sent) == 1 and b.load('2026-12-03')['sent'] is False


def test_run_compares_with_yesterday_and_last_week(dbdir, monkeypatch):
    b.save({'date': '2026-11-25', 'kind': 'daily', 'created': 'x', 'payload': _payload(800.0)})
    b.save({'date': '2026-12-01', 'kind': 'daily', 'created': 'x', 'payload': _payload(950.0)})
    monkeypatch.setattr(b, 'collect', lambda *a, **k: _payload(1000.0))
    rep = b.run('kurt', today='2026-12-02', ai=False, notify=False)
    p = rep['payload']
    assert p['changes_day']['base_date'] == '2026-12-01' and p['changes_day']['own']['value_abs'] == 50.0
    assert p['changes_week']['base_date'] == '2026-11-25' and p['changes_week']['own']['value_abs'] == 200.0


def test_failing_block_is_recorded_not_fatal(dbdir, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('no data')
    for name in ('trails_block', 'depot_block', 'market_block', 'sectors_block', 'trend_block',
                 'events_block', 'news_block'):
        monkeypatch.setattr(b, name, boom)
    p = b.collect('kurt', 'database', '2026-12-02')
    assert set(p['errors']) >= {'trails', 'depot_own', 'depot_multi', 'market', 'sectors', 'trend'}
    assert p['depots']['own'] == {'source': 'own', 'n': 0}


def test_page_renders_archive_and_calendar(dbdir):
    from streamlit.testing.v1 import AppTest
    b.save({'date': '2026-12-02', 'kind': 'daily', 'created': '2026-12-02T07:30:00',
            'payload': _payload(1000.0, findings=[('check', 'position_weight', 'AAA')]),
            'ai_text': 'KI-Text'})
    script = (dbdir / 'app.py')
    script.write_text(
        'from tradinglib import i18n, briefing_page\n'
        'i18n.load_language("de")\n'
        'briefing_page.render("kurt", "database", date="2026-12-02", kind="daily", is_admin=True)\n',
        encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception
    assert any('Briefing vom 02.12.2026' in s.value for s in at.subheader)
    assert any(i.value == 'KI-Text' for i in at.info)
    day_buttons = [x for x in at.button if x.label == '2']
    assert day_buttons and not day_buttons[0].disabled
    assert [x for x in at.button if x.label == '3'][0].disabled
