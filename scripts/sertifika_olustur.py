"""Yerel geliştirme için self-signed TLS sertifikası üretir (FOG-14: istemci-sunucu HTTPS).

Sertifika yalnızca 127.0.0.1 / localhost içindir; tarayıcı "güvenli değil" uyarısı verir, bu
beklenen durumdur (gerçek kurulumda kurum sertifikası kullanılır – K-12 kapsam notu).

Kullanım:  py -3.13 -m scripts.sertifika_olustur
Sonra:     $env:CT_HTTPS=1; py -3.13 run.py      ->  https://127.0.0.1:8765
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402


def main():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    d = settings.cert_dir
    d.mkdir(parents=True, exist_ok=True)
    crt, key = d / "localhost.crt", d / "localhost.key"

    anahtar = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ad = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
                    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Kalp Dijital Ikizi (gelistirme)")])
    simdi = dt.datetime.now(dt.timezone.utc)
    sertifika = (x509.CertificateBuilder()
                 .subject_name(ad).issuer_name(ad)
                 .public_key(anahtar.public_key())
                 .serial_number(x509.random_serial_number())
                 .not_valid_before(simdi - dt.timedelta(minutes=5))
                 .not_valid_after(simdi + dt.timedelta(days=365))
                 .add_extension(x509.SubjectAlternativeName([
                     x509.DNSName("localhost"),
                     x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                     x509.IPAddress(ipaddress.ip_address("::1"))]), critical=False)
                 .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                 .sign(anahtar, hashes.SHA256()))

    crt.write_bytes(sertifika.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(anahtar.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.TraditionalOpenSSL,
                                          serialization.NoEncryption()))
    print(f"Sertifika: {crt}\nAnahtar  : {key}\n"
          f"Çalıştırma: $env:CT_HTTPS=1; py -3.13 run.py  ->  https://{settings.host}:{settings.port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
