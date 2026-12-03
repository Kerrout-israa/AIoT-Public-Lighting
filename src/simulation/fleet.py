
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from src.simulation.scenarios import ScenarioConfig, validate_utc_timestamp
from src.simulation.virtual_lamp import LocationType, SimulationSnapshot, VirtualLamp

# Ten virtual lamps, each representing a different street environment.
FLEET_CONFIG = [
    ("lamp-02", LocationType.RESIDENTIAL),
    ("lamp-03", LocationType.RESIDENTIAL),
    ("lamp-04", LocationType.COMMERCIAL),
    ("lamp-05", LocationType.COMMERCIAL),
    ("lamp-06", LocationType.UNIVERSITY),
    ("lamp-07", LocationType.UNIVERSITY),
    ("lamp-08", LocationType.MAIN_ROAD),
    ("lamp-09", LocationType.MAIN_ROAD),
    ("lamp-10", LocationType.RESIDENTIAL),
    ("lamp-11", LocationType.COMMERCIAL),
]


class FleetSimulator:
    """Manage independent virtual lamps in a reproducibly ordered fleet.

    Custom fleet entries may be ``(device_id, location_type)`` pairs or mappings
    with those keys and optional additional ``VirtualLamp`` constructor options.
    Unless a mapping supplies an explicit seed, each lamp receives ``seed + its
    index``; reordering a custom fleet therefore changes the default seed assigned
    to each device.
    """

    def __init__(
        self,
        seed: int = 2026,
        fleet_config: Sequence[
            tuple[str, LocationType | str] | Mapping[str, Any]
        ] | None = None,
        scenario: ScenarioConfig | None = None,
    ):
        if scenario is not None and not isinstance(scenario, ScenarioConfig):
            raise TypeError("scenario must be a ScenarioConfig or None")

        self.lamps: dict[str, VirtualLamp] = {}
        self.scenario = scenario
        self._next_fault_change = 0
        configs = FLEET_CONFIG if fleet_config is None else fleet_config

        for index, config in enumerate(configs):
            if isinstance(config, Mapping):
                if "device_id" not in config or "location_type" not in config:
                    raise ValueError(
                        "Each fleet mapping must include device_id and location_type"
                    )
                device_id = config["device_id"]
                location_type = config["location_type"]
                lamp_options = {
                    key: value
                    for key, value in config.items()
                    if key not in ("device_id", "location_type")
                }
            else:
                try:
                    device_id, location_type = config
                except (TypeError, ValueError):
                    raise ValueError(
                        "Fleet entries must be (device_id, location_type) pairs "
                        "or mappings"
                    ) from None
                lamp_options = {}

            if not isinstance(device_id, str) or not device_id.strip():
                raise ValueError("device_id must be a non-empty string")
            if device_id in self.lamps:
                raise ValueError(f"Duplicate device_id in fleet configuration: {device_id}")
            lamp_seed = lamp_options.pop("seed", seed + index)
            if lamp_seed is None:
                raise ValueError(
                    f"Per-device seed for {device_id!r} cannot be None; "
                    "use an integer to keep the fleet deterministic"
                )

            if scenario is not None:
                lamp_options.update(scenario.environment_overrides.get(device_id, {}))

            lamp = VirtualLamp(
                device_id=device_id,
                location_type=location_type,
                seed=lamp_seed,
                **lamp_options,
            )

            self.lamps[device_id] = lamp

        if scenario is not None:
            scenario_device_ids = set(scenario.environment_overrides)
            scenario_device_ids.update(
                change.device_id for change in scenario.scheduled_fault_changes
            )
            unknown_devices = scenario_device_ids - self.lamps.keys()
            if unknown_devices:
                raise ValueError(
                    f"Scenario references unknown device(s): {sorted(unknown_devices)}"
                )

    def generate_samples(
        self,
        timestamp: datetime,
    ) -> list[tuple[dict[str, Any], SimulationSnapshot]]:
        """Generate telemetry and ground truth for every lamp at one timestamp."""

        self._validate_timestamp_for_all_lamps(timestamp)
        self._apply_scheduled_fault_changes(timestamp)
        return [
            lamp.generate_sample(timestamp)
            for lamp in self.lamps.values()
        ]

    def _validate_timestamp_for_all_lamps(self, timestamp: datetime) -> None:
        if not isinstance(timestamp, datetime):
            raise TypeError("timestamp must be a datetime")

        # Mirror each lamp's timestamp guard without advancing earlier lamps first.
        for lamp in self.lamps.values():
            origin = lamp._origin if lamp._origin is not None else timestamp
            if timestamp < origin or (
                lamp._last_ts is not None and timestamp < lamp._last_ts
            ):
                raise ValueError(
                    "timestamps must be non-decreasing (and not before start_time)"
                )

    def _apply_scheduled_fault_changes(self, timestamp: datetime) -> None:
        if self.scenario is None:
            return

        validate_utc_timestamp(timestamp, "Sample timestamp")
        changes = self.scenario.scheduled_fault_changes
        while (
            self._next_fault_change < len(changes)
            and changes[self._next_fault_change].timestamp <= timestamp
        ):
            change = changes[self._next_fault_change]
            self.set_fault(change.device_id, change.fault_type, change.active)
            self._next_fault_change += 1

    def generate_telemetry(
        self,
        timestamp: datetime,
    ) -> list[dict[str, Any]]:
        """Generate one telemetry message from every lamp."""

        return [
            telemetry
            for telemetry, _ in self.generate_samples(timestamp)
        ]

    def set_fault(
        self,
        device_id: str,
        fault_name: str,
        enabled: bool = True,
    ) -> None:
        """Enable or disable a fault on a specific lamp."""

        if device_id not in self.lamps:
            raise ValueError(f"Unknown device: {device_id}")

        self.lamps[device_id].set_fault(fault_name, enabled)

    def clear_faults(self, device_id: str) -> None:
        """Clear all faults on a specific lamp."""

        if device_id not in self.lamps:
            raise ValueError(f"Unknown device: {device_id}")

        self.lamps[device_id].clear_faults()

    def get_device_ids(self) -> list[str]:
        return list(self.lamps.keys())
