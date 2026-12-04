"""Visual theme: palette, injected CSS, inline SVG lamp icon and Plotly styling."""
from __future__ import annotations

import streamlit as st

ESPRESSO = "#1E1410"
ESPRESSO_2 = "#2A1A12"
AMBER = "#F28C28"
AMBER_DEEP = "#E8751A"
CREAM = "#F5EBDD"
TAN = "#C9A27A"
ALERT = "#D9480F"
OK_GREEN = "#6B8E5A"

FONTS_CSS = (
    "@import url('https://fonts.googleapis.com/css2?family=Playfair+Display:ital,wght@0,500;0,600;0,700;1,500;1,600"
    "&family=Inter:wght@400;500;600&display=swap');"
)

CSS = FONTS_CSS + """
.stApp{background:radial-gradient(1100px 560px at 88% -8%,rgba(242,140,40,.16),transparent 60%),
 linear-gradient(180deg,#1E1410 0%,#2A1A12 160%);color:#F5EBDD;font-family:'Inter',sans-serif}
header[data-testid="stHeader"]{background:transparent}
#MainMenu,footer{visibility:hidden}
.block-container{padding-top:1.4rem;max-width:1340px}
[data-testid="stSidebar"]{background:#2A1A12;border-right:1px solid rgba(201,162,122,.2)}
[data-testid="stSidebar"] *{font-family:'Inter',sans-serif}
.stButton>button{background:linear-gradient(135deg,#F28C28,#E8751A);color:#1E1410;border:0;border-radius:14px;
 font-weight:600;padding:.45rem 1.1rem;box-shadow:0 0 18px rgba(242,140,40,.35)}
.stButton>button:hover{box-shadow:0 0 26px rgba(242,140,40,.6);color:#1E1410}
.serif{font-family:'Playfair Display',serif}
.hero{position:relative;overflow:hidden;border-radius:28px;padding:2.6rem 3rem;margin-bottom:1.4rem;
 background:radial-gradient(520px 300px at 90% 20%,rgba(242,140,40,.38),transparent 65%),
 linear-gradient(135deg,#2A1A12,#1E1410);border:1px solid rgba(201,162,122,.25);
 box-shadow:0 20px 60px rgba(0,0,0,.45)}
.hero .brand{display:flex;align-items:center;gap:.7rem;color:#C9A27A;letter-spacing:.22em;text-transform:uppercase;
 font-size:.78rem;font-weight:600}
.hero h1{font-family:'Playfair Display',serif;font-weight:600;font-size:3.4rem;line-height:1.08;margin:.9rem 0 .4rem;color:#F5EBDD}
.hero h1 em,.sec em{color:#F28C28;font-style:italic}
.hero p{color:#C9A27A;max-width:560px;margin:0;font-size:1.02rem}
.hero .lamp{position:absolute;right:4.5rem;top:1.2rem;opacity:.95}
.sec{font-family:'Playfair Display',serif;font-size:1.85rem;font-weight:600;margin:2.2rem 0 .3rem;color:#F5EBDD}
.sec-sub{color:#C9A27A;font-size:.9rem;margin-bottom:1rem}
.card{background:#F5EBDD;color:#2A1A12;border-radius:24px;padding:1.25rem 1.4rem;
 box-shadow:0 10px 30px rgba(0,0,0,.28);border:1px solid rgba(201,162,122,.5)}
.kpi .lbl{font-size:.72rem;letter-spacing:.14em;text-transform:uppercase;color:#8a6a4c;font-weight:600}
.kpi .val{font-family:'Playfair Display',serif;font-size:2.5rem;font-weight:600;line-height:1.1;margin-top:.3rem}
.kpi .sub{font-size:.82rem;color:#7a5c40;margin-top:.15rem}
.kpi.glow{box-shadow:0 0 0 1px rgba(242,140,40,.6),0 0 34px rgba(242,140,40,.32)}
.kpi.bad{box-shadow:0 0 0 1px rgba(217,72,15,.7),0 0 34px rgba(217,72,15,.35)}
.lamp-card{min-height:262px}
.lamp-card.alert{box-shadow:0 0 0 2px #D9480F,0 0 30px rgba(217,72,15,.4)}
.lamp-card.ok:hover{box-shadow:0 0 28px rgba(242,140,40,.45)}
.lamp-card .top{display:flex;justify-content:space-between;align-items:center}
.lamp-card .name{font-family:'Playfair Display',serif;font-size:1.25rem;font-weight:600}
.lamp-card .loc{font-size:.78rem;color:#8a6a4c;text-transform:capitalize}
.chip{display:inline-block;border-radius:999px;padding:.18rem .7rem;font-size:.7rem;font-weight:700;letter-spacing:.08em;color:#fff}
.chip.ok{background:#6B8E5A}.chip.alert{background:#D9480F;box-shadow:0 0 14px rgba(217,72,15,.55)}
.chip.na{background:#8a7a6a}
.chip.High{background:#D9480F}.chip.Medium{background:#E8751A}.chip.Low{background:#C9A27A;color:#2A1A12}
.bar{height:8px;border-radius:99px;background:rgba(42,26,18,.14);margin:.6rem 0 .5rem;overflow:hidden}
.bar>div{height:100%;border-radius:99px;background:linear-gradient(90deg,#E8751A,#F28C28);box-shadow:0 0 10px rgba(242,140,40,.7)}
.row{display:flex;justify-content:space-between;font-size:.85rem;padding:.12rem 0}
.row b{font-weight:600}
.pill{border-radius:999px;padding:.05rem .55rem;font-size:.72rem;font-weight:600}
.pill.dark{background:#2A1A12;color:#F5EBDD}.pill.bright{background:#F28C28;color:#1E1410}
.diag{margin-top:.55rem;font-size:.8rem;color:#5b4330;border-top:1px dashed rgba(42,26,18,.25);padding-top:.5rem}
.diag.alert{color:#D9480F;font-weight:600}
table.tbl{width:100%;border-collapse:separate;border-spacing:0;background:#F5EBDD;color:#2A1A12;border-radius:24px;overflow:hidden;
 box-shadow:0 10px 30px rgba(0,0,0,.28)}
.tbl th{background:#E8D9C3;text-align:left;padding:.8rem 1rem;font-size:.72rem;letter-spacing:.12em;text-transform:uppercase;color:#7a5c40}
.tbl td{padding:.75rem 1rem;border-top:1px solid rgba(42,26,18,.1);font-size:.9rem}
.empty{background:rgba(245,235,221,.06);border:1px dashed rgba(201,162,122,.45);border-radius:24px;padding:1.4rem;color:#C9A27A}
.note{color:#C9A27A;font-size:.86rem}
.expl{background:rgba(245,235,221,.06);border:1px solid rgba(201,162,122,.3);border-radius:24px;padding:1.3rem 1.5rem;color:#F5EBDD;line-height:1.6}
.expl b{color:#F28C28}
[data-testid="stPlotlyChart"]{background:rgba(42,26,18,.55);border-radius:24px;border:1px solid rgba(201,162,122,.2);padding:.4rem}
[data-testid="stDataFrame"]{border-radius:20px;overflow:hidden}
"""


def lamp_svg(size: int = 56, color: str = AMBER) -> str:
    """Small inline SVG street-lamp bulb with a soft glow."""
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 48 48" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        f'<defs><radialGradient id="glow{color[1:]}"><stop offset="0" stop-color="{color}" stop-opacity=".85"/>'
        f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></radialGradient></defs>'
        f'<circle cx="24" cy="21" r="21" fill="url(#glow{color[1:]})"/>'
        '<path d="M24 8c-6 0-10 4.2-10 9.4 0 3.6 2 5.8 3.6 7.6.9 1 1.4 2 1.4 3.2h10c0-1.2.5-2.2 1.4-3.2C32 23.2 34 21 34 17.4 '
        '34 12.2 30 8 24 8z" fill="#F5EBDD" stroke="#E8751A" stroke-width="1.5"/>'
        '<rect x="19" y="31" width="10" height="3" rx="1.5" fill="#C9A27A"/>'
        '<rect x="21" y="35" width="6" height="3" rx="1.5" fill="#C9A27A"/></svg>'
    )


def inject_css() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def style_figure(fig, height: int = 640):
    """Apply the warm espresso theme to a Plotly figure."""
    fig.update_layout(
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, sans-serif", color=CREAM, size=12),
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", y=1.04, x=0, bgcolor="rgba(0,0,0,0)", font=dict(color=TAN)),
        hoverlabel=dict(bgcolor=ESPRESSO_2, font=dict(color=CREAM), bordercolor=AMBER),
    )
    fig.update_xaxes(gridcolor="rgba(201,162,122,.12)", linecolor="rgba(201,162,122,.3)", zeroline=False)
    fig.update_yaxes(gridcolor="rgba(201,162,122,.12)", linecolor="rgba(201,162,122,.3)", zeroline=False)
    return fig
