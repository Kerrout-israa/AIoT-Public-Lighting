"""Generate offline synthetic lighting data without MQTT or database services."""

import argparse
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

from src.simulation.dataset_exporter import (
    DatasetExportError,
    ExportResult,
    export_csv_batches,
    metadata_path_for,
)
from src.simulation.fleet import FLEET_CONFIG, FleetSimulator
from src.simulation.offline_generator import iter_dataset_batches
from src.simulation.virtual_lamp import LocationType

PROGRESS_EVERY_BATCHES = 10
DEFAULT_OUTPUT_PATH = Path("datasets") / "lighting_dataset.csv"


def _positive_number(value: str) -> float:
    try:
        number = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive number") from error
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return number


def _positive_integer(value: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _parse_start_time(value: str) -> datetime:
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "must be an ISO 8601 timestamp with a timezone"
        ) from error
    if parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError(
            "must include a timezone, for example 2026-01-01T12:00:00Z"
        )
    return parsed.astimezone(timezone.utc)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate synthetic lighting data offline; no MQTT or database is used."
    )
    parser.add_argument(
        "--duration-days",
        type=_positive_number,
        required=True,
        help="positive simulation duration in days",
    )
    parser.add_argument(
        "--interval-seconds",
        type=_positive_number,
        default=30.0,
        help="positive sampling interval in seconds (default: 30)",
    )
    parser.add_argument(
        "--batch-size",
        type=_positive_integer,
        default=5000,
        help="maximum records exported per batch (default: 5000)",
    )
    parser.add_argument("--seed", type=int, default=42, help="root random seed (default: 42)")
    parser.add_argument(
        "--start-time",
        type=_parse_start_time,
        default=None,
        help="optional ISO 8601 timestamp with timezone; default: current UTC time",
    )
    parser.add_argument(
        "--num-lamps",
        type=_positive_integer,
        default=10,
        help="number of lamps (default: 10; uses the existing default fleet)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"CSV output path (default: {DEFAULT_OUTPUT_PATH})",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace an existing dataset and its metadata",
    )
    return parser


def build_fleet(num_lamps: int, seed: int) -> FleetSimulator:
    """Create the default fleet or an ordered custom fleet with stable seeds."""
    if isinstance(num_lamps, bool) or not isinstance(num_lamps, int) or num_lamps <= 0:
        raise ValueError("num_lamps must be a positive integer")

    if num_lamps == len(FLEET_CONFIG):
        return FleetSimulator(seed=seed)

    locations = list(LocationType)
    config = [
        (f"custom-lamp-{index + 1:02d}", locations[index % len(locations)])
        for index in range(num_lamps)
    ]
    return FleetSimulator(seed=seed, fleet_config=config)


def _timedelta_microseconds(value: timedelta) -> int:
    return (
        (value.days * 86_400 + value.seconds) * 1_000_000
        + value.microseconds
    )


def _timestamp_count(duration: timedelta, interval: timedelta) -> int:
    duration_us = _timedelta_microseconds(duration)
    interval_us = _timedelta_microseconds(interval)
    return (duration_us + interval_us - 1) // interval_us


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        duration = timedelta(days=args.duration_days)
        interval = timedelta(seconds=args.interval_seconds)
    except OverflowError as error:
        parser.error(f"duration or interval is outside the supported range: {error}")
    if duration <= timedelta(0):
        parser.error("--duration-days is too small to represent at microsecond precision")
    if interval <= timedelta(0):
        parser.error("--interval-seconds is too small to represent at microsecond precision")

    start_time = args.start_time
    if start_time is None:
        start_time = datetime.now(timezone.utc)
    try:
        start_time + duration
    except OverflowError:
        parser.error("--start-time plus --duration-days exceeds the datetime range")

    total_timestamps = _timestamp_count(duration, interval)
    record_count = 0
    batch_count = 0
    started_at = time.perf_counter()

    def report_progress(completed_batches: int, completed_records: int) -> None:
        nonlocal batch_count, record_count
        batch_count = completed_batches
        record_count = completed_records
        if completed_batches % PROGRESS_EVERY_BATCHES == 0:
            print(
                f"Progress: {completed_records} records written in "
                f"{completed_batches} batches",
                flush=True,
            )

    output_path = args.output
    metadata_path = metadata_path_for(output_path)
    result: ExportResult
    try:
        fleet = build_fleet(args.num_lamps, args.seed)
        scenario_id = (
            fleet.scenario.scenario_id if fleet.scenario is not None else "default"
        )
        metadata = {
            "simulation_start_utc": start_time.isoformat(),
            "simulation_end_exclusive_utc": (start_time + duration).isoformat(),
            "duration_seconds": duration.total_seconds(),
            "sampling_interval_seconds": interval.total_seconds(),
            "number_of_lamps": len(fleet.lamps),
            "root_seed": args.seed,
            "scenario_id": scenario_id,
            "batch_size": args.batch_size,
        }
        result = export_csv_batches(
            iter_dataset_batches(
                fleet,
                start_time=start_time,
                duration=duration,
                interval=interval,
                batch_size=args.batch_size,
            ),
            output_path=output_path,
            metadata=metadata,
            overwrite=args.overwrite,
            on_batch=report_progress,
        )
    except KeyboardInterrupt:
        elapsed = time.perf_counter() - started_at
        print(
            f"Interrupted: records={record_count}, timestamps_target={total_timestamps}, "
            f"batches={batch_count}, elapsed_seconds={elapsed:.2f}, "
            f"output={output_path}, metadata={metadata_path} (not written)",
            file=sys.stderr,
        )
        return 130
    except DatasetExportError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    elapsed = time.perf_counter() - started_at
    print(
        f"Complete: records={result.total_records}, "
        f"timestamps={result.total_timestamps}, batches={result.batch_count}, "
        f"elapsed_seconds={elapsed:.2f}, output={result.output_path}, "
        f"metadata={result.metadata_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
