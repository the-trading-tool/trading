"""Buy/sell pushes carry a link into the Asset Viewer; the base address is app-wide."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from tradinglib import signal_notifier as sn


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
    return tmp_path


def test_url_built_from_base():
    url = sn.asset_viewer_url('https://trading.example.com/', 'SAP.DE')
    assert url == 'https://trading.example.com/?asset=true&symbol=SAP.DE&details=true'
    # query/fragment of a copied address are dropped, symbols are encoded
    assert sn.asset_viewer_url('https://x.org/?dashboard=true#a', '^GDAXI') == \
        'https://x.org/?asset=true&symbol=%5EGDAXI&details=true'
    assert sn.asset_viewer_url('http://pi:8080', 'SI=F').endswith('symbol=SI%3DF&details=true')


def test_template_and_off():
    assert sn.asset_viewer_url('https://x.org/a?s={ticker}', 'BRK-B') == 'https://x.org/a?s=BRK-B'
    assert sn.asset_viewer_url('', 'AAPL') == ''
    assert sn.asset_viewer_url('https://x.org', '') == ''
    assert sn.asset_viewer_url('ftp://x.org', 'AAPL') == ''


def test_valid_base_url():
    assert sn.valid_base_url('') and sn.valid_base_url('  https://a.b ')
    assert sn.valid_base_url('HTTP://a.b')
    assert not sn.valid_base_url('trading.example.com')


def test_save_and_read_app_wide(dbdir):
    assert sn.asset_viewer_base() == ''
    sn.save_asset_viewer_base(' https://trading.example.com ')
    assert sn.asset_viewer_base() == 'https://trading.example.com'
    with sqlite3.connect(dbdir / 'config.db') as conn:
        keys = [r[0] for r in conn.execute('SELECT key FROM config')]
    assert keys == [sn.ASSET_LINK_KEY]                 # not stored per user
    sn.save_asset_viewer_base('')
    assert sn.asset_viewer_base() == ''


class _FakeNotifier:
    def __init__(self):
        self.data, self.sent = {}, []

    def send_notification(self, **kw):
        self.sent.append(kw)
        return True


def test_buy_and_sell_pushes_carry_the_link(monkeypatch):
    monkeypatch.setattr(sn, '_load_sim', lambda *a, **k: {})
    monkeypatch.setattr(sn, '_load_ai_text', lambda *a, **k: '')
    n = _FakeNotifier()
    buys = pd.DataFrame([{'ticker': 'AAPL', 'buyDate': '2026-12-01', 'buyPrice': 1.0}])
    sells = pd.DataFrame([{'ticker': 'MSFT', 'sellDate': '2026-12-01', 'sellPrice': 2.0}])
    assert sn._send_buys(buys, n, 'EUR', False, 'https://t.x') == 1
    assert sn._send_sells(sells, n, False, 'https://t.x') == 1
    assert n.sent[0]['url'] == 'https://t.x/?asset=true&symbol=AAPL&details=true'
    assert n.sent[0]['url_title'] == 'Asset Viewer: AAPL'
    # the dedup key of a sell is 'MSFT_sell', the link must use the plain symbol
    assert n.sent[1]['ticker'] == 'MSFT_sell' and 'symbol=MSFT&' in n.sent[1]['url']


def test_no_base_no_link(monkeypatch):
    monkeypatch.setattr(sn, '_load_sim', lambda *a, **k: {})
    monkeypatch.setattr(sn, '_load_ai_text', lambda *a, **k: '')
    n = _FakeNotifier()
    sn._send_buys(pd.DataFrame([{'ticker': 'AAPL', 'buyDate': '2026-12-01', 'buyPrice': 1.0}]),
                  n, 'EUR', False)
    assert n.sent[0]['url'] == ''
