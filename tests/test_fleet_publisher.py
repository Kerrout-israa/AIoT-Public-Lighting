from datetime import datetime, timezone
from unittest.mock import patch

from fleet_publisher import create_live_fleet
from src.simulation.fleet import FleetSimulator


def test_live_fleet_initializations_use_fresh_boot_ids_and_reset_sequences() -> None:
    timestamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
    with patch("fleet_publisher.secrets.randbits", side_effect=[1001, 1002]):
        first = create_live_fleet()
        second = create_live_fleet()

    first_messages = first.generate_telemetry(timestamp)
    second_messages = second.generate_telemetry(timestamp)
    first_boot_ids = {message["device_id"]: message["boot_id"] for message in first_messages}
    second_boot_ids = {message["device_id"]: message["boot_id"] for message in second_messages}

    assert first_boot_ids.keys() == second_boot_ids.keys()
    assert all(first_boot_ids[device] != second_boot_ids[device] for device in first_boot_ids)
    assert len(set(first_boot_ids.values())) == len(first_boot_ids)
    assert len(set(second_boot_ids.values())) == len(second_boot_ids)
    assert all(message["sequence"] == 1 for message in first_messages + second_messages)


def test_offline_fleet_remains_deterministic_with_same_seed() -> None:
    timestamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
    first = FleetSimulator(seed=2026)
    second = FleetSimulator(seed=2026)

    assert first.generate_telemetry(timestamp) == second.generate_telemetry(timestamp)
