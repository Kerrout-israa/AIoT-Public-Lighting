"""Gateway behaviour with authentication, validation and abuse protections (temporary database)."""
import json
import logging
import sqlite3
from datetime import datetime, timezone

import pytest

from src import config, database
from src.gateway import Gateway
from src.security import derive_device_key, parse_master_key, sign_payload
from src.simulation.fleet import FleetSimulator

MASTER_HEX = "ab" * 32
MASTER = parse_master_key(MASTER_HEX)
BASE = "lighting/v1/test-lab"


def make_security(**overrides):
    values = dict(require_signature=True, master_key_hex=MASTER_HEX, revoked_devices=frozenset(),
                  max_payload_bytes=2048, rate_per_sec=1000.0, rate_burst=1000, retention_days=30)
    values.update(overrides)
    return config.GatewaySecurity(**values)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "telemetry.db")
    database.initialize_database()
    database.ensure_security_schema()
    return database.DATABASE_PATH


@pytest.fixture
def messages():
    """Real telemetry produced by the project's own fleet simulator."""
    fleet = FleetSimulator(seed=2026)
    return {m["device_id"]: m for m in fleet.generate_telemetry(datetime.now(timezone.utc))}


def topic(device="lamp-02"):
    return f"{BASE}/{device}/telemetry"


def signed(message, master=MASTER):
    return sign_payload(json.dumps(message, separators=(",", ":")), derive_device_key(master, message["device_id"]))


def count(db_path, table):
    con = sqlite3.connect(db_path)
    try:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
    finally:
        con.close()


def reasons(db_path):
    con = sqlite3.connect(db_path)
    try:
        return [r[0] for r in con.execute("SELECT reason FROM security_events")]
    finally:
        con.close()


def test_valid_signed_message_is_stored(db, messages):
    gateway = Gateway(make_security(), BASE)
    assert gateway.handle(topic(), signed(messages["lamp-02"]).encode()) == "NEW_SESSION"
    con = sqlite3.connect(db)
    raw = con.execute("SELECT raw_payload FROM telemetry").fetchone()[0]
    con.close()
    assert '"sig"' not in raw and json.loads(raw)["device_id"] == "lamp-02"


def test_unsigned_message_rejected(db, messages):
    gateway = Gateway(make_security(), BASE)
    out = gateway.handle(topic(), json.dumps(messages["lamp-02"]).encode())
    assert out == "REJECTED:missing_or_malformed_signature"
    assert count(db, "telemetry") == 0 and reasons(db) == ["missing_or_malformed_signature"]


def test_wrong_key_rejected(db, messages):
    gateway = Gateway(make_security(), BASE)
    forged = signed(messages["lamp-02"], master=parse_master_key("cd" * 32))
    assert gateway.handle(topic(), forged.encode()) == "REJECTED:bad_signature"
    assert count(db, "telemetry") == 0


def test_tampered_message_rejected(db, messages):
    gateway = Gateway(make_security(), BASE)
    payload = signed(messages["lamp-02"]).replace('"sequence":1', '"sequence":9')
    assert gateway.handle(topic(), payload.encode()) == "REJECTED:bad_signature"


def test_topic_spoofing_rejected(db, messages):
    gateway = Gateway(make_security(), BASE)
    out = gateway.handle(topic("lamp-03"), signed(messages["lamp-02"]).encode())
    assert out == "REJECTED:topic_device_mismatch"


def test_unexpected_topic_and_oversized_payload_rejected(db, messages):
    gateway = Gateway(make_security(), BASE)
    assert gateway.handle("other/lamp-02/telemetry", b"{}") == "REJECTED:unexpected_topic"
    assert gateway.handle(topic(), b"x" * 5000) == "REJECTED:payload_too_large"
    assert gateway.handle(topic(), b"\xff\xfe") == "REJECTED:invalid_encoding"


def test_invalid_values_rejected_even_when_signed(db, messages):
    gateway = Gateway(make_security(), BASE)
    bad = dict(messages["lamp-02"], actual_brightness_pct=500)
    assert gateway.handle(topic(), signed(bad).encode()).startswith("REJECTED:validation_failed")
    assert count(db, "telemetry") == 0


def test_revoked_device_rejected(db, messages):
    gateway = Gateway(make_security(revoked_devices=frozenset({"lamp-02"})), BASE)
    assert gateway.handle(topic(), signed(messages["lamp-02"]).encode()) == "REJECTED:revoked_device"


def test_rate_limit(db, messages):
    gateway = Gateway(make_security(rate_per_sec=0.001, rate_burst=2), BASE)
    outputs = [gateway.handle(topic(), signed(messages["lamp-02"]).encode()) for _ in range(4)]
    assert outputs[-1] == "REJECTED:rate_limited"


def test_reliability_tracking_still_works(db, messages):
    gateway = Gateway(make_security(), BASE)
    message = messages["lamp-02"]
    assert gateway.handle(topic(), signed(message).encode()) == "NEW_SESSION"
    assert gateway.handle(topic(), signed(message).encode()) == "DUPLICATE"
    assert gateway.handle(topic(), signed(dict(message, sequence=message["sequence"] + 3)).encode()) == "GAP"
    assert count(db, "telemetry") == 2 and count(db, "ingestion_events") == 2


def test_development_mode_accepts_unsigned_valid_messages(db, messages):
    gateway = Gateway(make_security(require_signature=False, master_key_hex=None), BASE)
    assert gateway.handle(topic(), json.dumps(messages["lamp-02"]).encode()) == "NEW_SESSION"


def test_signature_mode_requires_a_master_key():
    with pytest.raises(ValueError):
        Gateway(make_security(master_key_hex=None), BASE)


def test_no_secrets_or_signatures_in_logs(db, messages, caplog):
    caplog.set_level(logging.DEBUG)
    gateway = Gateway(make_security(), BASE)
    payload = signed(messages["lamp-02"])
    gateway.handle(topic(), payload.encode())
    gateway.handle(topic(), payload.replace("lamp-02", "lamp-02").encode()[:-5] + b'0"}')  # corrupted signature
    sig = payload.rsplit('"sig":"', 1)[1][:64]
    assert MASTER_HEX not in caplog.text and sig not in caplog.text
