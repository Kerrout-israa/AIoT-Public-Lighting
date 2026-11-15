
from datetime import datetime

from src.simulation.fleet import FleetSimulator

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
