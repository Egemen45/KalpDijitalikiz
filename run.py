"""Kalp Dijital İkizi emülatörünü başlatır:  py -3.13 run.py   ->  http://127.0.0.1:8765

  --auth-kapali   giriş ekranını kapatır (yalnızca geliştirme/önizleme; CT_AUTH_ENABLED=0 ile aynı)
  HTTPS (FOG-14): py -3.13 -m scripts.sertifika_olustur  ve  $env:CT_HTTPS=1  ->  https://...
"""
import argparse

import uvicorn

from cardiac_twin.config import settings

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--auth-kapali", action="store_true",
                    help="kimlik doğrulamayı kapat (geliştirme kipi)")
    a = ap.parse_args()
    if a.auth_kapali:
        settings.auth_enabled = False
        import os
        os.environ["CT_AUTH_ENABLED"] = "0"          # alt süreçler/yeniden yükleme için
        print("UYARI: kimlik doğrulama KAPALI (geliştirme kipi).")

    ssl = {}
    if settings.https:
        crt, key = settings.cert_dir / "localhost.crt", settings.cert_dir / "localhost.key"
        if not (crt.exists() and key.exists()):
            raise SystemExit("CT_HTTPS=1 ama sertifika yok. Önce: py -3.13 -m scripts.sertifika_olustur")
        ssl = {"ssl_certfile": str(crt), "ssl_keyfile": str(key)}
    uvicorn.run("cardiac_twin.server:app", host=settings.host, port=settings.port, log_level="info", **ssl)
