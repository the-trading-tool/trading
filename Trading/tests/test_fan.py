"""Forecast corridor (indicator/fan.py): causal, calibrated, robust to bad data."""
import numpy as np
import pandas as pd
import pytest

from tradinglib.indicator import fan


def _close(n=2500, seed=1, freq='B', scale=0.01):
    r = np.random.default_rng(seed).normal(0, scale, n)
    return pd.Series(100 * np.exp(r.cumsum()),
                     index=pd.date_range('2015-01-01', periods=n, freq=freq))


def _frame(close):
    return pd.DataFrame({'Open': close, 'High': close, 'Low': close, 'Close': close})


def test_no_look_ahead():
    ret = fan.clean_returns(_close())
    full, cut = fan.corridor(ret, 20), fan.corridor(ret.iloc[:1500], 20)
    pd.testing.assert_frame_equal(full.iloc[:1500], cut, check_freq=False)
    assert cut.iloc[-1].notna().all()


@pytest.mark.parametrize('level', fan.LEVELS)
@pytest.mark.parametrize('h', [1, 20])
def test_coverage_matches_level(level, h):
    share, n = fan.coverage(fan.clean_returns(_close(12000)), h, level)
    assert n > 10000 and share == pytest.approx(level / 100, abs=0.04)


def test_fan_last_row_equals_causal_corridor():
    ret = fan.clean_returns(_close())
    steps, band = fan.fan(ret, 20), fan.corridor(ret, 20)
    assert steps.loc[20, 'lo80'] == pytest.approx(band['lo'].iloc[-1])
    assert steps.loc[20, 'hi80'] == pytest.approx(band['hi'].iloc[-1])


def test_bands_are_nested_and_widen():
    f = fan.fan(fan.clean_returns(_close()), 20)
    assert (f.lo95 < f.lo80).all() and (f.lo80 < f.lo50).all()
    assert (f.hi50 < f.hi80).all() and (f.hi80 < f.hi95).all()
    assert f.hi80.iloc[-1] - f.lo80.iloc[-1] > 2 * (f.hi80.iloc[0] - f.lo80.iloc[0])


def test_unadjusted_split_does_not_widen_the_fan():
    close = _close()
    split = close.copy()
    split.iloc[2490:] /= 4
    a, b = (fan.fan(fan.clean_returns(c), 20).loc[20, 'hi80'] for c in (close, split))
    assert b == pytest.approx(a, rel=0.05)


def test_indicator_draws_business_days_after_last_bar():
    close = _close()
    ind = fan.Fan(_frame(close))
    assert len(ind.forecast) == 21 and ind.forecast.index[0] == close.index[-1]
    assert (ind.forecast.index[1:].dayofweek < 5).all()
    assert ind.df['fan_lo80'].iloc[-1] == pytest.approx(ind.forecast['lo80'].iloc[-1])
    ind.add_fig()
    assert len(ind.fig.data) == 5 and len(ind.fig.layout.annotations) == 1


def test_indicator_uses_calendar_days_for_crypto():
    ind = fan.Fan(_frame(_close(freq='D')))
    assert (ind.forecast.index[-1] - ind.forecast.index[0]).days == 20


@pytest.mark.parametrize('frame', [_frame(_close(200)), _frame(_close(freq='W-MON')),
                                   _frame(_close(freq='h'))],
                         ids=['short', 'weekly', 'intraday'])
def test_unsuitable_frames_draw_nothing(frame):
    ind = fan.Fan(frame)
    ind.add_fig()
    assert len(ind.fig.data) == 0 and ind.future_end is None
    assert ind.df['fan_lo80'].isna().all()
