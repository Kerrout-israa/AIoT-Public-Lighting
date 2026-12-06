
import math

from src.security import DEVICE_ID_RE

REQUIRED_FIELDS = {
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

REQUIRED_FAULTS = {
    "lamp",
    "abnormal_power",
    "ldr",
    "pir_stuck_high",
    "pir_stuck_low",
}


def is_number(value):
    """Accept finite integers or floats, but not booleans."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def validate_telemetry(data):
    """
    Validate an incoming ESP32 telemetry message.

    Returns:
        (True, None) if valid
        (False, error_message) if invalid
    """

    if not isinstance(data, dict):
        return False, "Message must be a JSON object"

    # Check required fields
    missing_fields = REQUIRED_FIELDS - data.keys()

    if missing_fields:
        return False, f"Missing fields: {sorted(missing_fields)}"

    # Device identification
    if not isinstance(data["device_id"], str) or not DEVICE_ID_RE.match(data["device_id"]):
        return False, "Invalid device_id"

    # Integer fields
    for field in ("boot_id", "sequence", "timestamp_ms", "light_adc"):
        value = data[field]

        if not isinstance(value, int) or isinstance(value, bool):
            return False, f"{field} must be an integer"

        if value < 0:
            return False, f"{field} cannot be negative"
    if data["boot_id"] > 4294967295:
        return False, "boot_id exceeds the uint32 range"
    # Sensor ADC range
    if not 0 <= data["light_adc"] <= 4095:
        return False, "light_adc must be between 0 and 4095"

    # Environment
    if data["environment"] not in ("DARK", "BRIGHT"):
        return False, "Invalid environment value"

    # Motion
    if not isinstance(data["motion"], bool):
        return False, "motion must be a boolean"

    # Numeric power and brightness fields
    numeric_fields = (
        "requested_brightness_pct",
        "actual_brightness_pct",
        "expected_power_w",
        "actual_power_w",
    )

    for field in numeric_fields:
        if not is_number(data[field]):
            return False, f"{field} must be a finite number"

    # Brightness range
    for field in ("requested_brightness_pct", "actual_brightness_pct"):
        if not 0 <= data[field] <= 100:
            return False, f"{field} must be between 0 and 100"

    # Power model limits (50 W rated lamp, 1.5x abnormal-power factor)
    if not 0 <= data["expected_power_w"] <= 50:
        return False, "expected_power_w must be between 0 and 50"

    if not 0 <= data["actual_power_w"] <= 75:
        return False, "actual_power_w must be between 0 and 75"

    # Fault information
    faults = data["faults"]

    if not isinstance(faults, dict):
        return False, "faults must be a JSON object"

    missing_faults = REQUIRED_FAULTS - faults.keys()

    if missing_faults:
        return False, f"Missing fault fields: {sorted(missing_faults)}"

    for fault, value in faults.items():
        if not isinstance(value, bool):
            return False, f"Fault '{fault}' must be a boolean"

    return True, None
