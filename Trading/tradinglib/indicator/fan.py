"""Forecast corridor (fan) -- how far the price is likely to move, not where to.

For 1..``horizon`` trading days ahead the overlay draws the ranges that should
contain the close in 50 / 80 / 95 % of cases. The width comes from the current
volatility: past moves are divided by the volatility known on their start day,
and the empirical quantiles of those ratios are scaled with today's volatility.
There is no direction forecast; quantiles may be slightly asymmetric because
past moves were.

Everything is causal. A move of h days that started on day s enters the
quantiles only from day s + h on. ``coverage`` replays the corridor over the
past on exactly that basis, so the hit rate shown in the chart is out of sample.

Runs on the full local daily history (like ``sdc``/``prof``), capped at the
chart's last bar, and is drawn on daily charts only. Single-day jumps above
``MAX_DAILY_MOVE`` are treated as data errors (unadjusted splits in yf_*.db) and
set to zero -- a genuine crash of that size is ignored as well.

Live only: the columns are not stored in asset_simulation.
"""
import sys

import numpy as np
import pandas as pd
import plotly.graph_objects as go

try:
    sys.path.insert(0, "../../tradinglib/indicator")
except ImportError:
    pass

from tradinglib.indicator import _indicator

# Corridor prices for ``horizon`` days ahead, as known on each bar.
COLUMNS = ('fan_lo80', 'fan_hi80', 'fan_width80')

LEVELS = (50, 80, 95)
DEFAULT_HORIZON = 20
EWMA_ALPHA = 0.06                 # RiskMetrics-style daily decay
MIN_SAMPLES = 500                 # known past moves before a corridor is given
MAX_DAILY_MOVE = np.log(1 / 0.6)  # about -40 % / +67 % in one day
REVERSION = 0.98                  # daily persistence of the gap to long-run variance
DEFAULT_COLOR = '#4169E1'


def clean_returns(close) -> pd.Series:
    """Daily log returns on a clean, naive DatetimeIndex; jumps set to 0."""
    s = pd.Series(close, dtype=float).dropna()
    s = s[s > 0]
    idx = pd.DatetimeIndex(pd.to_datetime(s.index, errors='coerce'))
    s.index = idx.tz_localize(None) if idx.tz is not None else idx
    s = s[~s.index.isna()].sort_index()
    s = s[~s.index.duplicated(keep='last')]
    ret = np.log(s).diff().fillna(0.0)
    return ret.where(ret.abs() <= MAX_DAILY_MOVE, 0.0)


def sigma(ret: pd.Series, h: int, reversion=REVERSION) -> pd.Series:
    """Expected standard deviation of the next *h* days' move, per day."""
    var = (ret ** 2).ewm(alpha=EWMA_ALPHA).mean()
    if reversion < 1:
        longrun = (ret ** 2).expanding(250).mean().fillna(var)
        weight = np.mean(reversion ** np.arange(1, h + 1))
        var = longrun + (var - longrun) * weight
    return np.sqrt(var * h).where(var > 0)


def moves(ret: pd.Series, h: int) -> pd.Series:
    """Log move over the *h* days after each day (NaN where still unknown)."""
    cum = ret.cumsum()
    return cum.shift(-h) - cum


def corridor(ret: pd.Series, h: int, level=80, reversion=REVERSION) -> pd.DataFrame:
    """Causal log-move bounds ``lo``/``hi`` for *h* days ahead, per day."""
    sig = sigma(ret, h, reversion)
    known = (moves(ret, h) / sig).shift(h).expanding(MIN_SAMPLES)
    tail = (1 - level / 100) / 2
    return pd.DataFrame({'lo': known.quantile(tail) * sig,
                         'hi': known.quantile(1 - tail) * sig})


def coverage(ret: pd.Series, h: int, level=80, band=None):
    """``(share of past closes inside the corridor, number of days)``."""
    band = corridor(ret, h, level) if band is None else band
    actual = moves(ret, h)
    ok = actual.notna() & band['lo'].notna() & band['hi'].notna()
    if not ok.any():
        return None, 0
    inside = (actual >= band['lo']) & (actual <= band['hi'])
    return float(inside[ok].mean()), int(ok.sum())


def fan(ret: pd.Series, horizon=DEFAULT_HORIZON, levels=LEVELS) -> pd.DataFrame:
    """Log-move bounds at the last day: index 1..horizon, columns lo50, hi50, ..."""
    rows = {}
    for h in range(1, int(horizon) + 1):
        sig = sigma(ret, h)
        z = (moves(ret, h) / sig).dropna()
        if len(z) < MIN_SAMPLES or not np.isfinite(sig.iloc[-1]):
            return pd.DataFrame()
        row = {}
        for level in levels:
            tail = (1 - level / 100) / 2
            lo, hi = z.quantile([tail, 1 - tail]) * sig.iloc[-1]
            row[f'lo{level}'], row[f'hi{level}'] = lo, hi
        rows[h] = row
    return pd.DataFrame.from_dict(rows, orient='index')


def _naive(idx) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(idx)
    return idx.tz_localize(None) if idx.tz is not None else idx


class Fan(_indicator._Indicator):

    is_oszilator = False
    name = 'Forecast corridor'

    params = {
        'horizon':  {'type': 'int', 'default': DEFAULT_HORIZON, 'min': 2, 'max': 60,
                     'label': 'Horizon (trading days)'},
        'show_hit': {'type': 'bool', 'default': True,
                     'label': 'Show past hit rate of the 80 % band'},
        'color':    {'type': 'color', 'default': DEFAULT_COLOR, 'label': 'Corridor color'},
    }

    def __init__(self, df, symbol="", horizon=DEFAULT_HORIZON, show_hit=True, color=''):
        """Initialize the indicator with the provided DataFrame and optional symbol/params."""
        super().__init__(df=df, symbol=symbol)
        try:
            self.horizon = min(60, max(2, int(horizon)))
        except (TypeError, ValueError):
            self.horizon = DEFAULT_HORIZON
        self.show_hit = (show_hit if isinstance(show_hit, bool)
                         else str(show_hit).strip().lower() in ('1', 'true', 'yes'))
        self.color = color or DEFAULT_COLOR
        self.forecast = pd.DataFrame()   # prices, indexed by future date
        self.hits = {}                   # {days ahead: (share, n)}
        # Read by tiny_chart: the zoomed view has to reach past the last bar.
        self.future_end = None
        self.future_range = None
        self.data()

    def _target_index(self) -> pd.DatetimeIndex:
        idx = pd.to_datetime(self.df.index, errors='coerce')
        if idx.isna().all() and 'Date' in self.df.columns:
            idx = pd.to_datetime(self.df['Date'], errors='coerce')
        return _naive(idx)

    def _history(self, target: pd.DatetimeIndex) -> pd.Series:
        """Full local daily closes up to the chart's end, or the chart's own."""
        if self.symbol:
            try:
                from tradinglib import four_ps
                hist = four_ps.cap_to_chart(four_ps.load_daily(self.symbol), target)
                if hist is not None and not hist.empty:
                    return hist['Close']
            except Exception:
                pass
        return pd.Series(pd.to_numeric(self.df['Close'], errors='coerce').to_numpy(),
                         index=target)

    def data(self):
        """Attach the causal 80 % corridor and prepare the fan at the last bar."""
        for column in COLUMNS:
            self.df[column] = np.nan
        if 'Close' not in self.df.columns or len(self.df) < 2:
            return
        target = self._target_index()
        if target.isna().any():
            return
        # Daily bars only: the horizon counts trading days.
        spacing = pd.Series(target).diff().dt.total_seconds().median()
        if not 0.5 * 86400 < spacing < 4 * 86400:
            return
        ret = clean_returns(self._history(target))
        if len(ret) < MIN_SAMPLES:
            return

        band = corridor(ret, self.horizon)
        close = pd.to_numeric(self.df['Close'], errors='coerce').to_numpy()
        on_chart = band.reindex(target, method='ffill')
        self.df['fan_lo80'] = close * np.exp(on_chart['lo'].to_numpy())
        self.df['fan_hi80'] = close * np.exp(on_chart['hi'].to_numpy())
        self.df['fan_width80'] = (self.df['fan_hi80'] - self.df['fan_lo80']) / close * 100

        steps = fan(ret, self.horizon)
        valid = np.flatnonzero(np.isfinite(close))
        if steps.empty or not len(valid):
            return
        last, price = target[valid[-1]].normalize(), close[valid[-1]]
        # 24/7 assets have weekend bars, everything else moves on business days.
        # A stray Sunday bar (futures) does not make an asset 24/7.
        weekend = (target.dayofweek >= 5).mean() > 0.15
        dates = pd.date_range(last + pd.Timedelta(days=1), periods=self.horizon,
                              freq='D' if weekend else 'B')
        prices = price * np.exp(steps)
        prices.index = dates
        start = pd.DataFrame(price, index=[last], columns=prices.columns)
        self.forecast = pd.concat([start, prices])
        self.future_end = dates[-1]
        self.future_range = (float(prices.min().min()), float(prices.max().max()))
        if self.show_hit:
            short = min(5, self.horizon)
            self.hits = {h: coverage(ret, h) for h in (short,)}
            self.hits[self.horizon] = coverage(ret, self.horizon, band=band)

    def add_fig(self):
        """Draw the fan to the right of the last bar."""
        self.fig = go.Figure()
        f = self.forecast
        if f.empty:
            return self.fig
        x = [d.strftime('%Y-%m-%d') for d in f.index]
        days = np.arange(len(f))
        for level, opacity in zip(sorted(LEVELS, reverse=True), (0.12, 0.18, 0.28)):
            lo, hi = f[f'lo{level}'], f[f'hi{level}']
            # One polygon; its vertices are trading days, so none lies in a rangebreak.
            self.fig.add_trace(go.Scatter(
                x=x + x[::-1], y=list(hi) + list(lo)[::-1], fill='toself',
                fillcolor=self.color, opacity=opacity, mode='lines', line=dict(width=0),
                hoverinfo='skip', showlegend=False, name=f'Fan {level} %'))
        for side in ('hi', 'lo'):
            self.fig.add_trace(go.Scatter(
                x=x, y=f[f'{side}80'], mode='lines', showlegend=False,
                line=dict(color=self.color, width=1, dash='dot'), customdata=days,
                name=f'Fan 80 % {side}',
                hovertemplate='+%{customdata} d: <b>%{y:.2f}</b><extra>80 %</extra>'))
        hits = [f'{share:.0%} ({h} d)' for h, (share, n) in sorted(self.hits.items())
                if share is not None]
        if hits:
            self.fig.add_annotation(
                x=x[-1], y=float(f['hi95'].iloc[-1]), xref='x', yref='y',
                text='80 % band, past hits:<br>' + ' / '.join(hits), showarrow=False,
                xanchor='right', yanchor='bottom', align='right',
                font=dict(color=self.color, size=11))
        return self.fig
