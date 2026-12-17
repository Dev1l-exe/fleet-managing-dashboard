"""Create the local CA and server certificate for the dashboard's HTTPS listener.

Run once from the backend directory:

    python -m app.scripts.make_certs

Then trust ``data/tls/fleet-ca.crt`` on every device that opens the dashboard.
Only viewing devices need the CA; the managed stations are reached over SSH and
are unaffected.

The server certificate covers loopback, the machine hostname, ``fleet.local``
and the current LAN address, so both the tray's local health probe and LAN
browsers validate cleanly. If the dashboard's address changes, re-run with
``--force``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import os
import socket
import subprocess
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_DAYS = 3650
# Browsers cap certificates chaining to a locally trusted root at 398 days.
SERVER_DAYS = 397

CA_CERT_NAME = "fleet-ca.crt"
CA_KEY_NAME = "fleet-ca.key"
SERVER_CERT_NAME = "fleet-server.crt"
SERVER_KEY_NAME = "fleet-server.key"


def lan_ip() -> str | None:
    """Best-effort LAN address of this machine (no packets are sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return None


def _san_entries(extra_hosts: list[str]) -> list[x509.GeneralName]:
    entries: list[x509.GeneralName] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        value = value.strip()
        if not value or value in seen:
            return
        try:
            entries.append(x509.IPAddress(ipaddress.ip_address(value)))
        except ValueError:
            entries.append(x509.DNSName(value))
        seen.add(value)

    add("localhost")
    add("fleet.local")
    add(socket.gethostname())
    add("127.0.0.1")
    add("::1")
    address = lan_ip()
    if address:
        add(address)
    for host in extra_hosts:
        add(host)
    return entries


def _name(common_name: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Fleet Dashboard"),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )


def _write_private_key(path: Path, key: rsa.RSAPrivateKey) -> None:
    path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    _harden(path)


def _write_certificate(path: Path, cert: x509.Certificate) -> None:
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def _harden(path: Path) -> None:
    """Keep the private key readable only by the service account."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if os.name != "nt":
        return
    grants = ["*S-1-5-18:F"]  # SYSTEM
    user = os.environ.get("USERNAME")
    if user:
        grants.insert(0, f"{user}:F")
    args = ["icacls", str(path), "/inheritance:r"]
    for grant in grants:
        args.extend(["/grant:r", grant])
    subprocess.run(args, capture_output=True, check=False)


def build_certificates(
    out_dir: Path,
    extra_hosts: list[str] | None = None,
    force: bool = False,
    ca_days: int = CA_DAYS,
    server_days: int = SERVER_DAYS,
) -> dict[str, Path]:
    """Create the CA and server certificate, returning their paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "ca_cert": out_dir / CA_CERT_NAME,
        "ca_key": out_dir / CA_KEY_NAME,
        "server_cert": out_dir / SERVER_CERT_NAME,
        "server_key": out_dir / SERVER_KEY_NAME,
    }
    if not force and all(path.exists() for path in paths.values()):
        return paths

    now = dt.datetime.now(dt.timezone.utc)
    not_before = now - dt.timedelta(hours=1)
    ca_not_after = now + dt.timedelta(days=ca_days)
    server_not_after = now + dt.timedelta(days=server_days)

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    ca_subject = _name("Fleet Dashboard Local CA")
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_subject)
        .issuer_name(ca_subject)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(ca_not_after)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )

    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(_name(socket.gethostname() or "fleet-dashboard"))
        .issuer_name(ca_subject)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(server_not_after)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .add_extension(
            x509.SubjectAlternativeName(_san_entries(extra_hosts or [])), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    _write_certificate(paths["ca_cert"], ca_cert)
    _write_private_key(paths["ca_key"], ca_key)
    _write_certificate(paths["server_cert"], server_cert)
    _write_private_key(paths["server_key"], server_key)
    return paths


def _fingerprint(cert_path: Path) -> str:
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    digest = cert.fingerprint(hashes.SHA256()).hex().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parents[2] / "data" / "tls"),
        help="output directory (default: backend/data/tls)",
    )
    parser.add_argument(
        "--host",
        action="append",
        default=[],
        help="extra hostname or IP to include (repeatable)",
    )
    parser.add_argument("--force", action="store_true", help="overwrite existing files")
    args = parser.parse_args(argv)

    paths = build_certificates(Path(args.out), args.host, force=args.force)
    print(f"CA certificate : {paths['ca_cert']}")
    print(f"CA key         : {paths['ca_key']}")
    print(f"Server cert    : {paths['server_cert']}")
    print(f"Server key     : {paths['server_key']}")
    print(f"CA SHA-256     : {_fingerprint(paths['ca_cert'])}")
    print()
    print("Trust the CA on each device that opens the dashboard:")
    print(f'  certutil -addstore -f Root "{paths["ca_cert"]}"   (elevated Windows)')
    print("Then set TLS_ENABLED=true in backend/.env and restart the dashboard.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
