"""Configuration for reproducible lamp simulation scenarios."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any

from src.simulation.virtual_lamp import FAULT_NAMES

_ENVIRONMENT_OVERRIDE_OPTIONS = frozenset(
    {"cloud_cover", "sunrise_hour", "sunset_hour", "activity_scale"}
)


def validate_utc_timestamp(timestamp: datetime, field_name: str) -> None:
    if not isinstance(timestamp, datetime):
        raise ValueError(f"{field_name} must be a datetime")
    try:
        offset = timestamp.utcoffset()
    except (OverflowError, TypeError, ValueError) as error:
        raise ValueError(f"{field_name} has an invalid timezone") from error
    if offset != timedelta(0):
        raise ValueError(f"{field_name} must be timezone-aware UTC")


@dataclass(frozen=True)
class ScheduledFaultChange:
    """Activate or deactivate one supported fault before a scheduled sample."""

    device_id: str
    timestamp: datetime
    fault_type: str
    active: bool

    def __post_init__(self) -> None:
        if not isinstance(self.device_id, str) or not self.device_id.strip():
            raise ValueError("Fault-change device_id must be a non-empty string")
        validate_utc_timestamp(self.timestamp, "Fault-change timestamp")
        if not isinstance(self.fault_type, str) or self.fault_type not in FAULT_NAMES:
            raise ValueError(
                f"Unknown fault type {self.fault_type!r}; valid types: {list(FAULT_NAMES)}"
            )
        if not isinstance(self.active, bool):
            raise ValueError("Fault-change active must be a boolean")


@dataclass(frozen=True)
class ScenarioConfig:
    """Environment overrides and ordered fault changes for one fleet run.

    Environment overrides may set only cloud_cover, sunrise_hour, sunset_hour,
    and activity_scale.
    Fault changes must be in chronological order. Changes sharing a timestamp
    retain their configured order and are applied before that timestamp's sample.
    """

    scenario_id: str
    environment_overrides: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    scheduled_fault_changes: Sequence[ScheduledFaultChange] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.scenario_id, str) or not self.scenario_id.strip():
            raise ValueError("scenario_id must be a non-empty string")
        if not isinstance(self.environment_overrides, Mapping):
            raise ValueError("environment_overrides must be a mapping by device_id")

        normalized_overrides: dict[str, Mapping[str, Any]] = {}
        for device_id, options in self.environment_overrides.items():
            if not isinstance(device_id, str) or not device_id.strip():
                raise ValueError("Environment override device_id must be a non-empty string")
            if not isinstance(options, Mapping):
                raise ValueError(
                    f"Environment overrides for {device_id!r} must be a mapping"
                )
            if any(not isinstance(key, str) for key in options):
                raise ValueError(
                    f"Environment override option names for {device_id!r} must be strings"
                )
            reserved = {"device_id", "location_type", "seed"} & options.keys()
            if reserved:
                raise ValueError(
                    f"Environment overrides cannot set reserved options: {sorted(reserved)}"
                )
            unsupported = set(options) - _ENVIRONMENT_OVERRIDE_OPTIONS
            if unsupported:
                raise ValueError(
                    f"Unsupported environment override option(s) for {device_id!r}: "
                    f"{sorted(unsupported)}"
                )
            normalized_overrides[device_id] = MappingProxyType(dict(options))

        try:
            changes = tuple(self.scheduled_fault_changes)
        except TypeError as error:
            raise ValueError("scheduled_fault_changes must be an ordered sequence") from error

        if any(not isinstance(change, ScheduledFaultChange) for change in changes):
            raise ValueError(
                "scheduled_fault_changes entries must be ScheduledFaultChange instances"
            )

        previous_timestamp: datetime | None = None
        for change in changes:
            if previous_timestamp is not None and change.timestamp < previous_timestamp:
                raise ValueError("scheduled_fault_changes must be in chronological order")
            previous_timestamp = change.timestamp

        object.__setattr__(
            self,
            "environment_overrides",
            MappingProxyType(normalized_overrides),
        )
        object.__setattr__(self, "scheduled_fault_changes", changes)
