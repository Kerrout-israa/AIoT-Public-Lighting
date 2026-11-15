
import json  # noqa: I001

import paho.mqtt.client as mqtt

from src.database import initialize_database, insert_telemetry, track_device_session, record_ingestion_event  ,process_telemetry  # noqa: F401
from src.validator import validate_telemetry

# MQTT configuration
BROKER = "broker.emqx.io"
PORT = 1883

# TOPIC = "lighting/v1/constantine-lab-7f3a/lamp-01/telemetry"

TOPIC = "lighting/v1/constantine-lab-7f3a/+/telemetry"

CLIENT_ID = "python-gateway-lamp-a7f3"


def on_connect(client, userdata, flags, reason_code, properties):

    if reason_code == 0:
        print("Gateway connected to MQTT broker!")

        client.subscribe(TOPIC, qos=0)

        print(f"Subscribed to: {TOPIC}")

    else:
        print(f"MQTT connection failed: {reason_code}")


def on_message(client, userdata, message):
    try:
        raw_payload = message.payload.decode("utf-8")
        data = json.loads(raw_payload)

        # Validate incoming telemetry.
        valid, error = validate_telemetry(data)

        if not valid:
            print(f"REJECTED: {error}")
            return

        # Process everything in one database transaction.
        status, missing, record_id = process_telemetry(
            data,
            message.topic,
            raw_payload
        )

        print(
            f"RELIABILITY | Device: {data['device_id']} | "
            f"Boot ID: {data['boot_id']} | "
            f"Sequence: {data['sequence']} | "
            f"Status: {status}"
        )

        if status == "GAP":
            print(f"WARNING: {missing} message(s) missing!")

        if status in ("DUPLICATE", "OUT_OF_ORDER"):
            print(f"REJECTED: {status} message")
            return

        print(
            f"STORED | ID: {record_id} | "
            f"Device: {data['device_id']} | "
            f"Sequence: {data['sequence']} | "
            f"Brightness: {data['actual_brightness_pct']}%"
        )

    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        print(f"Invalid message format: {error}")

    except Exception as error:  # noqa: BLE001
        print(f"Ingestion error: {error}")

def main():

    # Initialize SQLite database
    initialize_database()

    # Create MQTT client
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=CLIENT_ID
    )

    client.on_connect = on_connect
    client.on_message = on_message

    print("Starting IoT Gateway...")

    client.connect(BROKER, PORT, keepalive=60)

    # Keep listening for incoming messages
    client.loop_forever()


if __name__ == "__main__":
    main()
