import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.simulation.dataset_exporter import (
    DatasetExportError,
    export_csv_batches,
    metadata_path_for,
)
from src.simulation.fleet import FleetSimulator
from src.simulation.offline_generator import iter_dataset_batches
from src.simulation.scenarios import ScheduledFaultChange, ScenarioConfig


EXPECTED_COLUMNS = [
    "sample_time_utc",
    "scenario_id",
    "device_id",
    "location_type",
    "telemetry_device_id",
    "telemetry_boot_id",
    "telemetry_sequence",
    "telemetry_timestamp_ms",
    "telemetry_light_adc",
    "telemetry_environment",
    "telemetry_motion",
    "telemetry_requested_brightness_pct",
    "telemetry_actual_brightness_pct",
    "telemetry_expected_power_w",
    "telemetry_actual_power_w",
    "telemetry_fault_lamp",
    "telemetry_fault_abnormal_power",
    "telemetry_fault_ldr",
    "telemetry_fault_pir_stuck_high",
    "telemetry_fault_pir_stuck_low",
    "ground_truth_ambient_lux",
    "ground_truth_pedestrian_rate_per_min",
    "ground_truth_true_motion",
    "ground_truth_unfaulted_light_adc",
]


def _record(timestamp: str, device_id: str) -> dict:
    return {
        "sample_time_utc": timestamp,
        "scenario_id": "clear-night",
        "device": {
            "device_id": device_id,
            "location_type": "residential",
            "telemetry": {
                "device_id": device_id,
                "boot_id": 123,
                "sequence": 1,
                "timestamp_ms": 0,
                "light_adc": 3800,
                "environment": "DARK",
                "motion": False,
                "requested_brightness_pct": 30,
                "actual_brightness_pct": 30,
                "expected_power_w": 15.0,
                "actual_power_w": 15.0,
                "faults": {
                    "lamp": False,
                    "abnormal_power": False,
                    "ldr": False,
                    "pir_stuck_high": False,
                    "pir_stuck_low": False,
                },
            },
            "ground_truth": {
                "ambient_lux": 2.5,
                "pedestrian_rate_per_min": 0.25,
                "true_motion": False,
                "unfaulted_light_adc": 3800,
            },
        },
    }


def _metadata() -> dict:
    return {
        "simulation_start_utc": "2026-11-10T02:00:00+00:00",
        "simulation_end_exclusive_utc": "2026-11-10T02:00:10+00:00",
        "duration_seconds": 10.0,
        "sampling_interval_seconds": 5.0,
        "number_of_lamps": 2,
        "root_seed": 42,
        "scenario_id": "clear-night",
        "batch_size": 2,
    }


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), list(reader)


def _assert_raises(exception_type, action, message_fragment: str | None = None) -> None:
    try:
        action()
    except exception_type as error:
        if message_fragment is not None:
            assert message_fragment in str(error)
    else:
        raise AssertionError(f"{exception_type.__name__} was not raised")


def test_csv_header_order_rows_and_telemetry_ground_truth_values() -> None:
    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "lighting.csv"
        records = [
            _record("2026-11-10T02:00:00+00:00", "lamp-α"),
            _record("2026-11-10T02:00:00+00:00", "lamp-β"),
            _record("2026-11-10T02:00:05+00:00", "lamp-α"),
        ]
        result = export_csv_batches(
            [records[:2], records[2:]],
            output_path=output_path,
            metadata=_metadata(),
        )

        columns, rows = _read_csv(output_path)
        assert columns == EXPECTED_COLUMNS
        assert len(rows) == 3
        assert [row["device_id"] for row in rows] == ["lamp-α", "lamp-β", "lamp-α"]
        assert [row["sample_time_utc"] for row in rows] == [
            "2026-11-10T02:00:00+00:00",
            "2026-11-10T02:00:00+00:00",
            "2026-11-10T02:00:05+00:00",
        ]
        assert rows[0]["telemetry_device_id"] == "lamp-α"
        assert rows[0]["telemetry_boot_id"] == "123"
        assert rows[0]["telemetry_motion"] == "False"
        assert rows[0]["telemetry_fault_lamp"] == "False"
        assert rows[0]["ground_truth_ambient_lux"] == "2.5"
        assert rows[0]["ground_truth_true_motion"] == "False"
        telemetry_columns = [column for column in columns if column.startswith("telemetry_")]
        ground_truth_columns = [
            column for column in columns if column.startswith("ground_truth_")
        ]
        assert telemetry_columns and ground_truth_columns
        assert not any(column.startswith("ground_truth_") for column in telemetry_columns)
        assert "telemetry_faults" not in columns
        assert result.total_records == 3
        assert result.total_timestamps == 2
        assert result.batch_count == 2


def test_header_is_deterministic_and_written_exactly_once() -> None:
    with TemporaryDirectory() as temp_dir:
        first_path = Path(temp_dir) / "first.csv"
        second_path = Path(temp_dir) / "second.csv"
        batches = [
            [_record("2026-11-10T02:00:00+00:00", "lamp-a")],
            [_record("2026-11-10T02:00:05+00:00", "lamp-a")],
        ]

        export_csv_batches(batches, output_path=first_path, metadata=_metadata())
        export_csv_batches(batches, output_path=second_path, metadata=_metadata())

        first_columns, first_rows = _read_csv(first_path)
        second_columns, second_rows = _read_csv(second_path)
        assert first_columns == second_columns == EXPECTED_COLUMNS
        assert len(first_rows) == len(second_rows) == 2


def test_each_batch_is_written_before_the_next_batch_is_requested() -> None:
    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "incremental.csv"
        callbacks: list[tuple[int, int]] = []
        metadata_path = metadata_path_for(output_path)

        def batches():
            yield [_record("2026-11-10T02:00:00+00:00", "lamp-a")]
            assert callbacks == [(1, 1)]
            assert not metadata_path.exists()
            yield [_record("2026-11-10T02:00:05+00:00", "lamp-a")]
            assert callbacks == [(1, 1), (2, 2)]
            assert not metadata_path.exists()

        result = export_csv_batches(
            batches(),
            output_path=output_path,
            metadata=_metadata(),
            on_batch=lambda batch_count, record_count: callbacks.append(
                (batch_count, record_count)
            ),
        )

        assert callbacks == [(1, 1), (2, 2)]
        assert result.batch_count == 2
        assert len(_read_csv(output_path)[1]) == 2
        assert metadata_path.exists()


def test_metadata_identifies_csv_and_contains_actual_counts() -> None:
    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "data.csv"
        records = [
            _record("2026-11-10T02:00:00+00:00", "lamp-a"),
            _record("2026-11-10T02:00:00+00:00", "lamp-b"),
            _record("2026-11-10T02:00:05+00:00", "lamp-a"),
        ]
        result = export_csv_batches(
            [records[:2], records[2:]],
            output_path=output_path,
            metadata=_metadata(),
        )
        metadata = json.loads(result.metadata_path.read_text(encoding="utf-8"))

        assert metadata["dataset_format"] == "csv"
        assert metadata["schema_version"] == "1.0"
        assert metadata["generated_at_utc"].endswith("+00:00")
        assert metadata["total_timestamps"] == 2
        assert metadata["total_records"] == 3
        assert metadata["batch_size"] == 2
        assert metadata["output_filename"] == "data.csv"
        assert metadata["scenario_id"] == "clear-night"
        assert metadata["simulation_start_utc"] == "2026-11-10T02:00:00+00:00"
        assert result.total_timestamps == 2
        assert result.total_records == 3


def test_missing_output_directories_are_created() -> None:
    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "new" / "nested" / "data.csv"
        result = export_csv_batches(
            [[_record("2026-11-10T02:00:00+00:00", "lamp-a")]],
            output_path=output_path,
            metadata=_metadata(),
        )

        assert result.output_path.is_file()
        assert result.metadata_path.is_file()


def test_existing_dataset_and_metadata_are_protected_unless_overwrite_is_set() -> None:
    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "existing.csv"
        metadata_path = metadata_path_for(output_path)
        output_path.write_text("keep dataset\n", encoding="utf-8")
        metadata_path.write_text('{"keep": true}\n', encoding="utf-8")
        original_dataset = output_path.read_text(encoding="utf-8")
        original_metadata = metadata_path.read_text(encoding="utf-8")
        batches = [[_record("2026-11-10T02:00:00+00:00", "lamp-a")]]

        _assert_raises(
            DatasetExportError,
            lambda: export_csv_batches(
                batches,
                output_path=output_path,
                metadata=_metadata(),
            ),
            "overwrite",
        )
        assert output_path.read_text(encoding="utf-8") == original_dataset
        assert metadata_path.read_text(encoding="utf-8") == original_metadata

        result = export_csv_batches(
            batches,
            output_path=output_path,
            metadata=_metadata(),
            overwrite=True,
        )
        assert len(_read_csv(output_path)[1]) == 1
        assert json.loads(result.metadata_path.read_text(encoding="utf-8"))[
            "total_records"
        ] == 1


def test_invalid_output_paths_are_reported() -> None:
    with TemporaryDirectory() as temp_dir:
        directory_output = Path(temp_dir) / "directory"
        directory_output.mkdir()
        _assert_raises(
            DatasetExportError,
            lambda: export_csv_batches(
                [],
                output_path=directory_output,
                metadata=_metadata(),
            ),
            "directory",
        )

        parent_file = Path(temp_dir) / "not-a-directory"
        parent_file.write_text("file", encoding="utf-8")
        _assert_raises(
            DatasetExportError,
            lambda: export_csv_batches(
                [],
                output_path=parent_file / "data.csv",
                metadata=_metadata(),
            ),
            "Unable to write",
        )


def test_file_writing_errors_are_reported() -> None:
    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "denied.csv"
        original_open = Path.open

        def denied_open(path, *args, **kwargs):
            if path == output_path:
                raise PermissionError("simulated write denial")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", denied_open):
            _assert_raises(
                DatasetExportError,
                lambda: export_csv_batches(
                    [[_record("2026-11-10T02:00:00+00:00", "lamp-a")]],
                    output_path=output_path,
                    metadata=_metadata(),
                ),
                "Unable to write",
            )
        assert not metadata_path_for(output_path).exists()


def test_interrupted_or_failed_generation_closes_output_without_metadata() -> None:
    with TemporaryDirectory() as temp_dir:
        for suffix, failure in (
            ("interrupt", KeyboardInterrupt),
            ("failure", RuntimeError),
        ):
            output_path = Path(temp_dir) / f"{suffix}.csv"

            def partial_batches():
                yield [_record("2026-11-10T02:00:00+00:00", "lamp-a")]
                raise failure("generation stopped")

            _assert_raises(
                failure,
                lambda: export_csv_batches(
                    partial_batches(),
                    output_path=output_path,
                    metadata=_metadata(),
                ),
            )
            assert len(_read_csv(output_path)[1]) == 1
            assert not metadata_path_for(output_path).exists()


def test_empty_generation_does_not_publish_metadata() -> None:
    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "empty.csv"
        _assert_raises(
            DatasetExportError,
            lambda: export_csv_batches(
                [],
                output_path=output_path,
                metadata=_metadata(),
            ),
            "No dataset records",
        )
        assert output_path.exists()
        assert output_path.read_bytes() == b""
        assert not metadata_path_for(output_path).exists()


def test_scheduled_faults_are_exported_for_the_correct_devices_and_times() -> None:
    start = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    scenario = ScenarioConfig(
        "fault-export",
        scheduled_fault_changes=[
            ScheduledFaultChange("lamp-a", start + timedelta(seconds=5), "lamp", True),
            ScheduledFaultChange("lamp-b", start + timedelta(seconds=10), "ldr", True),
            ScheduledFaultChange("lamp-a", start + timedelta(seconds=15), "lamp", False),
            ScheduledFaultChange("lamp-b", start + timedelta(seconds=20), "ldr", False),
        ],
    )
    fleet = FleetSimulator(
        seed=314,
        fleet_config=[
            ("lamp-a", "residential"),
            {"device_id": "lamp-b", "location_type": "commercial", "ldr_stuck_adc": 1234},
        ],
        scenario=scenario,
    )

    with TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "faults.csv"
        result = export_csv_batches(
            iter_dataset_batches(
                fleet,
                start_time=start,
                duration=timedelta(seconds=25),
                interval=timedelta(seconds=5),
                batch_size=3,
            ),
            output_path=output_path,
            metadata={
                "simulation_start_utc": start.isoformat(),
                "simulation_end_exclusive_utc": (
                    start + timedelta(seconds=25)
                ).isoformat(),
                "duration_seconds": 25,
                "sampling_interval_seconds": 5,
                "number_of_lamps": 2,
                "root_seed": 314,
                "scenario_id": scenario.scenario_id,
                "batch_size": 3,
            },
        )

        columns, rows = _read_csv(output_path)

    assert result.total_records == len(rows) == 10
    assert result.total_timestamps == 5
    assert result.batch_count == 4
    assert len(columns) == len(set(columns))
    assert "telemetry_fault_lamp" in columns
    assert "telemetry_fault_ldr" in columns
    ground_truth_columns = [
        "ground_truth_ambient_lux",
        "ground_truth_pedestrian_rate_per_min",
        "ground_truth_true_motion",
        "ground_truth_unfaulted_light_adc",
    ]
    assert all(column in columns for column in ground_truth_columns)
    assert "telemetry_motion" in columns
    assert "ground_truth_true_motion" in columns

    expected_device_order = ["lamp-a", "lamp-b"] * 5
    assert [row["device_id"] for row in rows] == expected_device_order
    for row in rows:
        timestamp = datetime.fromisoformat(row["sample_time_utc"])
        offset_seconds = int((timestamp - start).total_seconds())
        lamp_fault_active = row["device_id"] == "lamp-a" and 5 <= offset_seconds < 15
        ldr_fault_active = row["device_id"] == "lamp-b" and 10 <= offset_seconds < 20

        assert row["telemetry_fault_lamp"] == str(lamp_fault_active)
        assert row["telemetry_fault_ldr"] == str(ldr_fault_active)
        for fault_name in ("abnormal_power", "pir_stuck_high", "pir_stuck_low"):
            assert row[f"telemetry_fault_{fault_name}"] == "False"
        assert all(row[column] != "" for column in ground_truth_columns)

        if lamp_fault_active:
            assert row["telemetry_actual_brightness_pct"] == "0"
        if ldr_fault_active:
            assert row["telemetry_light_adc"] == "1234"
