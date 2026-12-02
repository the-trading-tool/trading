"""
signal_notifier.py — Pushover-Benachrichtigungen für Buy- und Sell-Signale.

Liest direkt aus den DBs (kein Streamlit/MTP-Overhead):
  - trades{year}.db   → neue Buys / Sells des Tages
  - asset_simulation_.db / _all.db → stop_loss, take_profit (Zeile des Kauftags)
  - banner_notes.db   → KI-Analysetext (nur bei Buys)

Aufgerufen von:
  - tradinglib/premium/multi_transaction.py: run_notifier()
  - CLI: python -m tradinglib.signal_notifier [/force] [/date:YYYY-MM-DD]
"""
import datetime as dt
import logging
import os
import json
import sys
from urllib.parse import quote

import pandas as pd

from tradinglib import tools
from tradinglib.pushover_notifier import PushoverNotifier
from tradinglib.utils import DataUtils

logger = logging.getLogger(__name__)

_DB_PATH = "database"
_NOTIFIER_CACHE = "pushover_notifier.json"
_AI_TEXT_LIMIT = 300
# App-wide (not per user): the address under which the app is reachable from the
# phone. Set in Admin > System > Pushover; empty = no link in the push.
ASSET_LINK_KEY = "_app:asset_viewer_url"


def asset_viewer_base(db_path: str = _DB_PATH) -> str:
    """Configured base URL of the app for the Asset Viewer link ('' = none)."""
    db = tools.Db_tools(db_path=db_path, database_name="config.db")
    try:
        row = db.conn.execute("SELECT value FROM config WHERE key = ?", (ASSET_LINK_KEY,)).fetchone()
    except Exception as exc:
        logger.debug("signal_notifier: asset link lookup failed: %s", exc)
        row = None
    finally:
        db.conn.close()
    if not row or not row[0]:
        return ""
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError):
        value = row[0]
    return str(value or "").strip()


def save_asset_viewer_base(value: str, db_path: str = _DB_PATH) -> None:
    """Store the base URL app-wide (JSON like the other '_app:' keys)."""
    db = tools.Db_tools(db_path=db_path, database_name="config.db")
    try:
        db.conn.execute(
            "INSERT INTO config (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ASSET_LINK_KEY, json.dumps(str(value or "").strip())))
        db.conn.commit()
    finally:
        db.conn.close()


def valid_base_url(value: str) -> bool:
    """Empty (= off) or an http(s) address."""
    value = (value or "").strip()
    return not value or value.lower().startswith(("http://", "https://"))


def asset_viewer_url(base: str, ticker: str) -> str:
    """Link that opens *ticker* in the Asset Viewer, '' without base or ticker.

    *base* is the app address (e.g. ``https://trading.example.com``); a query or
    trailing slash is dropped. A base containing ``{ticker}`` is used as a template
    instead, for setups that need a different route.
    """
    base = (base or "").strip()
    ticker = str(ticker or "").strip()
    if not base or not ticker or not valid_base_url(base):
        return ""
    if "{ticker}" in base:
        return base.replace("{ticker}", quote(ticker))
    base = base.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return f"{base}/?asset=true&symbol={quote(ticker)}&details=true"


def _url_title(ticker: str) -> str:
    return f"Asset Viewer: {ticker}"


def _push_link(notifier, key: str, price: float, date: str, ticker: str,
               link_base: str, share_user: str | None) -> str:
    """Link for one push: one-time read-only link when enabled, else the Asset Viewer.

    A token is only created for a push that is actually sent (dedup check first),
    so skipped alerts leave no unused links behind.
    """
    if not link_base:
        return ""
    if share_user is not None and valid_base_url(link_base):
        should = getattr(notifier, "_should_send", None)
        if callable(should) and not should(key, price, date):
            return ""
        try:
            from tradinglib import share_links
            return share_links.share_url(link_base, share_links.create(share_user, ticker, _DB_PATH))
        except Exception as exc:
            logger.warning("signal_notifier: one-time link for %s failed (%s) — plain link", ticker, exc)
    return asset_viewer_url(link_base, ticker)


# ── DB-Abfragen ───────────────────────────────────────────────────────────────

def _load_buys(date_str: str) -> pd.DataFrame:
    """Offene Kauf-Positionen mit buyDate = date_str."""
    year = date_str[:4]
    db = tools.Db_tools(db_path=_DB_PATH, database_name=f"trades{year}.db")
    try:
        # "Offen" = noch nicht verkauft. Verlässlicher Indikator ist das fehlende
        # Verkaufsvolumen (sellVolume IS NULL OR = 0). Der frühere Filter prüfte
        # zusätzlich `sellDate IS NULL`, aber offene Positionen tragen als sellDate
        # einen Platzhalter (= aktuelles Datum) und sellVolume = NULL — dadurch griff
        # `sellDate IS NULL OR sellVolume = 0` bei genau diesen frischen Buys nicht
        # (NULL = 0 ist in SQL nicht wahr) und es kam nie ein Buy-Signal durch.
        return pd.read_sql_query(
            """SELECT ticker, longName, stockIndex, Strategy,
                      buyDate, buyPrice, buyVolume, buyValue, currency
               FROM trades
               WHERE buyDate LIKE ? AND (sellVolume IS NULL OR sellVolume = 0)
               ORDER BY buyDate DESC""",
            db.conn, params=(f"{date_str}%",),
        )
    except Exception as exc:
        logger.warning("signal_notifier: buys query failed: %s", exc)
        return pd.DataFrame()
    finally:
        db.conn.close()


def _load_sells(date_str: str) -> pd.DataFrame:
    """Abgeschlossene Verkäufe mit sellDate = date_str."""
    year = date_str[:4]
    db = tools.Db_tools(db_path=_DB_PATH, database_name=f"trades{year}.db")
    try:
        return pd.read_sql_query(
            """SELECT ticker, longName, Strategy,
                      sellDate, sellPrice, sellVolume, sellValue, currency,
                      gainPct, gain
               FROM trades
               WHERE sellDate LIKE ? AND sellVolume > 0
               ORDER BY sellDate DESC""",
            db.conn, params=(f"{date_str}%",),
        )
    except Exception as exc:
        logger.warning("signal_notifier: sells query failed: %s", exc)
        return pd.DataFrame()
    finally:
        db.conn.close()


_MAIN_SIM_DB = "asset_simulation_.db"


def _sim_dbs() -> tuple:
    """Simulation DBs to consult, main DB first.

    The order here is deliberately NOT recency: stop-loss and take-profit have
    to come from the DB the strategy actually traded on, so asset_simulation_.db
    keeps priority and the first hit wins (see _load_sim). Group files such as
    asset_simulation_etp.db are appended rather than hardcoded, so a ticker
    scored only by a group run is found at all instead of silently yielding no
    stop. Appending cannot change the pick for tickers the main DB knows.
    """
    from tradinglib.utils import current_sim_dbs
    names = list(current_sim_dbs(_DB_PATH))
    rest = [n for n in names if n != _MAIN_SIM_DB]
    return tuple(([_MAIN_SIM_DB] if _MAIN_SIM_DB in names else []) + rest)


def _load_sim(ticker: str, buy_date: str = "") -> dict:
    """stop_loss, take_profit + native currency of the row the buy was made on.

    The buy price comes from the buy day's close, so stop-loss and take-profit
    must come from that same row. The former lookup took the NEWEST row of
    asset_simulation_all.db, which at send time is usually the previous day's
    (the /all run happens later): of 163 buys since June every stop came from a
    row 1-4 days older, 16 were more than 5 % off and 5 lay ABOVE the buy price.

    Order: exact buy date across the simulation DBs (see _sim_dbs — the DB the
    multi strategies trade on first), then the newest row on or before the buy
    date in the same order. Values are in the ticker's NATIVE currency (e.g.
    GBp); the currency column is returned so the message can convert them.
    """
    day = str(buy_date or "")[:10]
    queries = []
    if day:
        queries.append(("SELECT stop_loss, take_profit, currency FROM asset_simulation "
                        "WHERE ticker = ? AND Date LIKE ? LIMIT 1", (ticker, f"{day}%")))
        queries.append(("SELECT stop_loss, take_profit, currency FROM asset_simulation "
                        "WHERE ticker = ? AND Date <= ? ORDER BY Date DESC LIMIT 1",
                        (ticker, f"{day} 23:59:59")))
    else:
        queries.append(("SELECT stop_loss, take_profit, currency FROM asset_simulation "
                        "WHERE ticker = ? ORDER BY Date DESC LIMIT 1", (ticker,)))
    for sql, params in queries:
        for fname in _sim_dbs():
            db = tools.Db_tools(db_path=_DB_PATH, database_name=fname)
            try:
                df = pd.read_sql_query(sql, db.conn, params=params)
                if not df.empty and pd.notna(df.iloc[0].get("stop_loss")):
                    return df.iloc[0].to_dict()
            except Exception as exc:
                logger.debug("signal_notifier: sim lookup %s failed for %s: %s", fname, ticker, exc)
            finally:
                db.conn.close()
    return {}


def _system_currency(username: str) -> str:
    """System currency from config.db — read directly, no SystemConfig/Streamlit.

    Nobody passed ``system_currency`` into run() (neither run_notifier nor the
    CLI), so the SL/TP conversion below never ran while the label still fell
    back to the trade's currency: GS was sent as "Stop-Loss: 833.12 EUR" with a
    USD figure (= 743.14 EUR).
    """
    db = tools.Db_tools(db_path=_DB_PATH, database_name="config.db")
    try:
        for key in (f"{username}:system_currency", ":system_currency"):
            df = pd.read_sql_query("SELECT value FROM config WHERE key = ?", db.conn, params=(key,))
            if not df.empty and df.iloc[0]["value"]:
                return str(df.iloc[0]["value"]).strip().strip('"')
    except Exception as exc:
        logger.debug("signal_notifier: system currency lookup failed: %s", exc)
    finally:
        db.conn.close()
    return ""


def _load_ai_text(ticker: str) -> str:
    """KI-Analysetext aus banner_notes.db (leer wenn nicht vorhanden)."""
    db = tools.Db_tools(db_path=_DB_PATH, database_name="banner_notes.db")
    try:
        df = pd.read_sql_query(
            "SELECT text FROM banner_notes WHERE ticker = ? ORDER BY id DESC LIMIT 1",
            db.conn, params=(ticker,),
        )
        return str(df.iloc[0]["text"]) if not df.empty else ""
    except Exception as exc:
        logger.debug("signal_notifier: no AI text for %s: %s", ticker, exc)
        return ""
    finally:
        db.conn.close()


# ── Nachrichtenformatierung ───────────────────────────────────────────────────

def _fmt(value, decimals: int = 2) -> str:
    """Format a numeric value with thousand separators; returns '–' on failure."""
    try:
        return f"{float(value):,.{decimals}f}"
    except (TypeError, ValueError):
        return "–"


def _build_buy_message(row: dict, sim: dict, ai_text: str, system_currency: str = "") -> str:
    """Build a multi-line Pushover message body for a buy signal.

    Includes ticker, strategy, index, price, stop-loss/take-profit, and a
    truncated AI summary when available.
    """
    ticker    = row.get("ticker", "")
    currency  = row.get("currency", "")
    cur_label = system_currency or currency

    # buyPrice/buyValue (aus trades.db) stehen bereits in der Systemwährung, aber
    # stop_loss/take_profit (aus asset_simulation) in der NATIVEN Währung des
    # Tickers (z. B. GBp/Pence bei LSE). Ohne Umrechnung erschienen SL/TP grob
    # falsch (AAF.L: 388 GBp mit EUR-Label statt 4,54 EUR). Daher auf die
    # Systemwährung umrechnen: price_system = price_native / rate (GBp->GBP*100
    # wird in get_exchange_rate intern behandelt).
    # Without a conversion the figures keep their native label instead of
    # borrowing the trade's currency — a USD stop must never read "EUR".
    sl = sim.get("stop_loss")
    tp = sim.get("take_profit")
    sim_ccy = str(sim.get("currency") or "")
    sl_label = sim_ccy or cur_label
    if sim_ccy and system_currency:
        if sim_ccy == system_currency:
            sl_label = system_currency
        else:
            try:
                rate = DataUtils.get_exchange_rate(symbol=sim_ccy, system_currency=system_currency)
                if rate:
                    if sl is not None:
                        sl = float(sl) / rate
                    if tp is not None:
                        tp = float(tp) / rate
                    sl_label = system_currency
                else:
                    logger.warning("signal_notifier: no %s->%s rate for %s — sending native values",
                                   sim_ccy, system_currency, ticker)
            except Exception:
                logger.debug("signal_notifier: SL/TP fx conversion failed for %s", ticker, exc_info=True)

    lines = [
        f"{ticker}  {row.get('longName', ticker)}",
        f"Strategie: {row.get('Strategy', '')}",
        f"Index: {row.get('stockIndex', '')}",
        f"Kurs: {_fmt(row.get('buyPrice'))} {currency}",
        f"Volumen: {_fmt(row.get('buyVolume'), 0)}  Wert: {_fmt(row.get('buyValue'))} {currency}",
        f"Stop-Loss: {_fmt(sl)} {sl_label}",
        f"Take-Profit: {_fmt(tp)} {sl_label}",
    ]
    if ai_text:
        summary = ai_text[:_AI_TEXT_LIMIT].rsplit(" ", 1)[0]
        if len(ai_text) > _AI_TEXT_LIMIT:
            summary += "…"
        lines += ["", summary]

    return "\n".join(lines)


def _build_sell_message(row: dict) -> str:
    """Build a multi-line Pushover message body for a sell signal, including gain/loss."""
    ticker   = row.get("ticker", "")
    currency = row.get("currency", "")
    gain_pct = row.get("gainPct")
    gain     = row.get("gain")

    sign = "+" if isinstance(gain_pct, (int, float)) and gain_pct >= 0 else ""
    return "\n".join([
        f"{ticker}  {row.get('longName', ticker)}",
        f"Strategie: {row.get('Strategy', '')}",
        f"Kurs: {_fmt(row.get('sellPrice'))} {currency}",
        f"Volumen: {_fmt(row.get('sellVolume'), 0)}  Wert: {_fmt(row.get('sellValue'))} {currency}",
        f"Ergebnis: {sign}{_fmt(gain_pct)} %  ({sign}{_fmt(gain)} {currency})",
    ])


# ── Hauptlogik ────────────────────────────────────────────────────────────────

def _latest_signal_date() -> str | None:
    """Neuestes Signal-Datum (Buy oder Sell) aus trades{aktuelles Jahr}.db.

    Der Backtest datiert Signale auf die **letzte verfügbare Kurskerze** — das ist
    typischerweise der vorige Handelstag, NICHT das Wanduhr-'heute' (Kursdaten sind
    meist T-1, und an Wochenenden/Feiertagen noch älter). Würde der Notifier auf
    dt.now() filtern, fände er an einem solchen Lauf nichts und meldete still nichts.
    Daher wird das jüngste in den Trades vorhandene Datum als Default genutzt.
    """
    year = dt.datetime.now().strftime("%Y")
    db = tools.Db_tools(db_path=_DB_PATH, database_name=f"trades{year}.db")
    try:
        row = db.conn.execute(
            "SELECT MAX(d) FROM ("
            "  SELECT MAX(buyDate) AS d FROM trades "
            "  UNION ALL "
            "  SELECT MAX(sellDate) AS d FROM trades WHERE sellVolume > 0"
            ")"
        ).fetchone()
        if row and row[0]:
            return str(row[0])[:10]
    except Exception as exc:
        logger.warning("signal_notifier: latest-date lookup failed: %s", exc)
    finally:
        db.conn.close()
    return None


def run(username: str = "admin", date_str: str | None = None, force: bool = False,
        system_currency: str = "") -> tuple[int, int]:
    """Alerts für Buys und Sells des jüngsten Signal-Tages senden.

    Returns:
        (buy_count, sell_count) — Anzahl gesendeter Nachrichten
    """
    system_currency = system_currency or _system_currency(username)
    if date_str is None:
        # Nicht dt.now() — die Signale tragen das Datum der letzten Kurskerze
        # (i. d. R. T-1). Fällt keine Ableitung an (leere DB), auf heute zurück.
        date_str = _latest_signal_date() or dt.datetime.now().strftime("%Y-%m-%d")

    logger.info("signal_notifier: run for %s (force=%s)", date_str, force)

    storage = tools.Tools().get_path(path="", file_name=_NOTIFIER_CACHE)
    try:
        notifier = PushoverNotifier(storage_file=storage)
    except Exception as exc:
        logger.error("signal_notifier: PushoverNotifier init failed — check KSP credentials: %s", exc)
        return 0, 0

    link_base = asset_viewer_base()
    share_user = None
    try:
        from tradinglib import share_links
        if link_base and share_links.enabled(_DB_PATH):
            share_user = username
    except Exception as exc:
        logger.debug("signal_notifier: share link switch unreadable: %s", exc)
    buy_count = _send_buys(_load_buys(date_str), notifier, system_currency, force, link_base,
                           share_user)
    sell_count = _send_sells(_load_sells(date_str), notifier, force, link_base, share_user)

    logger.info("signal_notifier: done — %d buy alert(s), %d sell alert(s) sent", buy_count, sell_count)
    return buy_count, sell_count


def _send_buys(df: pd.DataFrame, notifier: PushoverNotifier, system_currency: str, force: bool,
               link_base: str = "", share_user: str | None = None) -> int:
    """Send Pushover buy-signal alerts for each row in df; returns the number of alerts sent."""
    sent = 0
    for _, row in df.iterrows():
        ticker   = row["ticker"]
        buy_date = str(row.get("buyDate", ""))[:10]
        price    = float(row.get("buyPrice") or 0)

        if force:
            notifier.data.pop(ticker, None)

        sim     = _load_sim(ticker, buy_date)
        ai_text = _load_ai_text(ticker)
        message = _build_buy_message(row.to_dict(), sim, ai_text, system_currency)

        if notifier.send_notification(ticker=ticker, price=price, date=buy_date,
                                      message=message, title="Buy-Signal",
                                      url=_push_link(notifier, ticker, price, buy_date, ticker,
                                                     link_base, share_user),
                                      url_title=_url_title(ticker)):
            sent += 1
            logger.info("signal_notifier: buy alert sent for %s", ticker)
        else:
            logger.debug("signal_notifier: buy skipped (already sent) for %s", ticker)
    return sent


def _send_sells(df: pd.DataFrame, notifier: PushoverNotifier, force: bool,
                link_base: str = "", share_user: str | None = None) -> int:
    """Send Pushover sell-signal alerts for each row in df; returns the number of alerts sent."""
    sent = 0
    for _, row in df.iterrows():
        ticker    = row["ticker"]
        sell_date = str(row.get("sellDate", ""))[:10]
        price     = float(row.get("sellPrice") or 0)

        sell_key = f"{ticker}_sell"
        if force:
            notifier.data.pop(sell_key, None)

        message = _build_sell_message(row.to_dict())

        if notifier.send_notification(ticker=sell_key, price=price, date=sell_date,
                                      message=message, title="Sell-Signal",
                                      url=_push_link(notifier, sell_key, price, sell_date, ticker,
                                                     link_base, share_user),
                                      url_title=_url_title(ticker)):
            sent += 1
            logger.info("signal_notifier: sell alert sent for %s", ticker)
        else:
            logger.debug("signal_notifier: sell skipped (already sent) for %s", ticker)
    return sent


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

    force    = False
    date_str = None
    username = "admin"

    for arg in sys.argv[1:]:
        a = arg.lstrip("/").lower()
        if a == "force":
            force = True
        elif a.startswith("date:"):
            date_str = a.split(":", 1)[1]
        elif a.startswith("user:"):
            username = a.split(":", 1)[1]

    os.chdir(tools.Tools().get_path(path="", file_name=""))
    run(username=username, date_str=date_str, force=force)
