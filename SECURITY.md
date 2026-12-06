# Security

This document describes what the project actually implements, how to configure it, and what it does **not** protect against.

## 1. Architecture and threat model

```
 ESP32 / fleet simulator ──TLS (8883)──▶ MQTT broker ──TLS──▶ Gateway ──▶ SQLite ──▶ Dashboard (HTTPS + login)
   signs every message                   (auth + ACLs on        verifies signature,    file mode 0600     scrypt-hashed
   (HMAC-SHA256, per-device key)         a private broker)      topic, size, rate,                         password
                                                                schema; audits rejects
```

Assets: integrity of telemetry (it drives fault detection), availability of the gateway, dashboard access.
Attackers considered: anyone who can reach the MQTT broker (the default broker is public), a device that tries to
impersonate another, a dashboard visitor without credentials. Telemetry (light level, brightness, power, a PIR boolean) is
**not** confidential data and is deliberately not encrypted at rest.

## 2. Authentication

| Layer | Mechanism | Where |
|---|---|---|
| Device messages | HMAC-SHA256 signature per message; key = `HMAC(DEVICE_MASTER_KEY, "device-key:" + device_id)`, so one device's key cannot sign for another. Compared with `hmac.compare_digest`. | `src/security.py`, `src/gateway.py`, `fleet_publisher.py`, `wokwi/sketch.ino` |
| Topic binding | The device id inside the signed payload must equal the id in the topic. | `Gateway.handle` |
| Revocation | `REVOKED_DEVICES=lamp-07,...` blocks a device immediately. | `.env` |
| MQTT broker | Username/password per role (gateway, publisher, subscriber, one per device) and topic ACLs (`deploy/mosquitto/acl.conf`); anonymous access disabled. **Only effective on a private broker.** | `deploy/mosquitto/` |
| Dashboard | Login with scrypt-hashed password (`DASHBOARD_PASSWORD_HASH`), 5 failed attempts lock the login for 60 s. Locked by default when no password is configured. | `dashboard/auth.py` |

The signature is the last field of the JSON (`...,"sig":"<hex>"}`) and covers the exact message text, so Python and C++ agree without JSON canonicalisation.
Secrets are generated with `secrets`/`os.urandom` (`scripts/security_setup.py init-env`), stored only in `.env` (git-ignored, mode 0600 where supported), and registered with the log redactor.

## 3. Transport security (TLS / HTTPS)

* **MQTT:** `MQTT_TLS=true` is the default. Clients verify the broker certificate chain **and** hostname (`ssl.create_default_context`, TLS 1.2+). There is no option to disable verification; `MQTT_TLS=false` (plaintext) exists for local debugging and logs a warning.
  Default target `broker.emqx.io:8883` uses a publicly trusted certificate. A private broker uses `MQTT_CA_CERT=certs/ca.crt`.
* **Dashboard:** `python scripts/run_dashboard.py` serves HTTPS using `certs/server.crt` and `certs/server.key`, bound to `127.0.0.1` by default (`DASHBOARD_HOST` to change).
* **Development certificates:** `python scripts/generate_dev_certs.py` (EC P-256 CA + server certificate for `localhost`). They are untrusted by browsers until you import `certs/ca.crt`. `certs/` is git-ignored; the CA private key is discarded after signing.
* **Production:** use certificates from a real CA (e.g. Let's Encrypt) for the broker and the dashboard (or a TLS-terminating reverse proxy), point `MQTT_CA_CERT` at your CA bundle if private, and never reuse the development CA.
* **ThingSpeak** appears only as a placeholder in `.env.example`; no code calls it. If added, use HTTPS and read the key from the environment.

## 4. Sensitive data protection

* No passwords are stored in plaintext anywhere; the dashboard password is a salted scrypt hash (N=2^15, r=8, p=1).
* Secrets live in `.env`; the repository contains only placeholders. `certs/`, `*.key`, `*.pem`, `.env` and `deploy/mosquitto/passwd` are git-ignored.
* Logs: a redacting filter masks signatures, `password=`/`token=`-style values and registered secrets; the gateway never logs payloads, keys or tracebacks containing data. Attacker-controlled text (device ids, topics, validation errors) is sanitised and length-bounded before reaching logs or the database.
* Input validation: payload size limit (`MAX_PAYLOAD_BYTES`), strict device-id format (`^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$`), the existing schema/range validator, per-device token-bucket rate limit (`MAX_MSGS_PER_SEC`, `MAX_MSG_BURST`).
* Stored telemetry contains the validated message **without** its signature. Rejected messages are audited in `security_events` (time, sanitised device id, topic, reason; never the payload).
* The SQLite file is chmod 0600 on POSIX. It is not encrypted at rest (see limitations).

## 5. Privacy and data management

| Question | Answer |
|---|---|
| What is collected? | Lamp id, boot id, sequence, device uptime, ambient light (ADC), PIR motion **boolean**, brightness, power, fault flags, receive time, topic. |
| What is not collected? | Names, accounts, images, audio, GPS, IP/MAC addresses (the gateway does not store them), any identifier of a pedestrian. |
| Why? | Lamp control and fault detection only. |
| Where is it stored? | Locally: `data/telemetry.db` (SQLite), the synthetic CSV dataset, `models/`. No cloud copy. |
| Sensitivity | Motion events are aggregate presence signals at a lamp, not personal data, but long histories could reveal activity patterns at a location. Keep retention short and do not publish raw per-lamp motion histories. |
| Retention | `DATA_RETENTION_DAYS` (default 30). Delete expired rows: `python scripts/security_setup.py purge` (or `--days N`). The ML dataset is synthetic. |
| Deletion on request | Delete a lamp's rows from `telemetry`, `ingestion_events`, `device_sessions` with SQL, or delete `data/telemetry.db`. |

## 6. Configuration summary (`.env`, see `.env.example`)

`MQTT_HOST`, `MQTT_PORT`, `MQTT_TLS`, `MQTT_CA_CERT`, `MQTT_TOPIC`, `MQTT_<ROLE>_USERNAME/PASSWORD`, `DEVICE_MASTER_KEY`, `REQUIRE_SIGNATURE`, `REVOKED_DEVICES`, `DASHBOARD_USER`, `DASHBOARD_PASSWORD_HASH`, `MAX_PAYLOAD_BYTES`, `MAX_MSGS_PER_SEC`, `MAX_MSG_BURST`, `DATA_RETENTION_DAYS`.
Insecure development switches (`REQUIRE_SIGNATURE=false`, `MQTT_TLS=false`, `DASHBOARD_AUTH_DISABLED=true`) are off by default and produce visible warnings.

## 7. Verification status

Executed in the development sandbox (Linux, Python 3.12, Mosquitto 2.0.18):

| Check | Result |
|---|---|
| Full test suite (`python -m pytest`) | **120 passed**: 81 pre-existing tests, 30 security unit/gateway tests, 5 broker integration tests, 4 dashboard tests |
| Unsigned, wrongly signed, tampered, spoofed-topic, revoked, oversized, malformed, out-of-range and rate-limited messages are rejected and audited | passed |
| Real Mosquitto over TLS: anonymous and wrong-password connections refused, plaintext client refused on the TLS port, untrusted certificate refused, ACLs enforced (a read-only user cannot publish) | passed |
| Fresh-environment run from `.env` generation to stored data (10 lamps, 50 rows through TLS + auth + signatures; unsigned injection rejected; anonymous publish refused) | passed |
| Dashboard over HTTPS (health check verified against the dev CA; plain HTTP refused; untrusted CA rejected) and login gate (locked when unconfigured, wrong password, correct password, lockout) | passed |
| No secrets, signatures or master key in gateway/publisher/broker logs; no hardcoded secrets or key files in the repository | passed |
| `pip-audit` on the sandbox environment: no findings for the project's direct dependencies | passed (`pillow` could not be audited) |

**Not executed:** compiling/running the modified ESP32 sketch in Wokwi or on hardware; connecting to the public `broker.emqx.io:8883` (no external network in the sandbox); running on Windows/macOS; manual browser rendering of the dashboard.
Reproduce: `python -m pytest`, plus the commands in the README "Security" section.

## 8. Known limitations and assumptions

* **The public EMQX broker cannot enforce authentication or ACLs.** TLS protects traffic from eavesdroppers on the network, but anyone can connect, read all topics and flood the broker. Message signatures keep forged data out of the database; they do not stop reading or flooding. Use `deploy/mosquitto/` (private broker) for real access control.
* Signing uses shared symmetric keys. The gateway and the simulator hold `DEVICE_MASTER_KEY` and could forge any device; leaking it compromises every device (rotate it and re-provision keys). A device's key is stored in its firmware without flash encryption or secure boot.
* Replay: duplicates and out-of-order messages are detected through `boot_id`/`sequence`, but a captured message delayed before the gateway receives anything newer would be accepted (devices have no wall clock for freshness checks).
* The dashboard is a single-user login with a process-wide lockout (an attacker can trigger a 60 s lockout). It is intended for localhost or a trusted network, not for direct internet exposure.
* SQLite is unencrypted at rest; rely on file permissions (not enforced on Windows) and disk encryption.
* The ESP32 sketch defaults to `USE_TLS 0` because the Wokwi simulator setup was not verified for TLS; it still signs every message.
* Rate limiting is keyed by the device segment of the topic, which is attacker-chosen; the tracked-key table is bounded.
