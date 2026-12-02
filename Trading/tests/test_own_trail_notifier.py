"""Daily trailing-stop message for the own depot."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from tradinglib import own_trades_analysis as ota
from tradinglib import own_trail_notifier as otn


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
    sqlite3.connect(tmp_path / 'trades.db').close()
    return tmp_path


def _patch_market(monkeypatch, prices, atr=2.0, positions=None):
    positions = positions or [{'ticker': tk, 'avg_price': 100.0, 'shares': 1} for tk in prices]
    monkeypatch.setattr(ota, '_get_open_positions_for_trails', lambda db_path='database': positions)
    monkeypatch.setattr(ota, '_get_current_price', lambda tk, db_path='database': prices[tk])
    monkeypatch.setattr(ota, '_get_atr_for_own_trades', lambda tk, db_path='database': (atr, 'EUR'))
    monkeypatch.setattr(ota, '_native_currency_from_info', lambda tk, db_path='database': 'EUR')


def test_update_trails_stop_rises_with_the_high_water_mark(dbdir, monkeypatch):
    prices = {'AAA': 110.0}
    _patch_market(monkeypatch, prices)
    res = ota.update_trails(atr_mult=2.5)
    assert res['updated'] == ['AAA']
    row = ota.load_trails().iloc[0]
    assert row['high_water_mark'] == 110.0 and row['trail_stop'] == 105.0   # 110 - 2.5 x 2
    prices['AAA'] = 104.0                        # falls below the stop, mark stays
    ota.update_trails(atr_mult=2.5)
    row = ota.load_trails().iloc[0]
    assert row['high_water_mark'] == 110.0 and row['trail_stop'] == 105.0
    assert row['breached'] == 1 and row['dist_to_trail'] < 0


def test_update_trails_reports_missing_prices(dbdir, monkeypatch):
    _patch_market(monkeypatch, {'AAA': 0.0, 'BBB': 100.0})
    res = ota.update_trails()
    assert res['no_price'] == ['AAA'] and res['updated'] == ['BBB']


def test_trail_atr_mult_setting():
    class Cfg:
        def __init__(self, v):
            self.v = v

        def get_value(self, key, default=None):
            return self.v
    assert ota.trail_atr_mult(None) == 2.5
    assert ota.trail_atr_mult(Cfg(3.0)) == 3.0
    assert ota.trail_atr_mult(Cfg('abc')) == 2.5
    assert ota.trail_atr_mult(Cfg(50)) == 2.5


def _trails(rows):
    return pd.DataFrame(rows, columns=['ticker', 'last_price', 'trail_stop', 'breached',
                                       'dist_to_trail'])


def test_message_orders_breached_near_rest():
    df = _trails([('OK1', 120, 100, 0, 20.0), ('NEAR', 102, 100, 0, 2.0),
                  ('HIT', 95, 100, 1, -5.0), ('OK2', 110, 100, 0, 10.0)])
    title, text, counts = otn.build_message(df, 2.5, 'EUR', no_price=['X'])
    assert title == 'Trailing Stops (2.5 ATR)'
    lines = text.splitlines()
    assert lines[0].startswith('🔴 Stop gerissen (1), Kurs ≤ Stop EUR') and lines[1].startswith('HIT 95.00 ≤ 100.00')
    assert lines[2].startswith('🟠') and lines[3].startswith('NEAR 102.00 / 100.00')
    assert lines[4].startswith('🟢 2 Position(en)') and 'knappster OK2 +10.0 %' in lines[4]
    assert lines[5] == 'Kein Kurs: X'
    assert counts == {'breached': 1, 'near': 1, 'ok': 2, 'n': 4, 'first': 'HIT'}


def test_message_stays_within_pushover_limit():
    df = _trails([(f'T{i:03d}', 90, 100, 1, -10.0) for i in range(80)])
    _, text, _ = otn.build_message(df, 2.5)
    assert len(text) <= 1024 and 'weitere Zeile' in text


class _Notifier:
    """Stand-in for PushoverNotifier; the dedup state persists like its JSON file."""
    sent = []
    store = {}

    def __init__(self, storage_file=''):
        self.data = _Notifier.store

    def send_notification(self, **kw):
        if kw['ticker'] in self.data:
            return False
        self.data[kw['ticker']] = 1
        _Notifier.sent.append(kw)
        return True


def test_run_uses_the_user_setting_and_sends(dbdir, monkeypatch):
    import tradinglib.pushover_notifier as pn
    _patch_market(monkeypatch, {'AAA': 110.0})
    monkeypatch.setattr(pn, 'PushoverNotifier', _Notifier)
    _Notifier.sent = []
    _Notifier.store.clear()
    with sqlite3.connect(dbdir / 'config.db') as conn:
        conn.execute("INSERT INTO config VALUES ('kurt:own_trail_atr_mult', '3.0')")
        conn.execute("INSERT INTO config VALUES ('_app:asset_viewer_url', '\"https://t.x\"')")
    res = otn.run('kurt', today='2026-12-03')
    assert res['mult'] == 3.0 and res['sent']
    assert ota.load_trails().iloc[0]['trail_stop'] == 104.0          # 110 - 3 x 2
    sent = _Notifier.sent[0]
    assert sent['url'] == 'https://t.x/?symbol=AAA'
    assert sent['url_title'] == 'Asset Viewer: AAA' and sent['html'] is True
    assert '<a href="https://t.x/?symbol=AAA">AAA</a>' in sent['message']
    assert sent['ticker'] == 'OWN_TRAILS_2026-12-03'
    # a second run on the same day sends nothing
    assert not otn.run('kurt', today='2026-12-03')['sent'] and len(_Notifier.sent) == 1
    # /mult overrides the setting; /dry sends nothing
    res = otn.run('kurt', atr_mult=2.0, notify=False, today='2026-12-04')
    assert res['mult'] == 2.0 and not res['sent'] and len(_Notifier.sent) == 1


def test_links_in_text_and_html_escaping():
    df = _trails([('HIT', 95, 100, 1, -5.0), ('NEAR', 102, 100, 0, 2.0), ('OK', 120, 100, 0, 20.0)])
    _, text, counts = otn.build_message(df, 2.5, link=lambda t: f'https://t.x/?s={t}&a=1')
    assert counts['first'] == 'HIT'
    assert '<a href="https://t.x/?s=HIT&amp;a=1">HIT</a>' in text
    assert 'Nah am Stop (&lt; 3 %)' in text            # a bare "<" would break the HTML
    assert 'knappster <a href="https://t.x/?s=OK&amp;a=1">OK</a>' in text


def test_one_time_links_when_enabled(dbdir, monkeypatch):
    from tradinglib import share_links as sl
    import tradinglib.pushover_notifier as pn
    _patch_market(monkeypatch, {'AAA': 110.0, 'BBB': 120.0})
    monkeypatch.setattr(pn, 'PushoverNotifier', _Notifier)
    _Notifier.sent = []
    _Notifier.store.clear()
    with sqlite3.connect(dbdir / 'config.db') as conn:
        conn.execute("INSERT INTO config VALUES ('_app:asset_viewer_url', '\"https://t.x\"')")
    sl.set_enabled(True)
    assert otn.run('kurt', today='2026-12-05')['sent']
    sent = _Notifier.sent[0]
    token = sent['url'].split('?shared=', 1)[1]
    assert sl.redeem(token)['ticker'] == sent['url_title'].split(': ', 1)[1]


def test_implausible_high_water_mark_is_dropped(dbdir, monkeypatch):
    """CNA.L: a mark of 148.50 stored in EUR against a price of 1.86 EUR (pence)."""
    _patch_market(monkeypatch, {'CNA.L': 1.86}, atr=0.05,
                  positions=[{'ticker': 'CNA.L', 'avg_price': 2.12, 'shares': 471}])
    ota.update_trails()
    with sqlite3.connect(dbdir / 'trades.db') as conn:
        conn.execute("UPDATE own_trades_trails SET high_water_mark = 148.5")
    ota.update_trails(atr_mult=2.5)
    row = ota.load_trails().iloc[0]
    assert row['high_water_mark'] == 2.12 and row['trail_stop'] == 1.995
    # a real high (here 30 % above entry) is kept
    with sqlite3.connect(dbdir / 'trades.db') as conn:
        conn.execute("UPDATE own_trades_trails SET high_water_mark = 2.75")
    ota.update_trails(atr_mult=2.5)
    assert ota.load_trails().iloc[0]['high_water_mark'] == 2.75


def test_all_lines_kept_links_added_by_urgency():
    df = _trails([(f'T{i:02d}', 90, 100, 1, -float(30 - i)) for i in range(20)])
    url = 'http://192.168.0.23:8080/?asset=true&symbol={}&details=true'
    _, text, _ = otn.build_message(df, 2.5, link=lambda t: url.format(t))
    lines = text.splitlines()
    assert len(lines) == 21 and len(text) <= otn.MAX_CHARS
    linked = [ln for ln in lines if '<a href' in ln]
    assert linked and lines[1].startswith('<a href') and not lines[-1].startswith('<a href')
    assert all(lines.index(ln) <= len(linked) for ln in linked)   # most urgent first


def test_rebuild_high_water_marks_from_history(dbdir, monkeypatch):
    import tradinglib.portfolio_analysis as pa
    with sqlite3.connect(dbdir / 'trades.db') as conn:
        conn.execute('CREATE TABLE trades (timestamp TEXT, action TEXT, ticker TEXT, '
                     'shares REAL, price REAL, value REAL)')
        conn.executemany('INSERT INTO trades VALUES (?,?,?,?,?,?)', [
            ('2026-03-02 10:00:00', 'buy', 'AAA', 10, 100.0, -1000.0),
            ('2026-05-04 10:00:00', 'sell', 'AAA', 10, 120.0, 1200.0),   # closed round trip
            ('2026-06-01 10:00:00', 'buy', 'AAA', 5, 90.0, -450.0)])
    idx = pd.to_datetime(['2026-04-01', '2026-06-01', '2026-07-01', '2026-08-01'])
    closes = pd.Series([200.0, 95.0, 130.0, 110.0], index=idx)   # 200 was before this position
    monkeypatch.setattr(pa, '_fetch_close_series_for_portfolio', lambda tk, db_path='database': closes)
    monkeypatch.setattr(ota, '_get_atr_for_own_trades', lambda tk, db_path='database': (2.0, 'EUR'))
    monkeypatch.setattr(ota, '_native_currency_from_info', lambda tk, db_path='database': 'EUR')
    monkeypatch.setattr(ota, '_get_current_price', lambda tk, db_path='database': 110.0)
    got = ota.rebuild_high_water_marks()
    assert got == {'AAA': (None, 130.0)}
    ota.update_trails(atr_mult=2.5)
    row = ota.load_trails().iloc[0]
    assert row['high_water_mark'] == 130.0 and row['trail_stop'] == 125.0 and row['breached'] == 1
