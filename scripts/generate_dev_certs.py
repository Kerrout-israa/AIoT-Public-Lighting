"""Generate a LOCAL DEVELOPMENT certificate authority and server certificate.

    python scripts/generate_dev_certs.py [--host extra.dns.name ...]

Creates certs/ca.crt, certs/server.crt, certs/server.key (key is chmod 600 where supported).
The same certificate secures the dashboard (HTTPS) and a local Mosquitto broker (MQTT over TLS).
Clients verify it through MQTT_CA_CERT=certs/ca.crt. NEVER commit certs/, never use for production.
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

OUT = Path(os.getenv("AIOT_CERT_DIR") or Path(__file__).resolve().parents[1] / "certs")


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "AIoT Public Lighting (DEV)"),
                      x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", action="append", default=[], help="additional DNS name for the server cert")
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    if (OUT / "server.key").exists() and not args.force:
        raise SystemExit("certs/ already exist. Use --force to regenerate.")
    OUT.mkdir(exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(_name("AIoT DEV CA")).issuer_name(_name("AIoT DEV CA"))
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=args.days))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False,
                                       encipher_only=False, decipher_only=False), critical=True)
          .sign(ca_key, hashes.SHA256()))

    names = ["localhost", *args.host]
    san = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                                              x509.IPAddress(ipaddress.ip_address("::1"))]
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(_name("localhost")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=args.days))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))

    (OUT / "ca.crt").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (OUT / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (OUT / "server.key").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    try:
        os.chmod(OUT / "server.key", 0o600)
    except OSError:
        pass
    print(f"Created {OUT}/ca.crt, server.crt, server.key (valid for: {', '.join(names)}, 127.0.0.1, ::1)")
    print("The CA private key was discarded; regenerate with --force if you need new certificates.")


if __name__ == "__main__":
    main()
