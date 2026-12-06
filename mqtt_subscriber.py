
import json

import paho.mqtt.client as mqtt

from src import config
from src.mqtt_client import create_client

# MQTT configuration (values come from .env, see .env.example)
SETTINGS = config.mqtt_settings()
BROKER = SETTINGS.host
PORT = SETTINGS.port

TOPIC = f"{SETTINGS.base_topic}/lamp-01/telemetry"

# Must differ from the gateway's id: the broker disconnects clients that share an id.
CLIENT_ID = "python-debug-subscriber-a7f3"


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        print("Connected to MQTT broker!")

        client.subscribe(TOPIC, qos=0)
        print(f"Subscribed to: {TOPIC}")

    else:
        print(f"Connection failed: {reason_code}")


def on_message(client, userdata, message):
    try:
        payload = message.payload.decode("utf-8")
        data = json.loads(payload)

        print("\n--- New telemetry received ---")
        print(json.dumps(data, indent=4))

    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        print(f"Invalid message: {error}")


client = create_client("subscriber", CLIENT_ID)

client.on_connect = on_connect
client.on_message = on_message

print("Connecting to MQTT broker...")

client.connect(BROKER, PORT, keepalive=60)

client.loop_forever()
