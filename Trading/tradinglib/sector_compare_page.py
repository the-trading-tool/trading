"""Sector comparison page (?sector_compare=true): return vs. risk and valuation per sector.

All figures come from :mod:`tradinglib.sector_compare`; this module only renders.
The stored default indices are written by a button, never by an on_change callback.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import zlib
from urllib.parse import quote

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# not 'from tradinglib import ...': after a file change Streamlit drops the module from
# sys.modules, but the package attribute keeps the old one and would be handed out again
import tradinglib.sector_compare as sc
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

CONFIG_KEY = 'sector_compare_indices'
PRESET_KEY = '_summary_preset'          # picked up by the asset summary
MAX_CHARTS = 12                         # charts handed over without a row selection
TRAIL_LABELS = 8                        # up to this many trails the points read 3M / 1M
LABEL_ALL = 30                          # up to this many points every point gets a label

# Diverging pair with a neutral middle: cheap/calm = blue, expensive/lively = red.
_SCALE = [[0.0, '#2a78d6'], [0.5, '#d9d8d4'], [1.0, '#e34948']]
_INK, _MUTED = '#7a7a78', '#9a9a97'     # readable on the light and the dark theme
_HELD = '#eda100'
_FLAG_ICON = '⚠'


# view: (horizontal column, vertical column, colour besides quality)
VIEWS = {'vol': ('vol', 'excess', 'valuation'), 'valuation': ('valuation', 'excess', 'vol'),
         'ev': ('vol', 'ev_ebitda', 'ret'), 'debt': ('debt', 'ev_ebitda', 'ret')}


def plottable(g: pd.DataFrame, view: str) -> pd.DataFrame:
    """Rows with usable values on both axes. A negative EV/EBITDA says nothing, and for
    financials the multiple is meaningless (their debt is raw material)."""
    x, y, _ = VIEWS[view]
    if y == 'ev_ebitda':
        g = g[(g['ev_ebitda'] > 0) & (g['sector'] != sc.FINANCIAL)]
    return g.dropna(subset=[x, y])


def _config(username: str):
    from tradinglib.system_config import SystemConfig
    return SystemConfig(username=username)


def default_indices(username: str, options: list[str]) -> list[str]:
    """Stored index selection of the user, otherwise the module default."""
    try:
        stored = _config(username).get_value(CONFIG_KEY, '')
    except Exception:
        stored = ''
    names = [x.strip() for x in stored.split(',')] if isinstance(stored, str) else []
    return ([n for n in names if n in options]
            or [n for n in sc.DEFAULT_INDICES if n in options])


@st.cache_data(ttl=3600, show_spinner=False)
def _load(index_names: tuple, extra: tuple, db_path: str, currency: str, day: str,
          code: float) -> pd.DataFrame:
    """*code*: change time of the core module, so a cached frame never misses new columns."""
    return sc.load(index_names, extra, db_path, currency)


@st.cache_data(ttl=300, show_spinner=False)
def _held(sources: tuple) -> dict[str, list[str]]:
    """{ticker: [source, ...]} of the open positions."""
    from tradinglib import summary_sources as ss
    fn = {'own': ss.own_trade_tickers, 'paper': ss.paper_trade_tickers,
          'multi': ss.multi_strategy_tickers}
    out: dict[str, list[str]] = {}
    for src in sources:
        for tk in fn[src](open_only=True):
            out.setdefault(tk, []).append(src)
    return out


def _wrap_name(name, n: int = 38) -> str:
    s = str(name or '')
    return s if len(s) <= n else s[:n - 1] + '…'


def trail_traces(g: pd.DataFrame, tickers) -> list[go.Scatter]:
    """Path of *tickers* from 3 over 1 month ago to today (volatility axis only).

    Lines and points are separate traces: with empty texts in between, plotly
    dropped some of the point labels.
    """
    lx, ly, pts, n = [], [], [], 0
    for tk, r in g[g.index.isin(list(tickers))].iterrows():
        past = [(r[f'vol_b{m}'], r[f'excess_b{m}'], m) for m in sorted(sc.TRAIL, reverse=True)]
        past = [q for q in past if pd.notna(q[0]) and pd.notna(q[1])]
        if not past:
            continue
        n += 1
        lx += [q[0] for q in past] + [r['vol'], None]
        ly += [q[1] for q in past] + [r['excess'], None]
        pts += [(x, y, m, f'<b>{tk}</b> ' + t('sc.trail_point', m=m, excess=f'{y:+.1f}', vol=f'{x:.0f}'))
                for x, y, m in past]
    if not pts:
        return []
    few = n <= TRAIL_LABELS
    alpha = 0.85 if few else 0.35
    return [
        go.Scatter(x=lx, y=ly, mode='lines', hoverinfo='skip', opacity=alpha,
                   line=dict(color=_INK, width=1.5)),
        go.Scatter(x=[q[0] for q in pts], y=[q[1] for q in pts], opacity=alpha,
                   mode='markers+text' if few else 'markers',
                   text=[f'{q[2]}M' for q in pts] if few else None, textposition='bottom center',
                   textfont=dict(size=10, color=_INK), hovertext=[q[3] for q in pts], hoverinfo='text',
                   marker=dict(color=_INK, size=[6 if q[2] == max(sc.TRAIL) else 10 for q in pts]))]


def labelled(g: pd.DataFrame, held, every: bool = False) -> set:
    """Tickers that get a text label: all in small groups, else held, extremes, largest."""
    if every or len(g) <= LABEL_ALL:
        return set(g.index)
    picks = set(g.index[:8]) | set(g.index[-8:]) | set(g['market_cap'].nlargest(6).index)
    return picks | set(g.index[g.index.isin(list(held))])


def figure(g: pd.DataFrame, view: str, color: str, held: dict, every: bool = False,
           trail=(), marked=()) -> go.Figure:
    """Scatter of one group in one of the VIEWS.

    *trail*: tickers with a path (view ``vol`` only), *marked*: always labelled.
    """
    x, y, _ = VIEWS[view]
    g = plottable(g, view).sort_values(y, ascending=False)
    show = labelled(g, held, every) | set(marked)
    g = g.sort_values('market_cap', ascending=False)      # small circles on top of large ones
    cap = g['market_cap'].fillna(0.0)
    size = 11 + 31 * np.sqrt(cap / cap.max()) if cap.max() > 0 else pd.Series(13.0, index=g.index)
    is_held = g.index.isin(list(held))
    c = {'vol': g['p_vol'], 'valuation': g['valuation'], 'quality': 100 - g['quality'],
         'ret': 100 - g['p_ret']}[color]
    ends = {'valuation': ('sc.cheap', 'sc.expensive'), 'vol': ('sc.calm', 'sc.lively'),
            'quality': ('sc.q_high', 'sc.q_low'), 'ret': ('sc.strong', 'sc.weak')}[color]

    def num(v, fmt='{:.0f}'):
        return fmt.format(v) if pd.notna(v) else '–'

    hover = [
        f'<b>{tk}</b> {_wrap_name(r["name"])}<br>{t("sc.col_ret")}: {num(r["ret"], "{:+.1f}")} % '
        f'({num(r["excess"], "{:+.1f}")} {t("sc.pp")})<br>{t("sc.col_vol")}: {num(r["vol"])} % · '
        f'{t("sc.col_dd")}: {num(r["dd"])} %<br>{t("sc.col_val")}: {num(r["valuation"])} · '
        f'{t("sc.col_pe")}: {num(r["fwd_pe"], "{:.1f}")} · '
        f'EV/EBITDA: {num(r["ev_ebitda"], "{:.1f}")} · {t("sc.col_debt")}: {num(r["debt"], "{:.1f}")} · {t("sc.col_quality")}: {num(r["quality"])}'
        + (f'<br>{_FLAG_ICON} {r["flags"]}' if r['flags'] else '')
        for tk, r in g.iterrows()]
    fig = go.Figure(trail_traces(g, trail) if view == 'vol' else [])
    fig.add_trace(go.Scatter(
        x=g[x], y=g[y], mode='markers+text', hovertext=hover, hoverinfo='text',
        text=[(f'<b>{tk}</b>' if h else tk) if tk in show else '' for tk, h in zip(g.index, is_held)],
        textposition='top center', textfont=dict(size=11, color=_INK), cliponaxis=False,
        marker=dict(
            size=size, opacity=0.9, color=c.where(c.notna(), 50.0), cmin=0, cmax=100,
            colorscale=_SCALE,
            line=dict(width=np.where(is_held, 3.0, 1.0), color=np.where(is_held, _HELD, _MUTED)),
            colorbar=dict(title=t(f'sc.color_{color}'), tickvals=[0, 50, 100], thickness=14, len=0.7,
                          ticktext=[t(ends[0]), t('sc.middle'), t(ends[1])]))))
    fig.add_hline(y=g.loc[g['member'], y].median() if y == 'ev_ebitda' else 0,
                  line=dict(color=_MUTED, dash='dash', width=1))
    mid = 50.0 if x == 'valuation' else g.loc[g['member'], x].median()
    fig.add_vline(x=mid, line=dict(color=_MUTED, dash='dash', width=1))
    left, right = {'vol': ('sc.calm', 'sc.lively'), 'valuation': ('sc.cheap', 'sc.expensive'),
                   'debt': ('sc.debt_low', 'sc.debt_high')}[x]
    up, down = ('sc.expensive', 'sc.cheap') if y == 'ev_ebitda' else ('sc.strong', 'sc.weak')
    for px, py, side, top in ((0.01, 1.0, left, up), (0.99, 1.0, right, up),
                              (0.01, 0.0, left, down), (0.99, 0.0, right, down)):
        fig.add_annotation(xref='paper', yref='paper', x=px, y=py, showarrow=False,
                           xanchor='left' if px < 0.5 else 'right',
                           yanchor='top' if py > 0.5 else 'bottom',
                           text=f'<b>{t(top)} · {t(side)}</b>', font=dict(size=13, color=_MUTED))
    fig.update_layout(height=640, margin=dict(l=10, r=10, t=20, b=10), showlegend=False,
                      xaxis_title=t(f'sc.axis_{x}'), yaxis_title=t(f'sc.axis_{y}'))
    if y == 'ev_ebitda':
        # multiples are ratios: 5 to 10 is the same step as 10 to 20, and outliers fit in
        ticks = [1, 2, 3, 5, 7, 10, 15, 20, 30, 50, 100, 200, 500, 1000]
        fig.update_yaxes(type='log', tickvals=ticks, ticktext=[str(v) for v in ticks])
    return fig


def _overview(ov: pd.DataFrame, by: str) -> None:
    # the key follows the row order, otherwise a selection would point to another sector
    key = f"sc_ov_{zlib.crc32('|'.join(ov['name']).encode())}"

    def pick():
        rows = st.session_state[key].selection.rows
        if rows:
            st.session_state[f'sc_{by}'] = ov['name'].iloc[rows[0]]

    st.markdown(f"#### {t('sc.overview_' + by)}")
    st.caption(t('sc.overview_caption'))
    num = st.column_config.NumberColumn
    st.dataframe(ov.drop(columns='sector') if by == 'sector' else ov, hide_index=True, use_container_width=True, key=key,
                 on_select=pick, selection_mode='single-row', column_config={
                     'name': st.column_config.TextColumn(t(f'sc.{by}')),
                     'sector': st.column_config.TextColumn(t('sc.sector')),
                     'n': num(t('sc.col_n')),
                     'ret': num(t('sc.col_med_ret'), format='%+.1f'),
                     'up': num(t('sc.col_up'), format='%.0f'),
                     'vol': num(t('sc.col_med_vol'), format='%.0f'),
                     'fwd_pe': num(t('sc.col_med_pe'), format='%.1f'),
                     'quality': num(t('sc.col_med_quality'), format='%.0f'),
                     'held': num(t('sc.col_held')),
                 })


def _rows(g: pd.DataFrame, held: dict) -> pd.DataFrame:
    return pd.DataFrame({
        'view': [f'/?asset=true&symbol={quote(str(tk))}' for tk in g.index],
        'held': ['●' if tk in held else '' for tk in g.index],
        'ticker': list(g.index), 'name': [_wrap_name(n) for n in g['name']],
        'group': g['group'].to_numpy() if 'group' in g else '',
        'sector': g['sector'].to_numpy(), 'industry': g['industry'].fillna('').to_numpy(),
        **{c: g[c].astype(float).to_numpy() for c in
           ('ret', 'excess', 'p_ret', 'vol', 'p_vol', 'dd', 'valuation', 'fwd_pe', 'ev_ebitda', 'pb', 'debt', 'quality')},
        'flags': g['flags'].fillna('').to_numpy()})


def _table(df: pd.DataFrame, key: str, drop: tuple, **kw):
    num = st.column_config.NumberColumn
    bar = {'min_value': 0, 'max_value': 100, 'format': '%.0f'}
    cfg = {
        'view': st.column_config.LinkColumn('', display_text=t('sc.view'), width='small'),
        'held': st.column_config.TextColumn(t('sc.col_held'), width='small'),
        'ticker': st.column_config.TextColumn('Ticker'),
        'name': st.column_config.TextColumn(t('sc.col_name')),
        'group': st.column_config.TextColumn(t('sc.col_group')),
        'sector': st.column_config.TextColumn(t('sc.sector')),
        'industry': st.column_config.TextColumn(t('sc.col_industry')),
        'ret': num(f"{t('sc.col_ret')} %", format='%+.1f'),
        'excess': num(t('sc.col_excess'), format='%+.1f', help=t('sc.col_excess_help')),
        'p_ret': st.column_config.ProgressColumn(t('sc.col_p_ret'), help=t('sc.col_p_ret_help'), **bar),
        'vol': num(f"{t('sc.col_vol')} %", format='%.0f'),
        'p_vol': st.column_config.ProgressColumn(t('sc.col_p_vol'), help=t('sc.col_p_vol_help'), **bar),
        'dd': num(f"{t('sc.col_dd')} %", format='%.0f', help=t('sc.col_dd_help')),
        'valuation': st.column_config.ProgressColumn(t('sc.col_val'), help=t('sc.col_val_help'), **bar),
        'fwd_pe': num(t('sc.col_pe'), format='%.1f'), 'ev_ebitda': num('EV/EBITDA', format='%.1f'),
        'pb': num(t('sc.col_pb'), format='%.1f'),
        'debt': num(t('sc.col_debt'), format='%.1f', help=t('sc.col_debt_help')),
        'quality': num(t('sc.col_quality'), format='%.0f'),
        'flags': st.column_config.TextColumn(t('sc.col_flags')),
    }
    df = df.drop(columns=list(drop))
    return st.dataframe(df, hide_index=True, use_container_width=True, key=key,
                        column_config={k: v for k, v in cfg.items() if k in df.columns}, **kw)


def _charts_button(tickers: list[str], label: str) -> None:
    def go_to():
        st.session_state[PRESET_KEY] = {'tickers': tickers, 'label': label}
        st.session_state['_nav_params'] = {'summary': 'true'}

    st.button(t('sc.charts_btn', n=len(tickers)), key='sc_charts', on_click=go_to,
              help=t('sc.charts_help', n=MAX_CHARTS))


def _left_out(frame: pd.DataFrame) -> None:
    bad = frame[frame['issue'] != '']
    if bad.empty:
        return
    with st.expander(t('sc.left_out', n=len(bad))):
        st.caption(t('sc.left_out_caption'))
        for issue in sc.ISSUES:
            tk = bad.index[bad['issue'] == issue].tolist()
            if tk:
                st.markdown(f"- **{t('sc.issue_' + issue)}** ({len(tk)}): {', '.join(tk[:60])}"
                            + (' …' if len(tk) > 60 else ''))


def render(username: str = 'admin', db_path: str = 'database', currency: str = 'EUR',
           allow_multi: bool = False) -> None:
    """The whole page. *allow_multi*: the user may see the Multi Strategies positions."""
    st.title(t('sc.title'))
    st.caption(t('sc.subtitle'))

    options = sc.indices(db_path)
    if not options:
        st.info(t('sc.no_indices'))
        return
    c1, c2 = st.columns([0.62, 0.38])
    chosen = c1.multiselect(t('sc.indices'), options, default=default_indices(username, options),
                            key='sc_indices', help=t('sc.indices_help'))
    sources = ['own', 'paper'] + (['multi'] if allow_multi else [])
    marked = c2.multiselect(t('sc.highlight'), sources, default=['own'], key='sc_sources',
                            format_func=lambda s: t(f'summary.source_{s}'), help=t('sc.highlight_help'))
    if not chosen:
        st.info(t('sc.pick_index'))
        return
    if c1.button(t('sc.save_default'), key='sc_save'):
        _config(username).set_value(CONFIG_KEY, ','.join(chosen))
        st.success(t('sc.saved'))

    c3, c4 = st.columns([0.62, 0.38])
    period = c3.radio(t('sc.period'), list(sc.PERIODS), index=2, horizontal=True, key='sc_period',
                      format_func=lambda p: t(f'sc.p_{p}'))
    by = c4.radio(t('sc.by'), ['sector', 'industry'], horizontal=True, key='sc_by',
                  format_func=lambda k: t(f'sc.{k}'), help=t('sc.by_help'))
    held = _held(tuple(marked))
    with st.spinner(t('sc.loading')):
        frame = _load(tuple(sorted(chosen)), tuple(sorted(held)), db_path, currency,
                      dt.date.today().isoformat(), os.path.getmtime(sc.__file__))
    ov = sc.overview(frame, period, held, by) if not frame.empty else pd.DataFrame()
    if ov.empty:
        st.info(t('sc.no_data'))
        return
    info_date = pd.to_datetime(frame['info_date'], errors='coerce').max()
    st.caption(t('sc.asof', n=int(frame['member'].sum()), currency=currency,
                 price=frame['last'].max().strftime('%Y-%m-%d'),
                 info=info_date.strftime('%Y-%m-%d') if pd.notna(info_date) else '–'))
    if frame['fx_missing'].any():
        st.warning(t('sc.fx_missing', items=', '.join(sorted(frame.loc[frame['fx_missing'], 'currency'].unique()))))

    tab_sec, tab_held, tab_method = st.tabs([t('sc.tab_sector'), t('sc.tab_held'), t('sc.tab_method')])
    with tab_sec:
        _overview(ov, by)
        names = sorted(ov['name'])
        if st.session_state.get(f'sc_{by}') not in names:
            st.session_state[f'sc_{by}'] = ov['name'].iloc[0]
        c = st.columns([0.24, 0.22, 0.2, 0.21, 0.13])
        name = c[0].selectbox(t(f'sc.{by}'), names, key=f'sc_{by}')
        view = c[1].radio(t('sc.view_mode'), list(VIEWS), key='sc_mode', help=t('sc.view_mode_help'),
                          format_func=lambda k: t(f'sc.mode_{k}'))
        other = VIEWS[view][2]
        # One widget per view: the browser keeps a choice by its label, so an option whose
        # label changes with the view would end up unselected. Quality carries over.
        key = f'sc_color_{view}'
        if key not in st.session_state:
            st.session_state[key] = ('quality' if any(st.session_state.get(f'sc_color_{v}') == 'quality'
                                                   for v in VIEWS) else other)
        color = c[2].radio(t('sc.color'), [other, 'quality'], horizontal=True, key=key,
                           format_func=lambda k: t(f'sc.color_{k}'))
        mode = c[3].radio(t('sc.trail'), ['off', 'pick', 'all'], index=1, horizontal=True,
                          key='sc_trail', format_func=lambda k: t(f'sc.trail_{k}'),
                          disabled=view != 'vol', help=t('sc.trail_help'))
        every = c[4].checkbox(t('sc.label_all'), False, key='sc_label_all')
        g = sc.compare(frame, name, period, by)
        st.caption(t('sc.sector_line', n=g.attrs['n_peers'], ret=f"{g.attrs['median_ret']:+.1f}",
                     vol=f"{g.attrs['median_vol']:.0f}")
                   + (' · ' + t('sc.coarse') if g.attrs['n_peers'] < sc.COARSE_PEERS else ''))
        # the table stands below the chart, its selection is already in the session state
        table_key = f'sc_table_{by}_{name}_{period}'
        state = st.session_state.get(table_key)
        marked_rows = [g.index[i] for i in (state.selection.rows if state else []) if i < len(g)]
        trail = {'off': (), 'all': tuple(g.index),
                 'pick': tuple(set(marked_rows) | set(g.index[g.index.isin(list(held))]))}[mode]
        missing = len(g) - len(plottable(g, view))
        if missing == len(g):
            st.info(t('sc.no_ev' if VIEWS[view][1] == 'ev_ebitda' else 'sc.no_val'))
        else:
            st.plotly_chart(figure(g, view, color, held, every, trail, marked_rows),
                            use_container_width=True, theme='streamlit', key='sc_fig')
            st.caption(t('sc.chart_caption') + (' ' + t('sc.net_cash') if view == 'debt' else '')
                       + (' ' + t({'ev': 'sc.no_x_ev', 'debt': 'sc.no_x_debt'}.get(view, 'sc.no_x'), n=missing) if missing else ''))
        _table(_rows(g, held), table_key, ('sector', 'group'),
               on_select='rerun', selection_mode='multi-row')
        _charts_button(marked_rows or list(g.index[:MAX_CHARTS]), name)
        _left_out(frame)
    with tab_held:
        st.caption(t('sc.held_caption'))
        h = sc.held_table(frame, held, period, by)
        if h.empty:
            st.info(t('sc.held_none'))
        else:
            _table(_rows(h, held), 'sc_held', ('held', 'sector') if by == 'industry' else ('held', 'group'))
            rest = sorted(set(held) - set(h.index))
            if rest:
                st.caption(t('sc.held_rest', items=', '.join(rest)))
    with tab_method:
        st.markdown(t('sc.method'))
