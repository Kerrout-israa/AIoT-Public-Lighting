from datetime import timedelta

import pandas as pd

from dashboard import data as D


START = pd.Timestamp("2026-12-07T12:00:00Z")


class SpyDetector:
    window = 40

    def __init__(self) -> None:
        self.inputs: list[pd.DataFrame] = []

    def predict(self, raw: pd.DataFrame) -> pd.DataFrame:
        for _, group in raw.groupby("device_id", sort=False):
            timestamps = group["sample_time_utc"]
            assert timestamps.is_monotonic_increasing
            assert timestamps.is_unique
            assert timestamps.diff().dropna().eq(pd.Timedelta(seconds=30)).all()
        self.inputs.append(raw.copy())
        return raw.copy()


def samples(device: str, start: pd.Timestamp, count: int) -> pd.DataFrame:
    timestamps = pd.date_range(start, periods=count, freq="30s")
    return pd.DataFrame({
        "sample_time_utc": timestamps,
        "device_id": device,
        "light_adc": range(count),
        "environment": "DARK",
        "motion": False,
        "requested_brightness_pct": 75.0,
        "actual_brightness_pct": 75.0,
        "expected_power_w": 37.5,
        "actual_power_w": 37.5,
    })


def test_live_scoring_passes_continuous_segment_with_41_samples() -> None:
    detector = SpyDetector()
    raw = samples("lamp-02", START, 41)

    scored = D.score_live(detector, raw)

    assert len(detector.inputs) == 1
    assert len(scored) == 41
    assert scored["sample_time_utc"].tolist() == raw["sample_time_utc"].tolist()


def test_live_scoring_does_not_combine_samples_across_a_gap() -> None:
    detector = SpyDetector()
    previous_run = samples("lamp-02", START, 45)
    latest_run = samples("lamp-02", START + timedelta(minutes=60), 10)

    scored = D.score_live(detector, pd.concat([previous_run, latest_run], ignore_index=True))

    assert detector.inputs == []
    assert scored.empty


def test_live_scoring_uses_only_latest_eligible_run_without_fabricating_samples() -> None:
    detector = SpyDetector()
    previous_run = samples("lamp-02", START, 45)
    latest_start = START + timedelta(minutes=60)
    latest_run = samples("lamp-02", latest_start, 41)
    raw = pd.concat([previous_run, latest_run], ignore_index=True)

    scored = D.score_live(detector, raw)

    assert len(detector.inputs) == 1
    assert scored["sample_time_utc"].tolist() == latest_run["sample_time_utc"].tolist()
    assert set(scored["sample_time_utc"]) == set(raw["sample_time_utc"].tail(41))


def test_live_scoring_selects_latest_run_independently_per_device() -> None:
    detector = SpyDetector()
    lamp_02 = samples("lamp-02", START, 41)
    lamp_03_old = samples("lamp-03", START, 45)
    lamp_03_latest = samples("lamp-03", START + timedelta(minutes=60), 10)
    lamp_04_old = samples("lamp-04", START, 45)
    lamp_04_latest = samples("lamp-04", START + timedelta(minutes=60), 42)
    raw = pd.concat(
        [lamp_02, lamp_03_old, lamp_03_latest, lamp_04_old, lamp_04_latest],
        ignore_index=True,
    ).sample(frac=1, random_state=7)

    scored = D.score_live(detector, raw)

    assert set(scored["device_id"]) == {"lamp-02", "lamp-04"}
    assert len(scored[scored["device_id"] == "lamp-02"]) == 41
    assert scored[scored["device_id"] == "lamp-04"]["sample_time_utc"].tolist() == (
        lamp_04_latest["sample_time_utc"].tolist()
    )


def test_live_scoring_deduplicates_timestamps_using_last_row() -> None:
    detector = SpyDetector()
    raw = samples("lamp-02", START, 41)
    duplicate = raw.iloc[[20]].copy()
    duplicate["light_adc"] = 999
    raw = pd.concat([raw, duplicate], ignore_index=True)

    scored = D.score_live(detector, raw)

    assert len(detector.inputs) == 1
    assert len(scored) == 41
    assert not scored["sample_time_utc"].duplicated().any()
    assert scored.loc[scored["sample_time_utc"] == raw.loc[20, "sample_time_utc"], "light_adc"].iloc[0] == 999


def test_replay_scoring_keeps_existing_continuous_input_behavior() -> None:
    detector = SpyDetector()
    raw = samples("lamp-02", START, 45)

    scored = D.score(detector, raw)

    assert len(detector.inputs) == 1
    assert scored["sample_time_utc"].tolist() == raw["sample_time_utc"].tolist()
