"""Incrementally generate offline telemetry and ground-truth dataset batches."""

from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from src.simulation.fleet import FleetSimulator
from src.simulation.scenarios import validate_utc_timestamp


def _timedelta_microseconds(value: timedelta) -> int:
    return (
        (value.days * 86_400 + value.seconds) * 1_000_000
        + value.microseconds
    )


def iter_dataset_batches(
    fleet: FleetSimulator,
    *,
    start_time: datetime,
    duration: timedelta,
    interval: timedelta,
    batch_size: int,
) -> Iterator[list[dict[str, Any]]]:
    """Yield ordered, bounded batches of telemetry and matching ground truth.

    ``duration`` and ``interval`` are positive timedeltas. Samples are generated
    in the half-open interval ``[start_time, start_time + duration)``.
    """
    if not isinstance(fleet, FleetSimulator):
        raise TypeError("fleet must be a FleetSimulator")
    validate_utc_timestamp(start_time, "start_time")
    if not isinstance(duration, timedelta) or duration <= timedelta(0):
        raise ValueError("duration must be a positive timedelta")
    if not isinstance(interval, timedelta) or interval <= timedelta(0):
        raise ValueError("interval must be a positive timedelta")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
        raise ValueError("batch_size must be a positive integer")

    start_time = start_time.astimezone(timezone.utc)
    try:
        end_time = start_time + duration
    except OverflowError as error:
        raise ValueError("start_time + duration exceeds the datetime range") from error

    duration_us = _timedelta_microseconds(duration)
    interval_us = _timedelta_microseconds(interval)
    step_count = (duration_us + interval_us - 1) // interval_us
    scenario_id = fleet.scenario.scenario_id if fleet.scenario is not None else "default"
    batch: list[dict[str, Any]] = []

    for step in range(step_count):
        sample_time = start_time + timedelta(microseconds=step * interval_us)
        if sample_time >= end_time:
            break

        sample_time_utc = sample_time.isoformat()
        for telemetry, ground_truth in fleet.generate_samples(sample_time):
            lamp = fleet.lamps[telemetry["device_id"]]
            batch.append(
                {
                    "sample_time_utc": sample_time_utc,
                    "scenario_id": scenario_id,
                    "device": {
                        "device_id": telemetry["device_id"],
                        "location_type": lamp.location_type.value,
                        "telemetry": telemetry,
                        "ground_truth": {
                            "ambient_lux": ground_truth.ambient_lux,
                            "pedestrian_rate_per_min": ground_truth.pedestrian_rate_per_min,
                            "true_motion": ground_truth.true_motion,
                            "unfaulted_light_adc": ground_truth.unfaulted_light_adc,
                        },
                    },
                }
            )
            if len(batch) == batch_size:
                yield batch
                batch = []

    if batch:
        yield batch
