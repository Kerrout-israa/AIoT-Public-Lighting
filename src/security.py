"""Security primitives: message signing, password hashing, rate limiting, log hygiene.

Device authentication model
---------------------------
Every telemetry message carries an HMAC-SHA256 signature computed with a per-device key
derived from a master secret: device_key = HMAC(master, "device-key:" + device_id).
The signature covers the exact JSON text of the message and is appended as the last field,
so it works the same for Python and for ESP32 firmware (no JSON canonicalisation needed):

    body   = '{"device_id":"lamp-01",...}'
    signed = body[:-1] + ',"sig":"<hex hmac of body>"}'
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass

SIG_MARKER = ',"sig":"'
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_SIG_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------- device authentication
def parse_master_key(hex_key: str | None) -> bytes:
    if not hex_key:
        raise ValueError("DEVICE_MASTER_KEY is not set (run: python scripts/security_setup.py init-env)")
    try:
        key = bytes.fromhex(hex_key.strip())
    except ValueError as error:
        raise ValueError("DEVICE_MASTER_KEY must be hexadecimal") from error
    if len(key) < 32:
        raise ValueError("DEVICE_MASTER_KEY must be at least 32 bytes (64 hex characters)")
    return key


def derive_device_key(master: bytes, device_id: str) -> bytes:
    return hmac.new(master, b"device-key:" + device_id.encode("utf-8"), hashlib.sha256).digest()


def sign_payload(body_json: str, device_key: bytes) -> str:
    if not body_json.endswith("}"):
        raise ValueError("payload must be a JSON object string")
    sig = hmac.new(device_key, body_json.encode("utf-8"), hashlib.sha256).hexdigest()
    return body_json[:-1] + SIG_MARKER + sig + '"}'


def split_signed(raw: str) -> tuple[str | None, str | None]:
    idx = raw.rfind(SIG_MARKER)
    if idx == -1 or not raw.endswith('"}'):
        return None, None
    sig = raw[idx + len(SIG_MARKER):-2]
    if not _SIG_RE.match(sig):
        return None, None
    return raw[:idx] + "}", sig


@dataclass
class AuthResult:
    ok: bool
    reason: str = ""
    body: str | None = None
    data: dict | None = None


def verify_signed_payload(
    raw: str,
    master: bytes,
    revoked: frozenset[str] = frozenset(),
    expected_device: str | None = None,
) -> AuthResult:
    body, sig = split_signed(raw)
    if body is None:
        return AuthResult(False, "missing_or_malformed_signature")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return AuthResult(False, "invalid_json")
    device_id = data.get("device_id") if isinstance(data, dict) else None
    if not isinstance(device_id, str) or not DEVICE_ID_RE.match(device_id):
        return AuthResult(False, "invalid_device_id")
    if expected_device is not None and device_id != expected_device:
        return AuthResult(False, "topic_device_mismatch")
    if device_id in revoked:
        return AuthResult(False, "revoked_device")
    expected = hmac.new(derive_device_key(master, device_id), body.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return AuthResult(False, "bad_signature")
    return AuthResult(True, "", body, data)


# ----------------------------------------------------------------------- rate limiting
class RateLimiter:
    """Per-key token bucket with a bounded number of tracked keys."""

    def __init__(self, rate_per_sec: float, burst: int, max_keys: int = 4096) -> None:
        self.rate, self.burst, self.max_keys = rate_per_sec, burst, max_keys
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        tokens, last = self._buckets.pop(key, (float(self.burst), now))
        tokens = min(float(self.burst), tokens + (now - last) * self.rate)
        allowed = tokens >= 1.0
        self._buckets[key] = (tokens - 1.0 if allowed else tokens, now)
        while len(self._buckets) > self.max_keys:
            self._buckets.popitem(last=False)
        return allowed


# --------------------------------------------------------------------- password hashing
_SCRYPT_LOG_N, _SCRYPT_R, _SCRYPT_P = 15, 8, 1


def hash_password(password: str) -> str:
    """scrypt (memory-hard) with a random salt. Format: scrypt$logN$r$p$salt_b64$hash_b64"""
    if not password:
        raise ValueError("empty password")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**_SCRYPT_LOG_N, r=_SCRYPT_R,
                            p=_SCRYPT_P, maxmem=128 * 1024 * 1024, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_SCRYPT_LOG_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, log_n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt" or not 10 <= int(log_n) <= 20:
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(hash_b64)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=2 ** int(log_n), r=int(r), p=int(p),
                                maxmem=256 * 1024 * 1024, dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def generate_token(nbytes: int = 24) -> str:
    return secrets.token_urlsafe(nbytes)


# ------------------------------------------------------------------------ log hygiene
_secret_values: set[str] = set()
_REDACT_PATTERNS = [
    (re.compile(r'("sig"\s*:\s*")[0-9a-fA-F]+'), r"\1***"),
    (re.compile(r"(?i)\b(password|passwd|token|secret|api[_-]?key|master[_-]?key)\b(\s*[=:]\s*)(\S+)"), r"\1\2***"),
]


def register_secret(value: str | None) -> None:
    if value and len(value) >= 6:
        _secret_values.add(value)


def redact(text: str) -> str:
    for value in _secret_values:
        text = text.replace(value, "***")
    for pattern, repl in _REDACT_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def sanitize(value: object, max_len: int = 80) -> str:
    """Make attacker-controlled text safe for logs/DB (no control chars, bounded length)."""
    text = re.sub(r"[^\x20-\x7E]", "?", str(value))
    return text[:max_len]


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def configure_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for handler in logging.getLogger().handlers:
        handler.addFilter(RedactingFilter())
