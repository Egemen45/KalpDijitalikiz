"""Veri tabanı katmanı testleri: saklı yordam, tetikleyici, hata yönetimi, karmaşık sorgular.

Gereksinimler: VTG-06/10/11/19…25, FG-46, FOG-11/12, rapor 12.3 ve 13.3.
PostgreSQL yoksa testler atlanır (sistem veri tabanısız da çalışır – FOG-04).

Çalıştırma: py -3.13 -m pytest -q tests/test_vtys.py
"""
from __future__ import annotations

import numpy as np
import pytest

from cardiac_twin import db_errors
from cardiac_twin.repository import get_repository

REPO = get_repository()
pytestmark = pytest.mark.skipif(not REPO.available, reason=f"PostgreSQL yok: {REPO.last_error}")


@pytest.fixture(scope="module")
def sema():
    REPO.init_schema(with_index=False)
    return REPO


@pytest.fixture
def oturum(sema):
    """Test için geçici izlem oturumu; test sonunda tüm satırları silinir."""
    with REPO.conn() as c:
        r = c.execute("""SELECT h.hasta_id, k.kayit_id FROM kaynak_hasta h JOIN ekg_kayit k USING (hasta_id)
                         WHERE h.veri_seti='INCART' LIMIT 1""").fetchone()
        if r is None:
            pytest.skip("INCART kaydı veri tabanında yok (önce bir oturum çalıştırın)")
        hid, kid = r
        oid = c.execute("""INSERT INTO izlem_oturumu(hasta_id,kayit_id,baslangic_sn) VALUES (%s,%s,0)
                           RETURNING oturum_id""", (hid, kid)).fetchone()[0]
    yield {"hasta_id": hid, "kayit_id": kid, "oturum_id": oid}
    with REPO.conn() as c:
        c.execute("DELETE FROM uyari WHERE oturum_id=%s", (oid,))
        c.execute("DELETE FROM ekg_parca WHERE oturum_id=%s", (oid,))
        c.execute("DELETE FROM izlem_oturumu WHERE oturum_id=%s", (oid,))


def test_db_nesneleri_kurulu(sema):
    """Saklı yordamlar, tetikleyiciler ve sorgu görünümleri kurulu olmalı (rapor 12.3 / 13.3)."""
    n = REPO.db_nesneleri()
    for yordam in ("sp_canli_parca_kaydet", "sp_benzer_vaka_ara", "sp_senaryo_baslat",
                   "sp_hekim_karari_kaydet", "fn_benzer_vaka_dagilim", "fn_senaryo_zaman_serisi"):
        assert yordam in n["saklı_yordamlar"], yordam
    adlar = [t["ad"] for t in n["tetikleyiciler"]]
    for trg in ("trg_parca_qt_uyari", "trg_hasta_dogrula", "trg_karar_etiket", "trg_denetim_kullanici"):
        assert trg in adlar, trg
    assert {"vw_gunluk_kullanim", "vw_risk_panosu"} <= set(n["görünümler"])
    for ad, tur in (("fn_benzer_vaka_dagilim", "fonksiyon"), ("vw_risk_panosu", "gorunum")):
        assert "SELECT" in (REPO.nesne_tanimi(ad, tur) or "").upper()


def test_sakli_yordam_parca_ve_vektoru_tek_islemde_yazar(oturum):
    """K-05 / VTG-06: parça ve 28 boyutlu vektörü aynı kimlikle, tek işlemde yazılır."""
    v = np.random.default_rng(1).normal(size=28).astype(np.float32)
    pid = REPO.insert_live_segment(oturum["kayit_id"], oturum["oturum_id"], oturum["hasta_id"], 0.0, 10.0,
                                   {"hr_bpm": 72.0, "qtcf_ms": 410.0, "qt_ms": 380.0, "beat_count": 12},
                                   {"code": "REG", "v_count": 0}, v, 55, "M")
    with REPO.conn() as c:
        assert c.execute("SELECT count(*) FROM ekg_parca WHERE parca_id=%s", (pid,)).fetchone()[0] == 1
        emb = c.execute("SELECT embedding FROM sinyal_embedding WHERE parca_id=%s", (pid,)).fetchone()
        assert emb is not None, "vektör parça ile aynı işlemde yazılmalı"
        assert c.execute("SELECT count(*) FROM uyari WHERE parca_id=%s", (pid,)).fetchone()[0] == 0


def test_tetikleyici_qtc_sinirinda_uyari_uretir(oturum):
    """VTG-24 / FG-46: QTcF güvenli sınırı aşınca tetikleyici otomatik uyarı kaydı ekler."""
    limit = REPO.ayar_oku("qtc_limit_ms", 500.0)
    v = np.zeros(28, np.float32)
    pid = REPO.insert_live_segment(oturum["kayit_id"], oturum["oturum_id"], oturum["hasta_id"], 10.0, 10.0,
                                   {"hr_bpm": 70.0, "qtcf_ms": limit + 45, "beat_count": 11},
                                   {"code": "REG", "v_count": 0}, v, 55, "M")
    with REPO.conn() as c:
        row = c.execute("""SELECT tur, kaynak, onem, neden, hasta_id FROM uyari WHERE parca_id=%s""",
                        (pid,)).fetchone()
    assert row is not None, "tetikleyici uyarı üretmeliydi"
    assert row[1] == "tetikleyici" and "QTc" in row[0]
    assert row[4] == oturum["hasta_id"]
    assert str(int(limit)) in row[3]


def test_hata_yonetimi_sqlstate_turkce_mesaja_cevrilir(sema):
    """FOG-11/12: CHECK, UNIQUE, yabancı anahtar ve yordam hataları anlaşılır mesaja dönüşür."""
    denemeler = [
        ("INSERT INTO kaynak_hasta(veri_seti,kaynak_kod,sentetik_ad,sentetik_soyad,yas,cinsiyet) "
         "VALUES ('PYTEST','x1','Ad','Soyad',-5,'M')", "P0001", "Yaş"),
        ("INSERT INTO kaynak_hasta(veri_seti,kaynak_kod,sentetik_ad,sentetik_soyad,yas,cinsiyet) "
         "VALUES ('PYTEST','x2','','Soyad',40,'F')", "P0001", "Sentetik ad"),
        ("INSERT INTO rol(rol_kodu,aciklama) VALUES ('hekim','ikinci')", "23505", "zaten var"),
        ("INSERT INTO kayit_tani(kayit_id,tani_kodu) VALUES (999999999,'NORM')", "23503", "bulunamadı"),
    ]
    for sql, state, parca in denemeler:
        with pytest.raises(Exception) as e:
            with REPO.conn() as c:
                c.execute(sql)
        h = db_errors.ceviri(e.value)
        assert h.sqlstate == state, (sql, h.sqlstate)
        assert parca.lower() in h.mesaj.lower(), h.mesaj
        assert h.status in (400, 409)
    # hiçbiri yazılmamış olmalı (geri alındı)
    with REPO.conn() as c:
        assert c.execute("SELECT count(*) FROM kaynak_hasta WHERE veri_seti='PYTEST'").fetchone()[0] == 0


def test_karmasik_sorgular_calisir(sema):
    """Rapor 13.3: dört karmaşık sorgu da sonuç döndürmeli ve bütçe içinde kalmalı."""
    import time
    v = np.random.default_rng(2).normal(size=28).astype(np.float32)
    t0 = time.perf_counter()
    d = REPO.benzer_vaka_dagilim(v, k=10)
    sure = (time.perf_counter() - t0) * 1000
    assert sure < 3000, f"hibrit sorgu FOG-13 bütçesini aştı: {sure:.0f} ms"
    assert len(d["komsular"]) == 10
    assert abs(sum(float(x["oran"]) for x in d["dagilim"]) - 1) < 0.01      # oran olarak (FG-22)
    assert d["istatistik"]["hr_ortalama"] is not None                        # FG-21
    assert "teşhis koymaz" in d["ibare"]                                     # FG-23
    assert isinstance(REPO.gunluk_kullanim(5), list)                         # FG-37
    assert isinstance(REPO.risk_panosu(5), list)


def test_senaryo_ve_hekim_karari_etiketi(sema, oturum):
    """VTG-21/22/23: senaryo kaydı, parça kaydı, teşhis girilince 'etiketli' tetikleyicisi."""
    kod = "PYTEST-SENARYO"
    with REPO.conn() as c:
        c.execute("DELETE FROM ilac_senaryosu WHERE senaryo_kodu=%s", (kod,))
    if not REPO.ilaclar():
        pytest.skip("ilaç tablosu boş: py -3.13 -m scripts.ilaclari_yukle")
    try:
        sid = REPO.senaryo_baslat(kod, oturum["oturum_id"], oturum["hasta_id"], oturum["kayit_id"],
                                  "dofetilid", 100.0, 60.0,
                                  {"qtcf_ms": 420.0, "hr_bpm": 60.0, "segments": [1, 2, 3]},
                                  {"test": True})
        assert sid > 0
        REPO.senaryo_parca_ekle(kod, 1, None, {"hours": 1.0, "target_ddqtcf_ms": 30.0,
                                               "measured_dqtcf_ms": 28.0, "error_ms": -2.0}, np.zeros(28))
        REPO.senaryo_bitir(kod, "test bitişi", {"mae_ms": 2.0})
        with REPO.conn() as c:
            assert c.execute("SELECT etiket_durumu FROM ilac_senaryosu WHERE senaryo_kodu=%s",
                             (kod,)).fetchone()[0] == "etiketsiz"
        REPO.hekim_karari_kaydet(kod, oturum["oturum_id"], "pytest", "Test teşhisi", "not", "yararli")
        with REPO.conn() as c:
            assert c.execute("SELECT etiket_durumu FROM ilac_senaryosu WHERE senaryo_kodu=%s",
                             (kod,)).fetchone()[0] == "etiketli"
        seri = REPO.senaryo_zaman_serisi(kod)
        assert len(seri) == 1 and seri[0]["olculen_dqtcf_ms"] == pytest.approx(28.0, abs=0.1)
        # teşhis de not da boşsa yordam reddetmeli (FOG-11)
        with pytest.raises(Exception) as e:
            REPO.hekim_karari_kaydet(kod, None, "pytest", "  ", "", None)
        assert db_errors.ceviri(e.value).sqlstate == "P0001"
    finally:
        with REPO.conn() as c:
            c.execute("DELETE FROM ilac_senaryosu WHERE senaryo_kodu=%s", (kod,))


def test_bos_senaryo_varsayilan_zaman_serisi_olarak_secilmez(sema, oturum):
    """S2 demosu: senaryo kodu verilmezse parçası olan en son senaryo seçilmeli (boş senaryo değil)."""
    if not REPO.ilaclar():
        pytest.skip("ilaç tablosu boş: py -3.13 -m scripts.ilaclari_yukle")
    dolu, bos = "PYTEST-DOLU", "PYTEST-BOS"
    try:
        for kod in (dolu, bos):
            with REPO.conn() as c:
                c.execute("DELETE FROM ilac_senaryosu WHERE senaryo_kodu=%s", (kod,))
        bazal = {"qtcf_ms": 420.0, "hr_bpm": 60.0, "segments": [1]}
        REPO.senaryo_baslat(dolu, oturum["oturum_id"], oturum["hasta_id"], oturum["kayit_id"],
                            "dofetilid", 100.0, 60.0, bazal, {})
        REPO.senaryo_parca_ekle(dolu, 1, None, {"hours": 1.0, "target_ddqtcf_ms": 30.0,
                                                "measured_dqtcf_ms": 28.0}, np.zeros(28))
        REPO.senaryo_baslat(bos, oturum["oturum_id"], oturum["hasta_id"], oturum["kayit_id"],
                            "dofetilid", 100.0, 60.0, bazal, {})            # sonradan açılan, parçasız
        assert REPO.senaryolar(1)[0]["senaryo_kodu"] == bos                 # ham liste en sonuncuyu verir
        secilen = REPO.senaryolar(1, en_az_parca=1)
        assert secilen and secilen[0]["senaryo_kodu"] == dolu, "parçasız senaryo varsayılan seçildi"
    finally:
        with REPO.conn() as c:
            c.execute("DELETE FROM ilac_senaryosu WHERE senaryo_kodu IN (%s,%s)", (dolu, bos))


def test_ilac_tablolari_yuklu(sema):
    """VTG-19/20: ilaç listesi ve saatlik etkiler, kaynak çalışma adıyla saklanır."""
    ilaclar = REPO.ilaclar()
    if not ilaclar:
        pytest.skip("ilaç tablosu boş: py -3.13 -m scripts.ilaclari_yukle")
    kodlar = {i["ilac_kodu"] for i in ilaclar}
    assert {"dofetilid", "kinidin", "ranolazin", "verapamil", "plasebo"} <= kodlar
    d = next(i for i in ilaclar if i["ilac_kodu"] == "dofetilid")
    assert d["nokta"] >= 15 and 60 <= d["tepe_ddqtcf_ms"] <= 95
    assert "ECGRDVQ" in (d["kaynak_calisma"] or "")


def test_gunluk_kullanim_gorunumu_benzerlik_sorgusunu_sayar(sema):
    """S3 (FG-37): arayüzden çalıştırılan hibrit benzerlik sorgusu 'benzerlik_sorgusu' sütununa düşmeli."""
    with REPO.conn() as c:
        c.execute("""INSERT INTO denetim_kaydi(kullanici,islem,detay)
                     VALUES ('pytest','karmasik_sorgu',
                             '{"kod":"benzer_vaka_dagilim","satir":10,"sure_ms":12.3}'::jsonb)""")
    try:
        bugun = [r for r in REPO.gunluk_kullanim(3) if str(r["gun"]) == str(__import__("datetime").date.today())]
        assert bugun, "bugünün satırı görünümde yok"
        assert bugun[0]["benzerlik_sorgusu"] >= 1, "arayüzdeki benzerlik sorgusu sayılmadı"
    finally:
        with REPO.conn() as c:
            c.execute("DELETE FROM denetim_kaydi WHERE kullanici='pytest' AND islem='karmasik_sorgu'")


def test_ayar_sayisal_olmayan_degeri_reddeder(sema):
    """FG-32 / FOG-11: sayısal ayara metin yazılamaz; tetikleyici Türkçe mesajla reddeder."""
    def ham_deger():
        # fn_ayar_sayi bozuk değerde varsayılana düştüğü için sütun ham okunur (yoksa bozulma görünmez).
        with REPO.conn() as c:
            return c.execute("SELECT deger FROM sistem_ayari WHERE anahtar='qtc_limit_ms'").fetchone()[0]

    eski = ham_deger()
    with pytest.raises(Exception) as e:
        REPO.ayar_yaz("qtc_limit_ms", "beş yüz", "pytest")
    h = db_errors.ceviri(e.value)
    assert h.sqlstate == "P0001" and "sayı" in h.mesaj.lower(), h.mesaj
    assert ham_deger() == eski, "geçersiz değer yazılmış"
    with pytest.raises(Exception) as e2:                      # aralık denetimi de tetikleyicide
        REPO.ayar_yaz("qtc_limit_ms", "900", "pytest")
    assert "300" in db_errors.ceviri(e2.value).mesaj
    assert ham_deger() == eski


def test_senaryo_bitir_bilinmeyen_kodu_turkce_reddeder(sema):
    """FOG-11: saklı yordam, olmayan senaryoyu kapatmaya çalışınca anlaşılır hata verir."""
    with pytest.raises(Exception) as e:
        REPO.senaryo_bitir("PYTEST-OLMAYAN-SENARYO", "test", {})
    h = db_errors.ceviri(e.value)
    assert h.sqlstate == "P0001" and "bulunamadı" in h.mesaj.lower(), h.mesaj


def test_er_diyagrami_guncel(sema):
    """docs/img/er-diyagrami.png canlı şemayla birebir aynı olmalı (tablo, sütun, anahtar, ilişki)."""
    pytest.importorskip("PIL")
    from scripts.er_diyagrami import diyagramdaki_sema, farklar, sema_oku
    assert farklar(diyagramdaki_sema(), sema_oku(REPO)) == [], "py -3.13 -m scripts.er_diyagrami çalıştırın"
