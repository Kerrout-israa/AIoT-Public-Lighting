"""Demonstration / tests for src/simulation/virtual_lamp.py.

Run from the project root:  python test_virtual_lamp.py   (or: pytest test_virtual_lamp.py)
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.simulation.virtual_lamp import (
    ADC_MAX,
    FAULT_NAMES,
    FaultConflictError,
    LDR_NUM_SAMPLES,
    VirtualLamp,
    classify_environment,
    requested_brightness,
)

TUESDAY = datetime(2026, 11, 10)   # weekday
SATURDAY = datetime(2026, 11, 14)  # weekend (Fri/Sat by default)
NOON = TUESDAY.replace(hour=12)
NIGHT = TUESDAY.replace(hour=2)

TELEMETRY_KEYS = [
    "device_id", "boot_id", "sequence", "timestamp_ms", "light_adc", "environment",
    "motion", "requested_brightness_pct", "actual_brightness_pct",
    "expected_power_w", "actual_power_w", "faults",
]


def assert_valid_telemetry(msg: dict) -> None:
    """Check a message against the exact ESP32 telemetry contract."""
    assert list(msg) == TELEMETRY_KEYS, f"unexpected keys: {list(msg)}"
    assert isinstance(msg["device_id"], str) and msg["device_id"]
    assert type(msg["boot_id"]) is int and msg["boot_id"] > 0
    assert type(msg["sequence"]) is int and msg["sequence"] >= 1
    assert type(msg["timestamp_ms"]) is int and msg["timestamp_ms"] >= 0
    assert type(msg["light_adc"]) is int and 0 <= msg["light_adc"] <= ADC_MAX
    assert msg["environment"] in ("DARK", "BRIGHT")
    assert type(msg["motion"]) is bool
    for key in ("requested_brightness_pct", "actual_brightness_pct"):
        assert type(msg[key]) is int and 0 <= msg[key] <= 100
    for key in ("expected_power_w", "actual_power_w"):
        assert isinstance(msg[key], (int, float)) and not isinstance(msg[key], bool)
        assert msg[key] >= 0
    assert list(msg["faults"]) == list(FAULT_NAMES)
    assert all(type(v) is bool for v in msg["faults"].values())
    assert not (msg["faults"]["pir_stuck_high"] and msg["faults"]["pir_stuck_low"])


def run(lamp: VirtualLamp, start: datetime, steps: int, step: timedelta) -> list[dict]:
    out = []
    for i in range(steps):
        msg = lamp.generate_telemetry(start + i * step)
        assert_valid_telemetry(msg)
        out.append(msg)
    return out


def test_creation_and_first_message() -> None:
    lamp = VirtualLamp("lamp-02", "university", seed=1)
    msg = lamp.generate_telemetry(NOON)
    assert_valid_telemetry(msg)
    assert msg["device_id"] == "lamp-02" and msg["sequence"] == 1 and msg["timestamp_ms"] == 0
    msg2 = lamp.generate_telemetry(NOON + timedelta(milliseconds=500))
    assert msg2["sequence"] == 2 and msg2["timestamp_ms"] == 500
    for bad in (lambda: VirtualLamp("", "university"), lambda: VirtualLamp("x", "park"),
                lambda: VirtualLamp("x", cloud_cover=1.5), lambda: VirtualLamp("x", ldr_stuck_adc=5000)):
        try:
            bad()
        except ValueError:
            continue
        raise AssertionError("invalid input was accepted")


def test_generate_sample_averages_five_ldr_readings() -> None:
    lamp = VirtualLamp("lamp-02", seed=2)
    readings = [100, 201, 302, 403, 504]

    with patch(
        "src.simulation.virtual_lamp.lux_to_adc",
        side_effect=readings,
    ) as adc_conversion:
        telemetry, ground_truth = lamp.generate_sample(NOON)

    assert adc_conversion.call_count == LDR_NUM_SAMPLES
    assert telemetry["light_adc"] == sum(readings) // LDR_NUM_SAMPLES
    assert ground_truth.unfaulted_light_adc == sum(readings) // LDR_NUM_SAMPLES


def test_ldr_fault_is_applied_after_average_and_consumes_all_readings() -> None:
    lamp = VirtualLamp("lamp-02", seed=3, ldr_stuck_adc=2500)
    lamp.set_fault("ldr")
    readings = [100, 201, 302, 403, 504]
    original_gauss = lamp._env_rng.gauss

    with (
        patch(
            "src.simulation.virtual_lamp.lux_to_adc",
            side_effect=readings,
        ) as adc_conversion,
        patch.object(lamp._env_rng, "gauss", wraps=original_gauss) as noise,
    ):
        telemetry, ground_truth = lamp.generate_sample(NOON)

    average = sum(readings) // LDR_NUM_SAMPLES
    assert telemetry["light_adc"] == 2500
    assert ground_truth.unfaulted_light_adc == average
    assert adc_conversion.call_count == LDR_NUM_SAMPLES
    assert noise.call_count == LDR_NUM_SAMPLES


def test_generate_sample_returns_four_ground_truth_fields_for_that_sample() -> None:
    lamp = VirtualLamp("lamp-02", seed=4)
    telemetry, ground_truth = lamp.generate_sample(NOON)
    first_ground_truth = (
        ground_truth.ambient_lux,
        ground_truth.pedestrian_rate_per_min,
        ground_truth.true_motion,
        ground_truth.unfaulted_light_adc,
    )

    assert_valid_telemetry(telemetry)
    assert ground_truth == lamp.last_snapshot
    assert set(ground_truth.__dataclass_fields__) == {
        "ambient_lux",
        "pedestrian_rate_per_min",
        "true_motion",
        "unfaulted_light_adc",
    }

    lamp.generate_sample(NOON + timedelta(seconds=1))
    assert (
        ground_truth.ambient_lux,
        ground_truth.pedestrian_rate_per_min,
        ground_truth.true_motion,
        ground_truth.unfaulted_light_adc,
    ) == first_ground_truth
    assert ground_truth is not lamp.last_snapshot


def test_day_and_night() -> None:
    lamp = VirtualLamp("lamp-02", "main_road", seed=3)
    day = lamp.generate_telemetry(NOON)
    night = VirtualLamp("lamp-02", "main_road", seed=3).generate_telemetry(NIGHT)
    assert day["environment"] == "BRIGHT" and day["requested_brightness_pct"] == 0
    assert day["actual_power_w"] == 0.0 and day["light_adc"] < 500       # more light -> lower ADC
    assert night["environment"] == "DARK" and night["light_adc"] > 3500  # less light -> higher ADC
    assert night["requested_brightness_pct"] in (30, 100)


def test_smooth_twilight_and_clouds() -> None:
    for cloud in (0.0, 0.7):
        lamp = VirtualLamp("lamp-02", seed=5, cloud_cover=cloud)
        adc = [m["light_adc"] for m in run(lamp, TUESDAY.replace(hour=0), 24 * 60, timedelta(minutes=1))]
        # Twilight legitimately moves ~100-300 counts/min; a step change would be >1000.
        assert max(abs(a - b) for a, b in zip(adc, adc[1:])) < 600, "ADC jumps too abruptly"
        assert adc[12 * 60] < adc[5 * 60] - 1000   # noon much brighter than pre-dawn
    clear = VirtualLamp("a", seed=5, cloud_cover=0.0).generate_telemetry(NOON)["light_adc"]
    cloudy = VirtualLamp("a", seed=5, cloud_cover=0.9).generate_telemetry(NOON)["light_adc"]
    assert cloudy > clear, "clouds should darken (raise ADC)"


def test_control_rules_and_hysteresis() -> None:
    assert requested_brightness("BRIGHT", True) == 0 and requested_brightness("BRIGHT", False) == 0
    assert requested_brightness("DARK", False) == 30 and requested_brightness("DARK", True) == 100
    assert classify_environment(2000, "DARK") == "DARK"
    assert classify_environment(2000, "BRIGHT") == "BRIGHT"
    assert classify_environment(2200, "BRIGHT") == "DARK"
    assert classify_environment(1800, "DARK") == "BRIGHT"

    # Night, PIR forced either way -> deterministic 100 % / 30 %.
    lamp = VirtualLamp("lamp-02", seed=7)
    lamp.set_fault("pir_stuck_high")
    assert lamp.generate_telemetry(NIGHT)["requested_brightness_pct"] == 100
    lamp.set_fault("pir_stuck_high", False)
    lamp.set_fault("pir_stuck_low")
    msg = lamp.generate_telemetry(NIGHT + timedelta(seconds=1))
    assert msg["requested_brightness_pct"] == 30 and msg["motion"] is False

    # Stuck LDR inside the hysteresis band keeps the initial DARK state, even at noon.
    band = VirtualLamp("lamp-04", seed=7, ldr_stuck_adc=2000)
    band.set_fault("ldr")
    assert band.generate_telemetry(NOON)["environment"] == "DARK"


def test_each_fault() -> None:
    lamp = VirtualLamp("lamp-02", seed=9)
    t = NIGHT
    lamp.set_fault("pir_stuck_high")  # makes expected power a known 50 W at night
    base = lamp.generate_telemetry(t)
    assert base["expected_power_w"] == 50.0 and base["actual_power_w"] == 50.0

    lamp.set_fault("lamp")
    m = lamp.generate_telemetry(t + timedelta(seconds=1))
    assert m["faults"]["lamp"] and m["requested_brightness_pct"] == 100
    assert m["actual_brightness_pct"] == 0 and m["actual_power_w"] == 0.0 and m["expected_power_w"] == 50.0
    lamp.set_fault("lamp", False)

    lamp.set_fault("abnormal_power")
    m = lamp.generate_telemetry(t + timedelta(seconds=2))
    assert m["faults"]["abnormal_power"] and m["actual_power_w"] == 75.0 and m["expected_power_w"] == 50.0
    lamp.set_fault("abnormal_power", False)

    stuck = VirtualLamp("lamp-05", seed=9, ldr_stuck_adc=2500)
    stuck.set_fault("ldr")
    assert stuck.generate_telemetry(NOON)["light_adc"] == 2500
    stuck.set_fault("ldr", False)
    assert stuck.generate_telemetry(NOON + timedelta(seconds=1))["light_adc"] != 2500

    # PIR faults are mutually exclusive.
    try:
        lamp.set_fault("pir_stuck_low")
    except FaultConflictError:
        pass
    else:
        raise AssertionError("conflicting PIR faults were accepted")
    lamp.set_fault("pir_stuck_high", False)
    lamp.set_fault("pir_stuck_low")
    assert lamp.generate_telemetry(t + timedelta(seconds=3))["motion"] is False

    lamp.clear_faults()
    assert not any(lamp.generate_telemetry(t + timedelta(seconds=4))["faults"].values())
    try:
        lamp.set_fault("no_such_fault")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown fault accepted")


def test_multiple_independent_lamps() -> None:
    lamps = [VirtualLamp(f"lamp-0{i}", loc, seed=42)
             for i, loc in zip((2, 3, 4), ("residential", "university", "main_road"))]
    lamps[0].set_fault("lamp")
    logs = [run(l, TUESDAY.replace(hour=7, minute=30), 720, timedelta(seconds=5)) for l in lamps]
    assert len({l.boot_id for l in lamps}) == 3
    assert all(l.sequence == 720 for l in lamps)
    assert all(m["faults"]["lamp"] for m in logs[0])
    assert not any(m["faults"]["lamp"] for m in logs[1] + logs[2])
    motions = [tuple(m["motion"] for m in log) for log in logs]
    assert len(set(motions)) == 3, "lamps should not share one motion trace"


def test_reproducibility_and_restart() -> None:
    args = dict(location_type="commercial", seed=123)
    a = run(VirtualLamp("lamp-02", **args), NOON, 600, timedelta(seconds=10))
    b = run(VirtualLamp("lamp-02", **args), NOON, 600, timedelta(seconds=10))
    c = run(VirtualLamp("lamp-02", location_type="commercial", seed=124), NOON, 600, timedelta(seconds=10))
    assert a == b, "same seed must reproduce identical telemetry"
    assert a != c, "different seed should differ"

    sample_a = VirtualLamp("lamp-02", **args)
    sample_b = VirtualLamp("lamp-02", **args)
    telemetry_a, ground_truth_a = sample_a.generate_sample(NOON)
    telemetry_b, ground_truth_b = sample_b.generate_sample(NOON)
    assert telemetry_a == telemetry_b
    assert ground_truth_a == ground_truth_b
    assert ground_truth_a == sample_a.last_snapshot

    # Toggling a fault must not change the underlying world (RNG isolation).
    plain = VirtualLamp("lamp-02", **args)
    faulty = VirtualLamp("lamp-02", **args)
    faulty.set_fault("ldr")
    for i in range(200):
        t = NOON + timedelta(seconds=10 * i)
        plain_sample, plain_truth = plain.generate_sample(t)
        faulty_sample, faulty_truth = faulty.generate_sample(t)
        assert faulty_sample["light_adc"] == faulty.ldr_stuck_adc
        assert plain_truth == faulty_truth
        assert plain._env_rng.getstate() == faulty._env_rng.getstate()

    lamp = VirtualLamp("lamp-02", seed=5)
    run(lamp, NOON, 10, timedelta(seconds=1))
    old_boot = lamp.boot_id
    assert lamp.restart() != old_boot
    msg = lamp.generate_telemetry(NOON + timedelta(seconds=30))
    assert msg["sequence"] == 1 and msg["timestamp_ms"] == 0 and msg["boot_id"] != old_boot


def test_temporal_activity_patterns() -> None:
    def trace(loc: str, start: datetime, seed: int = 11) -> list[bool]:
        lamp = VirtualLamp("lamp-02", loc, seed=seed)
        lamp.set_fault("ldr")  # irrelevant to motion; keeps the lamp state simple
        return [m["motion"] for m in run(lamp, start, 720, timedelta(seconds=5))]  # 1 hour

    frac = lambda x: sum(x) / len(x)  # noqa: E731
    peak = trace("university", TUESDAY.replace(hour=7, minute=45))
    late = trace("university", TUESDAY.replace(hour=3))
    weekend = trace("university", SATURDAY.replace(hour=7, minute=45))
    assert frac(peak) > 0.10 and frac(late) < 0.05
    assert frac(peak) > 2 * frac(weekend), "weekday university peak should beat weekend"
    assert frac(trace("main_road", TUESDAY.replace(hour=3))) > frac(late), "roads stay busier at night"

    # Persistence: P(motion | previous motion) well above the base rate.
    pairs = list(zip(peak, peak[1:]))
    p_cond = sum(b for a, b in pairs if a) / max(1, sum(a for a, _ in pairs))
    assert p_cond > frac(peak) + 0.2, (p_cond, frac(peak))


def _demo() -> None:
    print("Sample telemetry (noon):", VirtualLamp("lamp-02", "university", seed=2026).generate_telemetry(NOON))
    print("Sample telemetry (night):", VirtualLamp("lamp-02", "university", seed=2026).generate_telemetry(NIGHT))
    print("\nUniversity motion fraction per hour, weekday, seed 2026 (synthetic assumption):")
    lamp = VirtualLamp("lamp-03", "university", seed=2026)
    for hour in range(0, 24, 2):
        log = run(lamp, TUESDAY.replace(hour=hour), 720, timedelta(seconds=5))
        print(f"  {hour:02d}:00  motion={sum(m['motion'] for m in log) / 720:5.1%}  "
              f"adc={log[0]['light_adc']:4d}  env={log[0]['environment']}")


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"PASS  {name}")
    print(f"\nAll {len(tests)} tests passed.\n")
    _demo()