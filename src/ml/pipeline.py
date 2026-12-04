"""Hybrid fault detection for the AIoT public lighting fleet (v2).

Four complementary detectors, all fitted on CLEAN data only:

1. Consistency rules   lamp failure, abnormal power  (requested vs actual brightness / power)
2. LDR flatline        rolling light range collapses below half the minimum seen in clean data
3. Motion run-length   per-lamp / per-hour statistical model of how long a PIR can stay
                       HIGH (stuck high) or LOW (stuck low) before it is abnormal
4. Isolation Forest    unsupervised model of each lamp's motion pattern versus its hourly norm

Isolation Forest cannot split on features that are constant in clean data (brightness /
power deviation), so deterministic actuator faults are handled by the rules.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score

FAULT_COLUMNS = [
    "fault_lamp", "fault_abnormal_power", "fault_ldr", "fault_pir_stuck_high", "fault_pir_stuck_low",
]
REQUIRED_COLUMNS = [
    "sample_time_utc", "device_id", "light_adc", "environment", "motion",
    "requested_brightness_pct", "actual_brightness_pct", "expected_power_w", "actual_power_w",
]
PIR_FEATURES = ["motion_i", "motion_rate_w", "motion_dev", "motion_trans_w", "hour_sin", "hour_cos"]
WINDOW_COLUMNS = ["light_std_w", "light_range_w", "motion_rate_w", "motion_trans_w"]
WINDOW = 40          # samples per rolling window (20 min at 30 s sampling)
SMOOTH = 20          # samples used to smooth the Isolation Forest score (10 min)
POWER_TOLERANCE = 1.2
MIN_TRUE_RUN = 12    # a PIR high for less than 6 minutes is never suspicious


# ----------------------------------------------------------------------------- data
def load_dataset(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["sample_time_utc"])
    df = df.drop(columns=[c for c in ("telemetry_device_id",) if c in df.columns])
    df = df.rename(columns=lambda c: c[len("telemetry_"):] if c.startswith("telemetry_") else c)
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Dataset is missing columns: {missing}")
    df["motion"] = df["motion"].astype(bool)
    for col in FAULT_COLUMNS:
        if col in df.columns:
            df[col] = df[col].astype(bool)
    return df.sort_values(["device_id", "sample_time_utc"]).reset_index(drop=True)


def label_faults(df: pd.DataFrame) -> pd.DataFrame:
    """Adds is_fault, fault_type, observable (can telemetry reveal the fault at all?)."""
    out = df.copy()
    flags = out[FAULT_COLUMNS].astype(int)
    count = flags.sum(axis=1)
    first = flags.idxmax(axis=1).str.replace("fault_", "", regex=False)
    out["is_fault"] = count > 0
    out["fault_type"] = np.where(count == 0, "none", np.where(count == 1, first, "multiple"))
    visible = (
        (out["fault_lamp"] & (out["requested_brightness_pct"] > 0))
        | (out["fault_abnormal_power"] & (out["expected_power_w"] > 0))
        | out["fault_ldr"] | out["fault_pir_stuck_high"] | out["fault_pir_stuck_low"]
    )
    out["observable"] = ~out["is_fault"] | visible
    return out


# ------------------------------------------------------------------------- features
def _window_features(df: pd.DataFrame, window: int) -> pd.DataFrame:
    out = df.sort_values(["device_id", "sample_time_utc"]).reset_index(drop=True)
    out["motion_i"] = out["motion"].astype(int)
    grp = out.groupby("device_id", sort=False)
    roll = lambda s: s.rolling(window, min_periods=window)  # noqa: E731
    out["light_std_w"] = grp["light_adc"].transform(lambda s: roll(s).std())
    out["light_range_w"] = grp["light_adc"].transform(lambda s: roll(s).max() - roll(s).min())
    out["motion_rate_w"] = grp["motion_i"].transform(lambda s: roll(s).mean())
    out["motion_trans_w"] = grp["motion_i"].transform(lambda s: roll(s.diff().abs()).sum())
    out["hour"] = out["sample_time_utc"].dt.hour

    # Run lengths: how many consecutive samples the PIR has had the same value
    m = out["motion_i"]
    new_run = m.ne(m.shift()) | out["device_id"].ne(out["device_id"].shift())
    out["streak"] = new_run.cumsum()
    length = m.groupby(out["streak"]).cumcount() + 1
    out["true_run"] = np.where(m == 1, length, 0)
    out["false_run"] = np.where(m == 0, length, 0)
    return out


def _instant_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df
    out["env_dark"] = (out["environment"] == "DARK").astype(int)
    hour = out["sample_time_utc"].dt.hour + out["sample_time_utc"].dt.minute / 60.0
    out["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
    out["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
    return out


@dataclass
class HybridDetector:
    window: int = WINDOW
    smooth: int = SMOOTH
    quantile: float = 0.005
    trees: int = 300
    seed: int = 42
    run_margin: float = 3.0      # safety factor on the longest runs seen in clean data (chosen by CV)
    use_pir_if: bool = False     # PIR Isolation Forest: evaluated, adds false alarms (see notebook)
    model_pir: IsolationForest | None = None
    baseline: pd.DataFrame | None = None
    fallback: dict | None = None
    thr_pir: float | None = None
    flat_threshold: float | None = None
    thr_true_run: pd.DataFrame | None = None
    thr_false_run: pd.DataFrame | None = None

    # ------------------------------------------------------------------ internals
    def _apply_baseline(self, d: pd.DataFrame) -> pd.DataFrame:
        d = d.merge(self.baseline, on=["device_id", "hour"], how="left")
        d["light_base"] = d["light_base"].fillna(self.fallback["light_base"])
        d["motion_base"] = d["motion_base"].fillna(self.fallback["motion_base"])
        d["light_dev"] = d["light_adc"] - d["light_base"]
        d["motion_dev"] = d["motion_rate_w"] - d["motion_base"]
        return d

    def _smoothed(self, d: pd.DataFrame, scores: np.ndarray) -> pd.Series:
        d = d.assign(_s=scores)
        return d.groupby("device_id", sort=False)["_s"].transform(
            lambda s: s.rolling(self.smooth, min_periods=self.smooth).mean()
        )

    # ---------------------------------------------------------------------- fit
    def fit(self, train_raw: pd.DataFrame) -> "HybridDetector":
        d = _window_features(train_raw, self.window).dropna(subset=WINDOW_COLUMNS).reset_index(drop=True)
        if all(c in d.columns for c in FAULT_COLUMNS):
            any_fault = d[FAULT_COLUMNS].any(axis=1).astype(int)
            lookback = self.window + self.smooth
            near_fault = any_fault.groupby(d["device_id"]).transform(
                lambda s: s.rolling(lookback, min_periods=1).max()
            ).astype(bool)
            # a run that contains a faulty sample is not a valid example of normal behaviour
            fault_run = any_fault.groupby(d["streak"]).transform("max").astype(bool)
            contaminated = (near_fault | fault_run).to_numpy()
        else:
            contaminated = np.zeros(len(d), dtype=bool)
        clean = d[~contaminated]
        if clean.empty:
            raise ValueError("No clean training rows available")

        self.baseline = clean.groupby(["device_id", "hour"], as_index=False).agg(
            light_base=("light_adc", "mean"), motion_base=("motion_rate_w", "mean")
        )
        self.fallback = {
            "light_base": float(clean["light_adc"].mean()),
            "motion_base": float(clean["motion_rate_w"].mean()),
        }
        self.flat_threshold = float(0.5 * clean["light_range_w"].min())

        # Motion run-length model: longest normal HIGH run per lamp, LOW run per lamp and hour
        self.thr_true_run = (
            np.maximum(np.ceil(clean.groupby("device_id")["true_run"].max() * self.run_margin), MIN_TRUE_RUN)
            .rename("thr_true_run").reset_index()
        )
        self.thr_false_run = (
            np.ceil(clean.groupby(["device_id", "hour"])["false_run"].max() * self.run_margin)
            .rename("thr_false_run").reset_index()
        )

        d = _instant_features(self._apply_baseline(d))
        self.model_pir = IsolationForest(
            n_estimators=self.trees, random_state=self.seed, n_jobs=-1
        ).fit(d.loc[~contaminated, PIR_FEATURES])
        smooth = self._smoothed(d, self.model_pir.score_samples(d[PIR_FEATURES]))
        self.thr_pir = float(np.quantile(smooth[~contaminated].dropna(), self.quantile))
        return self

    # ------------------------------------------------------------------ predict
    def predict(self, raw: pd.DataFrame) -> pd.DataFrame:
        """Needs a few hours of recent history per lamp (run lengths and rolling windows are
        computed from the first row provided). Rows without a full window are dropped."""
        check = [c for c in REQUIRED_COLUMNS if c not in raw.columns]
        if check:
            raise ValueError(f"Missing columns: {check}")
        d = _window_features(raw, self.window).dropna(subset=WINDOW_COLUMNS).reset_index(drop=True)
        d = _instant_features(self._apply_baseline(d))
        d = d.merge(self.thr_true_run, on="device_id", how="left")
        d = d.merge(self.thr_false_run, on=["device_id", "hour"], how="left")

        d["score_pir"] = self._smoothed(d, self.model_pir.score_samples(d[PIR_FEATURES]))
        d["alert_pir_if"] = (d["score_pir"] < self.thr_pir).fillna(False) & self.use_pir_if
        d["alert_lamp"] = (d["requested_brightness_pct"] > 0) & (d["actual_brightness_pct"] == 0)
        d["alert_power"] = (d["expected_power_w"] > 0) & (
            d["actual_power_w"] > POWER_TOLERANCE * d["expected_power_w"]
        )
        d["alert_ldr_flat"] = d["light_range_w"] < self.flat_threshold
        d["alert_pir_high"] = (d["true_run"] > d["thr_true_run"]).fillna(False)
        d["alert_pir_low"] = (d["false_run"] > d["thr_false_run"]).fillna(False)

        d["alert_rules"] = d["alert_lamp"] | d["alert_power"]
        d["alert_sensor_rules"] = d["alert_ldr_flat"] | d["alert_pir_high"] | d["alert_pir_low"]
        d["alert_if"] = d["alert_pir_if"]
        d["alert"] = d["alert_rules"] | d["alert_sensor_rules"] | d["alert_if"]
        d["diagnosis"] = np.select(
            [d["alert_lamp"], d["alert_power"], d["alert_ldr_flat"], d["alert_pir_high"],
             d["alert_pir_low"], d["alert_pir_if"]],
            ["lamp_failure", "abnormal_power", "ldr_stuck", "pir_stuck_high",
             "pir_stuck_low_suspected", "pir_anomaly"],
            default="ok",
        )
        return d

    # --------------------------------------------------------------- persistence
    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)

    @staticmethod
    def load(path: str | Path) -> "HybridDetector":
        return joblib.load(path)


# ------------------------------------------------------------------ cross-validation
def blocked_time_cv(df: pd.DataFrame, split: pd.Timestamp, margin_minutes: int = 180, **detector_kwargs):
    """Two-fold blocked time-series CV. Fold A trains before `split` and tests from `split`;
    fold B trains from `split` and tests before it. Every fault episode is scored out-of-sample.
    Returns the labelled test predictions of both folds and the two fitted detectors."""
    margin = pd.Timedelta(minutes=margin_minutes)
    t = df["sample_time_utc"]
    folds = {
        "A": (t < split, split, None),     # train mask, test start, test end
        "B": (t >= split, None, split),
    }
    parts, models = [], {}
    for name, (train_mask, lo, hi) in folds.items():
        det = HybridDetector(**detector_kwargs).fit(df[train_mask])
        window = (t >= (lo - margin)) if lo is not None else (t < hi)
        scored = label_faults(det.predict(df[window]))
        keep = pd.Series(True, index=scored.index)
        if lo is not None:
            keep &= scored["sample_time_utc"] >= lo
        if hi is not None:
            keep &= scored["sample_time_utc"] < hi
        part = scored[keep].copy()
        part["fold"] = name
        parts.append(part)
        models[name] = det
    return pd.concat(parts, ignore_index=True), models


# ---------------------------------------------------------------------- evaluation
def row_metrics(df: pd.DataFrame, alert_col: str, observable_only: bool = True) -> dict:
    d = df[df["observable"]] if observable_only else df
    y, p = d["is_fault"].to_numpy(), d[alert_col].to_numpy()
    tn, fp, fn, tp = confusion_matrix(y, p, labels=[False, True]).ravel()
    return {
        "precision": float(precision_score(y, p, zero_division=0)),
        "recall": float(recall_score(y, p, zero_division=0)),
        "f1": float(f1_score(y, p, zero_division=0)),
        "false_positive_rate": float(fp / (fp + tn)) if (fp + tn) else 0.0,
        "tp": int(tp), "fp": int(fp), "tn": int(tn), "fn": int(fn),
    }


def recall_by_fault(df: pd.DataFrame, alert_col: str, observable_only: bool = True) -> pd.DataFrame:
    d = df[df["is_fault"]]
    if observable_only:
        d = d[d["observable"]]
    return d.groupby("fault_type")[alert_col].agg(rows="size", recall="mean").round(3).reset_index()


def episode_table(df: pd.DataFrame, alert_col: str) -> pd.DataFrame:
    """One row per fault episode: detected or not, and the delay in minutes."""
    rows = []
    for device, g in df.groupby("device_id", sort=False):
        g = g.sort_values("sample_time_utc")
        run = (g["fault_type"] != g["fault_type"].shift()).cumsum()
        for _, e in g.groupby(run):
            ftype = e["fault_type"].iloc[0]
            if ftype == "none":
                continue
            hits = e[e[alert_col]]
            start = e["sample_time_utc"].iloc[0]
            rows.append({
                "device_id": device, "fault_type": ftype, "start": start,
                "duration_min": round((e["sample_time_utc"].iloc[-1] - start).total_seconds() / 60 + 0.5, 1),
                "observable": bool(e["observable"].any()),
                "rows_alerted_pct": round(100 * e[alert_col].mean(), 1),
                "detected": not hits.empty,
                "delay_min": round((hits["sample_time_utc"].iloc[0] - start).total_seconds() / 60, 1)
                if not hits.empty else None,
            })
    return pd.DataFrame(rows)


def false_alerts_per_day(df: pd.DataFrame, alert_col: str) -> float:
    """Alert onsets outside any fault, per lamp per day."""
    clean = df[~df["is_fault"]]
    days = (clean["sample_time_utc"].max() - clean["sample_time_utc"].min()).total_seconds() / 86400
    onsets = 0
    for _, g in clean.groupby("device_id", sort=False):
        a = g[alert_col].to_numpy()
        onsets += int((a[1:] & ~a[:-1]).sum() + (1 if a[0] else 0))
    return onsets / (clean["device_id"].nunique() * max(days, 1e-9))
