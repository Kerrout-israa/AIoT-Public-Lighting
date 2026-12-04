from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import generate_final_dataset
from generate_final_dataset import load_scenario


ROOT = Path(__file__).resolve().parents[1]


def test_final_dataset_scenario_matches_documented_metadata() -> None:
    metadata_path = ROOT / "datasets" / "lighting_final_dataset_metadata.json"

    metadata, scenario = load_scenario(metadata_path)

    assert metadata["scenario_id"] == "final-combined-scenario-2026-11-10-18d"
    assert metadata["simulation_start_utc"] == "2026-11-10T00:00:00+00:00"
    assert metadata["duration_seconds"] == 18 * 24 * 60 * 60
    assert metadata["sampling_interval_seconds"] == 30
    assert metadata["number_of_lamps"] == 10
    assert metadata["root_seed"] == 42
    assert metadata["batch_size"] == 5000
    expected_changes = [
        (
            change["device_id"],
            change["timestamp_utc"],
            change["fault_type"],
            change["active"],
        )
        for change in metadata["scheduled_fault_changes"]
    ]
    actual_changes = [
        (
            change.device_id,
            change.timestamp.isoformat(),
            change.fault_type,
            change.active,
        )
        for change in scenario.scheduled_fault_changes
    ]
    assert actual_changes == expected_changes


def test_reproduction_reuses_metadata_configuration_without_generating_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, object] = {}

    def fake_iter(fleet, *, start_time, duration, interval, batch_size):
        captured["fleet"] = fleet
        captured["start_time"] = start_time
        captured["duration"] = duration
        captured["interval"] = interval
        captured["batch_size"] = batch_size
        return iter(())

    def fake_export(batches, *, output_path, metadata, overwrite):
        captured["batches"] = list(batches)
        captured["output_path"] = output_path
        captured["metadata"] = metadata
        captured["overwrite"] = overwrite
        return SimpleNamespace(
            total_records=0,
            total_timestamps=0,
            batch_count=0,
            output_path=output_path,
            metadata_path=tmp_path / "out.json",
        )

    def fake_fleet(*, seed, scenario):
        captured["root_seed"] = seed
        captured["scenario"] = scenario
        return SimpleNamespace(scenario=scenario)

    monkeypatch.setattr(generate_final_dataset, "iter_dataset_batches", fake_iter)
    monkeypatch.setattr(generate_final_dataset, "export_csv_batches", fake_export)
    monkeypatch.setattr(generate_final_dataset, "FleetSimulator", fake_fleet)
    output = tmp_path / "reproduced.csv"

    generate_final_dataset.reproduce_dataset(
        metadata_path=ROOT / "datasets" / "lighting_final_dataset_metadata.json",
        output_path=output,
    )

    assert captured["root_seed"] == 42
    assert len(captured["scenario"].scheduled_fault_changes) == 20
    assert captured["duration"].total_seconds() == 18 * 24 * 60 * 60
    assert captured["interval"].total_seconds() == 30
    assert captured["batch_size"] == 5000
    assert captured["overwrite"] is False
    assert captured["output_path"] == output
    assert captured["batches"] == []


def test_scenario_loader_rejects_incomplete_metadata(tmp_path: Path) -> None:
    metadata_path = tmp_path / "bad.json"
    metadata_path.write_text(json.dumps({"scenario_id": "missing-fields"}))

    with pytest.raises(ValueError, match="missing fields"):
        load_scenario(metadata_path)
