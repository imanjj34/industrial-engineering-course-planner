"""Run the app so other devices on the same network can open it, over HTTPS.

The admin password and uploaded transcripts must not travel over plain HTTP on
a shared network, so this script serves HTTPS only, with a self-signed
certificate made for this machine's addresses. Browsers show a one-time
warning for a self-signed certificate; that is expected on a LAN.

    pip install -r requirements-lan.txt
    python scripts/run_lan.py            # https://<this-pc-ip>:8443

This is for testing and small LAN use. For the internet use Gunicorn + Nginx
(deploy/nginx) with a real certificate.
"""

import datetime
import ipaddress
import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CERT_DIR = Path(__file__).resolve().parent.parent / "instance" / "lan-cert"


def lan_addresses():
    """IPv4 addresses of this machine that other devices can reach."""
    found = set()
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))        # UDP: no packet is sent
        found.add(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    return sorted(address for address in found if not address.startswith("127."))


def ensure_certificate(addresses):
    """Create (or reuse) a self-signed certificate valid for localhost + LAN IPs."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    cert_path, key_path, names_path = CERT_DIR / "cert.pem", CERT_DIR / "key.pem", CERT_DIR / "names.txt"
    names = ",".join(["localhost", "127.0.0.1", *addresses])
    if cert_path.exists() and key_path.exists() and names_path.exists() and names_path.read_text() == names:
        return cert_path, key_path

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "course-planner-lan")])
    alt_names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    alt_names += [x509.IPAddress(ipaddress.ip_address(address)) for address in addresses]
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    names_path.write_text(names)
    return cert_path, key_path


def main():
    from app import create_app

    port = int(os.environ.get("PORT", 8443))
    addresses = lan_addresses()
    cert_path, key_path = ensure_certificate(addresses)
    application = create_app(
        {"SESSION_COOKIE_SECURE": True, "FORCE_HTTPS": True, "HSTS_SECONDS": 0}
    )

    print("\nبرنامه روی شبکه محلی در دسترس است (فقط HTTPS):")
    for address in addresses or ["<آدرس-این-کامپیوتر>"]:
        print(f"  https://{address}:{port}")
    print(f"  https://localhost:{port}   (روی همین کامپیوتر)")
    print("\nنکته‌ها:")
    print("  - مرورگر برای گواهی خودامضا یک‌بار هشدار می‌دهد: «ادامه» را بزنید.")
    print(f"  - اگر دستگاه‌های دیگر وصل نمی‌شوند، فایروال ویندوز را باز کنید (PowerShell با دسترسی Administrator):")
    print(f'    netsh advfirewall firewall add rule name="Course planner" dir=in action=allow protocol=TCP localport={port}')
    print("  - برای توقف: Ctrl+C\n")

    application.run(host="0.0.0.0", port=port, ssl_context=(str(cert_path), str(key_path)), threaded=True)


if __name__ == "__main__":
    main()
