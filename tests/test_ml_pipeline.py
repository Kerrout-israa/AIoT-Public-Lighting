from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.ml.pipeline import (
    FAULT_COLUMNS,
    HybridDetector,
    _window_features,
    episode_table,
    false_alerts_per_day,
    forward_time_evaluate,
    label_faults,
    load_dataset,
)

START = pd.Timestamp("2026-01-01T00:00:00Z")


def make_frame(
    count: int = 80,
    *,
    device_id: str = "lamp-01",
    start: pd.Timestamp = START,
) -> pd.DataFrame:
    rows = []
    for index in range(count):
        rows.append(
            {
                "sample_time_utc": start + pd.Timedelta(seconds=30 * index),
                "device_id": device_id,
                "light_adc": 100 + (index % 8) * 3,
                "environment": "DARK",
                "motion": bool((index // 3) % 2),
                "requested_brightness_pct": 30.0,
                "actual_brightness_pct": 30.0,
                "expected_power_w": 15.0,
                "actual_power_w": 15.0,
                **{column: False for column in FAULT_COLUMNS},
            }
        )
    return pd.DataFrame(rows)


def small_detector(**kwargs) -> HybridDetector:
    return HybridDetector(window=4, smooth=2, trees=8, **kwargs)


def test_load_dataset_normalizes_exporter_schema_and_validates_fault_columns(
    tmp_path: Path,
) -> None:
    frame = make_frame(8)
    exported = frame.rename(
        columns={
            column: f"telemetry_{column}"
            for column in (
                "sample_time_utc",
                "light_adc",
                "environment",
                "motion",
                "requested_brightness_pct",
                "actual_brightness_pct",
                "expected_power_w",
                "actual_power_w",
            )
        }
    )
    exported["telemetry_device_id"] = exported["device_id"]
    path = tmp_path / "input.csv"
    exported.to_csv(path, index=False)

    loaded = load_dataset(path)

    assert loaded["device_id"].tolist() == ["lamp-01"] * 8
    assert "sample_time_utc" in loaded
    assert "telemetry_sample_time_utc" not in loaded
    assert "telemetry_device_id" not in loaded
    assert all(column in loaded for column in FAULT_COLUMNS)

    exported.drop(columns=["fault_ldr"]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="fault_ldr"):
        load_dataset(path)


def test_load_dataset_rejects_malformed_telemetry_and_wrong_cadence(
    tmp_path: Path,
) -> None:
    frame = make_frame(4)
    frame["light_adc"] = frame["light_adc"].astype(object)
    frame.loc[2, "light_adc"] = "not-a-number"
    path = tmp_path / "malformed.csv"
    frame.to_csv(path, index=False)
    with pytest.raises(ValueError, match="light_adc"):
        load_dataset(path)

    frame = make_frame(4)
    frame.loc[2, "sample_time_utc"] += pd.Timedelta(seconds=60)
    frame.to_csv(path, index=False)
    with pytest.raises(ValueError, match="sampled every"):
        load_dataset(path)


def test_fault_labels_capture_unobservable_and_overlapping_faults() -> None:
    frame = make_frame(3)
    frame["requested_brightness_pct"] = [0, 30, 30]
    frame["expected_power_w"] = [0, 15, 15]
    frame.loc[0, "fault_lamp"] = True
    frame.loc[1, "fault_lamp"] = True
    frame.loc[2, "fault_abnormal_power"] = True
    frame.loc[2, "fault_ldr"] = True

    labeled = label_faults(frame)

    assert labeled["is_fault"].tolist() == [True, True, True]
    assert labeled["fault_type"].tolist() == ["lamp", "lamp", "multiple"]
    assert labeled["observable"].tolist() == [False, True, True]


def test_rolling_features_and_pir_run_lengths() -> None:
    frame = make_frame(6)
    frame["light_adc"] = [10, 20, 30, 40, 50, 60]
    frame["motion"] = [False, False, True, True, True, False]

    features = _window_features(frame, window=3)

    assert features.loc[2, "light_range_w"] == 20
    assert features.loc[2, "motion_rate_w"] == pytest.approx(1 / 3)
    assert features.loc[4, "motion_trans_w"] == 1
    assert features["true_run"].tolist() == [0, 0, 1, 2, 3, 0]
    assert features["false_run"].tolist() == [1, 2, 0, 0, 0, 1]


def test_training_learns_baselines_from_clean_rows_only() -> None:
    frame = make_frame()
    frame.loc[50:52, "fault_lamp"] = True
    frame.loc[50:52, "light_adc"] = 4000
    frame.loc[50:52, "actual_brightness_pct"] = 0

    detector = small_detector().fit(frame)

    assert detector.baseline is not None
    assert detector.baseline["light_base"].max() < 200
    assert detector.model_pir is not None


def test_prediction_contains_direct_fault_rules() -> None:
    detector = small_detector().fit(make_frame())
    prediction = make_frame(12, start=START + pd.Timedelta(minutes=40))
    prediction.loc[4:5, "actual_brightness_pct"] = 0
    prediction.loc[8:9, "actual_power_w"] = 30

    result = detector.predict(prediction)

    lamp_rows = result[result["sample_time_utc"].isin(prediction.loc[4:5, "sample_time_utc"])]
    power_rows = result[result["sample_time_utc"].isin(prediction.loc[8:9, "sample_time_utc"])]
    assert lamp_rows["alert_lamp"].all()
    assert power_rows["alert_power"].all()
    assert lamp_rows["diagnosis"].eq("lamp_failure").all()
    assert power_rows["diagnosis"].eq("abnormal_power").all()


def test_episode_metric_groups_overlapping_faults_as_one_episode() -> None:
    frame = make_frame(8)
    frame.loc[2:5, "fault_abnormal_power"] = True
    frame.loc[4:6, "fault_ldr"] = True
    labeled = label_faults(frame)
    labeled["alert"] = False

    episodes = episode_table(labeled, "alert")

    assert len(episodes) == 1
    assert episodes.iloc[0]["fault_type"] == "abnormal_power+ldr"
    assert episodes.iloc[0]["duration_min"] == 2.5


def test_forward_validation_is_chronological_and_excludes_warmup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = make_frame(100)
    start = START + pd.Timedelta(seconds=30 * 50)
    end = START + pd.Timedelta(seconds=30 * 70)
    fitted_rows: list[pd.Timestamp] = []
    original_fit = HybridDetector.fit

    def capture_fit(self: HybridDetector, train: pd.DataFrame) -> HybridDetector:
        fitted_rows.extend(train["sample_time_utc"].tolist())
        return original_fit(self, train)

    monkeypatch.setattr(HybridDetector, "fit", capture_fit)
    result, _ = forward_time_evaluate(
        frame,
        start,
        end,
        history_minutes=5,
        window=4,
        smooth=2,
        trees=8,
    )

    expected_times = pd.date_range(start, end - pd.Timedelta(seconds=30), freq="30s")
    assert max(fitted_rows) < start
    assert result["sample_time_utc"].tolist() == list(expected_times)
    assert not result.duplicated(["device_id", "sample_time_utc"]).any()


def test_forward_validation_rejects_partial_predictions_from_insufficient_warmup() -> None:
    frame = make_frame(80)
    start = START + pd.Timedelta(seconds=30 * 73)
    end = START + pd.Timedelta(seconds=30 * 78)

    with pytest.raises(
        ValueError,
        match=r"missing 3 of 5 expected scored rows after feature warm-up",
    ):
        forward_time_evaluate(
            frame,
            start,
            end,
            history_minutes=0,
            window=4,
            smooth=2,
            trees=8,
        )


def test_forward_validation_rejects_missing_motion_values() -> None:
    frame = make_frame(80)
    frame["motion"] = frame["motion"].astype(object)
    frame.loc[10, "motion"] = None
    start = START + pd.Timedelta(seconds=30 * 50)
    end = START + pd.Timedelta(seconds=30 * 70)

    with pytest.raises(ValueError, match="motion"):
        forward_time_evaluate(
            frame,
            start,
            end,
            window=4,
            smooth=2,
            trees=8,
        )


def test_forward_validation_preserves_pir_run_started_before_warmup() -> None:
    samples_per_hour = 120
    run_start_index = 22 * samples_per_hour
    evaluation_start_index = 28 * samples_per_hour
    frame = make_frame(evaluation_start_index + 2)
    frame.loc[run_start_index - 1, "motion"] = True
    frame.loc[run_start_index:, "motion"] = False
    frame.loc[run_start_index:, "fault_pir_stuck_low"] = True
    start = START + pd.Timedelta(seconds=30 * evaluation_start_index)
    end = start + pd.Timedelta(seconds=60)

    result, _ = forward_time_evaluate(
        frame,
        start,
        end,
        history_minutes=180,
        window=4,
        smooth=2,
        trees=8,
    )

    first_scored = result.iloc[0]
    assert first_scored["sample_time_utc"] == start
    assert first_scored["false_run"] == evaluation_start_index - run_start_index + 1
    assert first_scored["alert_pir_low"]


def test_false_alert_metric_rejects_missing_or_zero_clean_exposure() -> None:
    all_faults = label_faults(make_frame(4))
    all_faults["fault_ldr"] = True
    all_faults = label_faults(all_faults)
    all_faults["alert"] = False
    with pytest.raises(ValueError, match="no clean observations"):
        false_alerts_per_day(all_faults, "alert")

    one_clean_row = label_faults(make_frame(1))
    one_clean_row["alert"] = False
    with pytest.raises(ValueError, match="positive clean-observation duration"):
        false_alerts_per_day(one_clean_row, "alert")


@pytest.mark.parametrize(
    ("prediction", "expected_key"),
    [
        (make_frame(8, device_id="lamp-new", start=START), "devices"),
        (
            make_frame(8, start=START + pd.Timedelta(hours=2)),
            "device_hours",
        ),
    ],
)
def test_prediction_rejects_unseen_device_or_device_hour(
    prediction: pd.DataFrame, expected_key: str
) -> None:
    detector = small_detector().fit(make_frame())

    with pytest.raises(ValueError, match=expected_key):
        detector.predict(prediction)


def test_save_and_load_preserve_predictions(tmp_path: Path) -> None:
    detector = small_detector().fit(make_frame())
    prediction = make_frame(12, start=START + pd.Timedelta(minutes=40))
    path = tmp_path / "model.joblib"
    detector.save(path)

    loaded = HybridDetector.load(path)

    expected = detector.predict(prediction)
    actual = loaded.predict(prediction)
    assert actual["alert"].tolist() == expected["alert"].tolist()
    assert actual["diagnosis"].tolist() == expected["diagnosis"].tolist()
