"""Tile colours of the dashboard's market situation."""
from tradinglib import market_assessment as ma

DATA = {
    'verdict': 'risk_on',
    'fg': {'score': 41.0, 'band': 'Fear', 'index': '^GDAXI', 'delta_30d': 5.0, 'delta_days': 30},
    'rotation': {'home': {'code': 'DE', 'quadrant': 'Leading', 'rsc': 1.7, 'rsc_prev': 3.8}},
    'correlation': {'value': -0.18, 'regime': 'neutral'},
    'sector': {'universe': 'EU Sectors', 'leader': ('Basic Resources', 6.7, 8.1),
               'laggard': ('Telecom', -6.1, -5.0)},
    'stress': {'index': '^GDAXI', 'score': 27.0, 'level': 'calm', 'divergence': True,
               'bull': 48.0, 'bear': 22.0, 'recovery_level': 'none'},
}


def test_tones_of_a_typical_day():
    assert ma.tile_tones(DATA) == {'fg': 'warn', 'rot': 'good', 'corr': 'neutral',
                                   'sec': 'good', 'flow': 'good'}


def test_limits_and_missing_blocks():
    fg = [ma.tile_tones({'fg': {'score': s}})['fg'] for s in (24, 25, 45, 55, 56)]
    assert fg == ['bad', 'warn', 'neutral', 'neutral', 'good']
    assert ma.tile_tones({'stress': {'level': 'warning', 'divergence': True}}) == {'flow': 'bad'}
    assert ma.tile_tones({'stress': {'level': 'elevated', 'bull': 50, 'bear': 20}}) == {'flow': 'warn'}
    # low score, but more bears than bulls: grey, green only with a recovery
    washed = {'level': 'calm', 'bull': 20.0, 'bear': 45.0, 'recovery_level': 'none'}
    assert ma.tile_tones({'stress': washed}) == {'flow': 'neutral'}
    assert ma.tile_tones({'stress': {**washed, 'recovery_level': 'turning'}}) == {'flow': 'good'}
    assert ma.tile_tones({'sector': {'leader': ('Utilities', 1.0, 0.5)}}) == {'sec': 'warn'}
    assert ma.tile_tones({'fg': None, 'rotation': {'home': None}}) == {}


def test_every_tone_and_state_is_mapped():
    tones = set(ma._QUAD_TONE.values()) | set(ma._CORR_TONE.values()) | set(ma._STRESS_TONE.values())
    assert tones <= set(ma._TONE_RGB)
    assert set(ma._QUAD_TONE) == set(ma._QUAD_KEYS) and set(ma._STRESS_TONE) == set(ma._STRESS_KEYS)


def test_header_renders_with_tiles(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    script = tmp_path / 'app.py'
    script.write_text('from tradinglib import i18n, market_assessment as ma\n'
                      'i18n.load_language("de")\n'
                      f'ma.assess = lambda *a, **k: {DATA!r}\n'
                      'ma.render(username="x")\n', encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception
    assert len(at.metric) == 5
    assert any('Vorsicht' in c.value for c in at.caption)
