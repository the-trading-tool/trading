"""Read-only view of one asset, opened through a one-time link (share_links).

Shows the chart with the link owner's indicator selection and a few figures.
Deliberately no widget that writes anything: no indicator selector, no zoom or
pips slider (they store settings), no order dialog, no AI call, no navigation.
"""
from __future__ import annotations

import logging

import pandas as pd
import streamlit as st

from tradinglib.i18n import t

logger = logging.getLogger(__name__)


def _asset_info(ticker: str) -> dict:
    from tradinglib import tools
    try:
        db = tools.Db_tools(db_path='database', database_name='asset_info.db')
        try:
            row = db.conn.execute('SELECT longName, currency FROM asset_info WHERE ticker = ?',
                                  (ticker,)).fetchone()
        finally:
            db.conn.close()
    except Exception:
        row = None
    return {'longName': (row[0] if row and row[0] else ticker),
            'currency': (row[1] if row and row[1] else '')}


def chart_settings(sys_config) -> dict:
    """The owner's stored Asset Viewer selection, read only (no selector widgets)."""
    interval, period, overlays, oszilators = sys_config.get_selectors()

    def _no_plot(key):
        raw = sys_config.get_value(key, [])
        return {str(n).lower() for n in raw} if isinstance(raw, list) else set()

    ov_np, oz_np = _no_plot('overlay_no_plot'), _no_plot('oszilator_no_plot')
    overlays, oszilators = list(overlays or []), list(oszilators or [])
    return {'interval': interval, 'period': period,
            'overlays': overlays, 'oszilators': oszilators,
            'no_plot_overlays': [n for n in overlays if str(n).lower() in ov_np],
            'no_plot_oszilators': [n for n in oszilators if str(n).lower() in oz_np],
            'candle': 'candle' in overlays}


def render(username: str, ticker: str, region=st) -> None:
    from tradinglib import graph_tools as gt
    from tradinglib import system_config as sysconf
    from tradinglib import tiny_chart as tc

    info = _asset_info(ticker)
    region.markdown(f"### {info['longName']} ({ticker})")
    region.caption(t('shared.caption'))

    sc = sysconf.SystemConfig(username=username, bare_mode=True)
    cs = chart_settings(sc)
    try:
        chart = tc.tiny_chart(
            ticker, longname=f"{info['longName']} - {cs['interval']}/{cs['period']}",
            interval=cs['interval'], period=cs['period'], candle_chart=cs['candle'],
            range_breaks=True, add_sub_plots=cs['oszilators'], add_overlays=cs['overlays'],
            no_plot_overlays=cs['no_plot_overlays'], no_plot_oszilators=cs['no_plot_oszilators'],
            username=username, zoom=False, pips_select=False, region=region)
    except Exception as exc:
        logger.warning('shared view: chart for %s failed: %s', ticker, exc, exc_info=True)
        region.warning(t('shared.no_data', ticker=ticker))
        return

    df = getattr(chart, 'df', None)
    if df is None or df.empty:
        region.warning(t('shared.no_data', ticker=ticker))
        return
    close = pd.to_numeric(df.get('Close', df.get('close')), errors='coerce').dropna()
    if len(close) >= 2:
        c1, c2 = region.columns(2)
        c1.metric(t('shared.last_close'), f"{close.iloc[-1]:,.2f} {info['currency']}",
                  delta=f"{(close.iloc[-1] / close.iloc[-2] - 1) * 100:+.2f} %")
        when = df['Date'].loc[close.index[-1]] if 'Date' in df.columns else close.index[-1]
        c2.metric(t('shared.as_of'), str(when)[:16])
    region.plotly_chart(chart.fig, use_container_width=True, theme='streamlit',
                        config=gt.chart_config)
    region.caption(t('shared.login_hint'))
