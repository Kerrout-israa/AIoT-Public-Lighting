"""Incrementally persist offline lighting datasets as CSV."""

import csv
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class DatasetExportError(Exception):
    """Raised when a dataset or its metadata cannot be safely exported."""


@dataclass(frozen=True)
class ExportResult:
    output_path: Path
    metadata_path: Path
    total_records: int
    total_timestamps: int
    batch_count: int


def metadata_path_for(output_path: Path) -> Path:
    return output_path.with_name(f"{output_path.stem}_metadata.json")


def _flatten_record(record: Mapping[str, Any]) -> dict[str, Any]:
    device = record["device"]
    flattened = {
        "sample_time_utc": record["sample_time_utc"],
        "scenario_id": record["scenario_id"],
        "device_id": device["device_id"],
        "location_type": device["location_type"],
    }

    for field, value in device["telemetry"].items():
        if field == "faults":
            for fault_name, active in value.items():
                flattened[f"telemetry_fault_{fault_name}"] = active
        else:
            flattened[f"telemetry_{field}"] = value

    for field, value in device["ground_truth"].items():
        flattened[f"ground_truth_{field}"] = value
    return flattened


def export_csv_batches(
    batches: Iterable[list[dict[str, Any]]],
    *,
    output_path: Path,
    metadata: Mapping[str, Any],
    overwrite: bool = False,
    on_batch: Callable[[int, int], None] | None = None,
) -> ExportResult:
    """Write flattened CSV rows and publish metadata only after completion."""
    output_path = Path(output_path)
    metadata_path = metadata_path_for(output_path)

    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.is_dir():
            raise DatasetExportError(f"Dataset output path is a directory: {output_path}")
        if metadata_path.is_dir():
            raise DatasetExportError(f"Metadata output path is a directory: {metadata_path}")

        existing_paths = [
            path for path in (output_path, metadata_path) if path.exists()
        ]
        if existing_paths and not overwrite:
            paths = ", ".join(str(path) for path in existing_paths)
            raise DatasetExportError(
                f"Output already exists: {paths}; pass --overwrite to replace it"
            )
        if overwrite and metadata_path.exists():
            metadata_path.unlink()

        record_count = 0
        timestamp_count = 0
        batch_count = 0
        previous_timestamp: str | None = None
        columns: tuple[str, ...] | None = None
        mode = "w" if overwrite else "x"
        with output_path.open(mode, encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            for batch in batches:
                batch_count += 1
                for record in batch:
                    timestamp = record["sample_time_utc"]
                    if timestamp != previous_timestamp:
                        timestamp_count += 1
                        previous_timestamp = timestamp
                    flattened = _flatten_record(record)
                    record_columns = tuple(flattened)
                    if columns is None:
                        columns = record_columns
                        writer.writerow(columns)
                    elif record_columns != columns:
                        raise DatasetExportError(
                            "Dataset record fields changed during CSV export"
                        )
                    writer.writerow(flattened[column] for column in columns)
                    record_count += 1
                stream.flush()
                if on_batch is not None:
                    on_batch(batch_count, record_count)
                del batch

        if record_count == 0:
            raise DatasetExportError("No dataset records were generated")

        completed_metadata = dict(metadata)
        completed_metadata.update(
            {
                "dataset_format": "csv",
                "schema_version": "1.0",
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "total_timestamps": timestamp_count,
                "total_records": record_count,
                "output_filename": output_path.name,
            }
        )
        _write_metadata(metadata_path, completed_metadata, overwrite=overwrite)
    except DatasetExportError:
        raise
    except OSError as error:
        raise DatasetExportError(
            f"Unable to write dataset or metadata: {error}"
        ) from error

    return ExportResult(
        output_path=output_path,
        metadata_path=metadata_path,
        total_records=record_count,
        total_timestamps=timestamp_count,
        batch_count=batch_count,
    )


def _write_metadata(
    metadata_path: Path,
    metadata: Mapping[str, Any],
    *,
    overwrite: bool,
) -> None:
    mode = "w" if overwrite else "x"
    opened = False
    completed = False
    try:
        with metadata_path.open(mode, encoding="utf-8", newline="\n") as stream:
            opened = True
            json.dump(metadata, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
        completed = True
    finally:
        if opened and not completed:
            try:
                metadata_path.unlink()
            except FileNotFoundError:
                pass
