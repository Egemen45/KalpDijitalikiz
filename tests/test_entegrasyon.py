"""Entegrasyon testleri: kimlik doğrulama/roller, dışa aktarma biçimleri, içe aktarma raporu, bildirim.

Gereksinimler: FG-29/38/39/40, FOG-10/18/19, FG-34/35, rapor 12.1/12.2/12.3.
Çalıştırma: py -3.13 -m pytest -q tests/test_entegrasyon.py
"""
from __future__ import annotations

import secrets
import time
import zipfile
from io import BytesIO
from xml.etree import ElementTree as ET

import pytest
from starlette.testclient import TestClient

from cardiac_twin import auth, disa_aktarma
from cardiac_twin.config import settings
from cardiac_twin.repository import get_repository
from cardiac_twin.server import app

REPO = get_repository()
TEST_EPOSTA = "pytest-hekim@localhost"
TEST_YONETICI = "pytest-yonetici@localhost"


# --------------------------------------------------------------------------- dışa aktarma (12.2)
SATIRLAR = [{"hasta": "Sentetik Ad", "hr_bpm": 72.5, "qtcf_ms": 410, "ritim": "REG", "not": "a<b&c"},
            {"hasta": "Diğer Kişi", "hr_bpm": None, "qtcf_ms": 0, "ritim": "IRREG", "not": "çğıöşü"}]


@pytest.mark.parametrize("bicim", ["json", "xml", "csv", "xlsx"])
def test_disa_aktarma_bicimleri(bicim):
    govde, ad = disa_aktarma.disa_aktar(bicim, "Test Çıktısı", SATIRLAR, {"kayit": "I61"})
    assert ad.endswith("." + bicim) and len(govde) > 100
    if bicim == "json":
        import json
        d = json.loads(govde)
        assert d["satir_sayisi"] == 2 and d["satirlar"][0]["hasta"] == "Sentetik Ad"
        assert "teşhis değildir" in d["ibare"]
    elif bicim == "xml":
        kok = ET.fromstring(govde)
        assert kok.tag == "disa_aktarma" and len(kok.find("satirlar")) == 2
        assert kok.find("satirlar/satir/hasta").text == "Sentetik Ad"
    elif bicim == "csv":
        metin = govde.decode("utf-8-sig")
        assert "hasta;hr_bpm" in metin and "çğıöşü" in metin
    else:
        z = zipfile.ZipFile(BytesIO(govde))
        assert z.testzip() is None
        assert "xl/worksheets/sheet1.xml" in z.namelist()
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "Sentetik Ad" in sheet and "a&lt;b&amp;c" in sheet


def test_ice_aktarma_bozuk_satirlari_atlar():
    """FG-34/35: okunamayan kayıtlar atlanır ve nedenleriyle listelenir."""
    veri = {"version": "9.9", "source": "TEST", "subjects": 3, "drugs": {
        "iyi": {"name": "İyi İlaç", "points": [{"h": 1, "ddqtcf_ms": 10, "ddhr_bpm": 1},
                                               {"h": 2, "ddqtcf_ms": 20, "ddhr_bpm": 2}]},
        "adsiz": {"points": [{"h": 1, "ddqtcf_ms": 5, "ddhr_bpm": 0}]},
        "bozuk": {"name": "Bozuk", "points": [{"h": "x", "ddqtcf_ms": 1, "ddhr_bpm": 0}]},
    }}
    s = disa_aktarma.ilac_etki_ice_aktar(veri)
    assert s["yuklenen"] == 1 and s["toplam"] == 3
    nedenler = {a["kayit"]: a["neden"] for a in s["atlanan"]}
    assert "adsiz" in nedenler and "bozuk" in nedenler
    assert s["ozet"]["drugs"]["iyi"]["points"][0]["h"] == 0.0      # 0. saat eklenir (etki yok)
    with pytest.raises(ValueError):
        disa_aktarma.ilac_etki_ice_aktar({"drugs": {}})


# --------------------------------------------------------------------------- kimlik doğrulama
def test_parola_ozeti_ve_token():
    """FOG-18: parola düz metin saklanmaz; JWT imzası ve işlemsizlik süresi doğrulanır."""
    p = secrets.token_urlsafe(12)
    ozet = auth.parola_ozeti(p)
    assert p not in ozet and ozet.startswith("$2")
    assert auth.parola_dogrula(p, ozet) and not auth.parola_dogrula(p + "x", ozet)
    with pytest.raises(ValueError):
        auth.parola_ozeti("kisa")
    t = auth.token_uret("a@b.c", "Ad", "hekim")
    assert auth.token_coz(t)["rol"] == "hekim"
    assert auth.token_coz(t[:-2] + "xy") is None                    # imza bozulursa reddedilir
    eski = auth.token_uret("a@b.c", "Ad", "hekim")
    p2 = auth.token_coz(eski)
    p2["sl"] = time.time() - auth.ISLEMSIZLIK_SN - 5                # 30 dk işlemsizlik
    import base64
    import json as js
    bas, gov, imza = eski.split(".")
    sahte = f"{bas}.{base64.urlsafe_b64encode(js.dumps(p2).encode()).decode().rstrip('=')}.{imza}"
    assert auth.token_coz(sahte) is None


@pytest.fixture(scope="module")
def istemci():
    if not REPO.available:
        pytest.skip(f"PostgreSQL yok: {REPO.last_error}")
    REPO.init_schema(with_index=False)
    eski = settings.auth_enabled
    settings.auth_enabled = True
    parolalar = {}
    for eposta, rol in ((TEST_EPOSTA, "hekim"), (TEST_YONETICI, "yonetici")):
        with REPO.conn() as c:
            c.execute("DELETE FROM kullanici WHERE eposta=%s", (eposta,))
        parolalar[eposta] = secrets.token_urlsafe(16)
        REPO.kullanici_olustur(eposta, "Pytest Kullanıcı", auth.parola_ozeti(parolalar[eposta]), rol)
    with TestClient(app) as c:
        yield c, parolalar
    settings.auth_enabled = eski
    with REPO.conn() as c:
        c.execute("DELETE FROM kullanici WHERE eposta IN (%s,%s)", (TEST_EPOSTA, TEST_YONETICI))


def test_giris_cikis_ve_rol_kisiti(istemci):
    """FG-29/39/40 ve FOG-10: giriş, korumalı uç nokta, rol kısıtı, çıkış."""
    c, parolalar = istemci
    c.cookies.clear()
    assert c.get("/api/patients").status_code == 401                      # oturumsuz erişim yok
    assert c.get("/api/auth/me").json()["oturum"] is False
    assert c.post("/api/auth/login", json={"eposta": TEST_EPOSTA, "parola": "yanlis-parola"}).status_code == 401

    r = c.post("/api/auth/login", json={"eposta": TEST_EPOSTA, "parola": parolalar[TEST_EPOSTA]})
    assert r.status_code == 200 and r.json()["kullanici"]["rol"] == "hekim"
    assert auth.OTURUM_COOKIE in r.cookies or auth.OTURUM_COOKIE in c.cookies
    assert c.get("/api/patients").status_code == 200
    assert c.get("/api/auth/me").json()["kullanici"]["eposta"] == TEST_EPOSTA
    # hekim yönetici uç noktasına erişemez
    assert c.get("/api/admin/ozet").status_code == 403
    assert c.post("/api/admin/ayar", json={"anahtar": "qtc_limit_ms", "deger": "450"}).status_code == 403
    assert c.post("/api/auth/logout", json={}).status_code == 200
    assert c.get("/api/patients").status_code == 401                      # token iptal edildi

    c.post("/api/auth/login", json={"eposta": TEST_YONETICI, "parola": parolalar[TEST_YONETICI]})
    assert c.get("/api/admin/ozet").status_code == 200
    n = c.get("/api/admin/ozet").json()["nesneler"]
    assert any(t["ad"] == "trg_parca_qt_uyari" for t in n["tetikleyiciler"])
    c.post("/api/auth/logout", json={})


def test_hata_demosu_ve_sorgu_ucnoktalari(istemci):
    """Rapor 12.3 / 13.3 demolarının API tarafı."""
    c, parolalar = istemci
    c.cookies.clear()
    c.post("/api/auth/login", json={"eposta": TEST_YONETICI, "parola": parolalar[TEST_YONETICI]})
    j = c.post("/api/admin/hata-demo", json={"tur": "tetikleyici"}).json()
    assert j["sqlstate"] == "P0001" and "Yaş" in j["mesaj"]
    assert c.post("/api/admin/hata-demo", json={"tur": "yok"}).status_code == 400
    sorgular = c.get("/api/sorgu/liste").json()["sorgular"]
    assert len(sorgular) >= 4 and all(s["sql"] for s in sorgular)
    r = c.post("/api/sorgu/calistir", json={"kod": "gunluk_kullanim", "limit": 5}).json()
    assert r["sure_ms"] < 3000 and isinstance(r["satirlar"], list)
    e = c.get("/api/export/kullanim.csv")
    assert e.status_code == 200 and e.headers["content-disposition"].startswith("attachment")
    c.post("/api/auth/logout", json={})


def test_bildirim_durumu_yapilandirilmamis_olabilir(istemci):
    """Bildirim ayarsızken sistem hata vermez, 'yapılandırılmamış' durumunu bildirir."""
    c, parolalar = istemci
    c.cookies.clear()
    c.post("/api/auth/login", json={"eposta": TEST_YONETICI, "parola": parolalar[TEST_YONETICI]})
    d = c.get("/api/bildirim").json()["durum"]
    assert set(("etkin", "eposta_hazir", "sms_hazir")) <= set(d)
    assert "parola" not in str(d).lower() or "gösterilmez" in str(d)
    if not d["etkin"]:
        r = c.post("/api/bildirim/test", json={})
        assert r.status_code in (200, 400)       # alıcı tanımsızsa 400, tanımlıysa kuyruğa alınır
    c.post("/api/auth/logout", json={})


# --------------------------------------------------------------------------- hata yönetimi (12.3)
def test_hata_demo_check_kisiti_dondurur(istemci):
    """Rapor 12.3: 'CHECK' düğmesi gerçekten CHECK kısıtını (23514) tetiklemeli, tetikleyiciyi değil."""
    c, parolalar = istemci
    c.cookies.clear()
    c.post("/api/auth/login", json={"eposta": TEST_YONETICI, "parola": parolalar[TEST_YONETICI]})
    j = c.post("/api/admin/hata-demo", json={"tur": "check"}).json()
    assert j["sqlstate"] == "23514", f"CHECK yerine {j['sqlstate']} döndü: {j['mesaj']}"
    assert "CHECK" in j["mesaj"]
    c.post("/api/auth/logout", json={})


def test_bozuk_json_govdesi_400_ve_turkce_mesaj_doner(istemci):
    """FOG-11 uygulama katmanı: okunamayan istek gövdesi sessizce yok sayılmamalı."""
    c, parolalar = istemci
    c.cookies.clear()
    c.post("/api/auth/login", json={"eposta": TEST_EPOSTA, "parola": parolalar[TEST_EPOSTA]})
    r = c.post("/api/session/load", content=b"{bozuk json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400, r.status_code
    assert "JSON" in r.json()["error"]
    c.post("/api/auth/logout", json={})


def test_bilinmeyen_adres_turkce_json_404_doner(istemci):
    """Arayüz her yanıtı JSON bekler; bilinmeyen adres HTML değil Türkçe JSON dönmeli."""
    c, parolalar = istemci
    c.cookies.clear()
    c.post("/api/auth/login", json={"eposta": TEST_EPOSTA, "parola": parolalar[TEST_EPOSTA]})
    r = c.get("/api/boyle-bir-sey-yok")
    assert r.status_code == 404, "oturum açıkken bilinmeyen adres 404 vermeli"
    assert r.headers["content-type"].startswith("application/json")
    assert "bulunamadı" in r.json()["error"].lower()
    c.post("/api/auth/logout", json={})


def test_beklenmeyen_uygulama_hatasi_500_json_ve_denetim_kaydi(istemci):
    """FOG-11/12: uç noktada yakalanmayan hata, Türkçe JSON'a dönüşür ve denetim kaydına yazılır."""
    c, parolalar = istemci
    c.cookies.clear()
    c.post("/api/auth/login", json={"eposta": TEST_YONETICI, "parola": parolalar[TEST_YONETICI]})
    r = c.post("/api/admin/hata-demo", json={"tur": "uygulama"})
    assert r.status_code == 500
    j = r.json()
    assert j["kaynak"] == "uygulama" and "beklenmeyen" in j["error"].lower()
    assert j.get("izleme_no")
    REPO.flush(5)
    kayitlar = REPO.denetim(20, "uygulama_hatasi")
    assert any(k["detay"].get("izleme_no") == j["izleme_no"] for k in kayitlar), "denetim kaydı yazılmadı"
    c.post("/api/auth/logout", json={})


# --------------------------------------------------------------------------- içe aktarma (FG-34/35)
ICE_AKTARMA_ORNEGI = {
    "version": "1.0.0", "source": "pytest", "method": "pytest", "subjects": 1,
    "drugs": {"pytest_ilac": {"name": "Pytest İlacı", "dose": "1 mg", "note": "test",
                              "points": [{"h": 1.0, "ddqtcf_ms": 10.0, "ddhr_bpm": 1.0},
                                         {"h": 2.0, "ddqtcf_ms": 42.0, "ddhr_bpm": 2.0},
                                         {"h": 4.0, "ddqtcf_ms": 5.0, "ddhr_bpm": 0.0}]},
              "bozuk_ilac": {"points": [{"h": 1.0}]}},
}


@pytest.fixture
def ice_aktarilmis(istemci):
    """Test ilacını içe aktarır, test sonunda veri tabanından ve bellekteki tablodan siler."""
    from cardiac_twin import drug_effects
    c, parolalar = istemci
    c.cookies.clear()
    c.post("/api/auth/login", json={"eposta": TEST_YONETICI, "parola": parolalar[TEST_YONETICI]})
    j = c.post("/api/admin/ilac-ice-aktar", json={"veri": ICE_AKTARMA_ORNEGI})
    yield c, j
    with REPO.conn() as conn:
        conn.execute("DELETE FROM ilac WHERE ilac_kodu='pytest_ilac'")
    drug_effects.tabloyu_sifirla()
    c.post("/api/auth/logout", json={})


def test_ice_aktarma_raporu_yuklenen_sayisini_yazar(ice_aktarilmis):
    """FG-34/35: yükleme raporunda 'yuklenen' ve 'atlanan' sayıları doğru görünmeli."""
    c, j = ice_aktarilmis
    assert j.status_code == 200, j.text
    rapor_id = j.json()["rapor_id"]
    r = next(x for x in REPO.yukleme_raporlari(10) if x["rapor_id"] == rapor_id)
    assert r["yuklenen"] == 1, f"yüklenen 1 olmalıydı, {r['yuklenen']} yazılmış"
    assert r["atlanan"] == 1, f"atlanan 1 olmalıydı, {r['atlanan']} yazılmış"
    assert r["durum"] == "tamamlandi" and r["ilerleme_yuzde"] == 100


def test_ice_aktarilan_ilac_simulasyonda_kullanilir(ice_aktarilmis):
    """İçe aktarma gerçek olmalı: tablo veri tabanından tazelenir, simülasyon yeni ilacı görür."""
    from cardiac_twin.drug_effects import get_drug_table
    c, j = ice_aktarilmis
    t = get_drug_table()
    assert "pytest_ilac" in t.drugs, "içe aktarılan ilaç etki tablosuna girmedi"
    assert t.effect("pytest_ilac", 2.0).ddqtcf_ms == pytest.approx(42.0, abs=0.01)
    assert c.get("/api/drugs").json()["drugs"]["pytest_ilac"]["name"] == "Pytest İlacı"
