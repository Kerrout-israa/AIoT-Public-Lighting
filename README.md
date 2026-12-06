# AIoT Public Lighting

An end-to-end **AIoT (AI + IoT) public lighting** prototype. ESP32 street lamps
behave as edge devices that sense ambient light and motion, decide their own
brightness, and publish telemetry over MQTT. A Python gateway validates each
message, tracks reliability (restarts, gaps, duplicates, out-of-order
delivery), and stores the accepted data in SQLite.

The project was built for an M2 SDIA course and runs entirely with software
simulation: an ESP32 circuit in **Wokwi**, plus a **Python fleet simulator**
that reproduces the same firmware behaviour for ten additional lamps.

---

## Table of contents

- [Architecture](#architecture)
- [Features](#features)
- [Repository layout](#repository-layout)
- [Getting started](#getting-started)
- [Running the system](#running-the-system)
- [Offline ML fault detection](#offline-ml-fault-detection)
- [Telemetry contract](#telemetry-contract)
- [Data storage](#data-storage)
- [Reliability tracking](#reliability-tracking)
- [Fault injection](#fault-injection)
- [Security](#security)
- [Tests](#tests)
- [Configuration and secrets](#configuration-and-secrets)
- [Notes and limitations](#notes-and-limitations)

---

## Architecture

```text
┌──────────────────────────┐        ┌──────────────────────────┐
│  lamp-01 (ESP32/Wokwi)   │        │  lamp-02 … lamp-11       │
│  LDR + PIR + LED         │        │  Python fleet simulator  │
└────────────┬─────────────┘        └────────────┬─────────────┘
             │  MQTT publish (JSON telemetry)     │
             └───────────────┬───────────────────┘
                             ▼
                 ┌───────────────────────┐
                 │  MQTT broker          │
                 │  broker.emqx.io:1883  │
                 └───────────┬───────────┘
                             │  topic: lighting/v1/<lab>/<device>/telemetry
                             ▼
                 ┌───────────────────────┐
                 │  Gateway (Python)     │
                 │  validate → reliability│
                 │  → store              │
                 └───────────┬───────────┘
                             ▼
                 ┌───────────────────────┐
                 │  SQLite               │
                 │  data/telemetry.db    │
                 └───────────────────────┘
```

## Features

**Edge firmware (ESP32 / Wokwi)**

- LDR light sensing with moving-average filtering
- PIR motion detection
- Hysteresis-based day/night classification (no flicker at dusk)
- Automatic brightness control: `0 %` in daylight, `30 %` idle at night, `100 %` when motion is detected
- Simulated 50 W lamp power model
- Runtime fault injection: lamp failure, abnormal power draw, stuck LDR, PIR stuck high/low

**Gateway (Python)**

- JSON payload validation with strict field types and physical ranges
- Sequence-number and `boot_id` based reliability tracking
- Device restart detection (new `boot_id`) and missed-message gap detection
- Duplicate and out-of-order message rejection
- Atomic SQLite persistence of telemetry and reliability events
- Wildcard MQTT subscription for a whole lamp fleet

**Fleet simulation (Python)**

- Ten independent virtual lamps with location-specific pedestrian profiles
  (residential, commercial, university, main road)
- Deterministic, seed-based randomness for reproducible scenarios
- Synthetic daylight model (sunrise/sunset, cloud cover, twilight)
- Same telemetry contract as the ESP32 firmware, including simulated reboots

## Repository layout

```text
.
├── fleet_publisher.py          # Publishes simulated fleet telemetry to MQTT
├── mqtt_subscriber.py          # Minimal subscriber that prints raw telemetry
├── requirements.txt            # Python dependencies
├── .env.example                # Template for local configuration
├── src/
│   ├── gateway.py              # MQTT gateway: validate, track reliability, store
│   ├── validator.py            # Telemetry schema and range validation
│   ├── database.py             # SQLite schema, sessions and ingestion events
│   └── simulation/
│       ├── fleet.py            # Fleet of virtual lamps
│       └── virtual_lamp.py     # Single-lamp firmware/behaviour simulator
├── tests/
│   ├── test_virtual_lamp.py    # Simulator self-checks and demo trace
│   ├── test_fleet.py           # Fleet demo, fault injection, night telemetry
│   └── test_validator.py       # Validation cases (valid and invalid payloads)
├── wokwi/                      # ESP32 circuit and firmware
│   ├── sketch.ino
│   ├── diagram.json
│   ├── libraries.txt
│   └── wokwi-project.txt
└── data/                       # Created at runtime (telemetry.db is git-ignored)
```

## Getting started

### Prerequisites

- Python 3.10 or newer
- An MQTT broker (the public [EMQX broker](https://www.emqx.com/en/mqtt/public-mqtt5-broker) `broker.emqx.io:1883` is used by default)
- Optional: a free [Wokwi](https://wokwi.com) account to run the ESP32 circuit

### Installation

```bash
git clone https://github.com/Kerrout-israa/AIoT-Public-Lighting.git
cd AIoT-Public-Lighting

python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

Copy the configuration template and adjust the topic to match your setup:

```bash
cp .env.example .env     # Windows: copy .env.example .env
```

## Running the system

All commands are run from the project root.

### 1. ESP32 lamp in Wokwi

Open the project in Wokwi (import `wokwi/diagram.json`, `wokwi/sketch.ino` and
`wokwi/libraries.txt`, or use the published project linked in
`wokwi/wokwi-project.txt`). The firmware connects to `Wokwi-GUEST` Wi-Fi and
publishes a message every 500 ms to:

```text
lighting/v1/constantine-lab-7f3a/lamp-01/telemetry
```

### 2. Python fleet simulator

```bash
python fleet_publisher.py
```

Publishes one message per virtual lamp every 5 seconds on
`lighting/v1/<lab>/<device_id>/telemetry`.

### 3. Gateway

```bash
python -m src.gateway
```

Subscribes to `lighting/v1/<lab>/+/telemetry`, validates and stores messages,
and prints a reliability status line for every message.

### 4. Debug subscriber (optional)

```bash
python mqtt_subscriber.py
```

Prints incoming `lamp-01` payloads as formatted JSON.

### Offline synthetic dataset export

Generate a reproducible dataset without starting MQTT, the gateway, or SQLite:

```bash
python generate_dataset.py --duration-days 7
```

By default, the command writes `datasets/lighting_dataset.csv` and its
`datasets/lighting_dataset_metadata.json` metadata file. Each CSV row
contains one sample, with sensor telemetry and simulation ground truth kept
separate. Use `--output` to choose another CSV path; existing dataset or
metadata files are protected unless `--overwrite` is supplied. Sampling interval,
batch size, random seed, lamp count, and optional start time can be configured
with `--interval-seconds`, `--batch-size`, `--seed`, `--num-lamps`, and
`--start-time`.

### Offline ML fault detection

The optional detector in `src/ml/pipeline.py` works on exported, regularly
sampled CSV data; it is not connected to the MQTT subscriber or gateway. It
combines direct actuator-consistency rules (lamp and abnormal-power faults),
an LDR rolling-range rule, per-device/per-hour PIR run-length thresholds, and
an optional Isolation Forest for motion patterns. Training learns baselines
and thresholds from clean rows only; fault flags are labels and are not model
features. The checked-in evaluation notebook uses the deterministic synthetic
scenario described below.

Reproduce its 18-day dataset from the tracked fault schedule in
`datasets/lighting_final_dataset_metadata.json`:

```bash
python generate_final_dataset.py
```

By default this writes the ignored file
`datasets/lighting_final_dataset_reproduced.csv` and its metadata sidecar.
The source schedule specifies scenario
`final-combined-scenario-2026-11-10-18d`, UTC start `2026-11-10 00:00`,
18 days, 30-second samples, 10 devices, root seed 42, batch size 5000, and the
scheduled fault changes. The script reuses the simulator, batch generator,
and CSV exporter. It refuses to overwrite output files unless `--overwrite`
is explicitly supplied. For example, to choose another output path:

```bash
python generate_final_dataset.py --output datasets/my_lighting_data.csv
```

Open `notebooks/aiot_anomaly_detection.ipynb` from the repository root and run
its cells to train and evaluate. The forward-only protocol trains before
`2026-11-14`, selects `run_margin` on the validation interval
`[2026-11-14, 2026-11-18)`, and evaluates the chronological retest interval
`[2026-11-18, 2026-11-28)` once. The configured three-hour history is extended
back to each device's last PIR state transition when needed to preserve run
lengths; all warm-up rows are excluded from scores. This date interval was
already evaluated in earlier experiments, so it is a chronological retest,
not an untouched holdout or an independent final estimate. The notebook's
current margin search does not consult the interval; use a future dataset for
an independent final test. The notebook saves the evaluation-model provenance,
the separately refitted all-data model provenance, and metrics under
`models/` and `reports/ml/`. Previous metrics from bidirectional blocked
validation are outdated and must not be interpreted as current estimates.

> **HISTORICAL / OUTDATED RESULTS — previous bidirectional blocked-CV evaluation.**
> These PNGs are preserved for transparency; they do not represent the
> forward-only chronological retest or current performance:
>
> - [HISTORICAL / OUTDATED — confusion matrices](reports/ml/confusion_matrices.png)
> - [HISTORICAL / OUTDATED — detection examples](reports/ml/detection_examples.png)
> - [HISTORICAL / OUTDATED — fault timeline](reports/ml/fault_timeline.png)
>
> Running the notebook writes current retest figures under separate
> `chronological_retest_*.png` names and does not overwrite these historical files.

The pipeline can also be used directly:

```python
from src.ml.pipeline import HybridDetector, load_dataset

data = load_dataset("datasets/lighting_final_dataset_reproduced.csv")
detector = HybridDetector(run_margin=3.0).fit(data)
detector.save("models/hybrid_detector.joblib")

loaded = HybridDetector.load("models/hybrid_detector.joblib")
predictions = loaded.predict(data.tail(500))
```

The direct example demonstrates the API, not an evaluation protocol; use the
notebook's chronological partitions to report performance. Predictions need
enough recent history for rolling features and only support devices and
device-hours represented during fitting. This remains an **offline detector**:
real-time buffering/resampling, MQTT inference, operational alert routing, and
field validation are not implemented.

> **Note:** the broker address and base topic are currently declared as
> constants at the top of each script. Keep them identical across the
> firmware, publisher and gateway so that messages are routed correctly.

## Telemetry contract

Every message is a single JSON object:

```json
{
  "device_id": "lamp-01",
  "boot_id": 284736192,
  "sequence": 42,
  "timestamp_ms": 21500,
  "light_adc": 3800,
  "environment": "DARK",
  "motion": true,
  "requested_brightness_pct": 100,
  "actual_brightness_pct": 100,
  "expected_power_w": 50.0,
  "actual_power_w": 50.0,
  "faults": {
    "lamp": false,
    "abnormal_power": false,
    "ldr": false,
    "pir_stuck_high": false,
    "pir_stuck_low": false
  }
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `device_id` | string | Unique lamp identifier |
| `boot_id` | uint32 | Random id regenerated on every device boot |
| `sequence` | integer | Strictly increasing message counter, resets on reboot |
| `timestamp_ms` | integer | Milliseconds since device boot |
| `light_adc` | integer 0–4095 | Filtered LDR reading (higher = darker) |
| `environment` | `"DARK"` / `"BRIGHT"` | Hysteresis classification |
| `motion` | boolean | PIR state after faults |
| `requested_brightness_pct` | number 0–100 | Brightness requested by the control rules |
| `actual_brightness_pct` | number 0–100 | Brightness actually delivered (0 on lamp failure) |
| `expected_power_w` | number 0–50 | Power for the requested brightness |
| `actual_power_w` | number 0–75 | Power actually drawn (up to 1.5× when faulty) |
| `faults` | object of booleans | Active fault flags |

`src/validator.py` rejects any payload with missing fields, wrong types,
non-finite numbers, out-of-range values, or incomplete fault objects.

## Data storage

Accepted telemetry is stored in `data/telemetry.db` (created on first gateway
start, excluded from git).

| Table | Purpose |
| --- | --- |
| `telemetry` | One row per accepted message, including the raw JSON payload |
| `device_sessions` | Per `(device_id, boot_id)` cursor: last sequence and timestamp |
| `ingestion_events` | Reliability events: `NEW_SESSION`, `RESTART`, `GAP`, `DUPLICATE`, `OUT_OF_ORDER` |

`process_telemetry()` performs the session update, event recording and
telemetry insert inside a single transaction, so a crash cannot leave the
reliability state and the stored data out of sync.

Example query:

```bash
python -c "import sqlite3; c=sqlite3.connect('data/telemetry.db'); print(c.execute('select event_type, count(*) from ingestion_events group by 1').fetchall())"
```

## Reliability tracking

- A new `(device_id, boot_id)` pair starts a session: `NEW_SESSION`, or
  `RESTART` if the device has already been seen with another boot id.
- `sequence == last_sequence` → `DUPLICATE` (stored as an event, not as telemetry).
- `sequence < last_sequence` → `OUT_OF_ORDER` (rejected).
- `sequence > last_sequence + 1` → `GAP` with the number of missing messages
  (the latest message is still stored).
- Message replays and reordering caused by prolonged uptime are therefore
  visible without ever losing the raw payload of accepted data.

## Fault injection

**Firmware (`wokwi/sketch.ino`)** — toggle the booleans near the top of the file:

```cpp
bool lampFailure  = false;  // lamp delivers 0 % brightness
bool abnormalPower = false; // actual power × 1.5
bool ldrFailure   = false;  // LDR stuck at a fixed ADC value
bool pirStuckHigh = false;  // PIR always reports motion
bool pirStuckLow  = false;  // PIR never reports motion
```

**Python simulator** — either call the API directly:

```python
from src.simulation.fleet import FleetSimulator

fleet = FleetSimulator(seed=2026)
fleet.set_fault("lamp-04", "abnormal_power", True)
fleet.clear_faults("lamp-04")
```

or run `python tests/test_fleet.py` for a demonstration. `pir_stuck_high` and
`pir_stuck_low` are mutually exclusive; activating both raises
`FaultConflictError`.

## Dashboard

A Streamlit monitoring dashboard (fleet status, alerts, per-lamp charts, reliability, model metrics).

```bash
pip install -r requirements.txt
streamlit run dashboard/app.py
```

- **Replay mode** (default, offline): streams `datasets/lighting_final_dataset.csv` with a playhead slider and Play/Pause. On every refresh the hybrid detector (`models/hybrid_detector.joblib`) scores only the trailing 3 hours per lamp. Use **Jump to incident** to land on a known fault episode (e.g. lamp-09 stuck LDR, 24 Nov 18:00).
- **Live mode**: reads `data/telemetry.db` written by the gateway, including the reliability panel (`ingestion_events`).
- The dataset and model are not committed; generate them with `generate_dataset.py` and the notebook. Missing files produce an on-screen message.
- Theme: `.streamlit/config.toml` and `dashboard/theme.py`.

## Tests

The `tests/` files are executable self-checks and demos. They rely on imports
from the project root, so either install `pytest`:

```bash
pip install pytest
python -m pytest tests -q
```

or run them directly with the root on `PYTHONPATH`:

```bash
# Windows
$env:PYTHONPATH="."; python tests/test_virtual_lamp.py
$env:PYTHONPATH="."; python tests/test_validator.py

# Linux / macOS
PYTHONPATH=. python tests/test_virtual_lamp.py
PYTHONPATH=. python tests/test_validator.py
```

`test_virtual_lamp.py` verifies the telemetry contract, hysteresis boundaries,
day/night behaviour, reproducibility and reboot semantics.
`test_validator.py` checks that malformed payloads are rejected.

## Security

The project adds a security layer on top of the original design (details and limitations: [SECURITY.md](SECURITY.md)).

| Mechanism | What it does |
|---|---|
| Device authentication | Every telemetry message carries an HMAC-SHA256 signature made with a per-device key; the gateway rejects unsigned, forged, tampered, spoofed-topic and revoked messages |
| MQTT over TLS | Certificate and hostname verification are always on (default port 8883) |
| Private broker option | `deploy/mosquitto/`: username/password per role and topic ACLs, no anonymous access |
| Dashboard | HTTPS launcher and a login with a scrypt-hashed password and lockout |
| Data protection | Secrets only in `.env`, log redaction, input/size/rate limits, audit table of rejected messages |
| Privacy | Data minimisation, 30-day retention with a purge command |

> The default public broker (`broker.emqx.io`) is encrypted by TLS but **not access controlled**. Use the private Mosquitto broker for real access control.

### Setup from scratch

```bash
python -m venv .venv
# Windows (PowerShell):  .venv\Scripts\Activate.ps1
# Linux / macOS:         source .venv/bin/activate
pip install -r requirements.txt

# 1. Generate .env with random secrets and a hashed dashboard password
python scripts/security_setup.py init-env            # add --local-broker for a private Mosquitto

# 2. Development TLS certificates (certs/ is git-ignored)
python scripts/generate_dev_certs.py
```

**Option A, public broker (default).** Nothing else to configure.

**Option B, private Mosquitto broker** (install Mosquitto from https://mosquitto.org/download/):

```bash
python scripts/security_setup.py init-env --local-broker --force
python scripts/security_setup.py mosquitto-passwd
mosquitto -c deploy/mosquitto/mosquitto.conf          # run from the project root
```

On Linux, Mosquitto drops privileges and must be able to read `certs/server.key`.

### Run

```bash
python -m src.gateway                  # terminal 1
python fleet_publisher.py              # terminal 2 (signs every message)
python scripts/run_dashboard.py        # terminal 3: https://localhost:8501
```

The browser warns about the development certificate until you trust `certs/ca.crt`.
Dashboard login: user `admin` (or `DASHBOARD_USER`) and the password chosen in `init-env`.

**ESP32 / Wokwi:** print the device key with `python scripts/security_setup.py device-key lamp-01` and paste it locally into `DEVICE_KEY_HEX` in `wokwi/sketch.ino` (never commit it). The sketch change has not been run in Wokwi; see SECURITY.md.

### Run the security tests

```bash
python -m pytest tests/test_security.py tests/test_gateway_security.py tests/test_dashboard_auth.py
python -m pytest tests/test_mqtt_tls_integration.py   # needs Mosquitto installed, otherwise skipped
python -m pytest                                       # whole suite
```

### Verify manually

```bash
# Unsigned message must be rejected (gateway log: REJECTED ... missing_or_malformed_signature)
mosquitto_pub -h localhost -p 8883 --cafile certs/ca.crt -u fleet-publisher -P <MQTT_PUBLISHER_PASSWORD> \
  -t lighting/v1/constantine-lab-7f3a/lamp-02/telemetry -m '{"device_id":"lamp-02"}'
# Anonymous connection must be refused
mosquitto_pub -h localhost -p 8883 --cafile certs/ca.crt -t lighting/v1/constantine-lab-7f3a/lamp-02/telemetry -m x
# Audit trail of rejected messages
python -c "import sqlite3; print(sqlite3.connect('data/telemetry.db').execute('select * from security_events').fetchall())"
# Dashboard certificate check
curl --cacert certs/ca.crt https://localhost:8501/_stcore/health
```

### Data retention

```bash
python scripts/security_setup.py purge            # deletes rows older than DATA_RETENTION_DAYS (default 30)
```

## Configuration and secrets

- `.env` holds local credentials (broker settings, device master key, dashboard
  password hash, optional ThingSpeak write key) and is **ignored by git**; generate it with
  `python scripts/security_setup.py init-env`.
- `.env.example` documents the expected variables with placeholder values.
- Databases (`*.db`), logs, virtual environments and editor settings are also
  ignored.
- Never commit real API keys. If a key is exposed, rotate it immediately.

## Notes and limitations

- This is a **simulation-first prototype**: there is no physical lamp, power
  meter or calibrated lux sensor.
- Pedestrian activity is a synthetic assumption, not measured traffic.
- Power values are derived from brightness with a linear model.
- The public broker has no authentication or persistence guarantees; use a
  private broker with TLS for anything beyond a lab demo.
- Configuration constants (broker, topics, client ids) are duplicated across
  scripts and should eventually move into a single shared configuration module.
