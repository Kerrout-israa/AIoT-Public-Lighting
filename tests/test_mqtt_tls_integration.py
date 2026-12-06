"""End-to-end test against a real Mosquitto broker: TLS, authentication and topic ACLs.

Skipped automatically when the `mosquitto` and `mosquitto_passwd` executables are not installed.
"""
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src import database
from src.gateway import Gateway
from src.mqtt_client import create_client
from src.security import derive_device_key, parse_master_key, sign_payload
from src.simulation.fleet import FleetSimulator

pytestmark = pytest.mark.skipif(
    not (shutil.which("mosquitto") and shutil.which("mosquitto_passwd")), reason="Mosquitto is not installed"
)

ROOT = Path(__file__).resolve().parents[1]
BASE = "lighting/v1/test-lab"
MASTER_HEX = "ab" * 32
PASSWORDS = {"gateway": "gw-pass-123", "fleet-publisher": "pub-pass-123", "debug-subscriber": "sub-pass-123"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("broker")
    certs = tmp / "certs"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_dev_certs.py")], check=True,
                   env={**os.environ, "AIOT_CERT_DIR": str(certs)}, capture_output=True)
    passwd = tmp / "passwd"
    for i, (user, pwd) in enumerate(PASSWORDS.items()):
        subprocess.run(["mosquitto_passwd", "-b", *(["-c"] if i == 0 else []), str(passwd), user, pwd], check=True)
    acl = (ROOT / "deploy" / "mosquitto" / "acl.conf").read_text().replace("lighting/v1/constantine-lab-7f3a", BASE)
    (tmp / "acl.conf").write_text(acl)
    port = free_port()
    conf = (ROOT / "deploy" / "mosquitto" / "mosquitto.conf").read_text()
    conf = conf.replace("listener 8883", f"listener {port} 127.0.0.1")
    for old, new in (("deploy/mosquitto/passwd", passwd), ("deploy/mosquitto/acl.conf", tmp / "acl.conf"),
                     ("certs/ca.crt", certs / "ca.crt"), ("certs/server.crt", certs / "server.crt"),
                     ("certs/server.key", certs / "server.key")):
        conf = conf.replace(old, str(new))
    (tmp / "mosquitto.conf").write_text("user root\n" + conf)
    process = subprocess.Popen(["mosquitto", "-c", str(tmp / "mosquitto.conf")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    else:
        process.kill()
        pytest.fail("Mosquitto did not start")
    yield {"port": port, "ca": str(certs / "ca.crt")}
    process.terminate()
    process.wait(timeout=5)


@pytest.fixture
def env(broker, monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "localhost")
    monkeypatch.setenv("MQTT_PORT", str(broker["port"]))
    monkeypatch.setenv("MQTT_TLS", "true")
    monkeypatch.setenv("MQTT_CA_CERT", broker["ca"])
    monkeypatch.setenv("MQTT_TOPIC", BASE)
    for prefix, user in (("GATEWAY", "gateway"), ("PUBLISHER", "fleet-publisher"), ("SUBSCRIBER", "debug-subscriber")):
        monkeypatch.setenv(f"MQTT_{prefix}_USERNAME", user)
        monkeypatch.setenv(f"MQTT_{prefix}_PASSWORD", PASSWORDS[user])
    return broker


def connect(role, client_id, wait=3.0):
    """Returns (client, reason_code or None if no CONNACK arrived)."""
    from src.config import mqtt_settings

    result, done = {}, threading.Event()
    client = create_client(role, client_id)

    def on_connect(c, u, f, rc, p):
        result["rc"] = rc
        done.set()

    client.on_connect = on_connect
    settings = mqtt_settings()
    client.connect(settings.host, settings.port)
    client.loop_start()
    done.wait(wait)
    return client, result.get("rc")


def stop(client):
    client.loop_stop()
    client.disconnect()


def test_anonymous_and_wrong_password_rejected(env, monkeypatch):
    monkeypatch.delenv("MQTT_GATEWAY_USERNAME")
    monkeypatch.delenv("MQTT_GATEWAY_PASSWORD")
    client, rc = connect("gateway", "t-anon")
    stop(client)
    assert rc is not None and rc.is_failure
    monkeypatch.setenv("MQTT_GATEWAY_USERNAME", "gateway")
    monkeypatch.setenv("MQTT_GATEWAY_PASSWORD", "wrong-password")
    client, rc = connect("gateway", "t-wrong")
    stop(client)
    assert rc is not None and rc.is_failure


def test_valid_credentials_over_tls_connect(env):
    client, rc = connect("gateway", "t-ok")
    assert rc is not None and not rc.is_failure
    stop(client)


def test_untrusted_certificate_is_refused(env, monkeypatch):
    monkeypatch.setenv("MQTT_CA_CERT", "")  # system CAs only: the dev CA is not trusted
    with pytest.raises(ssl.SSLError):
        client, _ = connect("gateway", "t-untrusted")


def test_plaintext_client_cannot_use_the_tls_listener(env, monkeypatch):
    monkeypatch.setenv("MQTT_TLS", "false")
    client, rc = connect("gateway", "t-plain", wait=1.5)
    stop(client)
    assert rc is None


def test_acl_end_to_end_with_gateway_ingestion(env, tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "t.db")
    database.initialize_database()
    database.ensure_security_schema()
    from src import config

    gateway = Gateway(config.GatewaySecurity(True, MASTER_HEX, frozenset(), 2048, 1000.0, 1000, 30), BASE)
    outcomes, got_debug = [], []
    gw, rc = connect("gateway", "t-gw")
    assert not rc.is_failure
    gw.on_message = lambda c, u, m: outcomes.append(gateway.handle(m.topic, m.payload))
    gw.subscribe(f"{BASE}/+/telemetry")
    dbg, rc = connect("subscriber", "t-dbg")
    dbg.on_message = lambda c, u, m: got_debug.append(m.topic)
    dbg.subscribe(f"{BASE}/lamp-01/telemetry")
    pub, rc = connect("publisher", "t-pub")
    time.sleep(0.5)

    message = next(m for m in FleetSimulator(seed=2026).generate_telemetry(datetime.now(timezone.utc)) if m["device_id"] == "lamp-02")
    key = derive_device_key(parse_master_key(MASTER_HEX), "lamp-02")
    pub.publish(f"{BASE}/lamp-02/telemetry", sign_payload(json.dumps(message, separators=(",", ":")), key))
    pub.publish(f"{BASE}/lamp-02/telemetry", json.dumps(message))                      # unsigned: broker allows, gateway refuses
    pub.publish(f"{BASE}/lamp-01/telemetry", "{}")                                      # allowed by ACL, reaches debug subscriber
    pub.publish("lighting/v1/other-lab/lamp-02/telemetry", "{}")                        # outside ACL: dropped by broker
    gw.publish(f"{BASE}/lamp-01/telemetry", "from-read-only-gateway")                  # gateway has no write right
    time.sleep(1.5)
    for c in (gw, dbg, pub):
        stop(c)

    assert outcomes.count("NEW_SESSION") == 1
    assert "REJECTED:missing_or_malformed_signature" in outcomes
    assert got_debug.count(f"{BASE}/lamp-01/telemetry") == 1   # only the fleet publisher's message, not the gateway's
