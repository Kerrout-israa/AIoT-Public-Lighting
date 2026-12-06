"""Environment-driven configuration. Secrets come from .env / the environment, never from code."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_BASE_TOPIC = "lighting/v1/constantine-lab-7f3a"


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None or raw.strip() == "" else raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    try:
        return int(raw) if raw and raw.strip() else default
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error


def _path(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    p = Path(raw.strip())
    return str(p if p.is_absolute() else PROJECT_ROOT / p)


@dataclass(frozen=True)
class MqttSettings:
    host: str
    port: int
    tls: bool
    ca_cert: str | None
    base_topic: str


def mqtt_settings() -> MqttSettings:
    tls = _bool("MQTT_TLS", True)
    return MqttSettings(
        host=os.getenv("MQTT_HOST", "broker.emqx.io").strip(),
        port=_int("MQTT_PORT", 8883 if tls else 1883),
        tls=tls,
        ca_cert=_path(os.getenv("MQTT_CA_CERT")),
        base_topic=os.getenv("MQTT_TOPIC", DEFAULT_BASE_TOPIC).strip().strip("/"),
    )


def mqtt_credentials(role: str) -> tuple[str | None, str | None]:
    """role: GATEWAY | PUBLISHER | SUBSCRIBER. Falls back to MQTT_USERNAME / MQTT_PASSWORD."""
    role = role.upper()
    user = os.getenv(f"MQTT_{role}_USERNAME") or os.getenv("MQTT_USERNAME") or None
    pwd = os.getenv(f"MQTT_{role}_PASSWORD") or os.getenv("MQTT_PASSWORD") or None
    return user, pwd


@dataclass(frozen=True)
class GatewaySecurity:
    require_signature: bool
    master_key_hex: str | None
    revoked_devices: frozenset[str]
    max_payload_bytes: int
    rate_per_sec: float
    rate_burst: int
    retention_days: int


def gateway_security() -> GatewaySecurity:
    revoked = {d.strip() for d in os.getenv("REVOKED_DEVICES", "").split(",") if d.strip()}
    return GatewaySecurity(
        require_signature=_bool("REQUIRE_SIGNATURE", True),
        master_key_hex=(os.getenv("DEVICE_MASTER_KEY") or "").strip() or None,
        revoked_devices=frozenset(revoked),
        max_payload_bytes=_int("MAX_PAYLOAD_BYTES", 2048),
        rate_per_sec=float(os.getenv("MAX_MSGS_PER_SEC", "10")),
        rate_burst=_int("MAX_MSG_BURST", 30),
        retention_days=_int("DATA_RETENTION_DAYS", 30),
    )
