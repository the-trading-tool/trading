"""One-time links that open a read-only view of one asset without logging in.

Used by the Pushover buy/sell alerts (signal_notifier): each push carries a fresh
random token. Opening the link redeems the token -- once, within ``TTL_HOURS``
of sending -- and shows that single asset read-only; nothing else of the app is
reachable with it. Only a SHA-256 hash of the token is stored, so the database
alone does not reveal a usable link.

Storage: ``share_links.db`` (table ``share_links``) next to the other databases.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import secrets

from tradinglib import tools

logger = logging.getLogger(__name__)

DB_NAME = 'share_links.db'
TTL_HOURS = 24
PURGE_DAYS = 14
# App-wide switch (Admin > System > Pushover); off = pushes link to the normal,
# login-protected Asset Viewer.
ENABLED_KEY = '_app:share_links_enabled'

_SCHEMA = """CREATE TABLE IF NOT EXISTS share_links (
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL,
    ticker     TEXT NOT NULL,
    created    TEXT NOT NULL,
    expires    TEXT NOT NULL,
    used_at    TEXT
)"""


def _now(now=None) -> dt.datetime:
    return (now or dt.datetime.now()).replace(microsecond=0)


def _hash(token: str) -> str:
    return hashlib.sha256(str(token or '').encode('utf-8')).hexdigest()


def _conn(db_path: str):
    db = tools.Db_tools(db_path=db_path, database_name=DB_NAME)
    db.conn.execute(_SCHEMA)
    return db


def create(username: str, ticker: str, db_path: str = 'database',
           ttl_hours: float = TTL_HOURS, now=None) -> str:
    """New one-time token for *ticker*, shown with *username*'s chart settings."""
    token = secrets.token_urlsafe(24)
    t0 = _now(now)
    db = _conn(db_path)
    try:
        db.conn.execute(
            'INSERT INTO share_links (token_hash, username, ticker, created, expires) '
            'VALUES (?, ?, ?, ?, ?)',
            (_hash(token), str(username or ''), str(ticker),
             t0.isoformat(sep=' '), (t0 + dt.timedelta(hours=ttl_hours)).isoformat(sep=' ')))
        db.conn.execute('DELETE FROM share_links WHERE expires < ?',
                        ((t0 - dt.timedelta(days=PURGE_DAYS)).isoformat(sep=' '),))
        db.conn.commit()
    finally:
        db.conn.close()
    return token


def redeem(token: str, db_path: str = 'database', now=None) -> dict | None:
    """Use *token* once: ``{'username', 'ticker'}``, or None (unknown, used, expired).

    The UPDATE only matches an unused, unexpired row, so two requests racing for
    the same link cannot both succeed.
    """
    if not token:
        return None
    t0 = _now(now).isoformat(sep=' ')
    h = _hash(token)
    db = _conn(db_path)
    try:
        cur = db.conn.execute(
            'UPDATE share_links SET used_at = ? '
            'WHERE token_hash = ? AND used_at IS NULL AND expires >= ?', (t0, h, t0))
        db.conn.commit()
        if cur.rowcount != 1:
            return None
        row = db.conn.execute('SELECT username, ticker FROM share_links WHERE token_hash = ?',
                              (h,)).fetchone()
    finally:
        db.conn.close()
    return {'username': row[0], 'ticker': row[1]} if row else None


def peek(token: str, db_path: str = 'database') -> str:
    """Ticker of *token* without using it ('' if unknown) -- for logged-in users only."""
    if not token:
        return ''
    db = _conn(db_path)
    try:
        row = db.conn.execute('SELECT ticker FROM share_links WHERE token_hash = ?',
                              (_hash(token),)).fetchone()
    finally:
        db.conn.close()
    return row[0] if row else ''


def enabled(db_path: str = 'database') -> bool:
    """App-wide switch from config.db (default off)."""
    db = tools.Db_tools(db_path=db_path, database_name='config.db')
    try:
        row = db.conn.execute('SELECT value FROM config WHERE key = ?', (ENABLED_KEY,)).fetchone()
    except Exception:
        row = None
    finally:
        db.conn.close()
    return bool(row) and str(row[0]).strip().strip('"').lower() in ('true', '1', 'yes')


def set_enabled(value: bool, db_path: str = 'database') -> None:
    db = tools.Db_tools(db_path=db_path, database_name='config.db')
    try:
        db.conn.execute(
            'INSERT INTO config (key, value) VALUES (?, ?) '
            'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
            (ENABLED_KEY, 'true' if value else 'false'))
        db.conn.commit()
    finally:
        db.conn.close()


def share_url(base: str, token: str) -> str:
    """Link carrying *token* ('' without base)."""
    base = (base or '').strip()
    if not base or not token:
        return ''
    base = base.split('?', 1)[0].split('#', 1)[0].rstrip('/')
    return f'{base}/?shared={token}'
