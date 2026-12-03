from datetime import datetime, timedelta, timezone

from src.simulation.fleet import FleetSimulator
from src.simulation.offline_generator import iter_dataset_batches
from src.simulation.scenarios import ScenarioConfig, ScheduledFaultChange


START = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
GROUND_TRUTH_FIELDS = {
    "ambient_lux",
    "pedestrian_rate_per_min",
    "true_motion",
    "unfaulted_light_adc",
}


def _records(
    fleet: FleetSimulator,
    *,
    start_time: datetime = START,
    duration: timedelta = timedelta(seconds=10),
    interval: timedelta = timedelta(seconds=5),
    batch_size: int = 100,
) -> list[dict]:
    return [
        record
        for batch in iter_dataset_batches(
            fleet,
            start_time=start_time,
            duration=duration,
            interval=interval,
            batch_size=batch_size,
        )
        for record in batch
    ]


def _assert_raises(exception_type, action, message_fragment: str | None = None) -> None:
    try:
        action()
    except exception_type as error:
        if message_fragment is not None:
            assert message_fragment in str(error)
    else:
        raise AssertionError(f"{exception_type.__name__} was not raised")


def test_record_structure_and_ground_truth_match_each_sample() -> None:
    fleet_config = [
        ("lamp-a", "residential"),
        ("lamp-b", "commercial"),
    ]
    fleet = FleetSimulator(
        seed=10,
        fleet_config=fleet_config,
    )
    reference = FleetSimulator(seed=10, fleet_config=fleet_config)
    records = _records(fleet, duration=timedelta(seconds=5), interval=timedelta(seconds=5))
    expected_samples = reference.generate_samples(START)

    assert len(records) == 2
    for record, (expected_telemetry, expected_truth) in zip(records, expected_samples):
        assert set(record) == {"sample_time_utc", "scenario_id", "device"}
        device = record["device"]
        assert set(device) == {"device_id", "location_type", "telemetry", "ground_truth"}
        assert device["telemetry"]["device_id"] == device["device_id"]
        assert set(device["ground_truth"]) == GROUND_TRUTH_FIELDS
        assert device["location_type"] in {"residential", "commercial"}
        assert device["telemetry"] == expected_telemetry
        assert device["ground_truth"] == {
            "ambient_lux": expected_truth.ambient_lux,
            "pedestrian_rate_per_min": expected_truth.pedestrian_rate_per_min,
            "true_motion": expected_truth.true_motion,
            "unfaulted_light_adc": expected_truth.unfaulted_light_adc,
        }


def test_timestamps_are_iso8601_utc() -> None:
    records = _records(
        FleetSimulator(seed=11, fleet_config=[("lamp-a", "residential")]),
        start_time=datetime(2026, 11, 10, 2, 0, tzinfo=timezone(timedelta(0))),
        duration=timedelta(seconds=1),
        interval=timedelta(seconds=1),
    )

    assert records[0]["sample_time_utc"] == "2026-11-10T02:00:00+00:00"
    parsed = datetime.fromisoformat(records[0]["sample_time_utc"])
    assert parsed.utcoffset() == timedelta(0)


def test_half_open_interval_excludes_end_timestamp() -> None:
    records = _records(
        FleetSimulator(seed=12, fleet_config=[("lamp-a", "residential")]),
        duration=timedelta(seconds=10),
        interval=timedelta(seconds=5),
    )

    assert [record["sample_time_utc"] for record in records] == [
        "2026-11-10T02:00:00+00:00",
        "2026-11-10T02:00:05+00:00",
    ]
    assert all(record["sample_time_utc"] != "2026-11-10T02:00:10+00:00" for record in records)


def test_record_counts_for_divisible_and_non_divisible_durations() -> None:
    fleet_config = [("lamp-a", "residential"), ("lamp-b", "commercial")]
    divisible = _records(
        FleetSimulator(seed=13, fleet_config=fleet_config),
        duration=timedelta(seconds=10),
        interval=timedelta(seconds=5),
    )
    non_divisible = _records(
        FleetSimulator(seed=13, fleet_config=fleet_config),
        duration=timedelta(seconds=11),
        interval=timedelta(seconds=5),
    )

    assert len(divisible) == 2 * 2
    assert len(non_divisible) == 3 * 2


def test_batches_obey_multiple_sizes_and_never_yield_empty_batches() -> None:
    fleet_config = [("lamp-a", "residential"), ("lamp-b", "commercial")]
    for batch_size in (1, 2, 4, 5, 20):
        fleet = FleetSimulator(seed=14, fleet_config=fleet_config)
        batches = list(
            iter_dataset_batches(
                fleet,
                start_time=START,
                duration=timedelta(seconds=15),
                interval=timedelta(seconds=5),
                batch_size=batch_size,
            )
        )
        assert batches
        assert all(0 < len(batch) <= batch_size for batch in batches)
        assert sum(map(len, batches)) == 6
        assert all(len(batch) == batch_size for batch in batches[:-1])
        assert len(batches[-1]) <= batch_size
        assert fleet.lamps["lamp-a"].sequence == 3
        assert fleet.lamps["lamp-b"].sequence == 3


def test_timestamp_and_device_order_are_preserved() -> None:
    fleet = FleetSimulator(
        seed=15,
        fleet_config=[
            ("lamp-z", "main_road"),
            ("lamp-a", "university"),
            ("lamp-m", "residential"),
        ],
    )
    records = _records(
        fleet,
        duration=timedelta(seconds=10),
        interval=timedelta(seconds=5),
        batch_size=2,
    )

    assert [
        record["device"]["device_id"]
        for record in records
        if record["sample_time_utc"] == START.isoformat()
    ] == ["lamp-z", "lamp-a", "lamp-m"]
    assert [
        record["device"]["device_id"]
        for record in records
        if record["sample_time_utc"] == (START + timedelta(seconds=5)).isoformat()
    ] == ["lamp-z", "lamp-a", "lamp-m"]


def test_scenario_id_and_default_scenario_id() -> None:
    scheduled = ScenarioConfig(
        "night-faults",
        scheduled_fault_changes=(
            ScheduledFaultChange("lamp-a", START, "lamp", True),
        ),
    )
    scenario_records = _records(
        FleetSimulator(
            seed=16,
            fleet_config=[("lamp-a", "residential")],
            scenario=scheduled,
        ),
        duration=timedelta(seconds=1),
        interval=timedelta(seconds=1),
    )
    default_records = _records(
        FleetSimulator(seed=16, fleet_config=[("lamp-a", "residential")]),
        duration=timedelta(seconds=1),
        interval=timedelta(seconds=1),
    )

    assert scenario_records[0]["scenario_id"] == "night-faults"
    assert default_records[0]["scenario_id"] == "default"


def test_identical_seed_fleet_and_scenario_produce_identical_records() -> None:
    def make_fleet() -> FleetSimulator:
        scenario = ScenarioConfig(
            "repeatable",
            scheduled_fault_changes=(
                ScheduledFaultChange("lamp-a", START, "pir_stuck_high", True),
                ScheduledFaultChange(
                    "lamp-a", START + timedelta(seconds=5), "pir_stuck_high", False
                ),
            ),
        )
        return FleetSimulator(
            seed=17,
            fleet_config=[("lamp-a", "commercial"), ("lamp-b", "residential")],
            scenario=scenario,
        )

    options = {
        "start_time": START,
        "duration": timedelta(seconds=10),
        "interval": timedelta(seconds=5),
        "batch_size": 3,
    }
    assert _records(make_fleet(), **options) == _records(make_fleet(), **options)


def test_generator_runs_with_a_fleet_without_mqtt_or_database_setup() -> None:
    fleet = FleetSimulator(seed=18, fleet_config=[("lamp-a", "residential")])
    batches = list(
        iter_dataset_batches(
            fleet,
            start_time=START,
            duration=timedelta(seconds=1),
            interval=timedelta(seconds=1),
            batch_size=1,
        )
    )

    assert len(batches) == 1
    assert len(batches[0]) == 1


def test_invalid_start_time_is_rejected() -> None:
    fleet = FleetSimulator(seed=19, fleet_config=[("lamp-a", "residential")])
    base = {
        "duration": timedelta(seconds=1),
        "interval": timedelta(seconds=1),
        "batch_size": 1,
    }
    for start_time in (
        datetime(2026, 11, 10, 2, 0),
        datetime(2026, 11, 10, 2, 0, tzinfo=timezone(timedelta(hours=2))),
        "2026-11-10T02:00:00Z",
    ):
        _assert_raises(
            ValueError,
            lambda: list(
                iter_dataset_batches(
                    fleet,
                    start_time=start_time,
                    **base,
                )
            ),
            "start_time",
        )


def test_invalid_duration_interval_and_batch_size_are_rejected() -> None:
    fleet = FleetSimulator(seed=20, fleet_config=[("lamp-a", "residential")])
    valid = {
        "start_time": START,
        "duration": timedelta(seconds=1),
        "interval": timedelta(seconds=1),
        "batch_size": 1,
    }
    for field, values in (
        ("duration", (timedelta(0), timedelta(seconds=-1), 1)),
        ("interval", (timedelta(0), timedelta(seconds=-1), 1)),
        ("batch_size", (0, -1, True, 1.5)),
    ):
        for value in values:
            options = dict(valid)
            options[field] = value
            _assert_raises(
                ValueError,
                lambda: list(iter_dataset_batches(fleet, **options)),
                field,
            )


def test_sub_microsecond_interval_is_rejected_when_rounded_to_zero() -> None:
    fleet = FleetSimulator(seed=21, fleet_config=[("lamp-a", "residential")])
    _assert_raises(
        ValueError,
        lambda: list(
            iter_dataset_batches(
                fleet,
                start_time=START,
                duration=timedelta(seconds=1),
                interval=timedelta(microseconds=0.4),
                batch_size=1,
            )
        ),
        "interval",
    )
