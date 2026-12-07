import pandas as pd
import pytest

from dashboard import data as D


REFERENCE_TIME = pd.Timestamp("2026-12-07T12:00:00Z")


def live_snapshot(
    last_seen: pd.Timestamp | None,
    *,
    scored: bool = False,
    alert: bool = False,
) -> pd.Series:
    raw = pd.DataFrame(
        [{
            "device_id": "lamp-02",
            "sample_time_utc": last_seen,
            "actual_brightness_pct": 75.0,
            "actual_power_w": 37.5,
            "environment": "dark",
            "motion": False,
        }] if last_seen is not None else [],
        columns=[
            "device_id", "sample_time_utc", "actual_brightness_pct",
            "actual_power_w", "environment", "motion",
        ],
    )
    scored_rows = (
        pd.DataFrame([{
            "device_id": "lamp-02",
            "sample_time_utc": last_seen,
            "alert": alert,
            "diagnosis": "lamp_failure" if alert else "ok",
        }])
        if scored and last_seen is not None
        else pd.DataFrame()
    )
    snapshot = D.fleet_snapshot(
        raw,
        scored_rows,
        ["lamp-02"],
        {},
        REFERENCE_TIME,
    ).iloc[0]
    snapshot["status"] = D.device_status(snapshot)
    snapshot["evaluation_status"] = D.evaluation_status(snapshot)
    return snapshot


@pytest.mark.parametrize(
    ("last_seen", "scored", "alert", "device_status", "evaluation_status"),
    [
        (REFERENCE_TIME - pd.Timedelta(seconds=30), False, False, "Online", "Warming up / Not evaluated"),
        (REFERENCE_TIME - pd.Timedelta(minutes=2, seconds=1), False, False, "Offline", "Warming up / Not evaluated"),
        (None, False, False, "Unavailable", "Warming up / Not evaluated"),
        (REFERENCE_TIME - pd.Timedelta(seconds=30), True, False, "Online", "Normal"),
        (REFERENCE_TIME - pd.Timedelta(seconds=30), True, True, "Online", "Anomaly detected"),
    ],
)
def test_device_connectivity_and_ai_evaluation_are_independent(
    last_seen: pd.Timestamp | None,
    scored: bool,
    alert: bool,
    device_status: str,
    evaluation_status: str,
) -> None:
    snapshot = live_snapshot(last_seen, scored=scored, alert=alert)

    assert snapshot["status"] == device_status
    assert snapshot["evaluation_status"] == evaluation_status


def test_two_minute_boundary_remains_online() -> None:
    snapshot = live_snapshot(REFERENCE_TIME - pd.Timedelta(minutes=2))

    assert snapshot["online"]
    assert snapshot["status"] == "Online"
