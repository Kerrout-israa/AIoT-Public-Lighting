"""AIoT Public Lighting: real-time monitoring dashboard.  Run: streamlit run dashboard/app.py"""
from __future__ import annotations

import html
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from dashboard import data as D
from dashboard.auth import require_login
from dashboard import theme as T

st.set_page_config(page_title="AIoT Public Lighting", layout="wide")
T.inject_css()
require_login()

SPANS = {"3 h": 3, "6 h": 6, "12 h": 12, "24 h": 24}
STEPS = {"5 min / tick": 5, "15 min / tick": 15, "30 min / tick": 30, "60 min / tick": 60}


# ----------------------------------------------------------------- cached resources
@st.cache_resource(show_spinner="Loading dataset…")
def get_replay() -> D.Replay:
    return D.load_replay()


@st.cache_resource(show_spinner="Loading model…")
def get_detector():
    return D.load_detector()


@st.cache_data(show_spinner=False, max_entries=256)
def replay_window(now_s: int, hours: float, devices: tuple[str, ...] | None):
    """Raw + scored rows for [now-hours, now]; the detector gets `hours` + SCORE_HOURS of history."""
    rp, det = get_replay(), get_detector()
    now = pd.Timestamp(now_s, unit="s", tz="UTC")
    devs = list(devices) if devices else None
    raw = rp.slice(now - pd.Timedelta(hours=hours + D.SCORE_HOURS), now, devs)
    scored = D.score(det, raw)
    cut = now - pd.Timedelta(hours=hours)
    return raw[raw["sample_time_utc"] >= cut].reset_index(drop=True), scored[scored["sample_time_utc"] >= cut].reset_index(drop=True) if not scored.empty else scored


@st.cache_data(show_spinner=False, ttl=3)
def live_window(hours: float):
    raw = D.load_live(D.DB_PATH, hours + D.SCORE_HOURS)
    scored = D.score(get_detector(), raw)
    return raw, scored


@st.cache_data(show_spinner=False)
def first_detection(device: str, start_s: int, end_s: int) -> int | None:
    """Epoch seconds of the first alert the detector raises for `device` inside an incident, or None."""
    rp = get_replay()
    start, end = pd.Timestamp(start_s, unit="s", tz="UTC"), pd.Timestamp(end_s, unit="s", tz="UTC")
    scored = D.score(get_detector(), rp.slice(start - pd.Timedelta(hours=D.SCORE_HOURS), end, [device]))
    hit = scored[(scored["sample_time_utc"] >= start) & scored["alert"]] if not scored.empty else scored
    return int(hit["sample_time_utc"].iloc[0].timestamp()) if len(hit) else None


@st.cache_data(show_spinner=False)
def get_incidents() -> pd.DataFrame:
    return D.incidents(get_replay().df)


# ----------------------------------------------------------------- html helpers
def section(title: str, accent: str, sub: str = "") -> None:
    st.markdown(f'<div class="sec">{title} <em>{accent}</em></div><div class="sec-sub">{sub}</div>', unsafe_allow_html=True)


def kpi(label: str, value: str, sub: str = "", cls: str = "") -> str:
    return f'<div class="card kpi {cls}"><div class="lbl">{label}</div><div class="val">{value}</div><div class="sub">{sub}</div></div>'


def fmt_dur(td: pd.Timedelta) -> str:
    m = int(td.total_seconds() // 60)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def lamp_card(r: pd.Series) -> str:
    state = "alert" if r["alert"] else "ok"
    chip = '<span class="chip alert">ALERT</span>' if r["alert"] else (
        '<span class="chip ok">OK</span>' if r["scored"] else '<span class="chip na">NO DATA</span>')
    dark = r["environment"] == "DARK"
    diag = D.DIAGNOSIS_TEXT.get(r["diagnosis"], "Waiting for enough history to score" if not r["scored"] else r["diagnosis"])
    b = 0 if pd.isna(r["brightness"]) else r["brightness"]
    p = 0 if pd.isna(r["power"]) else r["power"]
    return (
        f'<div class="card lamp-card {state}"><div class="top"><div><div class="name">{html.escape(r["device_id"])}</div>'
        f'<div class="loc">{html.escape(str(r["location"]).replace("_", " "))}</div></div>{chip}</div>'
        f'<div class="bar"><div style="width:{min(b, 100):.0f}%"></div></div>'
        f'<div class="row"><span>Brightness</span><b>{b:.0f} %</b></div>'
        f'<div class="row"><span>Power</span><b>{p:.1f} W</b></div>'
        f'<div class="row"><span>Ambient</span><span class="pill {"dark" if dark else "bright"}">{"DARK" if dark else "BRIGHT"}</span></div>'
        f'<div class="row"><span>Motion</span><b>{"Detected" if r["motion"] else "None"}</b></div>'
        f'<div class="diag {"alert" if r["alert"] else ""}">{html.escape(diag)}</div></div>'
    )


def alerts_table(ep: pd.DataFrame) -> str:
    rows = "".join(
        f'<tr><td><b>{html.escape(e.device_id)}</b></td><td>{html.escape(D.DIAGNOSIS_TEXT.get(e.diagnosis, e.diagnosis).split(":")[0])}</td>'
        f'<td>{"≥ " if e.clipped else ""}{e.since:%d %b %H:%M}</td><td>{fmt_dur(e.duration)}</td>'
        f'<td><span class="chip {e.severity}">{e.severity.upper()}</span></td>'
        f'<td>{"Active" if e.active else "Resolved"}</td></tr>' for e in ep.itertuples())
    return ('<table class="tbl"><tr><th>Lamp</th><th>Diagnosis</th><th>Since (UTC)</th><th>Duration</th><th>Severity</th>'
            f'<th>Status</th></tr>{rows}</table>')


def empty(msg: str) -> None:
    st.markdown(f'<div class="empty">{msg}</div>', unsafe_allow_html=True)


# ----------------------------------------------------------------- charts
def lamp_chart(raw: pd.DataFrame, scored: pd.DataFrame, episodes: pd.DataFrame, truth: pd.DataFrame | None, lamp: str) -> go.Figure:
    r = raw[raw["device_id"] == lamp].copy()
    x = r["sample_time_utc"].dt.tz_localize(None)
    fig = make_subplots(rows=4, cols=1, shared_xaxes=True, vertical_spacing=0.045, row_heights=[.25, .25, .27, .23],
                        subplot_titles=("Brightness (%)", "Power (W)", "Light sensor (ADC)", "Motion rate (% of last 10 min)"))
    line = lambda c, **k: dict(color=c, width=2, **k)
    fig.add_trace(go.Scatter(x=x, y=r["requested_brightness_pct"], name="Requested", line=line(T.TAN, dash="dot")), 1, 1)
    fig.add_trace(go.Scatter(x=x, y=r["actual_brightness_pct"], name="Actual", line=line(T.AMBER), fill="tozeroy",
                             fillcolor="rgba(242,140,40,.12)"), 1, 1)
    fig.add_trace(go.Scatter(x=x, y=r["expected_power_w"], name="Expected power", line=line(T.TAN, dash="dot")), 2, 1)
    fig.add_trace(go.Scatter(x=x, y=r["actual_power_w"], name="Actual power", line=line(T.AMBER_DEEP)), 2, 1)
    fig.add_trace(go.Scatter(x=x, y=r["light_adc"], name="light_adc", line=line(T.CREAM)), 3, 1)
    rate = r["motion"].astype(float).rolling(20, min_periods=1).mean() * 100
    fig.add_trace(go.Scatter(x=x, y=rate, name="Motion rate", line=line(T.OK_GREEN), fill="tozeroy",
                             fillcolor="rgba(107,142,90,.15)"), 4, 1)
    fig.update_yaxes(range=[-3, 108], row=1, col=1)
    fig.update_yaxes(range=[-2, 102], row=4, col=1)

    def band(x0, x1, fill, line_c=None):
        fig.add_shape(type="rect", xref="x", yref="paper", x0=x0, x1=x1, y0=0, y1=1, fillcolor=fill, layer="below",
                      line=dict(color=line_c, width=1, dash="dot") if line_c else dict(width=0))

    for e in episodes[episodes["device_id"] == lamp].itertuples():
        band(e.since.tz_localize(None), (e.until + pd.Timedelta(seconds=D.SAMPLE_SECONDS)).tz_localize(None), "rgba(217,72,15,.28)")
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Detected alert",
                             marker=dict(symbol="square", size=12, color=T.ALERT)), 1, 1)
    if truth is not None and not truth.empty:
        lo, hi = x.min(), x.max()
        for t in truth[truth["device_id"] == lamp].itertuples():
            s, e = t.start.tz_localize(None), (t.end + pd.Timedelta(seconds=D.SAMPLE_SECONDS)).tz_localize(None)
            if e >= lo and s <= hi:
                band(max(s, lo), min(e, hi), "rgba(201,162,122,.14)", T.TAN)
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="True fault (demo ground truth)",
                                 marker=dict(symbol="square-open", size=12, color=T.TAN)), 1, 1)
    T.style_figure(fig, 760)
    fig.update_annotations(font=dict(color=T.TAN, size=12), x=0, xanchor="left")
    return fig


# ----------------------------------------------------------------- sidebar
st.sidebar.markdown(f'<div style="display:flex;align-items:center;gap:.5rem">{T.lamp_svg(38)}'
                    '<span class="serif" style="font-size:1.25rem">Control room</span></div>', unsafe_allow_html=True)
mode = st.sidebar.radio("Data mode", ["Replay", "Live"], help="Replay streams the offline dataset; Live reads data/telemetry.db.")
show_truth = st.sidebar.toggle("Overlay true faults (demo)", value=False,
                               help="Uses the dataset fault_* labels purely as demo ground truth. Never used for detection.")
span_label = st.sidebar.select_slider("Chart window", list(SPANS), value="6 h")
span_h = SPANS[span_label]

try:
    detector = get_detector()
    replay = get_replay() if (mode == "Replay" or D.DATASET_PATH.exists()) else None
except D.DataError as exc:
    if mode == "Replay" or "Model" in str(exc):
        st.error(str(exc))
        st.stop()
    replay = None

# ----------------------------------------------------------------- time control
playing_key = "playing"
st.session_state.setdefault(playing_key, False)
auto_key = "auto_refresh"

if mode == "Replay":
    try:
        t_min = (replay.start + pd.Timedelta(hours=D.SCORE_HOURS)).to_pydatetime().replace(tzinfo=None)
        t_max = replay.end.to_pydatetime().replace(tzinfo=None)
        inc = get_incidents()
    except D.DataError as exc:
        st.error(str(exc))
        st.stop()
    devices = replay.devices
    st.session_state.setdefault("now", t_min)
    st.session_state.setdefault("lamp", devices[0])

    def jump():
        i = st.session_state["incident"]
        if i is None:
            return
        row = inc.loc[i]
        dur = row.end - row.start
        try:
            hit = first_detection(row.device_id, int(row.start.timestamp()), int(row.end.timestamp()))
        except D.DataError:
            hit = None
        # land 20 min after the first alert so the shaded band is visible; otherwise mid-incident
        t = (pd.Timestamp(hit, unit="s", tz="UTC") + pd.Timedelta(minutes=20)) if hit else row.start + dur * 0.75
        t = min(t, row.end + pd.Timedelta(minutes=30))
        st.session_state["now"] = min(t.to_pydatetime().replace(tzinfo=None), t_max)
        st.session_state["lamp"] = row.device_id
        st.session_state[playing_key] = False

    labels = {i: f"{r.device_id} · {D.FAULT_LABELS.get(r.fault, r.fault)} · {r.start:%d %b %H:%M}–{r.end:%H:%M}" for i, r in inc.iterrows()}
    st.sidebar.selectbox("Jump to incident", list(labels), index=None, key="incident", format_func=labels.get,
                         placeholder="Select a known fault episode", on_change=jump,
                         help="Known fault episodes, derived from the fault_* label columns (demo only).")
    step_min = STEPS[st.sidebar.selectbox("Playback speed", list(STEPS), index=1)]
    if st.session_state[playing_key]:
        nxt = st.session_state["now"] + timedelta(minutes=step_min)
        st.session_state["now"] = min(nxt, t_max)
        if nxt >= t_max:
            st.session_state[playing_key] = False
    st.sidebar.slider("Playhead (UTC)", t_min, t_max, key="now", step=timedelta(minutes=5), format="DD MMM YYYY, HH:mm")
    if st.sidebar.button("Pause" if st.session_state[playing_key] else "Play", width="stretch"):
        st.session_state[playing_key] = not st.session_state[playing_key]
        st.rerun()
    now = pd.Timestamp(st.session_state["now"], tz="UTC")
    ref_time = now
else:
    st.session_state.setdefault(auto_key, True)
    st.sidebar.toggle("Auto-refresh (5 s)", key=auto_key)
    if st.sidebar.button("Refresh now", width="stretch"):
        live_window.clear()
    devices = replay.devices if replay else []
    inc = None

# ----------------------------------------------------------------- load window
try:
    if mode == "Replay":
        raw_all, scored_all = replay_window(int(now.timestamp()), span_h, None)
        raw_fleet = raw_all[raw_all["sample_time_utc"] > now - pd.Timedelta(hours=D.SCORE_HOURS)]
        scored_fleet = scored_all[scored_all["sample_time_utc"] > now - pd.Timedelta(hours=D.SCORE_HOURS)] if not scored_all.empty else scored_all
        locations = replay.locations
        totals = replay.fleet_totals(now)
    else:
        raw_all, scored_all = live_window(span_h)
        devices = sorted(raw_all["device_id"].unique())
        now = raw_all["sample_time_utc"].max()
        ref_time = pd.Timestamp.now(tz="UTC")
        cut = now - pd.Timedelta(hours=D.SCORE_HOURS)
        raw_fleet = raw_all[raw_all["sample_time_utc"] > cut]
        scored_fleet = scored_all[scored_all["sample_time_utc"] > cut] if not scored_all.empty else scored_all
        locations = replay.locations if replay else {}
        lastw = raw_fleet.sort_values("sample_time_utc").groupby("device_id").tail(1)
        n_rows = len(raw_fleet)
        base = n_rows * D.FULL_POWER_W * D.SAMPLE_SECONDS / 3600
        act = raw_fleet["actual_power_w"].sum() * D.SAMPLE_SECONDS / 3600
        totals = {"power_w": float(lastw["actual_power_w"].sum()), "saved_kwh": (base - act) / 1000,
                  "saved_pct": 100 * (base - act) / base if base else 0.0}
except D.DataError as exc:
    st.markdown(f'<div class="hero"><div class="brand">{T.lamp_svg(30)} AIoT Public Lighting</div>'
                '<h1>Make Life <em>Brighter</em></h1></div>', unsafe_allow_html=True)
    (st.warning if mode == "Live" else st.error)(str(exc))
    st.stop()

snap = D.fleet_snapshot(raw_fleet, scored_fleet, devices, locations, ref_time)
episodes = D.alert_episodes(scored_fleet)
active_alerts = int(snap["alert"].sum())
if scored_fleet.empty:
    st.info("Detector warming up: it needs about 20 minutes of history per lamp (40 samples at 30 s). "
            "Keep the gateway and publisher running; alert status appears automatically.")

# ----------------------------------------------------------------- hero + KPIs
st.markdown(
    f'<div class="hero"><div class="lamp">{T.lamp_svg(120)}</div><div class="brand">{T.lamp_svg(26)} AIoT Public Lighting</div>'
    '<h1>Make Life <em>Brighter</em></h1><p>Intelligent street lighting that senses, adapts and tells you the moment '
    'something needs attention.</p></div>', unsafe_allow_html=True)
st.caption(f"{'Replay' if mode == 'Replay' else 'Live'} · now = {now:%d %b %Y, %H:%M} UTC · detector scored on the trailing {D.SCORE_HOURS} h per lamp")
saved_sub = f"vs. always 100 % ({D.FULL_POWER_W:.0f} W per lamp)"
k = st.columns(4)
k[0].markdown(kpi("Lamps online", f"{int(snap['online'].sum())} / {len(snap)}", "reporting in the last 2 min", "glow"), unsafe_allow_html=True)
k[1].markdown(kpi("Active alerts", str(active_alerts), "lamps needing attention" if active_alerts else "all lamps healthy",
                  "bad" if active_alerts else ""), unsafe_allow_html=True)
k[2].markdown(kpi("Fleet power", f"{totals['power_w']:.0f} W", f"of {len(snap) * D.FULL_POWER_W:.0f} W at full output", "glow"), unsafe_allow_html=True)
k[3].markdown(kpi("Energy saved", f"{totals['saved_kwh']:.1f} kWh", f"{totals['saved_pct']:.0f} % {saved_sub}", "glow"), unsafe_allow_html=True)

# ----------------------------------------------------------------- fleet grid
section("Fleet", "overview", "Latest reading and detector verdict for every lamp.")
for start in range(0, len(snap), 5):
    cols = st.columns(5)
    for col, (_, r) in zip(cols, snap.iloc[start:start + 5].iterrows()):
        col.markdown(lamp_card(r), unsafe_allow_html=True)

# ----------------------------------------------------------------- charts
section("Lamp", "telemetry", "Detected alert periods are shaded red-orange.")
sel_default = st.session_state.get("lamp", devices[0] if devices else None)
if sel_default not in devices:
    st.session_state["lamp"] = devices[0] if devices else None
lamp = st.selectbox("Lamp", devices, key="lamp", label_visibility="collapsed") if devices else None
if lamp and not raw_all.empty:
    truth = None
    if show_truth and mode == "Replay":
        truth = get_incidents()
    elif show_truth:
        st.caption("True-fault overlay needs the offline dataset labels, which Live mode does not have.")
    st.plotly_chart(lamp_chart(raw_all, scored_all, D.alert_episodes(scored_all), truth, lamp), width="stretch")
else:
    empty("No telemetry available for this window yet.")

# ----------------------------------------------------------------- alerts
section("Active", "alerts", f"Alert episodes in the trailing {D.SCORE_HOURS} h, newest first. “≥” means the episode began before the window.")
if episodes.empty:
    empty("No alerts in the current window. Every lamp is behaving as expected.")
else:
    st.markdown(alerts_table(episodes), unsafe_allow_html=True)

# ----------------------------------------------------------------- reliability
section("Ingestion", "reliability", "Gateway delivery health: gaps, duplicates, restarts and out-of-order messages.")
if mode == "Replay":
    empty("Reliability metrics are <b>not available in replay mode</b>: they come from the gateway’s <code>ingestion_events</code> table. Switch to Live mode.")
else:
    try:
        rel = D.reliability(D.DB_PATH)
        c = st.columns(4)
        for col, (lab, key) in zip(c, [("Gaps", "GAP"), ("Duplicates", "DUPLICATE"), ("Restarts", "RESTART"), ("Out of order", "OUT_OF_ORDER")]):
            col.markdown(kpi(lab, str(rel["counts"][key]), "events recorded"), unsafe_allow_html=True)
        if not rel["per_device"].empty:
            st.dataframe(rel["per_device"], width="stretch")
        if not rel["recent"].empty:
            st.caption("Latest ingestion events")
            st.dataframe(rel["recent"], width="stretch", hide_index=True)
    except D.DataError as exc:
        st.warning(str(exc))

# ----------------------------------------------------------------- model
section("Detection", "model", "Offline evaluation of the hybrid detector (reports/ml/metrics.json).")
M = D.load_metrics()
if not M:
    empty("`reports/ml/metrics.json` is missing or unreadable. Run the notebook to regenerate it.")
else:
    res = pd.DataFrame(M["results"]).T
    deployed = "Rules + LDR flatline + run-length"
    best = res.loc[deployed] if deployed in res.index else res.iloc[0]
    left, right = st.columns([1, 1.25])
    with left:
        m = st.columns(3)
        m[0].markdown(kpi("Precision", f"{best['precision']:.2f}", "", "glow"), unsafe_allow_html=True)
        m[1].markdown(kpi("Recall", f"{best['recall']:.2f}", "", "glow"), unsafe_allow_html=True)
        m[2].markdown(kpi("F1", f"{best['f1']:.2f}", f"episodes {best['episodes_detected']}", "glow"), unsafe_allow_html=True)
        st.caption(f"Deployed configuration: {deployed}. {M.get('evaluation', '')}")
    with right:
        st.markdown(
            '<div class="expl"><b>How it works.</b> Each lamp reports light, motion, requested and actual brightness and power. '
            '<b>Consistency rules</b> catch a lamp that is commanded on but dark, or draws more power than expected. '
            'A <b>light-sensor flatline</b> check flags an LDR whose reading stops moving. '
            'A <b>motion run-length</b> model learns how long a motion sensor normally stays high or low for each lamp and hour, '
            'and flags runs far beyond that. The detector only learns from healthy data, and each lamp is judged on its own recent history.</div>',
            unsafe_allow_html=True)
    show = res[["precision", "recall", "f1", "false_alerts_per_lamp_day", "episodes_detected"]].rename(
        columns={"false_alerts_per_lamp_day": "false alerts / lamp-day", "episodes_detected": "episodes"})
    st.markdown("**Ablation: what each component adds**")
    st.dataframe(show.style.format({"precision": "{:.3f}", "recall": "{:.3f}", "f1": "{:.3f}", "false alerts / lamp-day": "{:.3f}"}),
                 width="stretch")
    rbf = pd.DataFrame({k: {m_: v for m_, v in d.items() if m_ != "rows"} for k, d in M["recall_by_fault"].items()}).T
    hm = go.Figure(go.Heatmap(z=rbf.values, x=list(rbf.columns), y=[D.FAULT_LABELS.get(i, i.replace("_", " ").title()) for i in rbf.index],
                              colorscale=[[0, T.ESPRESSO_2], [.5, T.AMBER_DEEP], [1, T.CREAM]], zmin=0, zmax=1,
                              text=[[f"{v:.2f}" for v in row] for row in rbf.values], texttemplate="%{text}",
                              colorbar=dict(title="Recall")))
    T.style_figure(hm, 330)
    hm.update_layout(title=dict(text="Recall by fault type", font=dict(color=T.TAN, size=14)))
    hm.update_xaxes(tickangle=-15)
    st.plotly_chart(hm, width="stretch")

# ----------------------------------------------------------------- playback / auto refresh loop
if mode == "Replay" and st.session_state[playing_key]:
    time.sleep(1.0)
    st.rerun()
elif mode == "Live" and st.session_state.get(auto_key):
    time.sleep(5.0)
    st.rerun()
