"""Hekim / yönetici hesabı oluşturur (FG-38, VTG-28, FOG-18).

Parola ekranda görünmeden sorulur, yalnızca bcrypt özeti veri tabanına yazılır; düz metin hiçbir
yere (log, dosya, denetim kaydı) kaydedilmez.

Kullanım:
    py -3.13 -m scripts.kullanici_olustur --eposta hekim@ornek.com --ad "Ad Soyad" --rol hekim
    py -3.13 -m scripts.kullanici_olustur --liste
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.auth import ROLLER, parola_ozeti  # noqa: E402
from cardiac_twin.db_errors import ceviri  # noqa: E402
from cardiac_twin.repository import get_repository  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eposta")
    ap.add_argument("--ad", default="")
    ap.add_argument("--rol", choices=ROLLER, default="hekim")
    ap.add_argument("--liste", action="store_true", help="kayıtlı kullanıcıları listele")
    a = ap.parse_args()

    repo = get_repository()
    if not repo.available:
        print(f"Veri tabanı yok ({repo.last_error}); kullanıcı oluşturulamaz.")
        return 1
    repo.init_schema(with_index=False)

    if a.liste or not a.eposta:
        print(f"{'id':>3} {'e-posta':32s} {'rol':9s} {'ad soyad':24s} son giriş")
        for k in repo.kullanicilar():
            print(f"{k['kullanici_id']:>3} {k['eposta']:32s} {k['rol_kodu']:9s} {k['ad_soyad'][:24]:24s} "
                  f"{k['son_giris'] or '-'}")
        if not a.eposta:
            print("\nYeni hesap: --eposta ... --ad \"...\" --rol hekim|yonetici")
        return 0

    p1 = getpass.getpass("Parola (en az 8 karakter, ekranda görünmez): ")
    p2 = getpass.getpass("Parola (tekrar): ")
    if p1 != p2:
        print("Parolalar eşleşmedi.")
        return 1
    try:
        ozet = parola_ozeti(p1)
        kid = repo.kullanici_olustur(a.eposta, a.ad or a.eposta.split("@")[0], ozet, a.rol)
    except ValueError as e:
        print(f"Hata: {e}")
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"Hata: {ceviri(e).mesaj}")
        return 1
    finally:
        p1 = p2 = ""        # parolayı bellekte tutma
    print(f"Kullanıcı oluşturuldu (id={kid}, rol={a.rol}). Parola yalnızca bcrypt özeti olarak saklandı.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
