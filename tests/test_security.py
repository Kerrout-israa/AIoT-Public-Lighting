"""Unit tests for the security primitives."""
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from src import database
from src.security import (
    RateLimiter, derive_device_key, hash_password, parse_master_key, redact, register_secret,
    sanitize, sign_payload, split_signed, verify_password, verify_signed_payload,
)

MASTER = parse_master_key("ab" * 32)
BODY = json.dumps({"device_id": "lamp-01", "sequence": 1}, separators=(",", ":"))


def signed(body=BODY, device="lamp-01", master=MASTER):
    return sign_payload(body, derive_device_key(master, device))


def test_valid_signature_is_accepted():
    result = verify_signed_payload(signed(), MASTER, expected_device="lamp-01")
    assert result.ok and result.body == BODY and result.data["sequence"] == 1


def test_missing_and_malformed_signature_rejected():
    assert verify_signed_payload(BODY, MASTER).reason == "missing_or_malformed_signature"
    assert verify_signed_payload(BODY[:-1] + ',"sig":"zz"}', MASTER).reason == "missing_or_malformed_signature"


def test_tampered_payload_rejected():
    tampered = signed().replace('"sequence":1', '"sequence":2')
    assert verify_signed_payload(tampered, MASTER).reason == "bad_signature"


def test_wrong_key_and_other_devices_key_rejected():
    other = parse_master_key("cd" * 32)
    assert verify_signed_payload(signed(master=other), MASTER).reason == "bad_signature"
    # a device cannot sign for another device: lamp-02's key on a lamp-01 message
    forged = sign_payload(BODY, derive_device_key(MASTER, "lamp-02"))
    assert verify_signed_payload(forged, MASTER).reason == "bad_signature"


def test_topic_device_mismatch_and_revocation():
    assert verify_signed_payload(signed(), MASTER, expected_device="lamp-09").reason == "topic_device_mismatch"
    assert verify_signed_payload(signed(), MASTER, revoked=frozenset({"lamp-01"})).reason == "revoked_device"


def test_invalid_device_ids_rejected():
    body = json.dumps({"device_id": "../etc", "sequence": 1}, separators=(",", ":"))
    assert verify_signed_payload(signed(body, "../etc"), MASTER).reason == "invalid_device_id"


def test_split_signed_roundtrip():
    body, sig = split_signed(signed())
    assert body == BODY and len(sig) == 64


@pytest.mark.parametrize("bad", [None, "", "zz", "ab" * 10])
def test_master_key_validation(bad):
    with pytest.raises(ValueError):
        parse_master_key(bad)


def test_password_hashing():
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$") and "correct" not in stored
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong", stored)
    assert hash_password("x" * 12) != hash_password("x" * 12)  # random salt
    for malformed in ("", "plain", "scrypt$1$2", "md5$15$8$1$aa$bb"):
        assert not verify_password("x", malformed)


def test_rate_limiter_blocks_bursts_and_refills():
    limiter = RateLimiter(rate_per_sec=1, burst=3)
    assert [limiter.allow("a", now=0.0) for _ in range(4)] == [True, True, True, False]
    assert limiter.allow("b", now=0.0)             # independent per key
    assert limiter.allow("a", now=2.0)             # refilled


def test_rate_limiter_bounds_memory():
    limiter = RateLimiter(1, 1, max_keys=10)
    for i in range(100):
        limiter.allow(f"k{i}", now=0.0)
    assert len(limiter._buckets) <= 10


def test_redaction_and_sanitizing():
    register_secret("S3cr3t-Value")
    text = redact('password=hunter2 token: abc "sig":"' + "a" * 64 + '" S3cr3t-Value')
    assert "hunter2" not in text and "S3cr3t-Value" not in text and "a" * 64 not in text
    assert sanitize("lamp\n\x1b[31mX" + "y" * 200).isprintable() and len(sanitize("y" * 200)) == 80


def test_redacting_log_filter(caplog):
    from src.security import RedactingFilter

    record = logging.LogRecord("t", logging.INFO, "f", 1, "login password=%s", ("hunter2",), None)
    RedactingFilter().filter(record)
    assert "hunter2" not in record.getMessage()


def test_retention_purge(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "t.db")
    database.initialize_database()
    database.ensure_security_schema()
    old = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    new = datetime.now(timezone.utc).isoformat()
    con = sqlite3.connect(database.DATABASE_PATH)
    for ts in (old, new):
        con.execute("INSERT INTO security_events (occurred_at, device_id, topic, reason) VALUES (?,?,?,?)",
                    (ts, "d", "t", "r"))
    con.commit()
    assert database.purge_older_than(30)["security_events"] == 1
    assert con.execute("SELECT COUNT(*) FROM security_events").fetchone()[0] == 1
    with pytest.raises(ValueError):
        database.purge_older_than(0)
