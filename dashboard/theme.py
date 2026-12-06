"""Dark industrial design system for the Streamlit monitoring dashboard."""
from __future__ import annotations

import streamlit as st

INK = "#E7EEF8"
INK_SOFT = "#A8B7CB"
BLUE = "#43C4D2"
BLUE_DARK = "#2498B0"
BLUE_PALE = "#173747"
CREAM = "#0B1220"
TAN = "#7F94AC"
ALERT = "#F16B73"
OK_GREEN = "#4EC59A"
AMBER = "#E9B45F"
AMBER_DEEP = "#D99B3E"
ESPRESSO = "#0B1220"
ESPRESSO_2 = "#142238"

CSS = """
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap');
:root{--ink:#E7EEF8;--muted:#93A5BC;--blue:#43C4D2;--blue-dark:#2498B0;--blue-soft:#173747;--line:#26374E;--surface:#121E31;--surface2:#17263C;--canvas:#0B1220;--green:#4EC59A;--red:#F16B73;--amber:#E9B45F}
.stApp{background:var(--canvas);color:var(--ink);font-family:'DM Sans',sans-serif}
header[data-testid="stHeader"]{background:rgba(11,18,32,.94)}
#MainMenu,footer{visibility:hidden}
.block-container{padding:1.15rem 2rem 3rem;max-width:1580px}
[data-testid="stSidebar"]{background:#101A2B;border-right:1px solid var(--line)}
[data-testid="stSidebar"]>div:first-child{padding:1rem .9rem}
[data-testid="stSidebar"] *{font-family:'DM Sans',sans-serif;color:var(--ink)}
[data-testid="stSidebar"] [data-testid="stRadio"] label{font-weight:600;padding:.3rem .4rem;border-radius:8px}
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked){background:#173747;color:#DDF8FB}
.brand-lockup{display:flex;align-items:center;gap:.65rem;font-family:'Manrope',sans-serif;font-weight:800;font-size:1rem;letter-spacing:-.03em;color:var(--ink);padding:.25rem .2rem .9rem}
.brand-mark{width:34px;height:34px;border-radius:9px;background:#173747;border:1px solid #286176;display:grid;place-items:center;color:#65D5DF}
.brand-mark svg{width:22px;height:22px}
.side-label{font-size:.65rem;text-transform:uppercase;letter-spacing:.13em;color:#70839C;font-weight:700;padding:.75rem .35rem .18rem}
.page-head{display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;margin:0 0 .55rem;padding:.2rem .1rem}
.page-head h1{font-family:'Manrope',sans-serif;font-size:1.55rem;line-height:1.2;letter-spacing:-.04em;margin:0;color:var(--ink);font-weight:800}
.page-head p{color:var(--muted);font-size:.79rem;margin:.28rem 0 0}
.page-meta{font-size:.73rem;color:var(--muted);text-align:right;white-space:nowrap;padding-top:.25rem}
.sim-notice{background:#111F32;border:1px solid #263A53;border-left:3px solid var(--blue);border-radius:8px;padding:.55rem .8rem;color:#AEBED2;font-size:.72rem;margin:.75rem 0 1rem}
.sec{font-family:'Manrope',sans-serif;font-size:1.02rem;font-weight:800;letter-spacing:-.025em;margin:1.3rem 0 .22rem;color:var(--ink);scroll-margin-top:1rem}
.sec em{font-style:normal;color:var(--blue);font-weight:600;font-size:.72rem;letter-spacing:.03em;margin-left:.3rem}
.sec-sub{color:var(--muted);font-size:.75rem;margin-bottom:.7rem}
.card{background:var(--surface);color:var(--ink);border-radius:11px;padding:.9rem 1rem;box-shadow:0 5px 18px rgba(0,0,0,.16);border:1px solid var(--line)}
.kpi{min-height:94px;position:relative;overflow:hidden}.kpi:after{content:'';position:absolute;right:-19px;top:-25px;width:72px;height:72px;border-radius:50%;background:#173747;opacity:.72}
.kpi .lbl{font-size:.65rem;letter-spacing:.075em;text-transform:uppercase;color:var(--muted);font-weight:700;position:relative;z-index:1}
.kpi .val{font-family:'Manrope',sans-serif;font-size:1.65rem;font-weight:800;line-height:1.1;letter-spacing:-.04em;margin-top:.4rem;color:var(--ink);position:relative;z-index:1}
.kpi .sub{font-size:.68rem;color:var(--muted);margin-top:.18rem;position:relative;z-index:1}
.kpi.glow{border-color:#285064}.kpi.bad{border-color:#60313C}.kpi.bad .val{color:var(--red)}
.lamp-card{min-height:205px;padding:.85rem .9rem}.lamp-card.alert{border-color:#74414A}.lamp-card.offline{border-color:#604D35}.lamp-card.unavailable{border-style:dashed}
.lamp-card .top{display:flex;justify-content:space-between;align-items:center;gap:.4rem}.lamp-card .name{font-family:'Manrope',sans-serif;font-size:.93rem;font-weight:800;letter-spacing:-.02em}
.lamp-card .loc{font-size:.68rem;color:var(--muted);text-transform:capitalize}
.chip{display:inline-block;border-radius:999px;padding:.18rem .5rem;font-size:.59rem;font-weight:700;letter-spacing:.045em;color:#06121D}
.chip.ok{background:var(--green)}.chip.alert{background:var(--red);color:#210D14}.chip.offline{background:#E9B45F;color:#2B1D08}.chip.na{background:#697B92;color:#F2F6FC}
.bar{height:5px;border-radius:99px;background:#26364B;margin:.65rem 0 .48rem;overflow:hidden}.bar>div{height:100%;border-radius:99px;background:linear-gradient(90deg,#2498B0,#43C4D2)}
.row{display:flex;justify-content:space-between;gap:.5rem;font-size:.73rem;padding:.15rem 0;color:var(--muted)}.row b{color:var(--ink);font-weight:700}
.pill{border-radius:999px;padding:.07rem .45rem;font-size:.6rem;font-weight:700}.pill.dark{background:#183746;color:#74D5DE}.pill.bright{background:#44371E;color:#F0C772}.pill.na{background:#26364B;color:#A8B7CB}
.diag{margin-top:.42rem;font-size:.67rem;color:var(--muted);border-top:1px solid #27374C;padding-top:.42rem;line-height:1.4}.diag.alert{color:#FF9299;font-weight:700}
.empty{background:#111C2D;border:1px dashed #33465F;border-radius:10px;padding:1rem 1.1rem;color:var(--muted);font-size:.8rem}
.expl{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:.9rem 1rem;color:var(--ink-soft);line-height:1.55;font-size:.78rem}
[data-testid="stPlotlyChart"]{background:var(--surface);border-radius:11px;border:1px solid var(--line);padding:.15rem;box-shadow:0 5px 18px rgba(0,0,0,.14)}
[data-testid="stDataFrame"]{border-radius:9px;overflow:hidden;border:1px solid var(--line)}
.stButton>button{background:#1E7184;color:#F1FCFF;border:1px solid #31869A;border-radius:8px;font-weight:700;padding:.38rem .8rem}
.stButton>button:hover{background:#2498B0;color:white;border:1px solid #43C4D2}
[data-testid="stSelectbox"] div[data-baseweb="select"]>div,[data-testid="stTextInput"] input{border-radius:8px;border-color:#33465F;background:#111C2D;color:var(--ink)}
[data-testid="stSlider"] [data-baseweb="slider"]{padding-top:.4rem}
[data-testid="stExpander"]{background:#111C2D;border:1px solid var(--line);border-radius:9px}
[data-testid="stMetric"]{background:var(--surface);border:1px solid var(--line);padding:.7rem .85rem;border-radius:9px}
@media(max-width:900px){.block-container{padding:1rem 1rem 2.5rem}.page-head h1{font-size:1.38rem}}
@media(max-width:640px){.block-container{padding:.7rem .7rem 2rem}[data-testid="stHorizontalBlock"]{flex-direction:column;gap:.4rem}.page-head{flex-direction:column}.page-meta{text-align:left;padding:0}.lamp-card{min-height:0}}
"""


def lamp_svg(size: int = 56, color: str = BLUE) -> str:
    """Compact inline street-lamp mark."""
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 48 48" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        f'<path d="M24 8c-6 0-10 4.2-10 9.4 0 3.6 2 5.8 3.6 7.6.9 1 1.4 2 1.4 3.2h10c0-1.2.5-2.2 1.4-3.2C32 23.2 34 21 34 17.4 34 12.2 30 8 24 8z" fill="none" stroke="{color}" stroke-width="2.2"/>'
        '<rect x="19" y="31" width="10" height="3" rx="1.5" fill="#69829E"/><rect x="21" y="35" width="6" height="3" rx="1.5" fill="#69829E"/></svg>'
    )


def inject_css() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def style_figure(fig, height: int = 460):
    """Apply the dark industrial dashboard palette to a Plotly figure."""
    fig.update_layout(
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="DM Sans, sans-serif", color=INK_SOFT, size=11),
        margin=dict(l=12, r=12, t=38, b=12),
        legend=dict(orientation="h", y=1.07, x=0, bgcolor="rgba(0,0,0,0)", font=dict(color=INK_SOFT)),
        hoverlabel=dict(bgcolor="#101A2B", font=dict(color="#E7EEF8"), bordercolor=BLUE),
    )
    fig.update_xaxes(gridcolor="#26364B", linecolor="#33465F", zeroline=False, tickfont=dict(color=INK_SOFT))
    fig.update_yaxes(gridcolor="#26364B", linecolor="#33465F", zeroline=False, tickfont=dict(color=INK_SOFT))
    return fig
