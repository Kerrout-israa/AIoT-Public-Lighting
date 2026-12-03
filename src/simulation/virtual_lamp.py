"""Virtual street-lamp simulator for the AI-Powered Intelligent Public Lighting System.

A ``VirtualLamp`` reproduces the behaviour of the ESP32/Wokwi ``lamp-01`` firmware
(LDR + PIR sensing, hysteresis, deterministic lighting rules, fault injection,
simulated power) and emits telemetry in exactly the existing JSON contract.

This module contains NO networking, database or AI code. A lamp is driven by
simulated wall-clock datetimes, so the same class can feed an MQTT publisher
(live fleet) or a loop that writes historical data (offline generation).

Honesty notes
-------------
* Pedestrian activity is a *synthetic, configurable assumption*. It is NOT
  measured pedestrian behaviour.
* Power values are *simulated* from brightness (linear model). The project has
  no physical power sensor.
* The lux -> ADC conversion is an approximation of the Wokwi LDR, controlled by
  the ``LDR_*`` constants below; recalibrate them against the real Wokwi circuit
  if needed.
"""

from __future__ import annotations

import math
import random
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from types import MappingProxyType
from typing import Any, Final

# --------------------------------------------------------------------------- #
# Constants matching the ESP32 firmware / telemetry contract
# --------------------------------------------------------------------------- #
ADC_MAX: Final[int] = 4095
LDR_NUM_SAMPLES: Final[int] = 5
DARK_THRESHOLD: Final[int] = 2200    # ADC >= this  -> DARK
BRIGHT_THRESHOLD: Final[int] = 1800  # ADC <= this  -> BRIGHT (in between: keep previous)
ENV_DARK: Final[str] = "DARK"
ENV_BRIGHT: Final[str] = "BRIGHT"

BRIGHTNESS_BRIGHT: Final[int] = 0
BRIGHTNESS_DARK_IDLE: Final[int] = 30
BRIGHTNESS_DARK_MOTION: Final[int] = 100

RATED_POWER_W: Final[float] = 50.0
ABNORMAL_POWER_FACTOR: Final[float] = 1.5
DEFAULT_LDR_STUCK_ADC: Final[int] = 2500

FAULT_NAMES: Final[tuple[str, ...]] = (
    "lamp", "abnormal_power", "ldr", "pir_stuck_high", "pir_stuck_low",
)

# --------------------------------------------------------------------------- #
# Environment model constants (approximations, see module docstring)
# --------------------------------------------------------------------------- #
# Wokwi-style LDR: R = RL10 * (10 / lux)^gamma, read through a divider so that
# MORE light -> LOWER ADC. With these values the 2200/1800 thresholds fall at
# roughly 80 lux / 140 lux, i.e. street-lighting-relevant dusk levels.
LDR_RL10_OHM: Final[float] = 50_000.0
LDR_GAMMA: Final[float] = 0.7
LDR_FIXED_OHM: Final[float] = 10_000.0
LDR_ADC_NOISE_SD: Final[float] = 8.0   # ADC counts of sensor noise

_CLEAR_SUNRISE_LOG_LUX: Final[float] = 2.6   # ~400 lux at sunrise/sunset
_CLEAR_NOON_SLOPE: Final[float] = 2.18       # reaches ~60 000 lux at solar noon
_TWILIGHT_SLOPE: Final[float] = 17.0         # ~4 decades/hour drop after sunset
_NIGHT_FLOOR_LUX: Final[float] = 0.1         # dark-sky floor (no street lamps)
_CLOUD_MAX_ATTENUATION: Final[float] = 0.8   # cloud_cover=1 -> 20 % of clear-sky lux

# --------------------------------------------------------------------------- #
# Pedestrian model constants
# --------------------------------------------------------------------------- #
_MAX_DWELL_S: Final[float] = 60.0   # longest time one pedestrian keeps the PIR active
_DWELL_MIN_S: Final[float] = 5.0
_DWELL_EXTRA_MEAN_S: Final[float] = 10.0
_BURST_TAU_S: Final[float] = 1200.0  # persistence of busy/quiet spells (~20 min)
_BURST_SIGMA: Final[float] = 0.6
_DAY_SCALE_SIGMA: Final[float] = 0.25
_DAY_SHIFT_SD_H: Final[float] = 0.3


class LocationType(str, Enum):
    """Supported lamp locations; each has its own activity profile."""

    RESIDENTIAL = "residential"
    COMMERCIAL = "commercial"
    UNIVERSITY = "university"
    MAIN_ROAD = "main_road"


class FaultConflictError(ValueError):
    """Raised when both PIR stuck-high and stuck-low would be active."""


@dataclass(frozen=True)
class SimulationSnapshot:
    """Internal ground truth of the last sample. NOT part of the telemetry schema."""

    ambient_lux: float
    pedestrian_rate_per_min: float
    true_motion: bool  # real pedestrian presence, before PIR faults
    unfaulted_light_adc: int


# --------------------------------------------------------------------------- #
# Pure helper functions (easy to test and reuse)
# --------------------------------------------------------------------------- #
def classify_environment(adc: int, previous: str) -> str:
    """Hysteresis classifier identical to the firmware rule.

    ADC >= DARK_THRESHOLD -> DARK; ADC <= BRIGHT_THRESHOLD -> BRIGHT;
    otherwise the previous state is kept.
    """
    if adc >= DARK_THRESHOLD:
        return ENV_DARK
    if adc <= BRIGHT_THRESHOLD:
        return ENV_BRIGHT
    return previous


def requested_brightness(environment: str, motion: bool) -> int:
    """Deterministic safety rules, applied in firmware order."""
    if environment == ENV_BRIGHT:
        return BRIGHTNESS_BRIGHT
    return BRIGHTNESS_DARK_MOTION if motion else BRIGHTNESS_DARK_IDLE


def _solar_index(hour: float, sunrise: float, sunset: float) -> float:
    """Smooth day/night index: 0 at sunrise/sunset, +1 at noon, -1 at midnight."""
    day_len = sunset - sunrise
    if sunrise <= hour < sunset:
        return math.sin(math.pi * (hour - sunrise) / day_len)
    since_sunset = (hour - sunset) % 24.0
    return -math.sin(math.pi * since_sunset / (24.0 - day_len))


def ambient_lux(hour: float, sunrise: float, sunset: float, cloud_cover: float) -> float:
    """Approximate outdoor illuminance (lux) for a time of day.

    Log-lux is linear in the solar index: gentle rise through morning, a steep
    twilight (no step at sunrise/sunset), then a dark-sky floor at night.
    Cloud cover scales the daylight part only.
    """
    x = _solar_index(hour, sunrise, sunset)
    slope = _CLEAR_NOON_SLOPE if x >= 0 else _TWILIGHT_SLOPE
    clear_lux = 10.0 ** (_CLEAR_SUNRISE_LOG_LUX + slope * x)
    cloud_factor = 1.0 - _CLOUD_MAX_ATTENUATION * cloud_cover
    return clear_lux * cloud_factor + _NIGHT_FLOOR_LUX


def lux_to_adc(lux: float, noise_counts: float = 0.0) -> int:
    """Convert lux to an inverse-behaving ESP32 ADC reading (0..4095)."""
    lux = max(lux, 0.01)
    r_ldr = LDR_RL10_OHM * (10.0 / lux) ** LDR_GAMMA
    adc = ADC_MAX * r_ldr / (r_ldr + LDR_FIXED_OHM) + noise_counts
    return int(round(min(max(adc, 0.0), float(ADC_MAX))))


@dataclass(frozen=True)
class _Bump:
    center_h: float
    width_h: float
    amplitude: float  # pedestrians per minute at the peak


@dataclass(frozen=True)
class ActivityProfile:
    """Mean pedestrian arrival rate (per minute) as a function of hour of day."""

    base: float
    bumps: tuple[_Bump, ...]

    def rate(self, hour: float) -> float:
        total = self.base
        for b in self.bumps:
            for wrap in (-24.0, 0.0, 24.0):  # wrap around midnight
                z = (hour - b.center_h + wrap) / b.width_h
                total += b.amplitude * math.exp(-0.5 * z * z)
        return total


def _p(base: float, *bumps: tuple[float, float, float]) -> ActivityProfile:
    return ActivityProfile(base, tuple(_Bump(*b) for b in bumps))


# (weekday profile, weekend profile). Synthetic assumptions, not measurements.
_PROFILES: Final = MappingProxyType({
    LocationType.RESIDENTIAL: (
        _p(0.03, (7.5, 1.0, 0.6), (13.0, 1.5, 0.2), (18.5, 1.8, 1.1), (21.0, 1.2, 0.4)),
        _p(0.04, (10.5, 2.0, 0.5), (17.5, 2.5, 0.9), (21.0, 1.5, 0.5)),
    ),
    LocationType.COMMERCIAL: (
        _p(0.04, (10.0, 1.5, 1.0), (13.0, 2.0, 1.6), (17.5, 1.5, 1.2), (20.0, 1.2, 0.5)),
        _p(0.04, (11.0, 2.0, 0.7), (15.0, 2.5, 1.4), (20.0, 1.5, 1.0)),
    ),
    LocationType.UNIVERSITY: (
        _p(0.02, (8.0, 0.8, 2.0), (12.0, 0.9, 1.5), (15.5, 1.0, 1.9), (19.0, 1.0, 0.3)),
        _p(0.02, (13.0, 3.0, 0.35)),
    ),
    LocationType.MAIN_ROAD: (
        _p(0.15, (8.0, 1.2, 1.3), (13.0, 2.5, 0.5), (17.5, 1.5, 1.5), (21.0, 2.0, 0.4)),
        _p(0.12, (13.0, 4.0, 0.8), (19.0, 2.5, 0.7)),
    ),
})


class _OrnsteinUhlenbeck:
    """Mean-zero AR(1)/OU process with exact update for any time step."""

    def __init__(self, rng: random.Random, tau_s: float, sigma: float) -> None:
        self._rng, self._tau, self._sigma = rng, tau_s, sigma
        self.value = rng.gauss(0.0, sigma)  # start in the stationary distribution

    def step(self, dt_s: float) -> float:
        if dt_s > 0:
            decay = math.exp(-dt_s / self._tau)
            noise = self._sigma * math.sqrt(1.0 - decay * decay) * self._rng.gauss(0.0, 1.0)
            self.value = self.value * decay + noise
        return self.value


def _poisson(rng: random.Random, mean: float) -> int:
    if mean <= 0:
        return 0
    if mean > 30:
        return max(0, round(rng.gauss(mean, math.sqrt(mean))))
    limit, k, p = math.exp(-mean), 0, rng.random()
    while p > limit:  # Knuth
        k += 1
        p *= rng.random()
    return k


def _hour_of_day(ts: datetime) -> float:
    return ts.hour + ts.minute / 60.0 + ts.second / 3600.0 + ts.microsecond / 3.6e9


# --------------------------------------------------------------------------- #
# Virtual lamp
# --------------------------------------------------------------------------- #
class VirtualLamp:
    """One independent simulated street lamp.

    Drive it with ``generate_telemetry(timestamp)`` where ``timestamp`` is the
    simulated wall-clock ``datetime`` (non-decreasing). The wall clock decides
    daylight, weekday/weekend and pedestrian profile; ``timestamp_ms`` in the
    message is the elapsed time since the lamp's (re)boot.

    All randomness comes from independent streams derived from
    ``(seed, device_id)``; faults never consume random numbers, so toggling a
    fault does not change the underlying environment or activity.
    """

    def __init__(
        self,
        device_id: str,
        location_type: LocationType | str = LocationType.RESIDENTIAL,
        *,
        seed: int | None = None,
        cloud_cover: float = 0.0,
        sunrise_hour: float = 6.5,
        sunset_hour: float = 18.5,
        ldr_stuck_adc: int = DEFAULT_LDR_STUCK_ADC,
        weekend_days: Iterable[int] = (4, 5),
        activity_scale: float = 1.0,
        start_time: datetime | None = None,
    ) -> None:
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id must be a non-empty string")
        try:
            self._location = LocationType(location_type)
        except ValueError:
            valid = [m.value for m in LocationType]
            raise ValueError(f"Unknown location_type {location_type!r}; valid: {valid}") from None
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise TypeError("seed must be an int or None")
        if not 0.0 < sunrise_hour < sunset_hour < 24.0:
            raise ValueError("require 0 < sunrise_hour < sunset_hour < 24")
        if isinstance(ldr_stuck_adc, bool) or not isinstance(ldr_stuck_adc, int) \
                or not 0 <= ldr_stuck_adc <= ADC_MAX:
            raise ValueError(f"ldr_stuck_adc must be an int in 0..{ADC_MAX}")
        if activity_scale < 0:
            raise ValueError("activity_scale must be >= 0")
        weekend = frozenset(weekend_days)
        if not weekend <= set(range(7)):
            raise ValueError("weekend_days must contain ints 0 (Mon) .. 6 (Sun)")

        self._device_id = device_id
        self.seed = seed if seed is not None else secrets.randbits(32)
        self.sunrise_hour, self.sunset_hour = sunrise_hour, sunset_hour
        self.ldr_stuck_adc = ldr_stuck_adc
        self.weekend_days = weekend
        self.activity_scale = activity_scale
        self.cloud_cover = cloud_cover  # validated by the property setter

        self._boot_rng = self._stream("boot")
        self._env_rng = self._stream("env")
        self._act_rng = self._stream("activity")
        self._cloud_ou = _OrnsteinUhlenbeck(self._stream("cloud"), tau_s=300.0, sigma=1.0)
        self._burst_ou = _OrnsteinUhlenbeck(self._act_rng, _BURST_TAU_S, _BURST_SIGMA)

        self._faults: dict[str, bool] = {name: False for name in FAULT_NAMES}
        self._origin: datetime | None = start_time   # fixed time reference
        self._boot_time: datetime | None = start_time
        self._last_ts: datetime | None = None
        self._last_s: float | None = None
        self._presence_until: float = float("-inf")
        self._day_cache: tuple[date, float, float] | None = None
        self._environment = ENV_DARK  # firmware-safe initial state
        self._sequence = 0
        self._boot_id = self._boot_rng.randrange(1, 2**31 - 1)
        self.last_snapshot: SimulationSnapshot | None = None

    # ------------------------------------------------------------------ #
    # Properties
    # ------------------------------------------------------------------ #
    @property
    def device_id(self) -> str:
        return self._device_id

    @property
    def location_type(self) -> LocationType:
        return self._location

    @property
    def boot_id(self) -> int:
        return self._boot_id

    @property
    def sequence(self) -> int:
        """Sequence number of the last generated message (0 before the first)."""
        return self._sequence

    @property
    def cloud_cover(self) -> float:
        return self._cloud_cover

    @cloud_cover.setter
    def cloud_cover(self, value: float) -> None:
        if not 0.0 <= value <= 1.0:
            raise ValueError("cloud_cover must be between 0.0 (clear) and 1.0 (overcast)")
        self._cloud_cover = float(value)

    @property
    def faults(self) -> dict[str, bool]:
        """Copy of the current fault states."""
        return dict(self._faults)

    # ------------------------------------------------------------------ #
    # Fault injection and restart
    # ------------------------------------------------------------------ #
    def set_fault(self, name: str, active: bool = True) -> None:
        """Activate or deactivate one fault. PIR stuck-high/low are mutually exclusive."""
        if name not in self._faults:
            raise ValueError(f"Unknown fault {name!r}; valid: {list(FAULT_NAMES)}")
        if not isinstance(active, bool):
            raise TypeError("active must be a bool")
        if active:
            other = {"pir_stuck_high": "pir_stuck_low", "pir_stuck_low": "pir_stuck_high"}.get(name)
            if other and self._faults[other]:
                raise FaultConflictError(
                    f"Cannot activate {name!r} while {other!r} is active; clear it first"
                )
        self._faults[name] = active

    def clear_faults(self) -> None:
        """Deactivate all faults."""
        for name in self._faults:
            self._faults[name] = False

    def restart(self) -> int:
        """Simulate a reboot: new boot_id, sequence and uptime reset, hysteresis reset.

        Faults model physical hardware state and persist across a restart.
        The surrounding world (daylight, pedestrians) is unaffected.
        """
        old = self._boot_id
        while self._boot_id == old:
            self._boot_id = self._boot_rng.randrange(1, 2**31 - 1)
        self._sequence = 0
        self._boot_time = None  # next sample defines t = 0
        self._environment = ENV_DARK
        return self._boot_id

    # ------------------------------------------------------------------ #
    # Telemetry
    # ------------------------------------------------------------------ #
    def generate_telemetry(self, timestamp: datetime) -> dict[str, Any]:
        """Advance the simulation and return one telemetry dict."""
        telemetry, _ = self.generate_sample(timestamp)
        return telemetry

    def generate_sample(
        self,
        timestamp: datetime,
    ) -> tuple[dict[str, Any], SimulationSnapshot]:
        """Advance the simulation and return telemetry with its ground truth."""
        if not isinstance(timestamp, datetime):
            raise TypeError("timestamp must be a datetime")
        if self._origin is None:
            self._origin = timestamp
        if timestamp < self._origin or (self._last_ts is not None and timestamp < self._last_ts):
            raise ValueError("timestamps must be non-decreasing (and not before start_time)")
        if self._boot_time is None:
            self._boot_time = timestamp

        now_s = (timestamp - self._origin).total_seconds()
        dt_s = 0.0 if self._last_s is None else now_s - self._last_s

        # World: ambient light and pedestrians (random draws are fault-independent).
        lux = self._ambient_lux(timestamp, dt_s)
        sensor_adc = sum(
            lux_to_adc(lux, self._env_rng.gauss(0.0, LDR_ADC_NOISE_SD))
            for _ in range(LDR_NUM_SAMPLES)
        ) // LDR_NUM_SAMPLES
        rate, true_motion = self._step_pedestrians(timestamp, now_s, dt_s)

        # Sensors with faults applied.
        adc = self.ldr_stuck_adc if self._faults["ldr"] else sensor_adc
        if self._faults["pir_stuck_high"]:
            motion = True
        elif self._faults["pir_stuck_low"]:
            motion = False
        else:
            motion = true_motion

        # Firmware logic.
        self._environment = classify_environment(adc, self._environment)
        requested = requested_brightness(self._environment, motion)
        actual = 0 if self._faults["lamp"] else requested

        # Simulated power (linear model; no physical power sensor exists).
        expected_power = requested / 100.0 * RATED_POWER_W
        actual_power = actual / 100.0 * RATED_POWER_W
        if self._faults["abnormal_power"]:
            actual_power *= ABNORMAL_POWER_FACTOR

        self._sequence += 1
        self._last_ts, self._last_s = timestamp, now_s
        snapshot = SimulationSnapshot(lux, rate, true_motion, sensor_adc)
        self.last_snapshot = snapshot
        telemetry = {
            "device_id": self._device_id,
            "boot_id": self._boot_id,
            "sequence": self._sequence,
            "timestamp_ms": round((timestamp - self._boot_time).total_seconds() * 1000),
            "light_adc": adc,
            "environment": self._environment,
            "motion": motion,
            "requested_brightness_pct": requested,
            "actual_brightness_pct": actual,
            "expected_power_w": round(expected_power, 3),
            "actual_power_w": round(actual_power, 3),
            "faults": dict(self._faults),
        }
        return telemetry, snapshot

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _stream(self, purpose: str, *extra: object) -> random.Random:
        """Independent, reproducible RNG derived from (seed, device_id, purpose)."""
        key = "|".join(str(p) for p in (self.seed, self._device_id, purpose, *extra))
        return random.Random(key)  # str seeds are hashed deterministically (SHA-512)

    def _ambient_lux(self, ts: datetime, dt_s: float) -> float:
        base = ambient_lux(_hour_of_day(ts), self.sunrise_hour, self.sunset_hour, self._cloud_cover)
        # Passing-cloud flicker in log10(lux); larger when cloudier.
        flicker_decades = self._cloud_ou.step(dt_s) * (0.03 + 0.12 * self._cloud_cover)
        return base * 10.0 ** flicker_decades

    def _day_params(self, day: date) -> tuple[float, float]:
        """Per-calendar-day activity scale and peak-time shift (order-independent)."""
        if self._day_cache is None or self._day_cache[0] != day:
            rng = self._stream("day", day.toordinal())
            scale = math.exp(rng.gauss(0.0, _DAY_SCALE_SIGMA))
            shift = max(-0.75, min(0.75, rng.gauss(0.0, _DAY_SHIFT_SD_H)))
            self._day_cache = (day, scale, shift)
        return self._day_cache[1], self._day_cache[2]

    def _step_pedestrians(self, ts: datetime, now_s: float, dt_s: float) -> tuple[float, bool]:
        """Pedestrian arrivals as a Poisson process with a slowly varying rate.

        rate = profile(hour) x day factor x persistent burst factor. Each arrival
        keeps the PIR active for a short dwell time, so motion comes in
        clusters that follow busy/quiet spells instead of coin flips.
        Only arrivals within the last _MAX_DWELL_S can still be active, so only
        that window is simulated, whatever the time step.
        """
        day_scale, shift = self._day_params(ts.date())
        burst = math.exp(self._burst_ou.step(dt_s) - 0.5 * _BURST_SIGMA ** 2)
        weekend = ts.weekday() in self.weekend_days
        profile = _PROFILES[self._location][1 if weekend else 0]
        rate = profile.rate((_hour_of_day(ts) - shift) % 24.0) * day_scale * burst * self.activity_scale

        last_s = now_s - _MAX_DWELL_S if self._last_s is None else self._last_s
        start = max(last_s, now_s - _MAX_DWELL_S)
        for _ in range(_poisson(self._act_rng, rate / 60.0 * (now_s - start))):
            arrival = start + self._act_rng.random() * (now_s - start)
            dwell = min(_MAX_DWELL_S, _DWELL_MIN_S + self._act_rng.expovariate(1.0 / _DWELL_EXTRA_MEAN_S))
            self._presence_until = max(self._presence_until, arrival + dwell)
        return rate, now_s < self._presence_until