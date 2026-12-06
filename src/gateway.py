"""MQTT gateway: authenticate -> rate limit -> validate -> reliability tracking -> store."""
from __future__ import annotations

import json
import logging
import sys
import time

from src import config
from src.database import (
    ensure_security_schema,
    initialize_database,
    process_telemetry,
    record_security_event,
)
from src.mqtt_client import create_client
from src.security import (
    DEVICE_ID_RE,
    RateLimiter,
    configure_logging,
    parse_master_key,
    sanitize,
    verify_signed_payload,
)
from src.validator import validate_telemetry

log = logging.getLogger("gateway")

CLIENT_ID = "python-gateway-lamp-a7f3"
TOPIC = f"{config.mqtt_settings().base_topic}/+/telemetry"

ACCEPTED = {"NORMAL", "NEW_SESSION", "RESTART", "GAP"}


class Gateway:
    """Message handler, kept free of MQTT so that it can be tested directly."""

    def __init__(self, security: config.GatewaySecurity | None = None, base_topic: str | None = None):
        self.sec = security or config.gateway_security()
        self.base_topic = (base_topic or config.mqtt_settings().base_topic).strip("/")
        self.master = parse_master_key(self.sec.master_key_hex) if self.sec.require_signature else None
        self.limiter = RateLimiter(self.sec.rate_per_sec, self.sec.rate_burst)
        self._last_event: dict[tuple[str, str], float] = {}
        if not self.sec.require_signature:
            log.warning("REQUIRE_SIGNATURE=false: device authentication is DISABLED. Development only.")

    def topic_device(self, topic: str) -> str | None:
        prefix, suffix = self.base_topic + "/", "/telemetry"
        if not (topic.startswith(prefix) and topic.endswith(suffix)):
            return None
        device = topic[len(prefix):-len(suffix)]
        return device if DEVICE_ID_RE.match(device) else None

    def _reject(self, device: str | None, topic: str, reason: str) -> str:
        key = (sanitize(device or "-", 32), reason)
        now = time.monotonic()
        if now - self._last_event.get(key, 0.0) >= 5.0:  # throttle audit/log flooding
            if len(self._last_event) > 1000:
                self._last_event.clear()
            self._last_event[key] = now
            log.warning("REJECTED | device=%s | reason=%s", key[0], reason)
            try:
                record_security_event(key[0], sanitize(topic, 200), reason)
            except Exception:  # noqa: BLE001 - auditing must never crash ingestion
                log.error("Could not write security event")
        return f"REJECTED:{reason}"

    def handle(self, topic: str, payload: bytes) -> str:
        if len(payload) > self.sec.max_payload_bytes:
            return self._reject(None, topic, "payload_too_large")

        device = self.topic_device(topic)
        if device is None:
            return self._reject(None, topic, "unexpected_topic")

        if not self.limiter.allow(device):
            return self._reject(device, topic, "rate_limited")

        try:
            raw = payload.decode("utf-8")
        except UnicodeDecodeError:
            return self._reject(device, topic, "invalid_encoding")

        if self.sec.require_signature:
            result = verify_signed_payload(raw, self.master, self.sec.revoked_devices, expected_device=device)
            if not result.ok:
                return self._reject(device, topic, result.reason)
            data, body = result.data, result.body
        else:
            try:
                data, body = json.loads(raw), raw
            except json.JSONDecodeError:
                return self._reject(device, topic, "invalid_json")
            if not isinstance(data, dict) or data.get("device_id") != device:
                return self._reject(device, topic, "topic_device_mismatch")

        valid, error = validate_telemetry(data)
        if not valid:
            return self._reject(device, topic, f"validation_failed: {sanitize(error, 60)}")

        status, missing, record_id = process_telemetry(data, topic, body)
        log.info(
            "RELIABILITY | Device: %s | Boot ID: %s | Sequence: %s | Status: %s",
            data["device_id"], data["boot_id"], data["sequence"], status,
        )
        if status == "GAP":
            log.warning("%s message(s) missing from %s", missing, data["device_id"])
        if status in ("DUPLICATE", "OUT_OF_ORDER"):
            log.warning("REJECTED: %s message", status)
            return status
        log.info(
            "STORED | ID: %s | Device: %s | Sequence: %s | Brightness: %s%%",
            record_id, data["device_id"], data["sequence"], data["actual_brightness_pct"],
        )
        return status


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        log.info("Gateway connected to MQTT broker")
        client.subscribe(TOPIC, qos=0)
        log.info("Subscribed to: %s", TOPIC)
    else:
        log.error("MQTT connection failed: %s", reason_code)


def on_message(client, userdata, message):
    try:
        userdata.handle(message.topic, message.payload)
    except Exception as error:  # noqa: BLE001 - never log payloads or tracebacks with data
        log.error("Ingestion error: %s", type(error).__name__)


def main():
    configure_logging()
    initialize_database()
    ensure_security_schema()

    try:
        gateway = Gateway()
    except ValueError as error:
        log.error("Security configuration error: %s", error)
        sys.exit(1)

    settings = config.mqtt_settings()
    client = create_client("gateway", CLIENT_ID)
    client.user_data_set(gateway)
    client.on_connect = on_connect
    client.on_message = on_message

    log.info("Starting IoT Gateway (TLS=%s, signatures required=%s)", settings.tls, gateway.sec.require_signature)
    client.connect(settings.host, settings.port, keepalive=60)
    client.loop_forever()


if __name__ == "__main__":
    main()
