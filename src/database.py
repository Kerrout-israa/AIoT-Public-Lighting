
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

# Project root directory
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Database location
DATABASE_PATH = PROJECT_ROOT / "data" / "telemetry.db"


def initialize_database():
    """Create the database and telemetry table if they don't exist."""

    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(DATABASE_PATH)

    try:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS telemetry (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                boot_id INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                received_at TEXT NOT NULL,
                topic TEXT NOT NULL,
                light_adc INTEGER NOT NULL,
                environment TEXT NOT NULL,
                motion INTEGER NOT NULL,
                requested_brightness_pct REAL NOT NULL,
                actual_brightness_pct REAL NOT NULL,
                expected_power_w REAL NOT NULL,
                actual_power_w REAL NOT NULL,
                faults TEXT NOT NULL,
                raw_payload TEXT NOT NULL
            )
        """)

        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(telemetry)"
            ).fetchall()
        }

        if "boot_id" not in columns:
            connection.execute("""
                ALTER TABLE telemetry
                ADD COLUMN boot_id INTEGER NOT NULL DEFAULT 0
            """)
            print("Database migrated: boot_id column added.")

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_telemetry_device
            ON telemetry(device_id)
        """)

        connection.execute("""
    CREATE TABLE IF NOT EXISTS ingestion_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,

        device_id TEXT NOT NULL,
        boot_id INTEGER NOT NULL,

        event_type TEXT NOT NULL,
        sequence INTEGER NOT NULL,

        missing_count INTEGER NOT NULL DEFAULT 0,

        occurred_at TEXT NOT NULL,
        details TEXT
    )
""")

        connection.commit()

    finally:
        connection.close()

    print("Database initialized successfully!")
    print(f"Database location: {DATABASE_PATH}")
    """Create the database and telemetry table if they don't exist."""

    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(DATABASE_PATH)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            device_id TEXT NOT NULL,
            boot_id INTEGER NOT NULL,
            sequence INTEGER NOT NULL,
            timestamp_ms INTEGER NOT NULL,
            received_at TEXT NOT NULL,
            topic TEXT NOT NULL,

            light_adc INTEGER NOT NULL,
            environment TEXT NOT NULL,
            motion INTEGER NOT NULL,

            requested_brightness_pct REAL NOT NULL,
            actual_brightness_pct REAL NOT NULL,

            expected_power_w REAL NOT NULL,
            actual_power_w REAL NOT NULL,

            faults TEXT NOT NULL,
            raw_payload TEXT NOT NULL
        )
    """)

    connection.execute("""
    CREATE TABLE IF NOT EXISTS device_sessions (
        device_id TEXT NOT NULL,
        boot_id INTEGER NOT NULL,

        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,

        last_sequence INTEGER NOT NULL,
        last_timestamp_ms INTEGER NOT NULL,

        PRIMARY KEY (device_id, boot_id)
    )
    """)

    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_telemetry_device
        ON telemetry(device_id)
    """)
    columns = {
    row[1]
    for row in connection.execute(
        "PRAGMA table_info(telemetry)"
    ).fetchall()
}

    if "boot_id" not in columns:
        connection.execute("""
            ALTER TABLE telemetry
            ADD COLUMN boot_id INTEGER NOT NULL DEFAULT 0
        """)

        print("Database migrated: boot_id column added.")
        connection.commit()
        connection.close()

    print("Database initialized successfully!")
    print(f"Database location: {DATABASE_PATH}")





def insert_telemetry(data, topic, raw_payload):
    """Insert one validated telemetry message into SQLite."""

    received_at = datetime.now(timezone.utc).isoformat()  # noqa: UP017

    connection = sqlite3.connect(DATABASE_PATH)

    try:
        cursor = connection.execute("""
            INSERT INTO telemetry (
                device_id,
                boot_id,
                sequence,
                timestamp_ms,
                received_at,
                topic,
                light_adc,
                environment,
                motion,
                requested_brightness_pct,
                actual_brightness_pct,
                expected_power_w,
                actual_power_w,
                faults,
                raw_payload
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data["device_id"],
            data["boot_id"],
            data["sequence"],
            data["timestamp_ms"],
            received_at,
            topic,
            data["light_adc"],
            data["environment"],
            int(data["motion"]),
            data["requested_brightness_pct"],
            data["actual_brightness_pct"],
            data["expected_power_w"],
            data["actual_power_w"],
            json.dumps(data["faults"]),
            raw_payload
        ))

        connection.commit()
        return cursor.lastrowid

    finally:
        connection.close()

def track_device_session(data):
    """
    Track the sequence and session status of an IoT device.
    """

    device_id = data["device_id"]
    boot_id = data["boot_id"]
    sequence = data["sequence"]
    timestamp_ms = data["timestamp_ms"]

    now = datetime.now(timezone.utc).isoformat()  # noqa: UP017

    connection = sqlite3.connect(DATABASE_PATH)

    try:
        connection.execute("BEGIN")

        session = connection.execute("""
            SELECT last_sequence, last_timestamp_ms
            FROM device_sessions
            WHERE device_id = ? AND boot_id = ?
        """, (device_id, boot_id)).fetchone()

        if session is None:

            # Check whether this device has used another boot ID.
            previous_session = connection.execute("""
                SELECT boot_id
                FROM device_sessions
                WHERE device_id = ?
                ORDER BY last_seen_at DESC
                LIMIT 1
            """, (device_id,)).fetchone()

            connection.execute("""
                INSERT INTO device_sessions (
                    device_id, boot_id,
                    first_seen_at, last_seen_at,
                    last_sequence, last_timestamp_ms
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                device_id, boot_id,
                now, now,
                sequence, timestamp_ms
            ))

            connection.commit()

            if previous_session is not None:
                return "RESTART", 0

            return "NEW_SESSION", 0

        last_sequence, last_timestamp = session  # noqa: RUF059

        if sequence == last_sequence:
            connection.rollback()
            return "DUPLICATE", 0

        if sequence < last_sequence:
            connection.rollback()
            return "OUT_OF_ORDER", 0

        missing = max(0, sequence - last_sequence - 1)

        status = "GAP" if missing > 0 else "NORMAL"

        connection.execute("""
            UPDATE device_sessions
            SET last_seen_at = ?,
                last_sequence = ?,
                last_timestamp_ms = ?
            WHERE device_id = ? AND boot_id = ?
        """, (
            now, sequence, timestamp_ms,
            device_id, boot_id
        ))

        connection.commit()

        return status, missing

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def record_ingestion_event(
    data,
    event_type,
    missing_count=0,
    details=None
):
    """Store a device reliability event in SQLite."""

    occurred_at = datetime.now(timezone.utc).isoformat()  # noqa: UP017

    connection = sqlite3.connect(DATABASE_PATH)

    try:
        cursor = connection.execute("""
            INSERT INTO ingestion_events (
                device_id,
                boot_id,
                event_type,
                sequence,
                missing_count,
                occurred_at,
                details
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            data["device_id"],
            data["boot_id"],
            event_type,
            data["sequence"],
            missing_count,
            occurred_at,
            details
        ))

        connection.commit()
        return cursor.lastrowid

    finally:
        connection.close()

def process_telemetry(data, topic, raw_payload):
    """
    Atomically track the device session, record reliability events,
    and store accepted telemetry.
    """

    device_id = data["device_id"]
    boot_id = data["boot_id"]
    sequence = data["sequence"]
    timestamp_ms = data["timestamp_ms"]

    now = datetime.now(timezone.utc).isoformat()  # noqa: UP017

    connection = sqlite3.connect(DATABASE_PATH)

    try:
        connection.execute("BEGIN")

        # Check whether this device session already exists.
        session = connection.execute("""
            SELECT last_sequence, last_timestamp_ms
            FROM device_sessions
            WHERE device_id = ? AND boot_id = ?
        """, (device_id, boot_id)).fetchone()

        missing = 0

        if session is None:

            # Determine whether this is a device restart.
            previous_session = connection.execute("""
                SELECT boot_id
                FROM device_sessions
                WHERE device_id = ?
                LIMIT 1
            """, (device_id,)).fetchone()

            status = "RESTART" if previous_session else "NEW_SESSION"

            connection.execute("""
                INSERT INTO device_sessions (
                    device_id, boot_id,
                    first_seen_at, last_seen_at,
                    last_sequence, last_timestamp_ms
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                device_id, boot_id,
                now, now, sequence, timestamp_ms
            ))

        else:
            last_sequence, last_timestamp = session  # noqa: RUF059

            if sequence == last_sequence:
                status = "DUPLICATE"

            elif sequence < last_sequence:
                status = "OUT_OF_ORDER"

            else:
                missing = sequence - last_sequence - 1
                status = "GAP" if missing > 0 else "NORMAL"

                connection.execute("""
                    UPDATE device_sessions
                    SET last_seen_at = ?,
                        last_sequence = ?,
                        last_timestamp_ms = ?
                    WHERE device_id = ? AND boot_id = ?
                """, (
                    now, sequence, timestamp_ms,
                    device_id, boot_id
                ))

        # Record reliability events.
        if status in ("RESTART", "GAP", "DUPLICATE", "OUT_OF_ORDER"):

            details = {
                "RESTART": "Device started a new boot session.",
                "GAP": f"{missing} telemetry messages were not received.",
                "DUPLICATE": "Duplicate telemetry message received.",
                "OUT_OF_ORDER": "Telemetry message arrived out of sequence."
            }

            connection.execute("""
                INSERT INTO ingestion_events (
                    device_id, boot_id, event_type,
                    sequence, missing_count, occurred_at, details
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                device_id,
                boot_id,
                status,
                sequence,
                missing,
                now,
                details[status]
            ))

        # Duplicate and out-of-order messages are not stored as telemetry.
        if status in ("DUPLICATE", "OUT_OF_ORDER"):
            connection.commit()
            return status, missing, None

        # Store accepted telemetry.
        cursor = connection.execute("""
            INSERT INTO telemetry (
                device_id, boot_id, sequence, timestamp_ms,
                received_at, topic, light_adc, environment,
                motion, requested_brightness_pct,
                actual_brightness_pct, expected_power_w,
                actual_power_w, faults, raw_payload
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            device_id,
            boot_id,
            sequence,
            timestamp_ms,
            now,
            topic,
            data["light_adc"],
            data["environment"],
            int(data["motion"]),
            data["requested_brightness_pct"],
            data["actual_brightness_pct"],
            data["expected_power_w"],
            data["actual_power_w"],
            json.dumps(data["faults"]),
            raw_payload
        ))

        record_id = cursor.lastrowid

        # Commit all changes together.
        connection.commit()

        return status, missing, record_id

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# --------------------------------------------------------------------------- security
def ensure_security_schema():
    """Create the audit table for rejected messages and restrict file permissions."""
    import os

    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH)

    try:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS security_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at TEXT NOT NULL,
                device_id TEXT,
                topic TEXT,
                reason TEXT NOT NULL
            )
        """)
        connection.commit()
    finally:
        connection.close()

    try:
        os.chmod(DATABASE_PATH, 0o600)  # owner-only (no effect on Windows)
    except OSError:
        pass


def record_security_event(device_id, topic, reason):
    """Audit a rejected message. Never stores the payload, only bounded, sanitised metadata."""
    connection = sqlite3.connect(DATABASE_PATH)

    try:
        connection.execute(
            "INSERT INTO security_events (occurred_at, device_id, topic, reason) VALUES (?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), device_id, topic, reason),  # noqa: UP017
        )
        connection.commit()
    finally:
        connection.close()


def purge_older_than(days):
    """Data retention: delete records older than `days`. Returns rows deleted per table."""
    from datetime import timedelta

    if days < 1:
        raise ValueError("days must be >= 1")

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()  # noqa: UP017
    targets = {
        "telemetry": "received_at",
        "ingestion_events": "occurred_at",
        "security_events": "occurred_at",
        "device_sessions": "last_seen_at",
    }
    deleted = {}
    connection = sqlite3.connect(DATABASE_PATH)

    try:
        existing = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, column in targets.items():
            if table in existing:
                cursor = connection.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,))  # noqa: S608
                deleted[table] = cursor.rowcount
        connection.commit()
    finally:
        connection.close()

    return deleted


if __name__ == "__main__":
    initialize_database()
