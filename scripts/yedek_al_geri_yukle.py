"""Yedekleme ve geri yükleme testi (FOG-07, VTG-27).

1. `pg_dump -Fc` ile tam yedek alınır (backups/).
2. Geri yükleme doğrulanır:
   * Yetki varsa `kalp_dijital_ikiz_test` veritabanı oluşturulup `pg_restore` ile GERÇEK geri yükleme
     yapılır ve satır sayıları kaynakla karşılaştırılır.
   * Proje kullanıcısının CREATEDB yetkisi yoksa (bu makinedeki durum) yedek dosyası
     `pg_restore -f -` ile açılır, COPY blokları sayılarak içerik eksiksizliği doğrulanır.
     Yöneticinin tek seferlik vereceği komut ekrana yazılır.
3. Sonuç `data/yedek_raporu.json` dosyasına yazılır.

Kullanım:
    py -3.13 -m scripts.yedek_al_geri_yukle                 # yedek + doğrulama
    py -3.13 -m scripts.yedek_al_geri_yukle --geri-yukle-db kalp_dijital_ikiz_test
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.repository import get_repository  # noqa: E402

TABLOLAR = ["kaynak_hasta", "ekg_kayit", "tani", "kayit_tani", "izlem_oturumu", "ekg_parca",
            "sinyal_embedding", "dijital_ikiz", "uyari", "denetim_kaydi", "ilac", "ilac_etki",
            "ilac_senaryosu", "senaryo_parca", "hekim_karari", "kullanici", "bildirim",
            "yukleme_raporu", "sistem_ayari"]


def _pg_arac(ad: str) -> str:
    yol = shutil.which(ad)
    if yol:
        return yol
    for p in sorted(Path("C:/Program Files/PostgreSQL").glob("*/bin/" + ad + ".exe"), reverse=True):
        return str(p)
    raise SystemExit(f"{ad} bulunamadı. PostgreSQL bin dizinini PATH'e ekleyin.")


def _ortam() -> dict:
    o = dict(os.environ)
    o["PGPASSWORD"] = settings.db.password          # parola komut satırına yazılmaz
    return o


def _calistir(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, env=_ortam(), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", **kw)


def satir_sayilari(repo) -> dict:
    out = {}
    with repo.conn() as c:
        for t in TABLOLAR:
            try:
                out[t] = c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            except Exception:  # noqa: BLE001  – tablo yoksa atla
                pass
    return out


def yedek_al(repo) -> tuple[Path, float]:
    d = settings.paths.root / "backups"
    d.mkdir(exist_ok=True)
    ad = d / f"{settings.db.database}-{dt.datetime.now():%Y%m%d-%H%M%S}.dump"
    t0 = time.perf_counter()
    r = _calistir([_pg_arac("pg_dump"), "-h", settings.db.host, "-p", str(settings.db.port),
                   "-U", settings.db.user, "-d", settings.db.database, "-Fc", "-f", str(ad)])
    if r.returncode:
        raise SystemExit(f"pg_dump başarısız: {r.stderr.strip()[:400]}")
    return ad, time.perf_counter() - t0


def dump_icerigi(dosya: Path) -> dict:
    """Yedek dosyasını SQL'e açar ve COPY bloklarındaki satırları sayar (içerik doğrulaması)."""
    r = _calistir([_pg_arac("pg_restore"), "-f", "-", str(dosya)])
    if r.returncode:
        raise SystemExit(f"pg_restore okunamadı: {r.stderr.strip()[:400]}")
    sayim, tablo, n = {}, None, 0
    for satir in r.stdout.splitlines():
        if tablo is None:
            m = re.match(r"COPY public\.(\w+) .* FROM stdin;", satir)
            if m:
                tablo, n = m.group(1), 0
        elif satir == "\\.":
            sayim[tablo] = sayim.get(tablo, 0) + n
            tablo = None
        else:
            n += 1
    return sayim


def gercek_geri_yukle(dosya: Path, hedef: str) -> dict:
    """Hedef veritabanına pg_restore ile geri yükler ve satır sayılarını döndürür."""
    repo = get_repository()
    olusturuldu = False
    try:
        with repo.conn() as c:
            var = c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (hedef,)).fetchone()
            if not var:
                c.execute(f'CREATE DATABASE "{hedef}"')
                olusturuldu = True
    except Exception as e:  # noqa: BLE001
        return {"durum": "yetki_yok", "hata": str(e).splitlines()[0],
                "gereken": f'Yönetici (postgres) olarak: CREATE DATABASE "{hedef}" OWNER {settings.db.user};'}
    t0 = time.perf_counter()
    r = _calistir([_pg_arac("pg_restore"), "-h", settings.db.host, "-p", str(settings.db.port),
                   "-U", settings.db.user, "-d", hedef, "--clean", "--if-exists", "--no-owner",
                   "-j", "2", str(dosya)])
    sure = time.perf_counter() - t0
    import psycopg
    dsn = (f"host={settings.db.host} port={settings.db.port} dbname={hedef} "
           f"user={settings.db.user} password={settings.db.password}")
    sayim, ornek = {}, None
    with psycopg.connect(dsn, autocommit=True) as c:
        for t in TABLOLAR:
            try:
                sayim[t] = c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            except Exception:  # noqa: BLE001
                pass
        try:   # geri yüklenen vektör indeksiyle örnek bir arama (veri gerçekten kullanılabilir mi)
            v = "[" + ",".join(["0"] * settings.vector.dim) + "]"
            ornek = c.execute("SELECT count(*) FROM (SELECT parca_id FROM sinyal_embedding "
                              "ORDER BY embedding <-> %s::vector LIMIT 5) t", (v,)).fetchone()[0]
        except Exception as e:  # noqa: BLE001
            ornek = f"hata: {str(e).splitlines()[0][:80]}"
    return {"durum": "tamam" if r.returncode == 0 else "uyarili", "sure_sn": round(sure, 1),
            "veritabani": hedef, "olusturuldu": olusturuldu, "satirlar": sayim,
            "ornek_vektor_sorgusu": ornek, "stderr": r.stderr.strip()[-400:] or None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--geri-yukle-db", default=None,
                    help="gerçek geri yükleme için hedef veritabanı (ör. kalp_dijital_ikiz_test)")
    ap.add_argument("--yedek", default=None, help="var olan bir yedek dosyasını kullan")
    a = ap.parse_args()

    repo = get_repository()
    if not repo.available:
        raise SystemExit(f"Veri tabanı yok ({repo.last_error}); yedek alınamaz.")

    kaynak = satir_sayilari(repo)
    if a.yedek:
        dosya, sure = Path(a.yedek), 0.0
    else:
        dosya, sure = yedek_al(repo)
        print(f"Yedek alındı: {dosya}  ({dosya.stat().st_size / 2**20:.1f} MB, {sure:.1f} sn)")

    rapor = {"zaman": dt.datetime.now().isoformat(timespec="seconds"), "veritabani": settings.db.database,
             "yedek_dosyasi": str(dosya), "boyut_mb": round(dosya.stat().st_size / 2**20, 2),
             "yedek_sn": round(sure, 1), "kaynak_satirlar": kaynak}

    if a.geri_yukle_db:
        sonuc = gercek_geri_yukle(dosya, a.geri_yukle_db)
        rapor["geri_yukleme"] = sonuc
        if sonuc["durum"] == "yetki_yok":
            print(f"Gerçek geri yükleme yapılamadı: {sonuc['hata']}\n  {sonuc['gereken']}")
        else:
            fark = {t: (kaynak.get(t), sonuc["satirlar"].get(t)) for t in kaynak
                    if kaynak.get(t) != sonuc["satirlar"].get(t)}
            sonuc["farklar"] = fark
            print(f"Geri yükleme: {sonuc['durum']} ({sonuc['sure_sn']} sn), fark: {fark or 'yok'}")
    else:
        icerik = dump_icerigi(dosya)
        eksik = {t: (kaynak[t], icerik.get(t, 0)) for t in kaynak if kaynak[t] != icerik.get(t, 0)}
        rapor["dogrulama"] = {"yontem": "pg_restore -f - ile COPY satır sayımı",
                              "yedekteki_satirlar": icerik, "farklar": eksik,
                              "sonuc": "eksiksiz" if not eksik else "fark var",
                              "not": "Gerçek geri yükleme için: --geri-yukle-db kalp_dijital_ikiz_test "
                                     "(proje kullanıcısında CREATEDB yetkisi gerekir)"}
        print(f"Yedek içeriği doğrulandı: {len(icerik)} tablo, fark: {eksik or 'yok'}")

    p = settings.paths.data_dir / "yedek_raporu.json"
    p.write_text(json.dumps(rapor, ensure_ascii=False, indent=1), encoding="utf-8")
    repo.submit("audit", "yedekleme", {"dosya": dosya.name, "boyut_mb": rapor["boyut_mb"]})
    repo.flush(5)
    print(f"Rapor: {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
