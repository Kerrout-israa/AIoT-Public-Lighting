
from datetime import datetime, timedelta, timezone
from unittest.mock import call, patch

from src.simulation.fleet import FLEET_CONFIG, FleetSimulator
from src.simulation.scenarios import ScenarioConfig, ScheduledFaultChange
from src.simulation.virtual_lamp import LocationType

# Create the fleet
fleet = FleetSimulator(seed=2026)

print(f"Fleet size: {len(fleet.lamps)}")
print("Devices:", fleet.get_device_ids())


# Generate telemetry at the same simulated timestamp
timestamp = datetime(2026, 11, 10, 12, 0, 0)

messages = fleet.generate_telemetry(timestamp)

print("\n--- FLEET TELEMETRY ---")

for message in messages:
    print(
        f"{message['device_id']} | "
        f"Environment: {message['environment']} | "
        f"Motion: {message['motion']} | "
        f"Brightness: {message['actual_brightness_pct']}% | "
        f"Power: {message['actual_power_w']}W"
    )


# Test fault injection on one device
print("\n--- FAULT INJECTION TEST ---")

fleet.set_fault("lamp-04", "lamp", True)

next_timestamp = datetime(2026, 11, 10, 12, 0, 5)
messages = fleet.generate_telemetry(next_timestamp)

for message in messages:
    if message["device_id"] == "lamp-04":
        print("lamp-04 fault status:", message["faults"])
        print("Requested brightness:", message["requested_brightness_pct"])
        print("Actual brightness:", message["actual_brightness_pct"])



print("\n--- NIGHT-TIME FLEET TELEMETRY ---")

night_timestamp = datetime(2026, 11, 10, 22, 0, 0)
night_messages = fleet.generate_telemetry(night_timestamp)

for message in night_messages:
    print(
        f"{message['device_id']} | "
        f"Environment: {message['environment']} | "
        f"Motion: {message['motion']} | "
        f"Brightness: {message['actual_brightness_pct']}% | "
        f"Power: {message['actual_power_w']}W"
    )


def test_default_fleet_order_and_seed_assignment() -> None:
    default_fleet = FleetSimulator(seed=100)
    expected_ids = [
        "lamp-02", "lamp-03", "lamp-04", "lamp-05", "lamp-06",
        "lamp-07", "lamp-08", "lamp-09", "lamp-10", "lamp-11",
    ]

    assert [device_id for device_id, _ in FLEET_CONFIG] == expected_ids
    assert default_fleet.get_device_ids() == expected_ids
    assert [lamp.seed for lamp in default_fleet.lamps.values()] == list(
        range(100, 100 + len(expected_ids))
    )


def test_custom_fleets_and_per_device_options() -> None:
    config = [
        {
            "device_id": "custom-01",
            "location_type": "university",
            "cloud_cover": 0.6,
            "activity_scale": 0.0,
            "seed": 70,
        },
        ("custom-02", LocationType.MAIN_ROAD),
    ]
    custom_fleet = FleetSimulator(seed=42, fleet_config=config)

    assert custom_fleet.get_device_ids() == ["custom-01", "custom-02"]
    first, second = custom_fleet.lamps.values()
    assert first.location_type is LocationType.UNIVERSITY
    assert first.cloud_cover == 0.6 and first.activity_scale == 0.0
    assert first.seed == 70 and second.seed == 43
    assert second.location_type is LocationType.MAIN_ROAD


def test_duplicate_device_ids_are_rejected() -> None:
    try:
        FleetSimulator(
            fleet_config=[
                ("duplicate", "residential"),
                ("duplicate", "commercial"),
            ]
        )
    except ValueError as error:
        assert "duplicate" in str(error).lower()
    else:
        raise AssertionError("duplicate device IDs were accepted")


def test_generate_samples_returns_telemetry_and_ground_truth_in_order() -> None:
    sample_fleet = FleetSimulator(seed=2026, fleet_config=FLEET_CONFIG[:2])
    samples = sample_fleet.generate_samples(timestamp)

    assert len(samples) == 2
    assert [telemetry["device_id"] for telemetry, _ in samples] == [
        "lamp-02",
        "lamp-03",
    ]
    for telemetry, ground_truth in samples:
        assert telemetry["device_id"]
        assert set(ground_truth.__dataclass_fields__) == {
            "ambient_lux",
            "pedestrian_rate_per_min",
            "true_motion",
            "unfaulted_light_adc",
        }
        assert ground_truth == sample_fleet.lamps[telemetry["device_id"]].last_snapshot


def test_generate_telemetry_remains_compatible() -> None:
    telemetry_only = FleetSimulator(seed=2026, fleet_config=FLEET_CONFIG[:2])
    sample_fleet = FleetSimulator(seed=2026, fleet_config=FLEET_CONFIG[:2])

    messages = telemetry_only.generate_telemetry(timestamp)
    samples = sample_fleet.generate_samples(timestamp)

    assert messages == [sample for sample, _ in samples]
    assert all(
        set(message) == {
            "device_id",
            "boot_id",
            "sequence",
            "timestamp_ms",
            "light_adc",
            "environment",
            "motion",
            "requested_brightness_pct",
            "actual_brightness_pct",
            "expected_power_w",
            "actual_power_w",
            "faults",
        }
        for message in messages
    )


def test_custom_fleet_reproduces_with_same_seed_and_order() -> None:
    config = [
        {"device_id": "custom-01", "location_type": "commercial", "cloud_cover": 0.4},
        {"device_id": "custom-02", "location_type": "residential", "activity_scale": 0.5},
    ]
    first = FleetSimulator(seed=90, fleet_config=config)
    second = FleetSimulator(seed=90, fleet_config=config)

    assert first.generate_samples(timestamp) == second.generate_samples(timestamp)


def _assert_raises(exception_type, action, message_fragment: str | None = None) -> None:
    try:
        action()
    except exception_type as error:
        if message_fragment is not None:
            assert message_fragment in str(error)
    else:
        raise AssertionError(f"{exception_type.__name__} was not raised")


def test_scenario_construction_and_validation() -> None:
    first_time = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    second_time = datetime(2026, 11, 10, 2, 5, tzinfo=timezone.utc)
    scenario = ScenarioConfig(
        "night-faults",
        environment_overrides={"lamp-02": {"cloud_cover": 0.4}},
        scheduled_fault_changes=[
            ScheduledFaultChange("lamp-02", first_time, "lamp", True),
            ScheduledFaultChange("lamp-02", first_time, "lamp", False),
            ScheduledFaultChange("lamp-02", second_time, "ldr", True),
        ],
    )

    assert scenario.scenario_id == "night-faults"
    assert isinstance(scenario.scheduled_fault_changes, tuple)
    assert len(scenario.scheduled_fault_changes) == 3

    _assert_raises(ValueError, lambda: ScenarioConfig(""))
    _assert_raises(
        ValueError,
        lambda: ScenarioConfig("bad-overrides", environment_overrides=[]),
    )
    _assert_raises(
        ValueError,
        lambda: ScenarioConfig(
            "reserved-option",
            environment_overrides={"lamp-02": {"seed": None}},
        ),
        "reserved",
    )
    _assert_raises(
        ValueError,
        lambda: ScheduledFaultChange("lamp-02", "not-a-time", "lamp", True),
        "datetime",
    )
    _assert_raises(
        ValueError,
        lambda: ScheduledFaultChange("lamp-02", first_time, "unknown", True),
        "Unknown fault type",
    )
    _assert_raises(
        ValueError,
        lambda: ScheduledFaultChange("lamp-02", first_time, "lamp", 1),
        "boolean",
    )
    _assert_raises(
        ValueError,
        lambda: ScenarioConfig(
            "out-of-order",
            scheduled_fault_changes=[
                ScheduledFaultChange("lamp-02", second_time, "lamp", True),
                ScheduledFaultChange("lamp-02", first_time, "lamp", False),
            ],
        ),
        "chronological",
    )
    _assert_raises(
        ValueError,
        lambda: ScheduledFaultChange(
            "lamp-02",
            first_time.replace(tzinfo=None),
            "lamp",
            True,
        ),
        "timezone-aware UTC",
    )
    _assert_raises(
        ValueError,
        lambda: ScheduledFaultChange(
            "lamp-02",
            first_time.replace(tzinfo=timezone(timedelta(hours=1))),
            "lamp",
            True,
        ),
        "timezone-aware UTC",
    )


def test_scenario_environment_overrides_apply_to_lamps() -> None:
    scenario = ScenarioConfig(
        "cloudy",
        environment_overrides={
            "custom-01": {
                "cloud_cover": 0.8,
                "activity_scale": 0.25,
                "sunrise_hour": 7.0,
            }
        },
    )
    custom_fleet = FleetSimulator(
        seed=15,
        fleet_config=[{
            "device_id": "custom-01",
            "location_type": "residential",
            "cloud_cover": 0.1,
        }],
        scenario=scenario,
    )
    lamp = custom_fleet.lamps["custom-01"]

    assert lamp.cloud_cover == 0.8
    assert lamp.activity_scale == 0.25
    assert lamp.sunrise_hour == 7.0
    assert lamp.seed == 15


def test_scenario_rejects_non_environment_constructor_options() -> None:
    for option_name, value in (
        ("start_time", datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)),
        ("ldr_stuck_adc", 1234),
        ("weekend_days", (5, 6)),
    ):
        _assert_raises(
            ValueError,
            lambda: ScenarioConfig(
                "unsupported-option",
                environment_overrides={"lamp-02": {option_name: value}},
            ),
            "Unsupported environment override",
        )


def test_each_fault_type_can_be_activated_and_deactivated() -> None:
    start = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    stop = start + timedelta(minutes=5)

    for fault_type in ("lamp", "abnormal_power", "ldr", "pir_stuck_high", "pir_stuck_low"):
        changes = []
        if fault_type == "abnormal_power":
            changes.append(
                ScheduledFaultChange("custom-01", start, "pir_stuck_high", True)
            )
        changes.append(ScheduledFaultChange("custom-01", start, fault_type, True))
        changes.append(ScheduledFaultChange("custom-01", stop, fault_type, False))
        if fault_type == "abnormal_power":
            changes.append(
                ScheduledFaultChange("custom-01", stop, "pir_stuck_high", False)
            )

        scenario = ScenarioConfig(
            f"fault-{fault_type}",
            scheduled_fault_changes=changes,
        )
        custom_fleet = FleetSimulator(
            seed=27,
            fleet_config=[("custom-01", "residential")],
            scenario=scenario,
        )

        active_telemetry, _ = custom_fleet.generate_samples(start)[0]
        assert active_telemetry["faults"][fault_type]
        if fault_type == "lamp":
            assert active_telemetry["actual_brightness_pct"] == 0
        elif fault_type == "abnormal_power":
            assert active_telemetry["actual_power_w"] == 75.0
        elif fault_type == "ldr":
            assert active_telemetry["light_adc"] == custom_fleet.lamps[
                "custom-01"
            ].ldr_stuck_adc
        elif fault_type == "pir_stuck_high":
            assert active_telemetry["motion"] is True
        else:
            assert active_telemetry["motion"] is False

        inactive_telemetry, _ = custom_fleet.generate_samples(stop)[0]
        assert not inactive_telemetry["faults"][fault_type]


def test_fault_changes_apply_before_the_sample_at_their_timestamp() -> None:
    start = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    scheduled_time = start + timedelta(seconds=5)
    scenario = ScenarioConfig(
        "lamp-failure",
        scheduled_fault_changes=(
            ScheduledFaultChange("lamp-02", scheduled_time, "lamp", True),
        ),
    )
    custom_fleet = FleetSimulator(seed=30, fleet_config=FLEET_CONFIG[:1], scenario=scenario)

    before, _ = custom_fleet.generate_samples(start)[0]
    at_scheduled_time, _ = custom_fleet.generate_samples(scheduled_time)[0]

    assert before["faults"]["lamp"] is False
    assert at_scheduled_time["faults"]["lamp"] is True
    assert at_scheduled_time["actual_brightness_pct"] == 0


def test_rejected_timestamp_leaves_faults_cursor_and_all_lamps_unchanged() -> None:
    timestamp = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    later_start = timestamp + timedelta(minutes=5)
    scenario = ScenarioConfig(
        "invalid-fleet-timestamp",
        scheduled_fault_changes=(
            ScheduledFaultChange("first-lamp", timestamp, "lamp", True),
        ),
    )
    fleet_config = [
        ("first-lamp", "residential"),
        {
            "device_id": "later-start-lamp",
            "location_type": "commercial",
            "start_time": later_start,
        },
    ]
    fleet = FleetSimulator(seed=32, fleet_config=fleet_config, scenario=scenario)
    reference = FleetSimulator(seed=32, fleet_config=fleet_config, scenario=scenario)

    before = [
        (lamp.sequence, lamp.last_snapshot, lamp._last_ts)
        for lamp in fleet.lamps.values()
    ]
    _assert_raises(
        ValueError,
        lambda: fleet.generate_samples(timestamp),
        "non-decreasing",
    )

    assert fleet.lamps["first-lamp"].faults["lamp"] is False
    assert fleet._next_fault_change == 0
    assert [
        (lamp.sequence, lamp.last_snapshot, lamp._last_ts)
        for lamp in fleet.lamps.values()
    ] == before
    assert fleet.generate_samples(later_start) == reference.generate_samples(later_start)


def test_same_timestamp_changes_keep_order_and_are_applied_once() -> None:
    scheduled_time = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    scenario = ScenarioConfig(
        "same-time-changes",
        scheduled_fault_changes=(
            ScheduledFaultChange("lamp-02", scheduled_time, "lamp", True),
            ScheduledFaultChange("lamp-02", scheduled_time, "lamp", False),
        ),
    )
    custom_fleet = FleetSimulator(seed=31, fleet_config=FLEET_CONFIG[:1], scenario=scenario)

    with patch.object(custom_fleet, "set_fault", wraps=custom_fleet.set_fault) as set_fault:
        first, _ = custom_fleet.generate_samples(scheduled_time)[0]
        custom_fleet.generate_samples(scheduled_time)

    assert set_fault.call_args_list == [
        call("lamp-02", "lamp", True),
        call("lamp-02", "lamp", False),
    ]
    assert first["faults"]["lamp"] is False


def test_scenario_rejects_unknown_devices_and_timestamp_mismatch() -> None:
    start = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
    unknown_override = ScenarioConfig(
        "unknown-override",
        environment_overrides={"missing-lamp": {"cloud_cover": 0.5}},
    )
    _assert_raises(
        ValueError,
        lambda: FleetSimulator(seed=1, fleet_config=FLEET_CONFIG[:1], scenario=unknown_override),
        "unknown device",
    )

    unknown_fault = ScenarioConfig(
        "unknown-fault-device",
        scheduled_fault_changes=(
            ScheduledFaultChange("missing-lamp", start, "lamp", True),
        ),
    )
    _assert_raises(
        ValueError,
        lambda: FleetSimulator(seed=1, fleet_config=FLEET_CONFIG[:1], scenario=unknown_fault),
        "unknown device",
    )

    aware_scenario = ScenarioConfig(
        "aware-fault",
        scheduled_fault_changes=(
            ScheduledFaultChange("lamp-02", start.replace(tzinfo=timezone.utc), "lamp", True),
        ),
    )
    custom_fleet = FleetSimulator(
        seed=1,
        fleet_config=FLEET_CONFIG[:1],
        scenario=aware_scenario,
    )
    _assert_raises(
        ValueError,
        lambda: custom_fleet.generate_samples(start.replace(tzinfo=None)),
        "timezone-aware UTC",
    )


def test_no_scenario_preserves_existing_sample_and_telemetry_behavior() -> None:
    without_scenario = FleetSimulator(seed=2026, fleet_config=FLEET_CONFIG[:2])
    explicit_none = FleetSimulator(
        seed=2026,
        fleet_config=FLEET_CONFIG[:2],
        scenario=None,
    )

    assert without_scenario.generate_samples(timestamp) == explicit_none.generate_samples(
        timestamp
    )

    telemetry_only = FleetSimulator(seed=2026, fleet_config=FLEET_CONFIG[:2])
    sample_fleet = FleetSimulator(seed=2026, fleet_config=FLEET_CONFIG[:2])
    assert telemetry_only.generate_telemetry(timestamp) == [
        telemetry for telemetry, _ in sample_fleet.generate_samples(timestamp)
    ]


def test_same_seed_and_scenario_produce_identical_samples() -> None:
    start = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)

    def make_scenario() -> ScenarioConfig:
        return ScenarioConfig(
            "repeatable",
            environment_overrides={"custom-01": {"cloud_cover": 0.35}},
            scheduled_fault_changes=(
                ScheduledFaultChange("custom-01", start, "pir_stuck_high", True),
                ScheduledFaultChange(
                    "custom-01", start + timedelta(seconds=5), "pir_stuck_high", False
                ),
            ),
        )

    first = FleetSimulator(
        seed=84,
        fleet_config=[("custom-01", "commercial")],
        scenario=make_scenario(),
    )
    second = FleetSimulator(
        seed=84,
        fleet_config=[("custom-01", "commercial")],
        scenario=make_scenario(),
    )
    first_samples = [
        first.generate_samples(start),
        first.generate_samples(start + timedelta(seconds=5)),
    ]
    second_samples = [
        second.generate_samples(start),
        second.generate_samples(start + timedelta(seconds=5)),
    ]

    assert first_samples == second_samples


def test_per_device_seed_none_is_rejected() -> None:
    _assert_raises(
        ValueError,
        lambda: FleetSimulator(
            seed=84,
            fleet_config=[{
                "device_id": "custom-01",
                "location_type": "residential",
                "seed": None,
            }],
        ),
        "cannot be None",
    )
