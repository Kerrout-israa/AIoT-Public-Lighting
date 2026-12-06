"""Builds MQTT clients with TLS (certificate verification ON) and credentials from the environment."""
from __future__ import annotations

import logging
import ssl

import paho.mqtt.client as mqtt

from src.config import mqtt_credentials, mqtt_settings
from src.security import register_secret

log = logging.getLogger("mqtt")


def create_client(role: str, client_id: str) -> mqtt.Client:
    settings = mqtt_settings()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)

    user, password = mqtt_credentials(role)
    if user:
        register_secret(password)
        client.username_pw_set(user, password)
    else:
        log.warning("No MQTT credentials configured for role %s (anonymous connection).", role.lower())

    if settings.tls:
        context = ssl.create_default_context(cafile=settings.ca_cert)  # verifies chain and hostname
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        client.tls_set_context(context)
    else:
        log.warning("MQTT TLS is DISABLED (MQTT_TLS=false): traffic is not encrypted. Development only.")

    client.reconnect_delay_set(min_delay=1, max_delay=30)
    return client
