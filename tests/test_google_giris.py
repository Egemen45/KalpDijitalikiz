"""Google ile giriş testleri (OAuth 2.0 yetkilendirme kodu + PKCE, OpenID Connect).

Google'a bağlanılmaz: `_http_json` yerine, kendi RSA anahtarıyla belirteç imzalayan sahte bir sağlayıcı geçer.
Belirteç doğrulama testleri veri tabanı istemez; uçtan uca testler PostgreSQL yoksa atlanır.
Çalıştırma: py -3.13 -m pytest -q tests/test_google_giris.py
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from starlette.testclient import TestClient

from cardiac_twin import auth, google_giris, server
from cardiac_twin.config import settings
from cardiac_twin.repository import get_repository
from cardiac_twin.server import app

REPO = get_repository()
EPOSTA = "pytest-google@gmail.com"
ISTEMCI = "pytest.apps.googleusercontent.com"
ANAHTAR = rsa.generate_private_key(public_exponent=65537, key_size=2048)
YABANCI = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _tam(n: int) -> str:
    return auth._b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))


def _imzala(govde: dict, anahtar=ANAHTAR, alg="RS256") -> str:
    bas = auth._b64(json.dumps({"alg": alg, "kid": "k1", "typ": "JWT"}).encode())
    gov = auth._b64(json.dumps(govde).encode())
    imza = anahtar.sign(f"{bas}.{gov}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{bas}.{gov}.{auth._b64(imza)}"


class SahteGoogle:
    def __init__(self):
        self.degisiklik: dict = {}          # kimlik belirtecinde ezilecek alanlar
        self.anahtar = ANAHTAR
        self.nonce = self.challenge = ""
        self.istekler: list[dict] = []

    def govde(self) -> dict:
        now = int(time.time())
        return {"iss": "https://accounts.google.com", "aud": ISTEMCI, "azp": ISTEMCI, "sub": "g-1",
                "email": EPOSTA, "email_verified": True, "iat": now, "exp": now + 3600,
                "nonce": self.nonce, **self.degisiklik}

    def http(self, adres: str, form: dict | None = None) -> dict:
        if adres == google_giris.KESIF_ADRESI:
            return {"authorization_endpoint": "https://sahte.test/auth", "token_endpoint": "https://sahte.test/token",
                    "jwks_uri": "https://sahte.test/jwks"}
        if adres.endswith("/jwks"):
            a = ANAHTAR.public_key().public_numbers()
            return {"keys": [{"kid": "k1", "kty": "RSA", "alg": "RS256", "n": _tam(a.n), "e": _tam(a.e)}]}
        self.istekler.append(form)
        # PKCE: gerçek sağlayıcı gibi doğrulayıcının özetini ilk istekteki değerle karşılaştırır
        if auth._b64(hashlib.sha256(form["code_verifier"].encode()).digest()) != self.challenge:
            raise google_giris.GoogleHata("dogrulama", "invalid_grant")
        return {"access_token": "saklanmamali", "id_token": _imzala(self.govde(), self.anahtar)}


@pytest.fixture
def sahte(monkeypatch):
    s = SahteGoogle()
    monkeypatch.setattr(google_giris, "_http_json", s.http)
    monkeypatch.setattr(google_giris, "_onbellek", {})
    monkeypatch.setattr(settings.google, "client_id", ISTEMCI)
    monkeypatch.setattr(settings.google, "client_secret", "pytest")
    monkeypatch.setattr(settings.google, "redirect_uri", "http://testserver/api/auth/google/callback")
    return s


# --------------------------------------------------------------------------- kimlik belirteci (DB gerekmez)
def test_gecerli_belirtec_kabul_edilir(sahte):
    sahte.nonce = "n1"
    assert google_giris.kimlik_belirteci_dogrula(_imzala(sahte.govde()), "n1")["sub"] == "g-1"


@pytest.mark.parametrize("degisiklik", [
    {"iss": "https://kotu.example"}, {"aud": "baska-istemci"}, {"azp": "baska-istemci"},
    {"aud": [ISTEMCI, "x"], "azp": "x"}, {"exp": int(time.time()) - 3600}, {"nonce": "baska"}, {"sub": ""}])
def test_yanlis_alanli_belirtec_reddedilir(sahte, degisiklik):
    sahte.nonce, sahte.degisiklik = "n1", degisiklik
    with pytest.raises(google_giris.GoogleHata) as h:
        google_giris.kimlik_belirteci_dogrula(_imzala(sahte.govde()), "n1")
    assert h.value.kod == "dogrulama"


def test_yanlis_imza_ve_algoritma_reddedilir(sahte):
    sahte.nonce = "n1"
    for b in (_imzala(sahte.govde(), YABANCI), _imzala(sahte.govde(), alg="none"),
              _imzala(sahte.govde(), alg="HS256"), "bozuk", ""):
        with pytest.raises(google_giris.GoogleHata) as h:
            google_giris.kimlik_belirteci_dogrula(b, "n1")
        assert h.value.kod == "dogrulama"


def test_akis_cerezi_oturum_tokeni_yerine_gecmez(sahte):
    _, cerez = google_giris.baslat()
    assert auth.token_coz(cerez) is None
    with pytest.raises(google_giris.GoogleHata):
        google_giris._akis_oku(cerez[:-3] + "abc")
    with pytest.raises(google_giris.GoogleHata):
        google_giris._akis_oku(google_giris._akis_yaz({"state": "s", "nonce": "n", "pkce": "p", "exp": 1}))


# --------------------------------------------------------------------------- uçtan uca (DB gerekir)
@pytest.fixture(scope="module")
def istemci():
    if not REPO.available:
        pytest.skip(f"PostgreSQL yok: {REPO.last_error}")
    REPO.init_schema(with_index=False)
    eski, settings.auth_enabled = settings.auth_enabled, True
    with TestClient(app, follow_redirects=False) as c:
        yield c
    settings.auth_enabled = eski


@pytest.fixture
def hesap(istemci):
    def sil():
        with REPO.conn() as c:
            c.execute("DELETE FROM kullanici WHERE eposta=%s", (EPOSTA,))
    sil()
    istemci.cookies.clear()
    REPO.kullanici_olustur(EPOSTA, "Pytest Google", auth.parola_ozeti(secrets.token_urlsafe(16)), "hekim")
    yield
    sil()


def _basla(c, sahte) -> str:
    r = c.get("/api/auth/google/basla")
    assert r.status_code == 303 and r.headers["location"].startswith("https://sahte.test/auth?")
    cerez = r.headers["set-cookie"].lower()
    assert "httponly" in cerez and "samesite=lax" in cerez
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert q["response_type"] == "code" and q["code_challenge_method"] == "S256" and "openid" in q["scope"]
    sahte.nonce, sahte.challenge = q["nonce"], q["code_challenge"]
    return q["state"]


def _don(c, state, **ek):
    return c.get("/api/auth/google/callback", params={"code": "kod", "state": state, **ek})


def _hata(r) -> str:
    assert r.status_code == 303 and auth.OTURUM_COOKIE + "=" not in r.headers.get("set-cookie", "")
    return parse_qs(urlsplit(r.headers["location"]).query)["google_hata"][0]


def _bagli_sub():
    with REPO.conn() as c:
        return c.execute("SELECT google_sub FROM kullanici WHERE eposta=%s", (EPOSTA,)).fetchone()[0]


def test_google_ile_giris_oturum_acar_ve_hesabi_baglar(istemci, hesap, sahte):
    r = _don(istemci, _basla(istemci, sahte))
    assert r.status_code == 303 and r.headers["location"] == "/"
    me = istemci.get("/api/auth/me").json()
    assert me["kullanici"] == {"eposta": EPOSTA, "ad": "Pytest Google", "rol": "hekim"} and me["google"] == "kod"
    assert istemci.get("/api/admin/ozet").status_code == 403              # rol Google'dan değil hesaptan gelir
    assert _bagli_sub() == "g-1"
    # Sonraki girişte e-posta değişmiş olsa da hesap `sub` ile bulunur
    sahte.degisiklik = {"email": "yeni-adres@example.com"}
    assert _don(istemci, _basla(istemci, sahte)).headers["location"] == "/"
    assert istemci.get("/api/auth/me").json()["kullanici"]["eposta"] == EPOSTA


def test_acik_oturum_varken_google_girisi_yeni_oturuma_gecer(istemci, hesap, sahte):
    """Ara katman, dönüş yanıtındaki yeni oturum çerezinin üzerine eskisini yazmamalı."""
    istemci.cookies.set(auth.OTURUM_COOKIE, auth.token_uret("eski@localhost", "Eski", "yonetici"))
    r = _don(istemci, _basla(istemci, sahte))
    yazilan = [v for v in r.headers.get_list("set-cookie") if v.startswith(auth.OTURUM_COOKIE + "=")]
    assert len(yazilan) == 1
    assert auth.token_coz(yazilan[0].split(";")[0].split("=", 1)[1])["sub"] == EPOSTA


def test_state_uyusmazsa_veya_cerez_yoksa_reddedilir(istemci, hesap, sahte):
    state = _basla(istemci, sahte)
    assert _hata(_don(istemci, "baska")) == "akis"
    istemci.cookies.clear()
    assert _hata(_don(istemci, state)) == "akis"
    assert not sahte.istekler                                             # kod hiç kullanılmadı


def test_kullanici_vazgecerse_giris_ekranina_doner(istemci, hesap, sahte):
    state = _basla(istemci, sahte)
    assert _hata(istemci.get("/api/auth/google/callback", params={"error": "access_denied", "state": state})) == "iptal"


@pytest.mark.parametrize("degisiklik,kod", [
    ({"email": "pytest-hesapsiz@gmail.com"}, "hesap_yok"),                # kendiliğinden hesap açılmaz
    ({"email_verified": False}, "eposta_guvenilmez"),
    ({"nonce": "tekrar-oynatma"}, "dogrulama")])
def test_reddedilen_kimlikler(istemci, hesap, sahte, degisiklik, kod):
    sahte.degisiklik = degisiklik
    assert _hata(_don(istemci, _basla(istemci, sahte))) == kod
    assert _bagli_sub() is None
    assert REPO.kullanici_getir("pytest-hesapsiz@gmail.com") is None


def test_pasif_baska_kimlik_ve_guvenilmez_eposta(istemci, hesap, sahte):
    # Google'ın sahibini kesin bilmediği adres (gmail/Workspace dışı) var olan hesaba bağlanmaz
    assert REPO.google_giris("g-9", EPOSTA, False)["durum"] == "eposta_guvenilmez"
    assert REPO.google_giris("g-1", EPOSTA, True)["durum"] == "tamam"
    sahte.degisiklik = {"sub": "g-2"}
    assert _hata(_don(istemci, _basla(istemci, sahte))) == "baska_kimlik"
    with REPO.conn() as c:
        c.execute("UPDATE kullanici SET aktif=FALSE WHERE eposta=%s", (EPOSTA,))
    sahte.degisiklik = {}
    assert _hata(_don(istemci, _basla(istemci, sahte))) == "pasif"


def test_yapilandirilmamissa_kapali(istemci, sahte, monkeypatch):
    monkeypatch.setattr(settings.google, "client_secret", "")
    monkeypatch.setattr(settings.google, "client_id", "")
    istemci.cookies.clear()
    assert istemci.get("/api/auth/me").json()["google"] is None
    assert istemci.get("/api/auth/google/nonce").status_code == 404
    assert _hata(istemci.get("/api/auth/google/basla")) == "yapilandirilmamis"


def test_farkli_ana_bilgisayardan_baslarsa_donus_adresine_gecer(istemci, sahte):
    """localhost'ta açılan sayfanın çerezi 127.0.0.1'e gitmez; akış dönüş adresinin kökünde başlar."""
    r = istemci.get("http://localhost/api/auth/google/basla")
    assert r.headers["location"] == "http://testserver/api/auth/google/basla?k=1"


# --------------------------------------------------------------------------- gizli anahtarsız düğme
YENI = "pytest-hesapsiz@gmail.com"


@pytest.fixture
def dugme(sahte, monkeypatch):
    monkeypatch.setattr(settings.google, "client_secret", "")
    monkeypatch.setattr(settings, "host", "127.0.0.1")
    monkeypatch.setattr(settings, "auth_enabled", True)
    return sahte


def _dugme_giris(c, sahte, **degisiklik):
    j = c.get("/api/auth/google/nonce").json()
    assert j["client_id"] == ISTEMCI
    sahte.nonce, sahte.degisiklik = j["nonce"], degisiklik
    return c.post("/api/auth/google/kimlik", json={"credential": _imzala(sahte.govde())})


def test_dugme_veri_tabani_yokken_hekim_oturumu_acar(dugme, monkeypatch):
    monkeypatch.setattr(server, "get_repository", lambda: SimpleNamespace(available=False, last_error="yok"))
    c = TestClient(app)
    assert c.get("/api/auth/me").json()["google"] == "dugme"
    r = _dugme_giris(c, dugme, name="Ayşe  Yılmaz")
    assert r.status_code == 200 and r.json()["kullanici"] == {"eposta": EPOSTA, "ad": "Ayşe Yılmaz", "rol": "hekim"}
    assert c.get("/api/auth/me").json()["kullanici"]["rol"] == "hekim"
    assert not dugme.istekler                                             # belirteç uç noktası hiç çağrılmadı


def test_dugme_nonce_cerezi_ve_tek_kullanim(dugme, monkeypatch):
    monkeypatch.setattr(server, "get_repository", lambda: SimpleNamespace(available=False, last_error="yok"))
    c = TestClient(app)
    dugme.nonce = c.get("/api/auth/google/nonce").json()["nonce"]
    belirtec = {"credential": _imzala(dugme.govde())}
    assert TestClient(app).post("/api/auth/google/kimlik", json=belirtec).json()["kod"] == "akis"   # başka tarayıcı
    assert c.post("/api/auth/google/kimlik", json=belirtec).status_code == 200
    assert c.post("/api/auth/google/kimlik", json=belirtec).json()["kod"] == "akis"                 # tekrar oynatma
    r = _dugme_giris(c, dugme, nonce="baska")
    assert r.status_code == 401 and r.json()["kod"] == "dogrulama"
    c.cookies.set(google_giris.AKIS_COOKIE, google_giris.baslat()[1])                               # kod akışının çerezi
    assert c.post("/api/auth/google/kimlik", json=belirtec).json()["kod"] == "akis"


def test_dugme_disa_acik_sunucuda_kapali(dugme, monkeypatch):
    monkeypatch.setattr(settings, "host", "0.0.0.0")
    c = TestClient(app)
    assert c.get("/api/auth/me").json()["google"] is None
    assert c.get("/api/auth/google/nonce").status_code == 404
    assert c.post("/api/auth/google/kimlik", json={"credential": "x"}).status_code == 404


def test_gizli_anahtar_varsa_dugme_yolu_kapali(sahte):
    assert google_giris.yontem() == "kod"
    assert TestClient(app).post("/api/auth/google/kimlik", json={"credential": "x"}).status_code == 404


def test_dugme_yeni_hekim_hesabi_acar_var_olani_korur(istemci, hesap, dugme):
    def sil():
        with REPO.conn() as c:
            c.execute("DELETE FROM kullanici WHERE eposta=%s", (YENI,))
    sil()
    try:
        for _ in range(2):                                                # ikinci giriş aynı hesabı bulur
            r = _dugme_giris(istemci, dugme, email=YENI, sub="g-yeni", name="Yeni Kişi")
            assert r.json()["kullanici"] == {"eposta": YENI, "ad": "Yeni Kişi", "rol": "hekim"}
        assert istemci.get("/api/admin/ozet").status_code == 403
        # Var olan hesaba, sahibi kesin olmayan adresle bağlanılamaz ve ikinci hesap açılmaz
        monkey = {"email": YENI, "sub": "g-baska"}
        assert _dugme_giris(istemci, dugme, **monkey).json()["kod"] == "baska_kimlik"
    finally:
        sil()


def test_gizli_anahtar_kodda_yok():
    """Depoya giren kaynaklarda Google gizli anahtarı (GOCSPX-) bulunmamalı."""
    kok = settings.paths.web_dir.parent
    for d in ("cardiac_twin", "web", "scripts", "docs"):
        for p in (kok / d).rglob("*"):
            if p.suffix in (".py", ".js", ".html", ".md", ".sql", ".json"):
                assert not re.search(r"GOCSPX-[\w-]{10,}", p.read_text(encoding="utf-8")), p
