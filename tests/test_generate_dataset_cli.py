import csv
import io
import json
import sqlite3
import socket
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import generate_dataset
from generate_dataset import build_fleet, build_parser, main
from src.simulation.dataset_exporter import metadata_path_for
from src.simulation.fleet import FLEET_CONFIG
from src.simulation.virtual_lamp import LocationType


def _assert_parse_error(arguments: list[str]) -> str:
    stderr = io.StringIO()
    try:
        with redirect_stderr(stderr):
            build_parser().parse_args(arguments)
    except SystemExit as error:
        assert error.code == 2
        return stderr.getvalue()
    raise AssertionError(f"arguments were accepted: {arguments}")


def _small_cli_arguments(output_path: Path, *extra: str) -> list[str]:
    return [
        "--duration-days",
        "1",
        "--interval-seconds",
        "43200",
        "--batch-size",
        "3",
        "--start-time",
        "2026-11-10T02:00:00Z",
        "--num-lamps",
        "2",
        "--output",
        str(output_path),
        *extra,
    ]


def test_argument_defaults_and_parsing() -> None:
    args = build_parser().parse_args(["--duration-days", "1"])

    assert args.duration_days == 1.0
    assert args.interval_seconds == 30.0
    assert args.batch_size == 5000
    assert args.seed == 42
    assert args.start_time is None
    assert args.num_lamps == 10
    assert args.output == generate_dataset.DEFAULT_OUTPUT_PATH
    assert args.overwrite is False

    parsed = build_parser().parse_args(
        [
            "--duration-days",
            "0.5",
            "--interval-seconds",
            "2.5",
            "--batch-size",
            "12",
            "--seed",
            "-7",
            "--start-time",
            "2026-11-10T02:00:00+02:00",
            "--num-lamps",
            "3",
        ]
    )
    assert parsed.duration_days == 0.5
    assert parsed.interval_seconds == 2.5
    assert parsed.batch_size == 12
    assert parsed.seed == -7
    assert parsed.start_time == datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc)
    assert parsed.num_lamps == 3


def test_invalid_duration_interval_batch_size_and_lamp_count() -> None:
    assert "--duration-days" in _assert_parse_error([])
    for value in ("0", "-1", "nan", "inf", "not-a-number"):
        assert "positive" in _assert_parse_error(["--duration-days", value])

    for option in ("--interval-seconds", "--batch-size", "--num-lamps"):
        for value in ("0", "-1"):
            message = _assert_parse_error(
                ["--duration-days", "1", option, value]
            )
            assert "positive" in message

    assert "positive" in _assert_parse_error(
        ["--duration-days", "1", "--interval-seconds", "nan"]
    )
    assert "positive" in _assert_parse_error(
        ["--duration-days", "1", "--batch-size", "1.5"]
    )


def test_invalid_and_timezone_missing_start_times_are_rejected() -> None:
    for value in (
        "not-a-timestamp",
        "2026-11-10T02:00:00",
    ):
        error = _assert_parse_error(
            ["--duration-days", "1", "--start-time", value]
        )
        assert "timezone" in error or "ISO 8601" in error


def test_default_lamp_count_uses_existing_default_fleet() -> None:
    fleet = build_fleet(10, seed=70)

    assert fleet.get_device_ids() == [device_id for device_id, _ in FLEET_CONFIG]
    assert [lamp.seed for lamp in fleet.lamps.values()] == list(range(70, 80))


def test_custom_fleet_uses_ordered_locations_and_deterministic_seeds() -> None:
    first = build_fleet(6, seed=90)
    second = build_fleet(6, seed=90)
    locations = list(LocationType)

    assert first.get_device_ids() == [
        "custom-lamp-01",
        "custom-lamp-02",
        "custom-lamp-03",
        "custom-lamp-04",
        "custom-lamp-05",
        "custom-lamp-06",
    ]
    assert [lamp.seed for lamp in first.lamps.values()] == [90, 91, 92, 93, 94, 95]
    assert [lamp.location_type for lamp in first.lamps.values()] == [
        locations[index % len(locations)] for index in range(6)
    ]
    assert first.get_device_ids() == second.get_device_ids()
    assert [lamp.seed for lamp in first.lamps.values()] == [
        lamp.seed for lamp in second.lamps.values()
    ]


def test_cli_consumes_batches_and_reports_record_and_timestamp_counts() -> None:
    with TemporaryDirectory() as temp_dir:
        output = io.StringIO()
        dataset_path = Path(temp_dir) / "lighting.csv"
        with redirect_stdout(output):
            result = main(_small_cli_arguments(dataset_path))

        assert result == 0
        assert "records=4" in output.getvalue()
        assert "timestamps=2" in output.getvalue()
        assert "batches=2" in output.getvalue()
        assert "elapsed_seconds=" in output.getvalue()
        assert f"output={dataset_path}" in output.getvalue()
        assert f"metadata={metadata_path_for(dataset_path)}" in output.getvalue()


def test_progress_is_periodic_not_per_record() -> None:
    with TemporaryDirectory() as temp_dir:
        output = io.StringIO()
        arguments = [
            "--duration-days",
            "1",
            "--interval-seconds",
            "8640",
            "--batch-size",
            "1",
            "--num-lamps",
            "1",
            "--start-time",
            "2026-11-10T02:00:00Z",
            "--output",
            str(Path(temp_dir) / "progress.csv"),
        ]
        with patch.object(generate_dataset, "PROGRESS_EVERY_BATCHES", 2):
            with redirect_stdout(output):
                result = main(arguments)

        lines = output.getvalue().splitlines()
        progress_lines = [line for line in lines if line.startswith("Progress:")]
        assert result == 0
        assert len(progress_lines) == 5
        assert len(progress_lines) < 10
        assert "records=10" in lines[-1]


def test_start_time_defaults_to_one_current_utc_capture() -> None:
    now = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    with TemporaryDirectory() as temp_dir:
        output = io.StringIO()
        with patch("generate_dataset.datetime") as datetime_mock:
            datetime_mock.now.return_value = now
            with redirect_stdout(output):
                result = main(
                    [
                        "--duration-days",
                        "1",
                        "--interval-seconds",
                        "86400",
                        "--num-lamps",
                        "1",
                        "--output",
                        str(Path(temp_dir) / "now.csv"),
                    ]
                )

        assert result == 0
        datetime_mock.now.assert_called_once_with(timezone.utc)
        assert "records=1" in output.getvalue()


def test_generation_attempts_no_mqtt_or_database_connection() -> None:
    with TemporaryDirectory() as temp_dir:
        output = io.StringIO()
        with (
            patch.object(socket, "create_connection") as network_connection,
            patch.object(sqlite3, "connect") as database_connection,
            redirect_stdout(output),
        ):
            result = main(_small_cli_arguments(Path(temp_dir) / "isolated.csv"))

        assert result == 0
        network_connection.assert_not_called()
        database_connection.assert_not_called()
        assert "records=4" in output.getvalue()


def test_ctrl_c_reports_partial_progress_and_returns_interrupt_status() -> None:
    def interrupted_batches(*args, **kwargs):
        yield [
            {
                "sample_time_utc": "2026-11-10T02:00:00+00:00",
                "scenario_id": "default",
                "device": {
                    "device_id": "lamp-a",
                    "location_type": "residential",
                    "telemetry": {"device_id": "lamp-a", "faults": {"lamp": False}},
                    "ground_truth": {"true_motion": False},
                },
            }
        ]
        raise KeyboardInterrupt

    with TemporaryDirectory() as temp_dir:
        stdout = io.StringIO()
        stderr = io.StringIO()
        dataset_path = Path(temp_dir) / "interrupted.csv"
        with (
            patch.object(
                generate_dataset,
                "iter_dataset_batches",
                side_effect=interrupted_batches,
            ),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            result = main(_small_cli_arguments(dataset_path))

        assert result == 130
        assert "Interrupted:" in stderr.getvalue()
        assert "records=1" in stderr.getvalue()
        assert dataset_path.exists()
        assert not metadata_path_for(dataset_path).exists()


def test_cli_exports_csv_and_metadata_end_to_end() -> None:
    with TemporaryDirectory() as temp_dir:
        dataset_path = Path(temp_dir) / "nested" / "lighting.csv"
        output = io.StringIO()
        with redirect_stdout(output):
            result = main(_small_cli_arguments(dataset_path))

        with dataset_path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = reader.fieldnames
            records = list(reader)
        metadata_path = metadata_path_for(dataset_path)
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

        assert result == 0
        assert len(records) == 4
        assert columns is not None
        assert columns[:4] == [
            "sample_time_utc",
            "scenario_id",
            "device_id",
            "location_type",
        ]
        telemetry_columns = {
            column for column in columns if column.startswith("telemetry_")
        }
        ground_truth_columns = {
            column for column in columns if column.startswith("ground_truth_")
        }
        assert {"telemetry_motion", "telemetry_fault_lamp"} <= telemetry_columns
        assert "ground_truth_true_motion" in ground_truth_columns
        assert telemetry_columns.isdisjoint(ground_truth_columns)
        assert all(row["scenario_id"] == "default" for row in records)
        assert all(row["ground_truth_true_motion"] in {"True", "False"} for row in records)
        assert all(row["telemetry_motion"] in {"True", "False"} for row in records)
        assert metadata["dataset_format"] == "csv"
        assert metadata["schema_version"] == "1.0"
        assert metadata["simulation_start_utc"] == "2026-11-10T02:00:00+00:00"
        assert metadata["simulation_end_exclusive_utc"] == "2026-11-11T02:00:00+00:00"
        assert metadata["duration_seconds"] == 86400.0
        assert metadata["sampling_interval_seconds"] == 43200.0
        assert metadata["number_of_lamps"] == 2
        assert metadata["root_seed"] == 42
        assert metadata["scenario_id"] == "default"
        assert metadata["total_timestamps"] == 2
        assert metadata["total_records"] == 4
        assert metadata["batch_size"] == 3
        assert metadata["output_filename"] == "lighting.csv"
        assert (
            datetime.fromisoformat(metadata["generated_at_utc"]).utcoffset()
            == timedelta(0)
        )
        assert f"output={dataset_path}" in output.getvalue()


def test_cli_protects_existing_output_and_accepts_explicit_overwrite() -> None:
    with TemporaryDirectory() as temp_dir:
        dataset_path = Path(temp_dir) / "existing.csv"
        dataset_path.write_text("existing data\n", encoding="utf-8")
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            rejected = main(_small_cli_arguments(dataset_path))

        assert rejected == 1
        assert "overwrite" in stderr.getvalue()
        assert dataset_path.read_text(encoding="utf-8") == "existing data\n"

        output = io.StringIO()
        with redirect_stdout(output):
            accepted = main(_small_cli_arguments(dataset_path, "--overwrite"))
        assert accepted == 0
        assert "records=4" in output.getvalue()
        with dataset_path.open(encoding="utf-8", newline="") as stream:
            assert len(list(csv.DictReader(stream))) == 4
        assert metadata_path_for(dataset_path).is_file()
