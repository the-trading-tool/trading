"""One-time read-only links from Pushover alerts."""
import datetime as dt
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from tradinglib import share_links as sl
from tradinglib import signal_notifier as sn

T0 = dt.datetime(2026, 12, 2, 8, 0, 0)


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
    return tmp_path


def test_token_works_once(dbdir):
    tok = sl.create('kurt', 'SAP.DE', now=T0)
    assert sl.redeem(tok, now=T0 + dt.timedelta(minutes=5)) == {'username': 'kurt', 'ticker': 'SAP.DE'}
    assert sl.redeem(tok, now=T0 + dt.timedelta(minutes=6)) is None


def test_token_expires(dbdir):
    tok = sl.create('kurt', 'SAP.DE', now=T0)
    assert sl.redeem(tok, now=T0 + dt.timedelta(hours=sl.TTL_HOURS, seconds=1)) is None
    tok = sl.create('kurt', 'SAP.DE', now=T0)
    assert sl.redeem(tok, now=T0 + dt.timedelta(hours=sl.TTL_HOURS)) is not None


def test_unknown_or_empty_token(dbdir):
    sl.create('kurt', 'SAP.DE', now=T0)
    assert sl.redeem('nope', now=T0) is None
    assert sl.redeem('', now=T0) is None and sl.peek('') == ''


def test_only_the_hash_is_stored(dbdir):
    tok = sl.create('kurt', 'AAPL', now=T0)
    with sqlite3.connect(dbdir / sl.DB_NAME) as conn:
        stored = conn.execute('SELECT token_hash FROM share_links').fetchone()[0]
    assert tok not in stored and stored == sl._hash(tok)
    assert len(tok) >= 32


def test_peek_does_not_use_the_token(dbdir):
    tok = sl.create('kurt', 'AAPL', now=T0)
    assert sl.peek(tok) == 'AAPL'
    assert sl.redeem(tok, now=T0) is not None


def test_old_rows_are_purged(dbdir):
    sl.create('kurt', 'OLD', now=T0 - dt.timedelta(days=sl.PURGE_DAYS + 2))
    sl.create('kurt', 'NEW', now=T0)
    with sqlite3.connect(dbdir / sl.DB_NAME) as conn:
        assert [r[0] for r in conn.execute('SELECT ticker FROM share_links')] == ['NEW']


def test_switch_default_off(dbdir):
    assert sl.enabled() is False
    sl.set_enabled(True)
    assert sl.enabled() is True
    sl.set_enabled(False)
    assert sl.enabled() is False


def test_share_url():
    assert sl.share_url('https://t.x/?dashboard=true', 'abc') == 'https://t.x/?shared=abc'
    assert sl.share_url('', 'abc') == '' and sl.share_url('https://t.x', '') == ''


class _Notifier:
    def __init__(self, send=True):
        self.data, self.sent, self._send = {}, [], send

    def _should_send(self, key, price, date):
        return self._send

    def send_notification(self, **kw):
        if not self._send:
            return False
        self.sent.append(kw)
        return True


def _patch(monkeypatch):
    monkeypatch.setattr(sn, '_load_sim', lambda *a, **k: {})
    monkeypatch.setattr(sn, '_load_ai_text', lambda *a, **k: '')


def test_push_carries_a_redeemable_one_time_link(dbdir, monkeypatch):
    _patch(monkeypatch)
    n = _Notifier()
    buys = pd.DataFrame([{'ticker': 'AAPL', 'buyDate': '2026-12-01', 'buyPrice': 1.0}])
    sells = pd.DataFrame([{'ticker': 'MSFT', 'sellDate': '2026-12-01', 'sellPrice': 2.0}])
    sn._send_buys(buys, n, 'EUR', False, 'https://t.x', 'kurt')
    sn._send_sells(sells, n, False, 'https://t.x', 'kurt')
    tokens = [s['url'].split('?shared=', 1)[1] for s in n.sent]
    assert all(s['url'].startswith('https://t.x/?shared=') for s in n.sent)
    assert sl.redeem(tokens[0]) == {'username': 'kurt', 'ticker': 'AAPL'}
    assert sl.redeem(tokens[1]) == {'username': 'kurt', 'ticker': 'MSFT'}


def test_skipped_push_creates_no_token(dbdir, monkeypatch):
    _patch(monkeypatch)
    sn._send_buys(pd.DataFrame([{'ticker': 'AAPL', 'buyDate': '2026-12-01', 'buyPrice': 1.0}]),
                  _Notifier(send=False), 'EUR', False, 'https://t.x', 'kurt')
    assert not (dbdir / sl.DB_NAME).exists() or sqlite3.connect(
        dbdir / sl.DB_NAME).execute('SELECT COUNT(*) FROM share_links').fetchone()[0] == 0


def test_switch_off_keeps_the_plain_link(dbdir, monkeypatch):
    _patch(monkeypatch)
    n = _Notifier()
    sn._send_buys(pd.DataFrame([{'ticker': 'AAPL', 'buyDate': '2026-12-01', 'buyPrice': 1.0}]),
                  n, 'EUR', False, 'https://t.x', None)
    assert n.sent[0]['url'] == 'https://t.x/?asset=true&symbol=AAPL&details=true'
