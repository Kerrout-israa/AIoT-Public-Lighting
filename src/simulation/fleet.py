
from datetime import datetime
from typing import Any

from src.simulation.virtual_lamp import LocationType, VirtualLamp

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
    """Manage a fleet of independent virtual streetlights."""

    def __init__(self, seed: int = 2026):
        self.lamps = {}

        for index, (device_id, location_type) in enumerate(FLEET_CONFIG):
            lamp = VirtualLamp(
                device_id=device_id,
                location_type=location_type,
                seed=seed + index,
            )

            self.lamps[device_id] = lamp

    def generate_telemetry(
        self,
        timestamp: datetime,
    ) -> list[dict[str, Any]]:
        """Generate one telemetry message from every lamp."""

        messages = []

        for lamp in self.lamps.values():
            message = lamp.generate_telemetry(timestamp)
            messages.append(message)

        return messages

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
