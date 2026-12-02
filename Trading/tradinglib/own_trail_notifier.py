"""Daily Pushover summary of the ATR trailing stops on the own (Scalable) depot.

Recomputes the stops exactly like the Risk tab of Own Transactions
(``own_trades_analysis.update_trails``: high-water mark minus k x ATR, k per user,
default 2.5) and sends one message: breached stops first, then those close to
their stop, then a one-line summary of the rest. One message per day at most.

Entry point for the scheduler: ``notify_own_trails.py`` in the project root.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import logging

import pandas as pd

logger = logging.getLogger(__name__)

NEAR_PCT = 3.0          # "close to the stop": less than this much above it
MAX_CHARS = 1000        # Pushover limit is 1024 characters per message
_STORAGE = 'pushover_own_trails.json'


def _fmt(value, decimals: int = 2) -> str:
    try:
        return f'{float(value):,.{decimals}f}'
    except (TypeError, ValueError):
        return '–'


def build_message(trails: pd.DataFrame, atr_mult: float, currency: str = 'EUR',
                  no_price=(), fx_failed=(), near_pct: float = NEAR_PCT,
                  link=None) -> tuple[str, str, dict]:
    """(title, text, counts) for the stored trail rows of the open positions.

    *link(ticker) -> url* links tickers to the Asset Viewer; the text is then
    Pushover HTML (send with ``html=True``). Every line is kept; links are added in
    order of urgency for as long as the 1024-character limit allows, because each
    one costs ~80 characters. ``counts['first']`` is the most urgent ticker.
    """
    T = '\x00'                         # ticker placeholder inside a line

    df = trails.copy()
    breached = df[df['breached'] == 1].sort_values('dist_to_trail')
    rest = df[df['breached'] != 1]
    near = rest[rest['dist_to_trail'] < near_pct].sort_values('dist_to_trail')
    ok = rest[rest['dist_to_trail'] >= near_pct]
    counts = {'breached': len(breached), 'near': len(near), 'ok': len(ok), 'n': len(df)}
    order = pd.concat([breached, near, ok.sort_values('dist_to_trail')])
    counts['first'] = str(order.iloc[0]['ticker']) if len(order) else ''
    lt = '&lt;' if link else '<'

    title = f'Trailing Stops ({_fmt(atr_mult, 1)} ATR)'
    lines = []                          # (text with T, ticker or None)
    if len(breached):
        lines.append((f'🔴 Stop gerissen ({len(breached)}), Kurs ≤ Stop {currency}:', None))
        lines += [(f"{T} {_fmt(r.last_price)} ≤ {_fmt(r.trail_stop)} "
                   f"({_fmt(r.dist_to_trail, 1)} %)", r.ticker) for r in breached.itertuples()]
    if len(near):
        lines.append((f'🟠 Nah am Stop ({lt} {_fmt(near_pct, 0)} %), Kurs / Stop {currency}:', None))
        lines += [(f"{T} {_fmt(r.last_price)} / {_fmt(r.trail_stop)} "
                   f"(+{_fmt(r.dist_to_trail, 1)} %)", r.ticker) for r in near.itertuples()]
    if len(ok):
        lines.append((f'🟢 {len(ok)} Position(en) mit Abstand, Ø +{_fmt(ok["dist_to_trail"].mean(), 1)} %, '
                      f'knappster {T} +{_fmt(ok["dist_to_trail"].min(), 1)} %',
                      ok.sort_values('dist_to_trail').iloc[0].ticker))
    if not len(df):
        lines.append(('Keine offenen Positionen mit Trailing Stop.', None))
    if no_price:
        lines.append(('Kein Kurs: ' + ', '.join(no_price), None))
    if fx_failed:
        lines.append(('Kein Wechselkurs: ' + ', '.join(fx_failed), None))

    def name(ticker) -> str:
        return _html.escape(str(ticker)) if link else str(ticker)

    plain = [ln.replace(T, name(tk)) if tk is not None else ln for ln, tk in lines]
    if sum(len(p) + 1 for p in plain) > MAX_CHARS:
        text, kept = '', 0
        for ln in plain:
            if len(text) + len(ln) + 40 > MAX_CHARS:
                break
            text += ln + '\n'
            kept += 1
        return title, (text + f'… {len(plain) - kept} weitere Zeile(n) in der App').rstrip(), counts

    budget = MAX_CHARS - sum(len(p) + 1 for p in plain)
    out = list(plain)
    if link:
        for i, (ln, tk) in enumerate(lines):
            if tk is None or budget < 60:
                continue
            url = link(tk)
            if not url:
                continue
            linked = ln.replace(T, f'<a href="{_html.escape(url, quote=True)}">{name(tk)}</a>')
            extra = len(linked) - len(plain[i])
            if extra <= budget:
                out[i], budget = linked, budget - extra
    return title, '\n'.join(out), counts


def _user_settings(username: str, db_path: str) -> tuple[float, str]:
    from tradinglib import own_trades_analysis as ota
    from tradinglib import system_config as sysconf
    sc = sysconf.SystemConfig(username=username, db_path=db_path, bare_mode=True)
    currency = str(sc.get_value('system_currency', 'EUR') or 'EUR').strip().strip('"')
    return ota.trail_atr_mult(sc), currency


def run(username: str = 'admin', db_path: str = 'database', atr_mult: float | None = None,
        notify: bool = True, force: bool = False, today: str | None = None,
        rebuild: bool = False) -> dict:
    """Update the stops, build the summary and send it (once per day).

    *rebuild* first resets every high-water mark to the highest close since the buy
    (own_trades_analysis.rebuild_high_water_marks).
    """
    from tradinglib import own_trades_analysis as ota

    mult, currency = _user_settings(username, db_path)
    if atr_mult:
        mult = float(atr_mult)
    rebuilt = ota.rebuild_high_water_marks(db_path, currency) if rebuild else {}
    res = ota.update_trails(db_path, currency, mult)
    open_now = set(res['updated'])
    trails = ota.load_trails(db_path, tickers=open_now)
    title, text, counts = build_message(trails, mult, currency, res['no_price'], res['fx_failed'])
    out = {'title': title, 'text': text, 'sent': False, 'mult': mult, 'rebuilt': rebuilt, **counts}
    if not notify or not res['positions']:
        return out

    from tradinglib import signal_notifier as sn
    from tradinglib.pushover_notifier import PushoverNotifier
    from tradinglib.tools import Tools
    day = today or dt.date.today().isoformat()
    key = f'OWN_TRAILS_{day}'
    notifier = PushoverNotifier(storage_file=Tools().get_path(path='', file_name=_STORAGE))
    if force:
        notifier.data.pop(key, None)
    elif key in getattr(notifier, 'data', {}):
        return out                      # already sent today -- create no links
    link = viewer_link(username, db_path)
    if link:
        title, text, counts = build_message(trails, mult, currency, res['no_price'],
                                            res['fx_failed'], link=link)
        out['text'] = text
    first = counts.get('first', '')
    url = link(first) if (link and first) else ''
    out['sent'] = bool(notifier.send_notification(
        ticker=key, price=float(counts['breached']), date=day, message=text, title=title,
        url=url, url_title=sn._url_title(first) if url else '', html=bool(link)))
    return out


def compact_viewer_url(base: str, ticker: str) -> str:
    """Shortest URL that opens the Asset Viewer (``?symbol=`` alone routes there).

    Every character counts in a 1024-character message with one link per line.
    """
    from urllib.parse import quote
    base = base.split('?', 1)[0].split('#', 1)[0].rstrip('/')
    return f'{base}/?symbol={quote(str(ticker))}'


def viewer_link(username: str, db_path: str = 'database'):
    """ticker -> Asset Viewer URL (one-time read-only link when enabled), or None.

    Links are created on demand and cached, so a ticker named twice in one message
    gets one token.
    """
    from tradinglib import share_links
    from tradinglib import signal_notifier as sn
    base = sn.asset_viewer_base(db_path)
    if not base or not sn.valid_base_url(base):
        return None
    try:
        shared = share_links.enabled(db_path)
    except Exception:
        shared = False
    cache: dict = {}

    def _link(ticker: str) -> str:
        if ticker not in cache:
            url = ''
            if shared:
                try:
                    url = share_links.share_url(base, share_links.create(username, ticker, db_path))
                except Exception as exc:
                    logger.warning('own trails: one-time link for %s failed: %s', ticker, exc)
            cache[ticker] = url or compact_viewer_url(base, ticker)
        return cache[ticker]
    return _link
