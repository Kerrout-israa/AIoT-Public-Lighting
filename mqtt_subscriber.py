
import json

import paho.mqtt.client as mqtt

# MQTT configuration
BROKER = "broker.emqx.io"
PORT = 1883

TOPIC = "lighting/v1/constantine-lab-7f3a/lamp-01/telemetry"

CLIENT_ID = "python-gateway-lamp-a7f3"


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


client = mqtt.Client(
    mqtt.CallbackAPIVersion.VERSION2,
    client_id=CLIENT_ID
)

client.on_connect = on_connect
client.on_message = on_message

print("Connecting to MQTT broker...")

client.connect(BROKER, PORT, keepalive=60)

client.loop_forever()
