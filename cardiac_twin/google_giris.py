"""Google ile giriş: OAuth 2.0 yetkilendirme kodu akışı + PKCE, OpenID Connect kimlik doğrulaması.

Akış (tamamı sunucuda; tarayıcı yalnızca yönlendirilir):
  1. `baslat`  : state, nonce ve PKCE doğrulayıcısı üretilir, imzalı ve kısa ömürlü bir çereze konur;
                 kullanıcı Google'ın yetkilendirme adresine gönderilir.
  2. Google    : kullanıcı onaylar, tarayıcı `code` + `state` ile geri döner.
  3. `tamamla` : state çerezle karşılaştırılır (CSRF), kod belirtece çevrilir, kimlik belirtecinin (ID token)
                 RS256 imzası, iss, aud, azp, exp ve nonce alanları doğrulanır.

* Uç adresler ve imza anahtarları Google'ın OpenID keşif belgesinden okunur, koda gömülmez.
* İstemci gizli anahtarı yalnızca .env'dedir; Google belirteçleri saklanmaz ve loglanmaz.
* Buradan çıkan kimlik tek başına oturum açmaz: hesabı `sp_google_giris` arar, yeni hesap açılmaz (FG-38).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import auth
from .config import settings

KESIF_ADRESI = "https://accounts.google.com/.well-known/openid-configuration"
YAYINCILAR = ("https://accounts.google.com", "accounts.google.com")
COOKIE_YOLU = "/api/auth/google"
BASLA_YOLU = COOKIE_YOLU + "/basla"
DONUS_YOLU = COOKIE_YOLU + "/callback"
AKIS_COOKIE = "ct_google_akis"
AKIS_OMRU_SN = 10 * 60
SAAT_PAYI_SN = 60                   # Google ile bu makinenin saati arasındaki kabul edilen fark
ONBELLEK_SN = 3600


class GoogleHata(Exception):
    """`kod` giriş ekranındaki açıklamayı seçer; mesaj yalnızca log içindir (gizli değer içermez)."""

    def __init__(self, kod: str, mesaj: str = ""):
        super().__init__(mesaj or kod)
        self.kod = kod


# --------------------------------------------------------------------------- adresler ve HTTP
def donus_adresi() -> str:
    g = settings.google
    return g.redirect_uri or (f"{'https' if settings.https else 'http'}://{settings.host}:{settings.port}"
                              f"{DONUS_YOLU}")


def donus_koku() -> str:
    p = urllib.parse.urlsplit(donus_adresi())
    return f"{p.scheme}://{p.netloc}"


def _http_json(adres: str, form: dict | None = None) -> dict:
    veri = urllib.parse.urlencode(form).encode() if form is not None else None
    try:
        with urllib.request.urlopen(urllib.request.Request(adres, data=veri), timeout=10) as y:  # noqa: S310
            return json.loads(y.read())
    except urllib.error.HTTPError as e:
        try:                                    # yalnızca standart hata kodu (ör. invalid_grant) loglanır
            neden = str(json.loads(e.read()).get("error", ""))[:60]
        except Exception:  # noqa: BLE001
            neden = ""
        raise GoogleHata("ulasilamadi" if e.code >= 500 else "dogrulama",
                         f"Google {e.code} döndü {neden}") from None
    except (OSError, ValueError) as e:
        raise GoogleHata("ulasilamadi", f"{type(e).__name__}: {e}") from None


_onbellek: dict[str, tuple[float, dict]] = {}
_kilit = threading.Lock()


def _onbellekli(adres: str, tazele: bool = False) -> dict:
    with _kilit:
        zaman, veri = _onbellek.get(adres, (0.0, {}))
        if tazele or time.time() - zaman > ONBELLEK_SN:
            veri = _http_json(adres)
            _onbellek[adres] = (time.time(), veri)
        return veri


# --------------------------------------------------------------------------- akış çerezi
def _akis_imza(govde: str) -> str:
    # Önek, bu imzanın oturum token'ı imzasının yerine kullanılmasını engeller.
    return auth._b64(hmac.new(auth._anahtar(), b"google-akis." + govde.encode(), hashlib.sha256).digest())


def _akis_yaz(d: dict) -> str:
    govde = auth._b64(json.dumps(d, separators=(",", ":")).encode())
    return f"{govde}.{_akis_imza(govde)}"


def _akis_oku(cerez: str) -> dict:
    try:
        govde, imza = cerez.split(".")
        if not hmac.compare_digest(imza.encode(), _akis_imza(govde).encode()):
            raise ValueError("imza")
        d = json.loads(auth._b64d(govde))
        if time.time() > d["exp"]:
            raise ValueError("süre")
        return d
    except Exception:  # noqa: BLE001
        raise GoogleHata("akis", "akış çerezi yok, bozuk veya süresi dolmuş") from None


# --------------------------------------------------------------------------- 1. adım
def baslat() -> tuple[str, str]:
    """(Google yetkilendirme adresi, akış çerezinin değeri)"""
    akis = {"state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32),
            "pkce": secrets.token_urlsafe(64), "exp": int(time.time()) + AKIS_OMRU_SN}
    ozet = auth._b64(hashlib.sha256(akis["pkce"].encode()).digest())
    sorgu = urllib.parse.urlencode({
        "client_id": settings.google.client_id, "redirect_uri": donus_adresi(), "response_type": "code",
        "scope": "openid email", "state": akis["state"], "nonce": akis["nonce"],
        "code_challenge": ozet, "code_challenge_method": "S256", "prompt": "select_account"})
    return f"{_onbellekli(KESIF_ADRESI)['authorization_endpoint']}?{sorgu}", _akis_yaz(akis)


# --------------------------------------------------------------------------- 2. adım
def tamamla(parametreler: dict, cerez: str) -> dict:
    """Dönüş isteğini doğrular. -> {"sub", "eposta", "eposta_guvenilir"}"""
    akis = _akis_oku(cerez)
    if not hmac.compare_digest(str(parametreler.get("state", "")).encode(), akis["state"].encode()):
        raise GoogleHata("akis", "state uyuşmuyor")
    if parametreler.get("error"):
        iptal = parametreler["error"] == "access_denied"
        raise GoogleHata("iptal" if iptal else "dogrulama", f"Google: {str(parametreler['error'])[:60]!r}")
    if not parametreler.get("code"):
        raise GoogleHata("dogrulama", "yetkilendirme kodu yok")
    yanit = _http_json(_onbellekli(KESIF_ADRESI)["token_endpoint"], {
        "grant_type": "authorization_code", "code": parametreler["code"], "redirect_uri": donus_adresi(),
        "client_id": settings.google.client_id, "client_secret": settings.google.client_secret,
        "code_verifier": akis["pkce"]})
    p = kimlik_belirteci_dogrula(yanit.get("id_token") or "", akis["nonce"])
    eposta = str(p.get("email") or "").strip().lower()
    if not eposta or p.get("email_verified") not in (True, "true"):
        raise GoogleHata("eposta_guvenilmez", "e-posta yok veya doğrulanmamış")
    # Google yalnızca gmail.com ve Workspace (`hd`) adreslerinin bugünkü sahibini kesin bilir. Diğerlerinde
    # doğrulama eski kalmış olabilir; böyle bir adresle var olan hesaba ilk bağlanma yapılmaz.
    guvenilir = eposta.endswith(("@gmail.com", "@googlemail.com")) or bool(p.get("hd"))
    return {"sub": p["sub"], "eposta": eposta, "eposta_guvenilir": guvenilir}


def _imza_anahtari(kid: str) -> dict:
    adres = _onbellekli(KESIF_ADRESI)["jwks_uri"]
    for tazele in (False, True):                # Google anahtarları döndürür: bulunamazsa bir kez yenile
        for k in _onbellekli(adres, tazele).get("keys", []):
            if k.get("kid") == kid and k.get("kty") == "RSA":
                return k
    raise GoogleHata("dogrulama", "imza anahtarı bulunamadı")


def kimlik_belirteci_dogrula(belirtec: str, nonce: str) -> dict:
    """OpenID Connect Core §3.1.3.7: imza + iss + aud + azp + exp + nonce."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    try:
        bas, gov, imza = belirtec.split(".")
        baslik = json.loads(auth._b64d(bas))
        if baslik.get("alg") != "RS256":        # "none" veya HS256 ile kandırma denemesi
            raise GoogleHata("dogrulama", "beklenmeyen imza algoritması")
        k = _imza_anahtari(str(baslik.get("kid", "")))
        n, e = (int.from_bytes(auth._b64d(k[a]), "big") for a in ("n", "e"))
        rsa.RSAPublicNumbers(e, n).public_key().verify(
            auth._b64d(imza), f"{bas}.{gov}".encode(), padding.PKCS1v15(), hashes.SHA256())
        p = json.loads(auth._b64d(gov))
        hedef = p.get("aud")
        hedefler = hedef if isinstance(hedef, list) else [hedef]
        istemci = settings.google.client_id
        kontroller = {
            "iss": p.get("iss") in YAYINCILAR,
            "aud": istemci in hedefler,
            "azp": p.get("azp", istemci) == istemci and (len(hedefler) == 1 or "azp" in p),
            "exp": time.time() < float(p.get("exp", 0)) + SAAT_PAYI_SN,
            "nonce": hmac.compare_digest(str(p.get("nonce", "")).encode(), nonce.encode()),
            "sub": isinstance(p.get("sub"), str) and bool(p["sub"]),
        }
    except GoogleHata:
        raise
    except InvalidSignature:
        raise GoogleHata("dogrulama", "kimlik belirteci imzası geçersiz") from None
    except Exception as e:  # noqa: BLE001
        raise GoogleHata("dogrulama", f"kimlik belirteci okunamadı ({type(e).__name__})") from None
    bozuk = [ad for ad, tamam in kontroller.items() if not tamam]
    if bozuk:
        raise GoogleHata("dogrulama", f"kimlik belirteci reddedildi: {', '.join(bozuk)}")
    return p
