"""Data access for the dashboard: dataset replay, live SQLite, detector scoring, metrics."""
from __future__ import annotations

import json
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATASET_PATH = ROOT / "datasets" / "lighting_final_dataset.csv"
MODEL_PATH = ROOT / "models" / "hybrid_detector.joblib"
METRICS_PATH = ROOT / "reports" / "ml" / "metrics.json"
DB_PATH = ROOT / "data" / "telemetry.db"

FULL_POWER_W = 50.0        # one lamp at 100 % brightness
SAMPLE_SECONDS = 30
SCORE_HOURS = 3            # trailing history given to the detector per refresh
FAULT_COLS = ["fault_lamp", "fault_abnormal_power", "fault_ldr", "fault_pir_stuck_high", "fault_pir_stuck_low"]
FAULT_LABELS = {
    "lamp": "Lamp failure", "abnormal_power": "Abnormal power", "ldr": "Stuck LDR",
    "pir_stuck_high": "PIR stuck high", "pir_stuck_low": "PIR stuck low",
}
DIAGNOSIS_TEXT = {
    "ok": "Operating normally",
    "lamp_failure": "Lamp failure: commanded on, but no light output",
    "abnormal_power": "Abnormal power draw above expected",
    "ldr_stuck": "Light sensor (LDR) stuck: reading is flat",
    "pir_stuck_high": "Motion sensor stuck HIGH: motion never clears",
    "pir_stuck_low_suspected": "Motion sensor suspected stuck LOW: no motion for too long",
    "pir_anomaly": "Unusual motion pattern",
}
SEVERITY = {
    "lamp_failure": "High", "abnormal_power": "High", "ldr_stuck": "Medium",
    "pir_stuck_high": "Medium", "pir_stuck_low_suspected": "Low", "pir_anomaly": "Low",
}
EVENT_TYPES = ["NEW_SESSION", "RESTART", "GAP", "DUPLICATE", "OUT_OF_ORDER"]
_SCORE_COLS = [
    "sample_time_utc", "device_id", "light_adc", "environment", "motion", "requested_brightness_pct",
    "actual_brightness_pct", "expected_power_w", "actual_power_w",
]


class DataError(Exception):
    """A user-facing data problem (shown on screen, never as a traceback)."""


# ------------------------------------------------------------------ resources
def load_detector():
    if not MODEL_PATH.exists():
        raise DataError(
            f"Model not found at `{MODEL_PATH.relative_to(ROOT)}`. Run the notebook "
            "`notebooks/aiot_anomaly_detection.ipynb` to train and save it."
        )
    try:
        from src.ml.pipeline import HybridDetector

        return HybridDetector.load(MODEL_PATH)
    except Exception as exc:  # corrupt file, sklearn version mismatch, ...
        raise DataError(f"The model file could not be loaded ({type(exc).__name__}: {exc}).") from exc


def load_metrics() -> dict | None:
    if not METRICS_PATH.exists():
        return None
    try:
        return json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@dataclass
class Replay:
    df: pd.DataFrame          # sorted by time then device; has integer column t_s (epoch seconds)
    t_s: np.ndarray           # df["t_s"] as array
    grid_t: np.ndarray        # unique timestamps (epoch seconds)
    grid_power: np.ndarray    # fleet power per timestamp (W)
    cum_actual_wh: np.ndarray
    cum_baseline_wh: np.ndarray
    devices: list[str]
    locations: dict[str, str]

    @property
    def start(self) -> pd.Timestamp:
        return pd.to_datetime(self.grid_t[0], unit="s", utc=True)

    @property
    def end(self) -> pd.Timestamp:
        return pd.to_datetime(self.grid_t[-1], unit="s", utc=True)

    def slice(self, start: pd.Timestamp, end: pd.Timestamp, devices: list[str] | None = None) -> pd.DataFrame:
        lo = np.searchsorted(self.t_s, int(start.timestamp()), side="left")
        hi = np.searchsorted(self.t_s, int(end.timestamp()), side="right")
        out = self.df.iloc[lo:hi]
        if devices is not None:
            out = out[out["device_id"].isin(devices)]
        return out.sort_values(["device_id", "sample_time_utc"]).reset_index(drop=True)

    def fleet_totals(self, now: pd.Timestamp) -> dict:
        i = max(int(np.searchsorted(self.grid_t, int(now.timestamp()), side="right")) - 1, 0)
        base, actual = float(self.cum_baseline_wh[i]), float(self.cum_actual_wh[i])
        return {"power_w": float(self.grid_power[i]), "saved_kwh": (base - actual) / 1000,
                "baseline_kwh": base / 1000, "saved_pct": 100 * (base - actual) / base if base else 0.0}


def load_replay() -> Replay:
    if not DATASET_PATH.exists():
        raise DataError(
            f"Dataset not found at `{DATASET_PATH.relative_to(ROOT)}`. Generate it with "
            "`python generate_dataset.py` or copy `lighting_final_dataset.csv` into `datasets/`."
        )
    try:
        from src.ml.pipeline import load_dataset

        raw = load_dataset(DATASET_PATH)
    except Exception as exc:
        raise DataError(f"The dataset could not be read ({type(exc).__name__}: {exc}).") from exc
    keep = [c for c in raw.columns if not c.startswith("ground_truth_")]  # ground truth is never used
    df = raw[keep].sort_values(["sample_time_utc", "device_id"]).reset_index(drop=True)
    epoch = pd.Timestamp("1970-01-01", tz="UTC")
    df["t_s"] = ((df["sample_time_utc"] - epoch) // pd.Timedelta("1s")).astype("int64")
    g = df.groupby("t_s")
    power, n = g["actual_power_w"].sum(), g.size()
    hours = SAMPLE_SECONDS / 3600
    locations = (df.drop_duplicates("device_id").set_index("device_id")["location_type"].to_dict()
                 if "location_type" in df else {})
    return Replay(
        df=df, t_s=df["t_s"].to_numpy(), grid_t=power.index.to_numpy(), grid_power=power.to_numpy(),
        cum_actual_wh=np.cumsum(power.to_numpy() * hours), cum_baseline_wh=np.cumsum(n.to_numpy() * FULL_POWER_W * hours),
        devices=sorted(df["device_id"].unique()), locations=locations,
    )


# ------------------------------------------------------------------ live (SQLite)
def _connect(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def load_live(db_path: Path, hours: float) -> pd.DataFrame:
    """Last `hours` of telemetry, binned to the detector's 30 s sampling grid."""
    if not db_path.exists():
        raise DataError(f"Live database not found at `{db_path.relative_to(ROOT)}`. Start the gateway "
                        "(`python -m src.gateway`) and the lamp publishers, or switch to Replay mode.")
    try:
        con = _connect(db_path)
        try:
            last = con.execute("SELECT MAX(received_at) FROM telemetry").fetchone()[0]
            if last is None:
                raise DataError("The live database exists but contains no telemetry yet.")
            since = (pd.to_datetime(last, utc=True) - pd.Timedelta(hours=hours)).isoformat()
            q = ("SELECT device_id, received_at, light_adc, environment, motion, requested_brightness_pct, "
                 "actual_brightness_pct, expected_power_w, actual_power_w FROM telemetry WHERE received_at >= ?")
            df = pd.read_sql_query(q, con, params=(since,))
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise DataError(f"The live database could not be read ({exc}).") from exc
    df["received_at"] = pd.to_datetime(df["received_at"], utc=True, format="ISO8601")
    df["sample_time_utc"] = df["received_at"].dt.floor(f"{SAMPLE_SECONDS}s")
    df = (df.sort_values("received_at").drop_duplicates(["device_id", "sample_time_utc"], keep="last")
            .drop(columns="received_at").sort_values(["device_id", "sample_time_utc"]).reset_index(drop=True))
    df["motion"] = df["motion"].astype(bool)
    return df


def live_inventory(db_path: Path) -> pd.DataFrame:
    """Latest known telemetry row per device, including devices absent from the current chart window."""
    if not db_path.exists():
        raise DataError(f"Live database not found at `{db_path.relative_to(ROOT)}`.")
    query = (
        "SELECT t.device_id, t.received_at, t.light_adc, t.environment, t.motion, "
        "t.requested_brightness_pct, t.actual_brightness_pct, t.expected_power_w, t.actual_power_w "
        "FROM telemetry AS t JOIN (SELECT device_id, MAX(received_at) AS latest "
        "FROM telemetry GROUP BY device_id) AS latest "
        "ON t.device_id = latest.device_id AND t.received_at = latest.latest"
    )
    try:
        con = _connect(db_path)
        try:
            df = pd.read_sql_query(query, con)
        finally:
            con.close()
    except (sqlite3.Error, pd.errors.DatabaseError) as exc:
        raise DataError(f"The latest device readings could not be read ({exc}).") from exc
    if df.empty:
        return pd.DataFrame(columns=_SCORE_COLS)
    df["received_at"] = pd.to_datetime(df["received_at"], utc=True, format="ISO8601")
    df["sample_time_utc"] = df["received_at"].dt.floor(f"{SAMPLE_SECONDS}s")
    df = df.drop(columns="received_at").sort_values(["device_id", "sample_time_utc"]).reset_index(drop=True)
    df["motion"] = df["motion"].astype(bool)
    return df


def reliability(db_path: Path) -> dict:
    """Counts of ingestion events by type, per device, plus the latest events."""
    if not db_path.exists():
        raise DataError(f"Live database not found at `{db_path.relative_to(ROOT)}`.")
    try:
        con = _connect(db_path)
        try:
            ev = pd.read_sql_query(
                "SELECT device_id, boot_id, event_type, sequence, missing_count, occurred_at, details "
                "FROM ingestion_events ORDER BY id DESC", con)
        finally:
            con.close()
    except (sqlite3.Error, pd.errors.DatabaseError) as exc:
        raise DataError(f"Ingestion events could not be read ({exc}).") from exc
    counts = {t: int((ev["event_type"] == t).sum()) for t in EVENT_TYPES}
    per_dev = (ev.groupby(["device_id", "event_type"]).size().unstack(fill_value=0)
               .reindex(columns=EVENT_TYPES, fill_value=0))
    return {"counts": counts, "per_device": per_dev, "recent": ev.head(15)}


# ------------------------------------------------------------------ scoring
def score_live(detector, raw: pd.DataFrame) -> pd.DataFrame:
    """Score only each device's latest continuous 30-second Live segment."""
    if raw.empty:
        return pd.DataFrame()

    interval = pd.Timedelta(seconds=SAMPLE_SECONDS)
    latest_runs = []
    for _, device_rows in raw.groupby("device_id", sort=False):
        device_rows = (
            device_rows.sort_values("sample_time_utc", kind="stable")
            .drop_duplicates("sample_time_utc", keep="last")
        )
        run_ids = device_rows["sample_time_utc"].diff().ne(interval).cumsum()
        latest_runs.append(device_rows.loc[run_ids == run_ids.iloc[-1]])

    continuous = (
        pd.concat(latest_runs)
        .sort_values(["device_id", "sample_time_utc"])
        .reset_index(drop=True)
    )
    return score(detector, continuous)


def score(detector, raw: pd.DataFrame) -> pd.DataFrame:
    """Run the hybrid detector on raw rows (sorted per lamp). Labels are never passed in."""
    if raw.empty:
        return pd.DataFrame()
    # the detector needs a full rolling window (40 samples = 20 min) per lamp; younger lamps are still warming up
    need = int(getattr(detector, "window", 40)) + 1
    raw = raw[raw.groupby("device_id")["sample_time_utc"].transform("size") >= need]
    if raw.empty:
        return pd.DataFrame()
    cols = [c for c in _SCORE_COLS + ["location_type"] if c in raw.columns]
    try:
        out = detector.predict(raw[cols].sort_values(["device_id", "sample_time_utc"]).reset_index(drop=True))
    except Exception as exc:
        raise DataError(f"The detector failed on this window ({type(exc).__name__}: {exc}).") from exc
    return out


def alert_episodes(scored: pd.DataFrame) -> pd.DataFrame:
    """Merge consecutive alert rows (same lamp and diagnosis, gaps <= 5 min) into episodes."""
    cols = ["device_id", "diagnosis", "since", "until", "duration", "severity", "active", "clipped"]
    if scored.empty or not scored["alert"].any():
        return pd.DataFrame(columns=cols)
    a = scored[scored["alert"]].sort_values(["device_id", "sample_time_utc"])
    g = a.groupby("device_id")
    new = (g["sample_time_utc"].diff() > pd.Timedelta(minutes=5)) | (g["diagnosis"].shift() != a["diagnosis"])
    a = a.assign(ep=new.cumsum())
    ep = a.groupby("ep").agg(device_id=("device_id", "first"), diagnosis=("diagnosis", "first"),
                             since=("sample_time_utc", "min"), until=("sample_time_utc", "max"))
    first = scored.groupby("device_id")["sample_time_utc"].min()
    last = scored.groupby("device_id")["sample_time_utc"].max()
    ep["duration"] = ep["until"] - ep["since"] + pd.Timedelta(seconds=SAMPLE_SECONDS)
    ep["severity"] = ep["diagnosis"].map(SEVERITY).fillna("Low")
    ep["active"] = ep["until"] >= ep["device_id"].map(last)
    ep["clipped"] = ep["since"] <= ep["device_id"].map(first)
    return ep.sort_values("since", ascending=False).reset_index(drop=True)[cols]


def fleet_snapshot(raw: pd.DataFrame, scored: pd.DataFrame, devices: list[str], locations: dict, ref: pd.Timestamp) -> pd.DataFrame:
    """One row per lamp: latest telemetry and latest detector verdict."""
    last_raw = raw.sort_values("sample_time_utc").groupby("device_id").tail(1).set_index("device_id")
    last_sc = (scored.sort_values("sample_time_utc").groupby("device_id").tail(1).set_index("device_id")
               if not scored.empty else pd.DataFrame())
    rows = []
    for dev in devices:
        r = last_raw.loc[dev] if dev in last_raw.index else None
        s = last_sc.loc[dev] if dev in last_sc.index else None
        rows.append({
            "device_id": dev,
            "location": locations.get(dev) or (r["location_type"] if r is not None and "location_type" in r else "n/a"),
            "online": r is not None and (ref - r["sample_time_utc"]) <= pd.Timedelta(minutes=2),
            "last_seen": r["sample_time_utc"] if r is not None else pd.NaT,
            "brightness": float(r["actual_brightness_pct"]) if r is not None else np.nan,
            "power": float(r["actual_power_w"]) if r is not None else np.nan,
            "environment": r["environment"] if r is not None else "n/a",
            "motion": bool(r["motion"]) if r is not None else None,
            "scored": s is not None,
            "alert": bool(s["alert"]) if s is not None else False,
            "diagnosis": s["diagnosis"] if s is not None else "no_data",
        })
    return pd.DataFrame(rows)


def device_status(row: pd.Series) -> str:
    """Classify connectivity independently of whether the detector has scored the device."""
    if pd.isna(row["last_seen"]):
        return "Unavailable"
    if not row["online"]:
        return "Offline"
    return "Online"


def evaluation_status(row: pd.Series) -> str:
    """Describe the detector result independently of device connectivity."""
    if not row["scored"]:
        return "Warming up / Not evaluated"
    return "Anomaly detected" if row["alert"] else "Normal"


def incidents(df: pd.DataFrame) -> pd.DataFrame:
    """Known fault episodes from the fault_* label columns (demo ground truth only)."""
    d = df.sort_values(["device_id", "sample_time_utc"])
    out = []
    for col in FAULT_COLS:
        if col not in d:
            continue
        flag = d[col].astype(bool)
        chg = (flag != flag.groupby(d["device_id"]).shift()) | (d["device_id"] != d["device_id"].shift())
        run = chg.cumsum()
        g = d[flag].groupby(run[flag]).agg(device_id=("device_id", "first"), start=("sample_time_utc", "min"),
                                           end=("sample_time_utc", "max"))
        g["fault"] = col[len("fault_"):]
        out.append(g)
    if not out:
        return pd.DataFrame(columns=["device_id", "start", "end", "fault"])
    return pd.concat(out).sort_values("start").reset_index(drop=True)
