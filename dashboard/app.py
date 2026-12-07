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

# Apply cross-view navigation before constructing the navigation widget.
pending_view = st.session_state.pop("_pending_view", None)
if pending_view:
    st.session_state["view"] = pending_view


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
    scored = D.score_live(get_detector(), raw)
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
    anchor = title.lower().replace(" ", "-")
    st.markdown(f'<div class="sec" id="{anchor}">{title} <em>{accent}</em></div><div class="sec-sub">{sub}</div>', unsafe_allow_html=True)


def kpi(label: str, value: str, sub: str = "", cls: str = "") -> str:
    return f'<div class="card kpi {cls}"><div class="lbl">{label}</div><div class="val">{value}</div><div class="sub">{sub}</div></div>'


def fmt_dur(td: pd.Timedelta) -> str:
    m = int(td.total_seconds() // 60)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def lamp_status(row: pd.Series) -> str:
    return D.device_status(row)


def lamp_card(r: pd.Series) -> str:
    status = r["status"]
    state = {"Offline": "offline", "Unavailable": "unavailable"}.get(status, "normal")
    chip_class = {"Online": "ok", "Offline": "offline", "Unavailable": "na"}[status]
    chip = f'<span class="chip {chip_class}">{html.escape(status.upper())}</span>'
    env = str(r["environment"]).upper()
    env_class = "dark" if env == "DARK" else "bright" if env == "BRIGHT" else "na"
    env_text = env if env in {"DARK", "BRIGHT"} else "UNAVAILABLE"
    diag = (D.DIAGNOSIS_TEXT.get(r["diagnosis"], r["diagnosis"]) if r["scored"] else
            "Detector warming up / not evaluated" if not pd.isna(r["last_seen"]) else "No telemetry available")
    if status == "Offline":
        diag = f"Telemetry is stale · last result: {diag}" if r["scored"] else "Telemetry is stale · detector result unavailable"
    b = None if pd.isna(r["brightness"]) else r["brightness"]
    p = None if pd.isna(r["power"]) else r["power"]
    brightness = f"{b:.0f} %" if b is not None else "—"
    power = f"{p:.1f} W" if p is not None else "—"
    bar_width = min(max(b, 0), 100) if b is not None else 0
    motion = "Unavailable" if pd.isna(r["motion"]) else "Detected" if r["motion"] else "None"
    last_seen = f'{r["last_seen"]:%d %b %H:%M} UTC' if pd.notna(r["last_seen"]) else "Unavailable"
    return (
        f'<div class="card lamp-card {state}"><div class="top"><div><div class="name">{html.escape(r["device_id"])}</div>'
        f'<div class="loc">{html.escape(str(r["location"]).replace("_", " "))}</div></div>{chip}</div>'
        f'<div class="bar"><div style="width:{bar_width:.0f}%"></div></div>'
        f'<div class="row"><span>Brightness</span><b>{brightness}</b></div>'
        f'<div class="row"><span>Power</span><b>{power}</b></div>'
        f'<div class="row"><span>Ambient</span><span class="pill {env_class}">{env_text}</span></div>'
        f'<div class="row"><span>Motion</span><b>{motion}</b></div>'
        f'<div class="row"><span>Last report</span><b>{last_seen}</b></div>'
        f'<div class="row"><span>AI evaluation</span><b>{html.escape(r["evaluation_status"])}</b></div>'
        f'<div class="diag {"alert" if r["alert"] else ""}">{html.escape(diag)}</div></div>'
    )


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
    fig.add_trace(go.Scatter(x=x, y=r["actual_brightness_pct"], name="Actual", line=line(T.BLUE), fill="tozeroy",
                             fillcolor="rgba(82,127,199,.10)"), 1, 1)
    fig.add_trace(go.Scatter(x=x, y=r["expected_power_w"], name="Expected power", line=line(T.TAN, dash="dot")), 2, 1)
    fig.add_trace(go.Scatter(x=x, y=r["actual_power_w"], name="Actual power", line=line(T.BLUE_DARK)), 2, 1)
    fig.add_trace(go.Scatter(x=x, y=r["light_adc"], name="light_adc", line=line(T.AMBER_DEEP)), 3, 1)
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


# ----------------------------------------------------------------- view helpers
def anomaly_table(episodes: pd.DataFrame, snapshot: pd.DataFrame, limit: int | None = None) -> pd.DataFrame:
    if episodes.empty:
        return pd.DataFrame()
    context = snapshot[["device_id", "status", "brightness", "power", "environment", "motion"]]
    joined = episodes.merge(context, on="device_id", how="left")
    if limit is not None:
        joined = joined.head(limit)
    return pd.DataFrame({
        "Lamp": joined["device_id"],
        "Diagnosis": joined["diagnosis"].map(lambda d: D.DIAGNOSIS_TEXT.get(d, d)),
        "First detected (UTC)": joined["since"],
        "Last flagged (UTC)": joined["until"],
        "Episode length": joined["duration"].map(fmt_dur),
        "State": joined["active"].map({True: "Active", False: "Resolved"}),
        "Network status": joined["status"],
        "Brightness (%)": joined["brightness"].map(lambda v: f"{v:.0f}" if pd.notna(v) else "—"),
        "Power (W)": joined["power"].map(lambda v: f"{v:.1f}" if pd.notna(v) else "—"),
        "Ambient": joined["environment"].fillna("Unavailable"),
        "Motion": joined["motion"].map(lambda v: "Unavailable" if pd.isna(v) else "Detected" if v else "None"),
    })


def select_lamp_from_table(event, frame: pd.DataFrame, widget_key: str) -> None:
    rows = getattr(getattr(event, "selection", None), "rows", [])
    if not rows or frame.empty:
        return
    row_number = rows[0]
    lamp_id = str(frame.iloc[row_number]["Lamp"])
    signature = (widget_key, row_number, lamp_id)
    if signature == st.session_state.get("_last_opened_row"):
        return
    st.session_state["_last_opened_row"] = signature
    st.session_state["lamp"] = lamp_id
    st.session_state["_pending_view"] = "Lamp Details"
    st.rerun()


def fleet_power_chart(raw: pd.DataFrame) -> go.Figure:
    trend = raw.groupby("sample_time_utc", as_index=False)["actual_power_w"].sum()
    fig = go.Figure(go.Scatter(x=trend["sample_time_utc"], y=trend["actual_power_w"], name="Observed fleet power",
                               mode="lines", line=dict(color=T.BLUE, width=2), fill="tozeroy",
                               fillcolor="rgba(67,196,210,.10)"))
    fig.update_layout(title="Fleet power · observed readings", xaxis_title="Time (UTC)", yaxis_title="Power (W)")
    return T.style_figure(fig, 340)


def page_header(title: str, subtitle: str, mode: str, now: pd.Timestamp) -> None:
    mode_label = "Replay · simulated telemetry" if mode == "Replay" else "Live · gateway-ingested telemetry"
    st.markdown(f'<div class="page-head"><div><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p></div>'
                f'<div class="page-meta">{mode_label}<br>{now:%d %b %Y, %H:%M} UTC</div></div>', unsafe_allow_html=True)
    st.markdown('<div class="sim-notice">Prototype data is simulated or modelled. “Live” means records are being ingested by the gateway; it does not mean measurements from deployed physical streetlights.</div>',
                unsafe_allow_html=True)


# ----------------------------------------------------------------- navigation and controls
st.sidebar.markdown(f'<div class="brand-lockup"><span class="brand-mark">{T.lamp_svg(22)}</span>'
                    '<span>CityLight<span style="display:block;font:600 .62rem DM Sans,sans-serif;color:#8294AC;letter-spacing:.09em;text-transform:uppercase">Monitoring</span></span></div>',
                    unsafe_allow_html=True)
VIEW_OPTIONS = ["Overview", "Lighting Network", "AI Insights", "Lamp Details", "System Health"]
st.session_state.setdefault("view", "Overview")
st.sidebar.radio("Workspace", VIEW_OPTIONS, key="view")
st.sidebar.markdown('<div class="side-label">Data controls</div>', unsafe_allow_html=True)
mode = st.sidebar.radio("Data mode", ["Replay", "Live"], help="Replay browses the offline dataset; Live reads gateway-ingested telemetry from data/telemetry.db.")
if mode == "Replay":
    show_truth = st.sidebar.toggle("Overlay demo fault labels", value=False,
                                   help="Displays synthetic dataset ground truth for comparison. It is never used by the detector.")
else:
    show_truth = False
span_label = st.sidebar.select_slider("Chart history", list(SPANS), value="6 h")
span_h = SPANS[span_label]

try:
    detector = get_detector()
    replay = get_replay() if (mode == "Replay" or D.DATASET_PATH.exists()) else None
except D.DataError as exc:
    st.error(str(exc))
    st.stop()

# ----------------------------------------------------------------- replay/live time controls
playing_key = "playing"
st.session_state.setdefault(playing_key, False)
auto_key = "auto_refresh"
inc = None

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
    if devices:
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
        t = (pd.Timestamp(hit, unit="s", tz="UTC") + pd.Timedelta(minutes=20)) if hit else row.start + dur * 0.75
        t = min(t, row.end + pd.Timedelta(minutes=30))
        st.session_state["now"] = min(t.to_pydatetime().replace(tzinfo=None), t_max)
        st.session_state["lamp"] = row.device_id
        st.session_state[playing_key] = False
        st.session_state["view"] = "Lamp Details"

    labels = {i: f"{r.device_id} · {D.FAULT_LABELS.get(r.fault, r.fault)} · {r.start:%d %b %H:%M}–{r.end:%H:%M}"
              for i, r in inc.iterrows()}
    st.sidebar.selectbox("Jump to incident", list(labels), index=None, key="incident", format_func=labels.get,
                         placeholder="Select a demo fault episode", on_change=jump,
                         help="Known synthetic fault episodes from the Replay dataset.")
    step_min = STEPS[st.sidebar.selectbox("Playback speed", list(STEPS), index=1)]
    if st.session_state[playing_key]:
        nxt = st.session_state["now"] + timedelta(minutes=step_min)
        st.session_state["now"] = min(nxt, t_max)
        if nxt >= t_max:
            st.session_state[playing_key] = False
    st.sidebar.slider("Replay playhead (UTC)", t_min, t_max, key="now", step=timedelta(minutes=5), format="DD MMM YYYY, HH:mm")
    if st.sidebar.button("Pause replay" if st.session_state[playing_key] else "Play replay", width="stretch"):
        st.session_state[playing_key] = not st.session_state[playing_key]
        st.rerun()
    now = pd.Timestamp(st.session_state["now"], tz="UTC")
    ref_time = now
else:
    st.session_state.setdefault(auto_key, True)
    st.sidebar.toggle("Auto-refresh every 5 s", key=auto_key)
    if st.sidebar.button("Refresh live data", width="stretch"):
        live_window.clear()
    devices = replay.devices if replay else []
    ref_time = pd.Timestamp.now(tz="UTC")

# ----------------------------------------------------------------- data window and current fleet state
try:
    if mode == "Replay":
        raw_all, scored_all = replay_window(int(now.timestamp()), span_h, None)
        raw_fleet = raw_all[raw_all["sample_time_utc"] > now - pd.Timedelta(hours=D.SCORE_HOURS)]
        scored_fleet = scored_all[scored_all["sample_time_utc"] > now - pd.Timedelta(hours=D.SCORE_HOURS)] if not scored_all.empty else scored_all
        locations = replay.locations
        totals = replay.fleet_totals(now)
        snapshot_raw = (replay.df[replay.df["sample_time_utc"] <= now]
                        .sort_values("sample_time_utc").groupby("device_id").tail(1))
    else:
        raw_history, scored_history = live_window(span_h)
        now = raw_history["sample_time_utc"].max()
        chart_cut = now - pd.Timedelta(hours=span_h)
        raw_all = raw_history[raw_history["sample_time_utc"] >= chart_cut].reset_index(drop=True)
        scored_all = scored_history[scored_history["sample_time_utc"] >= chart_cut].reset_index(drop=True) if not scored_history.empty else scored_history
        snapshot_raw = D.live_inventory(D.DB_PATH)
        devices = sorted(snapshot_raw["device_id"].unique())
        ref_time = pd.Timestamp.now(tz="UTC")
        cut = now - pd.Timedelta(hours=D.SCORE_HOURS)
        raw_fleet = raw_all[raw_all["sample_time_utc"] > cut]
        scored_fleet = scored_all[scored_all["sample_time_utc"] > cut] if not scored_all.empty else scored_all
        locations = replay.locations if replay else {}
        lastw = raw_fleet.sort_values("sample_time_utc").groupby("device_id").tail(1)
        n_rows = len(raw_fleet)
        base = n_rows * D.FULL_POWER_W * D.SAMPLE_SECONDS / 3600
        act = raw_fleet["actual_power_w"].sum() * D.SAMPLE_SECONDS / 3600
        online_lastw = lastw[(ref_time - lastw["sample_time_utc"]) <= pd.Timedelta(minutes=2)]
        totals = {"power_w": float(online_lastw["actual_power_w"].sum()), "saved_kwh": (base - act) / 1000,
                  "saved_pct": 100 * (base - act) / base if base else 0.0}
except D.DataError as exc:
    page_header("Lighting operations", "Fleet monitoring", mode, pd.Timestamp.now(tz="UTC"))
    (st.warning if mode == "Live" else st.error)(str(exc))
    st.stop()

snap = D.fleet_snapshot(snapshot_raw, scored_fleet, devices, locations, ref_time)
if not snap.empty:
    snap["status"] = snap.apply(lamp_status, axis=1)
    snap["evaluation_status"] = snap.apply(D.evaluation_status, axis=1)
episodes = D.alert_episodes(scored_fleet)
active_alerts = int(snap["alert"].sum()) if not snap.empty else 0
if scored_fleet.empty:
    st.info("Detector warming up: each lamp needs about 20 minutes of history (41 samples on the 30-second grid) before it can be scored.")

# Keep the selected lamp valid as the data mode/window changes.
if st.session_state.get("lamp") not in devices:
    st.session_state["lamp"] = devices[0] if devices else None

view = st.session_state["view"]

if view == "Overview":
    page_header("Lighting operations", "Operational overview of the connected public-lighting fleet.", mode, now)
    status_counts = snap["status"].value_counts().to_dict() if not snap.empty else {}
    evaluation_counts = snap["evaluation_status"].value_counts().to_dict() if not snap.empty else {}
    online_count = status_counts.get("Online", 0)
    offline_count = status_counts.get("Offline", 0)
    full_power = len(snap) * D.FULL_POWER_W
    k = st.columns(5)
    k[0].markdown(kpi("Total lamps", str(len(snap)), "in the current fleet view"), unsafe_allow_html=True)
    k[1].markdown(kpi("Online", f"{online_count} / {len(snap)}", "telemetry within 2 min", "glow"), unsafe_allow_html=True)
    k[2].markdown(kpi("Offline", str(offline_count), "last telemetry is over 2 min old", "bad" if offline_count else ""), unsafe_allow_html=True)
    k[3].markdown(kpi("Active AI detections", str(active_alerts), "latest score · check lamp freshness", "bad" if active_alerts else ""), unsafe_allow_html=True)
    k[4].markdown(kpi("Fleet power", f"{totals['power_w']:.0f} W", f"online lamps only · nominal full output {full_power:.0f} W"), unsafe_allow_html=True)
    saved_period = "since replay start" if mode == "Replay" else "estimated over the last 3 h of observed samples"
    st.caption(f"Estimated energy saved: {totals['saved_kwh']:.1f} kWh ({totals['saved_pct']:.0f}% vs. a fixed {D.FULL_POWER_W:.0f} W/lamp baseline), {saved_period}.")

    connectivity_text = " &nbsp;·&nbsp; ".join(
        f"<b>{name}</b> {status_counts.get(name, 0)}" for name in ["Online", "Offline", "Unavailable"]
    )
    evaluation_text = " &nbsp;·&nbsp; ".join(
        f"<b>{name}</b> {evaluation_counts.get(name, 0)}"
        for name in ["Warming up / Not evaluated", "Normal", "Anomaly detected"]
    )
    st.markdown(
        f'<div class="sec">Fleet status</div><div class="sec-sub">Device connectivity</div>'
        f'<div class="expl">{connectivity_text}</div><div class="sec-sub">AI evaluation</div>'
        f'<div class="expl">{evaluation_text}</div>',
        unsafe_allow_html=True,
    )

    if not snap.empty:
        priority = {"Offline": 0, "Unavailable": 1, "Online": 2}
        preview = snap.assign(_priority=snap["status"].map(priority)).sort_values(["_priority", "device_id"]).head(4).drop(columns="_priority")
        st.markdown('<div class="sec">Lamp status</div>', unsafe_allow_html=True)
        cols = st.columns(4)
        for col, (_, row) in zip(cols, preview.iterrows()):
            col.markdown(lamp_card(row), unsafe_allow_html=True)
        if st.button("Open lighting network", key="overview_network"):
            st.session_state["_pending_view"] = "Lighting Network"
            st.rerun()
    else:
        empty("No lamp readings are available in this window.")

    left, right = st.columns([1.25, 1])
    with left:
        st.markdown('<div class="sec">Fleet power trend</div><div class="sec-sub">Sum of actual_power_w values observed at each sample time.</div>', unsafe_allow_html=True)
        if not raw_all.empty:
            st.plotly_chart(fleet_power_chart(raw_all), width="stretch", key="overview_power")
        else:
            empty("No power readings are available for this period.")
    with right:
        st.markdown('<div class="sec">Recent AI detections</div><div class="sec-sub">Select a detection row to inspect its lamp and telemetry.</div>', unsafe_allow_html=True)
        recent_full = anomaly_table(episodes, snap, limit=5)
        if recent_full.empty:
            empty("No detector anomalies in the current 3-hour window.")
        else:
            recent = recent_full[["Lamp", "Diagnosis", "First detected (UTC)", "State", "Network status"]]
            event = st.dataframe(recent, key="overview_anomalies", on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch")
            select_lamp_from_table(event, recent, "overview_anomalies")

elif view == "Lighting Network":
    page_header("Lighting network", "Search and filter lamps by current telemetry and detector availability.", mode, now)
    query_col, status_col, evaluation_col = st.columns([1.3, 1, 1])
    with query_col:
        search = st.text_input("Search lamps", placeholder="Lamp ID or location", key="network_search")
    with status_col:
        status_filter = st.selectbox("Device status", ["All", "Online", "Offline", "Unavailable"], key="network_status")
    with evaluation_col:
        evaluation_filter = st.selectbox(
            "AI evaluation",
            ["All", "Warming up / Not evaluated", "Normal", "Anomaly detected"],
            key="network_evaluation",
        )
    listing = snap.copy()
    if search.strip():
        mask = listing["device_id"].str.contains(search.strip(), case=False, na=False) | listing["location"].astype(str).str.contains(search.strip(), case=False, na=False)
        listing = listing[mask]
    if status_filter != "All":
        listing = listing[listing["status"] == status_filter]
    if evaluation_filter != "All":
        listing = listing[listing["evaluation_status"] == evaluation_filter]
    if listing.empty:
        empty("No lamps match this search and status filter.")
    else:
        network_table = listing[["device_id", "location", "status", "evaluation_status", "online", "last_seen", "brightness", "power", "environment", "motion", "diagnosis"]].rename(columns={
            "device_id": "Lamp", "location": "Location", "status": "Device status",
            "evaluation_status": "AI evaluation", "online": "Online now", "last_seen": "Last telemetry (UTC)",
            "brightness": "Brightness (%)", "power": "Power (W)", "environment": "Ambient", "motion": "Motion", "diagnosis": "Detector result"})
        network_table["Detector result"] = listing.apply(
            lambda r: ("Last result · " if r["status"] == "Offline" else "") + D.DIAGNOSIS_TEXT.get(r["diagnosis"], r["diagnosis"])
            if r["scored"] else "Not evaluated yet", axis=1).values
        event = st.dataframe(network_table, key="network_lamps", on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch")
        select_lamp_from_table(event, network_table, "network_lamps")
        st.caption("Select a row to open that lamp’s details. Device status reflects telemetry freshness; AI evaluation is shown separately.")

elif view == "AI Insights":
    page_header("AI insights", "Anomaly episodes raised by the existing detector; detections are not confirmation of physical faults.", mode, now)
    st.markdown(kpi("Active AI detections", str(active_alerts), "latest score in the trailing 3 h · check network status"), unsafe_allow_html=True)
    insights = anomaly_table(episodes, snap)
    if insights.empty:
        empty("No detector anomalies were recorded in the current 3-hour scoring window.")
    else:
        st.caption("Episodes are grouped from consecutive detector alerts with the same diagnosis. Active means the last scored row still flags the episode. No confidence score or severity is generated by this detector.")
        event = st.dataframe(insights, key="ai_anomalies", on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch")
        select_lamp_from_table(event, insights, "ai_anomalies")

elif view == "Lamp Details":
    page_header("Lamp details", "Current readings, detector state, and history for one lamp.", mode, now)
    if not devices:
        empty("No lamp data is available in this window.")
    else:
        lamp = st.selectbox("Lamp", devices, key="lamp")
        current = snap.loc[snap["device_id"] == lamp].iloc[0]
        detector_value = current["evaluation_status"]
        detector_state = (D.DIAGNOSIS_TEXT.get(current["diagnosis"], current["diagnosis"]) if current["scored"] else
                          "The detector has not produced a result yet.")
        if current["status"] == "Offline" and current["scored"]:
            detector_state = f"Last result · {detector_state}"
        values = st.columns(5)
        values[0].markdown(kpi("Network status", current["status"], "2-minute freshness rule"), unsafe_allow_html=True)
        values[1].markdown(kpi("Latest detector result", detector_value, detector_state), unsafe_allow_html=True)
        values[2].markdown(kpi("Brightness", f"{current['brightness']:.0f} %" if pd.notna(current["brightness"]) else "—", "actual brightness"), unsafe_allow_html=True)
        values[3].markdown(kpi("Power", f"{current['power']:.1f} W" if pd.notna(current["power"]) else "—", "actual power reading"), unsafe_allow_html=True)
        values[4].markdown(kpi("Last telemetry", f"{current['last_seen']:%H:%M:%S}" if pd.notna(current["last_seen"]) else "—", "UTC"), unsafe_allow_html=True)
        st.caption(f"Ambient: {current['environment'] if pd.notna(current['environment']) else 'Unavailable'} · Motion: {'Unavailable' if pd.isna(current['motion']) else 'Detected' if current['motion'] else 'None'} · Detector diagnosis is a model output, not a confirmed physical fault.")
        lamp_raw = raw_all[raw_all["device_id"] == lamp]
        if lamp_raw.empty:
            empty("No telemetry is available for this lamp in the selected chart window.")
        else:
            truth = get_incidents() if show_truth and mode == "Replay" else None
            st.plotly_chart(lamp_chart(raw_all, scored_all, D.alert_episodes(scored_all), truth, lamp), width="stretch", key="lamp_history")
        lamp_episodes = D.alert_episodes(scored_all)
        lamp_episodes = lamp_episodes[lamp_episodes["device_id"] == lamp]
        st.markdown('<div class="sec">Detection history</div><div class="sec-sub">Detector episodes in the selected chart window.</div>', unsafe_allow_html=True)
        if lamp_episodes.empty:
            if not current["scored"]:
                empty("No detection history is available yet; the detector may still be warming up.")
            else:
                empty("No detector anomaly episodes for this lamp in the selected window.")
        else:
            history = pd.DataFrame({"Diagnosis": lamp_episodes["diagnosis"].map(lambda d: D.DIAGNOSIS_TEXT.get(d, d)),
                                    "First detected (UTC)": lamp_episodes["since"], "Last flagged (UTC)": lamp_episodes["until"],
                                    "Duration": lamp_episodes["duration"].map(fmt_dur),
                                    "State": lamp_episodes["active"].map({True: "Active", False: "Resolved"})})
            st.dataframe(history, hide_index=True, width="stretch")

else:  # System Health
    page_header("System health", "Gateway telemetry freshness and ingestion reliability.", mode, now)
    if mode == "Replay":
        empty("Ingestion reliability is available in Live mode only. Replay controls the dataset playhead and has no gateway event history.")
    else:
        latest = raw_all["sample_time_utc"].max() if not raw_all.empty else pd.NaT
        st.caption("No separate gateway heartbeat is stored; latest received telemetry is the available freshness signal.")
        if pd.notna(latest):
            st.markdown(f'<div class="expl"><b>Latest telemetry in view:</b> {latest:%d %b %Y, %H:%M:%S} UTC</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="expl">No telemetry timestamp is available.</div>', unsafe_allow_html=True)
        try:
            rel = D.reliability(D.DB_PATH)
            st.caption("Event counters cover all records in the ingestion_events table; they are not limited to the chart window.")
            c = st.columns(4)
            for col, (label, key) in zip(c, [("Gaps", "GAP"), ("Duplicates", "DUPLICATE"), ("Restarts", "RESTART"), ("Out of order", "OUT_OF_ORDER")]):
                col.markdown(kpi(label, str(rel["counts"][key]), "recorded events"), unsafe_allow_html=True)
            with st.expander("Troubleshooting details"):
                if not rel["per_device"].empty:
                    st.markdown("**Event counts by lamp**")
                    st.dataframe(rel["per_device"], width="stretch")
                if not rel["recent"].empty:
                    st.markdown("**Most recent ingestion events**")
                    st.dataframe(rel["recent"], width="stretch", hide_index=True)
                if rel["recent"].empty:
                    st.caption("No ingestion events have been recorded.")
        except D.DataError as exc:
            st.warning(str(exc))

# ----------------------------------------------------------------- refresh loops
if mode == "Replay" and st.session_state[playing_key]:
    time.sleep(1.0)
    st.rerun()
elif mode == "Live" and st.session_state.get(auto_key):
    time.sleep(5.0)
    st.rerun()
