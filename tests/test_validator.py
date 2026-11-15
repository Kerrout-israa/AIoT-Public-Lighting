
from src.validator import validate_telemetry

sample = {
    "device_id": "lamp-01",
    "boot_id": 284736192,
    "sequence": 1,
    "timestamp_ms": 5666,
    "light_adc": 2500,
    "environment": "DARK",
    "motion": True,
    "requested_brightness_pct": 100,
    "actual_brightness_pct": 100,
    "expected_power_w": 50,
    "actual_power_w": 50,
    "faults": {
        "lamp": False,
        "abnormal_power": False,
        "ldr": False,
        "pir_stuck_high": False,
        "pir_stuck_low": False
    }
}

# Test 1: Valid message
valid, error = validate_telemetry(sample)
print("Test 1:", "PASSED" if valid else error)

# Test 2: Impossible ADC reading
invalid_sample = sample.copy()
invalid_sample["light_adc"] = 9000

valid, error = validate_telemetry(invalid_sample)
print("Test 2:", "PASSED" if not valid else "Unexpectedly accepted")

# Test 3: Invalid brightness
invalid_sample = sample.copy()
invalid_sample["actual_brightness_pct"] = 150

valid, error = validate_telemetry(invalid_sample)
print("Test 3:", "PASSED" if not valid else "Unexpectedly accepted")

# Test 4: Missing device ID
invalid_sample = sample.copy()
del invalid_sample["device_id"]

valid, error = validate_telemetry(invalid_sample)
print("Test 4:", "PASSED" if not valid else "Unexpectedly accepted")
