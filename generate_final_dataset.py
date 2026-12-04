"""Reproduce the documented final fault-injection dataset from its metadata."""

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.simulation.dataset_exporter import (
    DatasetExportError,
    export_csv_batches,
    metadata_path_for,
)
from src.simulation.fleet import FLEET_CONFIG, FleetSimulator
from src.simulation.offline_generator import iter_dataset_batches
from src.simulation.scenarios import (
    ScenarioConfig,
    ScheduledFaultChange,
    validate_utc_timestamp,
)

DEFAULT_METADATA_PATH = Path("datasets") / "lighting_final_dataset_metadata.json"
DEFAULT_OUTPUT_PATH = Path("datasets") / "lighting_final_dataset_reproduced.csv"


def _utc_datetime(value: str, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO 8601 timestamp")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp") from error
    validate_utc_timestamp(parsed, field)
    return parsed.astimezone(timezone.utc)


def load_scenario(metadata_path: Path) -> tuple[dict[str, Any], ScenarioConfig]:
    with Path(metadata_path).open(encoding="utf-8") as stream:
        metadata = json.load(stream)
    if not isinstance(metadata, dict):
        raise ValueError("Scenario metadata must be a JSON object")

    required = (
        "scenario_id",
        "simulation_start_utc",
        "duration_seconds",
        "sampling_interval_seconds",
        "number_of_lamps",
        "root_seed",
        "batch_size",
        "scheduled_fault_changes",
    )
    missing = [key for key in required if key not in metadata]
    if missing:
        raise ValueError(f"Scenario metadata is missing fields: {missing}")
    if metadata["number_of_lamps"] != len(FLEET_CONFIG):
        raise ValueError(
            f"Expected {len(FLEET_CONFIG)} default fleet lamps, got "
            f"{metadata['number_of_lamps']}"
        )
    if not isinstance(metadata["scheduled_fault_changes"], list):
        raise ValueError("scheduled_fault_changes must be a list")

    changes = []
    for index, change in enumerate(metadata["scheduled_fault_changes"]):
        try:
            changes.append(
                ScheduledFaultChange(
                    device_id=change["device_id"],
                    timestamp=_utc_datetime(
                        change["timestamp_utc"],
                        f"scheduled_fault_changes[{index}].timestamp_utc",
                    ),
                    fault_type=change["fault_type"],
                    active=change["active"],
                )
            )
        except (KeyError, TypeError) as error:
            raise ValueError(
                f"Invalid scheduled fault change at index {index}"
            ) from error

    scenario = ScenarioConfig(
        scenario_id=metadata["scenario_id"],
        environment_overrides=metadata.get("environment_overrides", {}),
        scheduled_fault_changes=changes,
    )
    return metadata, scenario


def reproduce_dataset(
    *,
    metadata_path: Path = DEFAULT_METADATA_PATH,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    overwrite: bool = False,
) -> None:
    metadata, scenario = load_scenario(metadata_path)
    output_path = Path(output_path)
    metadata_path = Path(metadata_path)
    generated_metadata_path = metadata_path_for(output_path)
    if (
        output_path.resolve() == metadata_path.resolve()
        or generated_metadata_path.resolve() == metadata_path.resolve()
    ):
        raise ValueError(
            "Output paths must not replace the source scenario metadata; "
            "choose a different --output path"
        )

    start_time = _utc_datetime(metadata["simulation_start_utc"], "simulation_start_utc")
    duration_seconds = float(metadata["duration_seconds"])
    interval_seconds = float(metadata["sampling_interval_seconds"])
    if (
        not math.isfinite(duration_seconds)
        or duration_seconds <= 0
        or not math.isfinite(interval_seconds)
        or interval_seconds <= 0
    ):
        raise ValueError("Duration and sampling interval must be positive finite values")
    duration = timedelta(seconds=duration_seconds)
    interval = timedelta(seconds=interval_seconds)
    root_seed = metadata["root_seed"]
    batch_size = metadata["batch_size"]
    if isinstance(root_seed, bool) or not isinstance(root_seed, int):
        raise ValueError("root_seed must be an integer")
    if (
        isinstance(batch_size, bool)
        or not isinstance(batch_size, int)
        or batch_size <= 0
    ):
        raise ValueError("batch_size must be a positive integer")
    fleet = FleetSimulator(seed=root_seed, scenario=scenario)

    result = export_csv_batches(
        iter_dataset_batches(
            fleet,
            start_time=start_time,
            duration=duration,
            interval=interval,
            batch_size=batch_size,
        ),
        output_path=output_path,
        metadata=metadata,
        overwrite=overwrite,
    )
    print(
        f"Complete: records={result.total_records}, "
        f"timestamps={result.total_timestamps}, batches={result.batch_count}, "
        f"output={result.output_path}, metadata={result.metadata_path}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reproduce the final lighting dataset using its scenario metadata."
    )
    parser.add_argument("--metadata", type=Path, default=DEFAULT_METADATA_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace the selected output CSV and its metadata sidecar",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        reproduce_dataset(
            metadata_path=args.metadata,
            output_path=args.output,
            overwrite=args.overwrite,
        )
    except (DatasetExportError, OSError, ValueError, TypeError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
