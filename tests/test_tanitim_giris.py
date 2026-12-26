"""README'deki tanıtım hesabı: veri tabanı yokken giriş ve boş veri tabanında kendiliğinden açılma.

Veri tabanı gerektirmez. Çalıştırma: py -3.13 -m pytest -q tests/test_tanitim_giris.py
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from cardiac_twin import auth, server
from cardiac_twin.config import settings

HESAP = {"eposta": auth.TANITIM_EPOSTA, "parola": auth.TANITIM_PAROLA}


@pytest.fixture
def istemci(monkeypatch):
    """Veri tabanı erişilemeyen, yerel sunucu. `with` kullanılmaz: açılış işleri çalışmaz."""
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "host", "127.0.0.1")
    monkeypatch.setattr(settings, "tanitim_giris", True)
    monkeypatch.setattr(server, "get_repository", lambda: SimpleNamespace(available=False, last_error="yok"))
    return TestClient(server.app)


def test_vt_yokken_tanitim_hesabi_yonetici_olarak_girer(istemci):
    assert istemci.get("/api/patients").status_code == 401
    r = istemci.post("/api/auth/login", json={**HESAP, "eposta": " Admin@Gmail.com "})
    assert r.status_code == 200 and r.json()["kullanici"]["rol"] == "yonetici"
    assert istemci.get("/api/auth/me").json()["oturum"] is True
    assert istemci.get("/api/patients").status_code == 200


@pytest.mark.parametrize("degisen", [{"parola": "yanlis-parola"}, {"eposta": "baska@gmail.com"}])
def test_vt_yokken_yanlis_bilgi_reddedilir(istemci, degisen):
    r = istemci.post("/api/auth/login", json={**HESAP, **degisen})
    assert r.status_code == 503 and "set-cookie" not in r.headers


@pytest.mark.parametrize("ayar,deger", [("host", "0.0.0.0"), ("tanitim_giris", False)])
def test_disa_acik_sunucuda_veya_kapaliyken_calismaz(istemci, monkeypatch, ayar, deger):
    monkeypatch.setattr(settings, ayar, deger)
    assert istemci.post("/api/auth/login", json=HESAP).status_code == 503


@pytest.mark.parametrize("host,mevcut,beklenen", [
    ("127.0.0.1", [], 1), ("127.0.0.1", [{"eposta": "x@y.z"}], 0), ("0.0.0.0", [], 0)])
def test_hesap_yalniz_bos_yerel_veri_tabaninda_acilir(monkeypatch, host, mevcut, beklenen):
    acilan = []
    monkeypatch.setattr(settings, "host", host)
    monkeypatch.setattr(settings, "tanitim_giris", True)
    server.tanitim_hesabi_ac(SimpleNamespace(kullanicilar=lambda: mevcut,
                                             kullanici_olustur=lambda *a: acilan.append(a)))
    assert len(acilan) == beklenen
    if acilan:
        eposta, _, ozet, rol = acilan[0]
        assert (eposta, rol) == (auth.TANITIM_EPOSTA, "yonetici")
        assert auth.parola_dogrula(auth.TANITIM_PAROLA, ozet)      # yalnızca bcrypt özeti yazılır
