
import json
import secrets
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from src import config
from src.mqtt_client import create_client
from src.security import configure_logging, derive_device_key, parse_master_key, sign_payload
from src.simulation.fleet import FleetSimulator

# MQTT configuration (values come from .env, see .env.example)
SETTINGS = config.mqtt_settings()
BROKER = SETTINGS.host
PORT = SETTINGS.port
CLIENT_ID = "python-fleet-publisher-a7f3"

BASE_TOPIC = SETTINGS.base_topic

# Publish interval for the entire fleet
PUBLISH_INTERVAL = 5


def create_live_fleet() -> FleetSimulator:
    """Create a fleet with fresh boot IDs for this publisher process."""
    return FleetSimulator(seed=secrets.randbits(128))


fleet = create_live_fleet()


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        print("Connected to MQTT broker!")
    else:
        print(f"MQTT connection failed: {reason_code}")


def main():
    configure_logging()
    master = parse_master_key(config.gateway_security().master_key_hex)

    client = create_client("publisher", CLIENT_ID)
    client.on_connect = on_connect

    print("Connecting to MQTT broker...")

    client.connect(BROKER, PORT, keepalive=60)
    client.loop_start()

    # Wait for the connection to be established.
    timeout = time.monotonic() + 15

    while not client.is_connected():
        if time.monotonic() > timeout:
            client.loop_stop()
            raise TimeoutError("Could not connect to MQTT broker.")

        time.sleep(0.1)

    print(f"Publishing telemetry from {len(fleet.lamps)} virtual lamps.")
    print(f"Publish interval: {PUBLISH_INTERVAL} seconds")
    print("Press CTRL+C to stop.\n")

    try:
        while True:
            timestamp = datetime.now(timezone.utc)

            messages = fleet.generate_telemetry(timestamp)

            for message in messages:
                device_id = message["device_id"]

                topic = f"{BASE_TOPIC}/{device_id}/telemetry"
                payload = sign_payload(
                    json.dumps(message, separators=(",", ":")),
                    derive_device_key(master, device_id),
                )

                result = client.publish(
                    topic,
                    payload,
                    qos=0,
                )

                if result.rc == mqtt.MQTT_ERR_SUCCESS:
                    print(
                        f"PUBLISHED | {device_id} | "
                        f"Sequence: {message['sequence']} | "
                        f"Environment: {message['environment']} | "
                        f"Brightness: {message['actual_brightness_pct']}%"
                    )
                else:
                    print(
                        f"FAILED | {device_id} | "
                        f"Error code: {result.rc}"
                    )

            print("-" * 65)
            time.sleep(PUBLISH_INTERVAL)

    except KeyboardInterrupt:
        print("\nStopping fleet publisher...")

    finally:
        client.loop_stop()
        client.disconnect()
        print("MQTT publisher disconnected.")


if __name__ == "__main__":
    main()
