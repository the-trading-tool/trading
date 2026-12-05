"""Asset Viewer, Tab "Rotation": Spur des Assets gegen einen Vergleichswert (RRG)
bzw. im Momentum-Volumen-Raum. Rechenkern: :mod:`tradinglib.asset_rotation`.

Prototyp — Einordnung, kein Signal.
"""
from __future__ import annotations

import datetime as dt
import logging

import plotly.graph_objects as go
import streamlit as st

from tradinglib import asset_rotation as ar
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

_QUAD_COLOR = {
    "leading": "rgba(46,125,50,0.10)", "weakening": "rgba(249,171,0,0.12)",
    "lagging": "rgba(198,40,40,0.10)", "improving": "rgba(31,120,209,0.10)",
    "up_vol": "rgba(46,125,50,0.10)", "up_quiet": "rgba(249,171,0,0.12)",
    "down_vol": "rgba(198,40,40,0.10)", "down_quiet": "rgba(31,120,209,0.08)",
}
_POINT_COLOR = {
    "leading": "#2E7D32", "weakening": "#E09A00", "lagging": "#C62828", "improving": "#1F78D1",
    "up_vol": "#2E7D32", "up_quiet": "#E09A00", "down_vol": "#C62828", "down_quiet": "#1F78D1",
}


def quad_label(q: str) -> str:
    return t(f"gr.q_{q}") if q in ar.QUADRANTS_RRG else t(f"rot.q_{q}")


def arrow(dx: float, dy: float) -> str:
    """Pfeil fuer die Richtung der letzten Schritte (8 Richtungen)."""
    import math
    if dx == 0 and dy == 0:
        return "•"
    ang = math.degrees(math.atan2(dy, dx)) % 360
    return "→↗↑↖←↙↓↘"[int(((ang + 22.5) % 360) // 45)]


@st.cache_data(ttl=1800, show_spinner=False)
def _compute_cached(ticker: str, bench: str | None, freq: str, tail: int, day: str) -> dict:
    return ar.compute(ticker, bench, freq, tail)


def _figure(s: dict, kind: str, freq: str) -> go.Figure:
    xs, ys = s["trail_x"], s["trail_y"]
    cx, cy = (100.0, 100.0) if kind == "rrg" else (0.0, 1.0)
    # symmetrisch um die Mitte, damit alle vier Quadranten sichtbar bleiben
    span_x = max(abs(v - cx) for v in xs) * 1.15 or 1.0
    span_y = max(abs(v - cy) for v in ys) * 1.15 or (1.0 if kind == "rrg" else 0.2)
    if kind == "rrg":
        span_x, span_y = max(span_x, 1.5), max(span_y, 1.5)
    else:
        span_x, span_y = max(span_x, 2.0), max(span_y, 0.2)
    x0, x1, y0, y1 = cx - span_x, cx + span_x, cy - span_y, cy + span_y
    if kind == "mv":
        y0 = max(y0, 0.0)

    # Reihenfolge: oben rechts, unten rechts, unten links, oben links
    boxes = [(cx, x1, cy, y1), (cx, x1, y0, cy), (x0, cx, y0, cy), (x0, cx, cy, y1)]
    quads = (("leading", "weakening", "lagging", "improving") if kind == "rrg"
             else ("up_vol", "up_quiet", "down_quiet", "down_vol"))
    fig = go.Figure()
    for q, (qx0, qx1, qy0, qy1) in zip(quads, boxes):
        fig.add_shape(type="rect", x0=qx0, x1=qx1, y0=qy0, y1=qy1,
                      fillcolor=_QUAD_COLOR[q], line_width=0, layer="below")
        fig.add_annotation(x=qx0 + (qx1 - qx0) * (0.85 if qx0 >= cx else 0.15),
                           y=qy0 + (qy1 - qy0) * (0.92 if qy0 >= cy else 0.08),
                           text=quad_label(q), showarrow=False,
                           font=dict(size=12, color="rgba(110,110,110,0.9)"))
    fig.add_hline(y=cy, line_color="rgba(150,150,150,0.5)", line_width=1)
    fig.add_vline(x=cx, line_color="rgba(150,150,150,0.5)", line_width=1)

    n = len(xs)
    opac = [0.25 + 0.75 * i / max(n - 1, 1) for i in range(n)]
    colors = [_POINT_COLOR[q] for q in s["trail_quadrants"]]
    labels = [quad_label(q) for q in s["trail_quadrants"]]
    fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines",
                             # gerade Verbindungen: ein Spline schiesst ueber und zeigt Wege, die es nicht gab
                             line=dict(color="rgba(110,110,110,0.55)", width=2),
                             hoverinfo="skip", showlegend=False))
    # Hover-Werte in Python vorformatiert: Plotlys "%{x:+.1f}" griff im Text-Trace
    # nicht und zeigte die volle Nachkommastellenzahl.
    vals = [hover_values(kind, x, y) for x, y in zip(xs, ys)]
    custom = [[d, lb, v] for d, lb, v in zip(s["trail_dates"], labels, vals)]
    tmpl = "%{customdata[0]} · %{customdata[1]}<br>%{customdata[2]}<extra></extra>"
    fig.add_trace(go.Scatter(
        x=xs[:-1], y=ys[:-1], mode="markers",
        # aeltere Punkte kleiner und blasser
        marker=dict(size=[6 + 4 * o for o in opac[:-1]],
                    color=[_with_alpha(c, o) for c, o in zip(colors[:-1], opac[:-1])],
                    line=dict(width=0)),
        customdata=custom[:-1], hovertemplate=tmpl, showlegend=False))
    fig.add_trace(go.Scatter(
        x=[xs[-1]], y=[ys[-1]], mode="markers+text",
        marker=dict(size=16, color=colors[-1], line=dict(width=2, color="white")),
        text=[t("rot.today")], textposition="top center",
        customdata=[custom[-1]], hovertemplate=tmpl, showlegend=False))
    if n >= 2:
        fig.add_annotation(x=xs[-1], y=ys[-1], ax=xs[-2], ay=ys[-2], xref="x", yref="y",
                           axref="x", ayref="y", showarrow=True, arrowhead=3, arrowsize=1.3,
                           arrowwidth=2, arrowcolor="rgba(70,70,70,0.8)", text="")
        fig.add_annotation(x=xs[0], y=ys[0], text=f"{t('rot.start')} {s['trail_dates'][0]}",
                           showarrow=False, yshift=-12, font=dict(size=10, color="rgba(110,110,110,0.9)"))
    unit = t(f"rot.unit_{freq}")
    if kind == "rrg":
        fig.update_xaxes(title_text=t("rot.axis_rrg_x"), range=[x0, x1], zeroline=False)
        fig.update_yaxes(title_text=t("rot.axis_rrg_y"), range=[y0, y1], zeroline=False)
    else:
        fig.update_xaxes(title_text=t("rot.axis_mv_x", n=ar.FREQ[freq]["roc"], unit=unit),
                         range=[x0, x1], zeroline=False, ticksuffix=" %")
        fig.update_yaxes(title_text=t("rot.axis_mv_y", n=ar.FREQ[freq]["vol_window"], unit=unit),
                         range=[y0, y1], zeroline=False, ticksuffix="×")
    fig.update_layout(height=520, margin=dict(t=10, b=10, l=10, r=10))
    return fig


def bench_label(kind: str, ticker: str) -> str:
    """Anzeige im Vergleichs-Dropdown, Indizes mit Namen."""
    return t(f"rot.bench_{kind}", t=ar.index_label(ticker) if kind == "index" else ticker)


def hover_values(kind: str, x: float, y: float) -> str:
    """Gerundete Werte fuer den Hover-Text eines Spurpunkts."""
    if kind == "rrg":
        return f"RS-Ratio {x:.2f} / RS-Momentum {y:.2f}"
    return f"{x:+.1f} % / {y:.2f}×"


def _with_alpha(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha:.2f})"


def _summary(s: dict, freq: str) -> None:
    unit = t(f"rot.unit1_{freq}") if s["stay"] == 1 else t(f"rot.unit_{freq}")
    st.markdown(t("rot.now", q=quad_label(s["quadrant"]), n=s["stay"], unit=unit))
    if s.get("heading"):
        st.markdown(t("rot.heading", arrow=arrow(s["dx"], s["dy"]), q=quad_label(s["heading"])))
    st.caption(t(f"rot.expl_{s['quadrant']}"))


@st.fragment
def render(ticker: str, index_name: str | None, sector: str | None = None,
           currency: str | None = None, region=None, default_freq: str = "D") -> None:
    """Tab-Inhalt; eigenes Fragment, damit die Auswahl nicht den Chart neu rechnet.

    ``default_freq`` = vorgewaehlter Takt ("D"/"W", Konfig ``rotation_freq``).
    """
    cands = ar.benchmark_candidates(ticker, index_name, sector, currency)

    c1, c2, c3, c4 = st.columns([3, 3, 2, 2])
    views = ["rrg", "mv"]
    view = c1.radio(t("rot.view"), views, format_func=lambda v: t(f"rot.view_{v}"),
                    horizontal=True, key="_rot_view")
    bench = None
    if view == "rrg":
        if not cands:
            st.info(t("rot.no_bench"))
            return
        opts = [tk for _k, tk in cands]
        kinds = dict((tk, k) for k, tk in cands)
        bench = c2.selectbox(t("rot.bench"), opts,
                             format_func=lambda tk: bench_label(kinds[tk], tk),
                             key=f"_rot_bench_{ticker}")
    default_freq = default_freq if default_freq in ar.FREQ else "D"
    # Vorgabe im Key: aendert jemand die Konfig, gilt der neue Wert sofort
    # (sonst behielte Streamlit die Wahl aus der laufenden Sitzung).
    freq = c3.radio(t("rot.freq"), ["W", "D"], format_func=lambda f: t(f"rot.freq_{f}"),
                    index=["W", "D"].index(default_freq), horizontal=True,
                    key=f"_rot_freq_{default_freq}")
    tail = c4.slider(t("rot.tail"), 4, 26, 12, key="_rot_tail")

    try:
        res = _compute_cached(ticker, bench if view == "rrg" else None, freq, tail,
                              dt.date.today().isoformat())
    except Exception as e:
        logger.exception("rotation tab failed for %s", ticker)
        st.error(t("rot.error", error=e))
        return

    s = res[view]
    if not s.get("ok"):
        if view == "rrg":
            st.info(t("rot.no_rrg", t=bench, n=ar.FREQ[freq]["min_bars"] + ar.FREQ[freq]["rrg_long"]))
        else:
            st.info(t("rot.no_mv"))
        return

    _summary(s, freq)
    st.plotly_chart(_figure(s, view, freq), use_container_width=True,
                    config={"displayModeBar": False}, key=f"_rot_fig_{view}")
    stand = t("rot.stand", d=res.get("last_date") or "–")
    if view == "rrg":
        stand += " · " + t("rot.stand_bench", t=bench, d=res.get("bench_last_date") or "–")
    st.caption(stand + " · " + t("rot.disclaimer"))
    with st.expander(t("rot.how")):
        p = ar.FREQ[freq]
        st.markdown(t("rot.how_md", roc=p["roc"], vol=p["vol_window"], unit=t(f"rot.unit_{freq}"),
                      s=p["rrg_short"], l=p["rrg_long"], m=p["rrg_mom"]))
