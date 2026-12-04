"""Offline hybrid fault detection for the AIoT public lighting fleet.

Four complementary detectors, all fitted on CLEAN data only:

1. Consistency rules   lamp failure, abnormal power  (requested vs actual brightness / power)
2. LDR flatline        rolling light range collapses below half the minimum seen in clean data
3. Motion run-length   per-lamp / per-hour statistical model of how long a PIR can stay
                       HIGH (stuck high) or LOW (stuck low) before it is abnormal
4. Isolation Forest    unsupervised model of each lamp's motion pattern versus its hourly norm

Isolation Forest cannot split on features that are constant in clean data (brightness /
power deviation), so deterministic actuator faults are handled by the rules.

The pipeline expects regularly sampled data at 30-second intervals. Evaluation blocks
are always forward in time; prior rows may be supplied as feature warm-up but are not
scored.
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
DEFAULT_SAMPLE_INTERVAL_SECONDS = 30.0
NUMERIC_BOUNDS = {
    "light_adc": (0.0, 4095.0),
    "requested_brightness_pct": (0.0, 100.0),
    "actual_brightness_pct": (0.0, 100.0),
    "expected_power_w": (0.0, 50.0),
    "actual_power_w": (0.0, 75.0),
}
WINDOW = 40          # samples per rolling window (20 min at 30 s sampling)
SMOOTH = 20          # samples used to smooth the Isolation Forest score (10 min)
POWER_TOLERANCE = 1.2
MIN_TRUE_RUN = 12    # a PIR high for less than 6 minutes is never suspicious


# ----------------------------------------------------------------------------- data
def _coerce_boolean_column(values: pd.Series, name: str) -> pd.Series:
    def parse(value: object) -> bool:
        if isinstance(value, (bool, np.bool_)):
            return bool(value)
        if isinstance(value, (int, float, np.integer, np.floating)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized == "true":
                return True
            if normalized == "false":
                return False
        raise ValueError(f"Column {name!r} must contain only true/false values")

    try:
        return values.map(parse).astype(bool)
    except ValueError as error:
        raise ValueError(f"Invalid boolean values in column {name!r}: {error}") from error


def _validate_frame(
    df: pd.DataFrame,
    *,
    sample_interval_seconds: float,
    require_faults: bool,
) -> pd.DataFrame:
    if not isinstance(df, pd.DataFrame):
        raise TypeError("Dataset must be a pandas DataFrame")
    if (
        isinstance(sample_interval_seconds, bool)
        or not isinstance(sample_interval_seconds, (int, float, np.number))
        or not np.isfinite(sample_interval_seconds)
        or sample_interval_seconds <= 0
    ):
        raise ValueError("sample_interval_seconds must be a positive finite number")

    required = REQUIRED_COLUMNS + (FAULT_COLUMNS if require_faults else [])
    missing = [column for column in required if column not in df.columns]
    if missing:
        raise ValueError(f"Dataset is missing columns: {missing}")

    out = df.copy()
    out["sample_time_utc"] = pd.to_datetime(
        out["sample_time_utc"], errors="coerce", utc=True
    )
    if out["sample_time_utc"].isna().any():
        raise ValueError("sample_time_utc must contain valid timestamps")
    if out["device_id"].isna().any() or not out["device_id"].map(
        lambda value: isinstance(value, str) and bool(value.strip())
    ).all():
        raise ValueError("device_id must contain non-empty strings")
    if not out["environment"].isin(("DARK", "BRIGHT")).all():
        raise ValueError("environment must contain only 'DARK' or 'BRIGHT'")

    for column in ["motion"] + (FAULT_COLUMNS if require_faults else []):
        out[column] = _coerce_boolean_column(out[column], column)

    for column, (minimum, maximum) in NUMERIC_BOUNDS.items():
        values = pd.to_numeric(out[column], errors="coerce")
        numeric = values.to_numpy(dtype=float, na_value=np.nan)
        if not np.isfinite(numeric).all():
            raise ValueError(f"{column} must contain finite numeric values")
        if ((numeric < minimum) | (numeric > maximum)).any():
            raise ValueError(f"{column} must be between {minimum:g} and {maximum:g}")
        out[column] = values

    out = out.sort_values(["device_id", "sample_time_utc"]).reset_index(drop=True)
    if out.duplicated(["device_id", "sample_time_utc"]).any():
        raise ValueError("Each device must have at most one row per sample timestamp")

    expected_interval = pd.Timedelta(seconds=float(sample_interval_seconds))
    for device_id, group in out.groupby("device_id", sort=False):
        intervals = group["sample_time_utc"].diff().dropna()
        if not intervals.eq(expected_interval).all():
            raise ValueError(
                f"Device {device_id!r} must be sampled every "
                f"{sample_interval_seconds:g} seconds without gaps"
            )
    return out


def load_dataset(
    path: str | Path,
    *,
    sample_interval_seconds: float = DEFAULT_SAMPLE_INTERVAL_SECONDS,
) -> pd.DataFrame:
    df = pd.read_csv(path)
    df = df.drop(columns=[c for c in ("telemetry_device_id",) if c in df.columns])
    df = df.rename(columns=lambda c: c[len("telemetry_"):] if c.startswith("telemetry_") else c)
    return _validate_frame(
        df,
        sample_interval_seconds=sample_interval_seconds,
        require_faults=True,
    )


def label_faults(df: pd.DataFrame) -> pd.DataFrame:
    """Adds is_fault, fault_type, observable (can telemetry reveal the fault at all?)."""
    missing = [column for column in FAULT_COLUMNS if column not in df.columns]
    if missing:
        raise ValueError(f"Dataset is missing fault columns: {missing}")
    out = df.copy()
    for column in FAULT_COLUMNS:
        out[column] = _coerce_boolean_column(out[column], column)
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
    run_margin: float = 3.0      # safety factor on the longest runs seen in clean data
    use_pir_if: bool = False     # optional PIR Isolation Forest contribution to the final alert
    model_pir: IsolationForest | None = None
    baseline: pd.DataFrame | None = None
    fallback: dict | None = None
    thr_pir: float | None = None
    flat_threshold: float | None = None
    thr_true_run: pd.DataFrame | None = None
    thr_false_run: pd.DataFrame | None = None
    sample_interval_seconds: float = DEFAULT_SAMPLE_INTERVAL_SECONDS

    def __post_init__(self) -> None:
        for name in ("window", "smooth", "trees"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if not 0 < self.quantile < 1:
            raise ValueError("quantile must be between 0 and 1")
        if not np.isfinite(self.run_margin) or self.run_margin <= 0:
            raise ValueError("run_margin must be a positive finite number")
        if (
            isinstance(self.sample_interval_seconds, bool)
            or not isinstance(self.sample_interval_seconds, (int, float, np.number))
            or not np.isfinite(self.sample_interval_seconds)
            or self.sample_interval_seconds <= 0
        ):
            raise ValueError("sample_interval_seconds must be a positive finite number")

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
        train_raw = _validate_frame(
            train_raw,
            sample_interval_seconds=self.sample_interval_seconds,
            require_faults=True,
        )
        d = _window_features(train_raw, self.window).dropna(subset=WINDOW_COLUMNS).reset_index(drop=True)
        if d.empty:
            raise ValueError("Not enough samples to compute rolling features")
        any_fault = d[FAULT_COLUMNS].any(axis=1).astype(int)
        lookback = self.window + self.smooth
        near_fault = any_fault.groupby(d["device_id"]).transform(
            lambda s: s.rolling(lookback, min_periods=1).max()
        ).astype(bool)
        # A run containing a faulty sample is not a valid example of normal behaviour.
        fault_run = any_fault.groupby(d["streak"]).transform("max").astype(bool)
        contaminated = (near_fault | fault_run).to_numpy()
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
    def predict(
        self,
        raw: pd.DataFrame,
        *,
        score_from: pd.Timestamp | None = None,
    ) -> pd.DataFrame:
        """Predict from ordered data; ``score_from`` limits threshold checks to scored rows."""
        if self.model_pir is None or any(
            value is None
            for value in (
                self.baseline,
                self.fallback,
                self.thr_pir,
                self.flat_threshold,
                self.thr_true_run,
                self.thr_false_run,
            )
        ):
            raise RuntimeError("HybridDetector must be fitted before prediction")
        raw = _validate_frame(
            raw,
            sample_interval_seconds=self.sample_interval_seconds,
            require_faults=False,
        )
        d = _window_features(raw, self.window).dropna(subset=WINDOW_COLUMNS).reset_index(drop=True)
        if d.empty:
            raise ValueError("Not enough samples to compute rolling features")
        d = _instant_features(self._apply_baseline(d))
        d = d.merge(self.thr_true_run, on="device_id", how="left")
        d = d.merge(self.thr_false_run, on=["device_id", "hour"], how="left")
        if score_from is None:
            scored_rows = pd.Series(True, index=d.index)
        else:
            score_from = pd.Timestamp(score_from)
            if score_from.tzinfo is None:
                raise ValueError("score_from must be timezone-aware")
            scored_rows = d["sample_time_utc"].ge(score_from.tz_convert("UTC"))
        missing_devices = sorted(
            d.loc[scored_rows & d["thr_true_run"].isna(), "device_id"].unique()
        )
        missing_hours = d.loc[
            scored_rows & d["thr_false_run"].isna(), ["device_id", "hour"]
        ].drop_duplicates()
        if missing_devices or not missing_hours.empty:
            raise ValueError(
                "PIR thresholds are unavailable for prediction keys: "
                f"devices={missing_devices}, device_hours="
                f"{missing_hours.to_dict(orient='records')}"
            )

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


# --------------------------------------------------------------- forward validation
def forward_time_evaluate(
    df: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    history_minutes: float = 180,
    **detector_kwargs,
) -> tuple[pd.DataFrame, HybridDetector]:
    """Fit strictly before ``start`` and score only ``[start, end)``.

    Rows in the preceding history interval are supplied only to warm up rolling
    features. They are never included in the returned predictions. Every input
    observation in the scoring interval must produce a prediction.
    """
    detector = HybridDetector(**detector_kwargs)
    data = _validate_frame(
        df,
        sample_interval_seconds=detector.sample_interval_seconds,
        require_faults=True,
    )
    start = pd.Timestamp(start)
    end = pd.Timestamp(end)
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("start and end must be timezone-aware timestamps")
    start = start.tz_convert("UTC")
    end = end.tz_convert("UTC")
    if end <= start:
        raise ValueError("end must be later than start")
    if (
        isinstance(history_minutes, bool)
        or not isinstance(history_minutes, (int, float, np.number))
        or not np.isfinite(history_minutes)
        or history_minutes < 0
    ):
        raise ValueError("history_minutes must be a non-negative finite number")

    times = data["sample_time_utc"]
    train = data[times < start]
    if train.empty:
        raise ValueError("No training observations precede the evaluation block")
    context_start = start - pd.Timedelta(minutes=float(history_minutes))
    history_starts = {}
    for device_id, group in train.groupby("device_id", sort=False):
        run_starts = group.loc[
            group["motion"].ne(group["motion"].shift()), "sample_time_utc"
        ]
        history_starts[device_id] = min(context_start, run_starts.iloc[-1])
    context_cutoffs = data["device_id"].map(history_starts).fillna(context_start)
    block = data[(times >= context_cutoffs) & (times < end)]
    if not (times.ge(start) & times.lt(end)).any():
        raise ValueError("The evaluation block contains no observations")

    detector.fit(train)
    predictions = label_faults(detector.predict(block, score_from=start))
    predictions = predictions[
        predictions["sample_time_utc"].ge(start)
        & predictions["sample_time_utc"].lt(end)
    ].copy()
    if predictions.duplicated(["device_id", "sample_time_utc"]).any():
        raise ValueError("Evaluation produced duplicate device/timestamp predictions")

    expected_keys = data.loc[
        times.ge(start) & times.lt(end), ["device_id", "sample_time_utc"]
    ].set_index(["device_id", "sample_time_utc"]).index
    predicted_keys = predictions.set_index(
        ["device_id", "sample_time_utc"]
    ).index
    missing_keys = expected_keys.difference(predicted_keys)
    if len(missing_keys):
        raise ValueError(
            f"Evaluation is missing {len(missing_keys)} of {len(expected_keys)} "
            "expected scored rows after feature warm-up; provide more history "
            f"or prior telemetry. First missing (device_id, sample_time_utc) keys: "
            f"{list(missing_keys[:5])}"
        )
    return predictions.reset_index(drop=True), detector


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


def episode_table(
    df: pd.DataFrame,
    alert_col: str,
    sample_interval_seconds: float = DEFAULT_SAMPLE_INTERVAL_SECONDS,
) -> pd.DataFrame:
    """Return one row per contiguous injected-fault period on each device."""
    missing = [column for column in FAULT_COLUMNS if column not in df.columns]
    if missing:
        raise ValueError(f"Dataset is missing fault columns: {missing}")
    if (
        isinstance(sample_interval_seconds, bool)
        or not isinstance(sample_interval_seconds, (int, float, np.number))
        or not np.isfinite(sample_interval_seconds)
        or sample_interval_seconds <= 0
    ):
        raise ValueError("sample_interval_seconds must be a positive finite number")

    rows = []
    for device, g in df.groupby("device_id", sort=False):
        g = g.sort_values("sample_time_utc")
        g = g.assign(_episode=(g["is_fault"] != g["is_fault"].shift(fill_value=False)).cumsum())
        for _, e in g[g["is_fault"]].groupby("_episode", sort=False):
            active_types = [
                column.removeprefix("fault_")
                for column in FAULT_COLUMNS
                if e[column].any()
            ]
            ftype = "+".join(active_types)
            hits = e[e[alert_col]]
            start = e["sample_time_utc"].iloc[0]
            rows.append({
                "device_id": device, "fault_type": ftype, "start": start,
                "duration_min": round(
                    (
                        e["sample_time_utc"].iloc[-1] - start
                    ).total_seconds() / 60
                    + float(sample_interval_seconds) / 60,
                    1,
                ),
                "observable": bool(e["observable"].any()),
                "rows_alerted_pct": round(100 * e[alert_col].mean(), 1),
                "detected": not hits.empty,
                "delay_min": round((hits["sample_time_utc"].iloc[0] - start).total_seconds() / 60, 1)
                if not hits.empty else None,
            })
    return pd.DataFrame(rows)


def false_alerts_per_day(df: pd.DataFrame, alert_col: str) -> float:
    """Alert onsets outside faults per lamp-day; undefined exposure raises ValueError."""
    clean = df[~df["is_fault"]]
    if clean.empty:
        raise ValueError("False-alert rate is undefined because there are no clean observations")
    days = (clean["sample_time_utc"].max() - clean["sample_time_utc"].min()).total_seconds() / 86400
    if not np.isfinite(days) or days <= 0:
        raise ValueError(
            "False-alert rate is undefined without a positive clean-observation duration"
        )
    onsets = 0
    for _, g in clean.groupby("device_id", sort=False):
        a = g[alert_col].to_numpy()
        onsets += int((a[1:] & ~a[:-1]).sum() + (1 if a[0] else 0))
    return onsets / (clean["device_id"].nunique() * days)
