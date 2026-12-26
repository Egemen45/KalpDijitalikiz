"""Kimlik doğrulama ve yetkilendirme (FG-28/29/38/39/40, FOG-10/18/19, VTG-28).

* Parolalar bcrypt ile tuzlanmış özet olarak saklanır; düz metin hiçbir yerde tutulmaz (FOG-18).
* Oturum, HS256 imzalı bir JWT ile taşınır. Token HttpOnly + SameSite=Strict çerezdedir; JavaScript
  okuyamaz. İmza anahtarı `data/jwt_secret` dosyasındadır (git dışı), yoksa ilk açılışta üretilir.
* 30 dakika işlem yapılmayan oturum kapanır (FOG-18): her istekte `sl` (son işlem) damgası yenilenir.
* Çıkışta token kimliği (jti) `iptal_token` tablosuna yazılır ve yeniden kullanılamaz (FG-40).
* Roller: hekim (simülasyon/sorgu/not) ve yonetici (veri yükleme, yapılandırma, kullanıcı) (FOG-10).
* E-posta yalnızca kimlik doğrulama amacıyla işlenir, üçüncü tarafla paylaşılmaz (FOG-19/KVKK).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time

from .config import settings

log = logging.getLogger(__name__)

try:
    import bcrypt
except ImportError:  # pragma: no cover
    bcrypt = None

OTURUM_COOKIE = "ct_oturum"
ROLLER = ("hekim", "yonetici")
TOKEN_OMRU_SN = 12 * 3600           # mutlak üst sınır
ISLEMSIZLIK_SN = 30 * 60            # FOG-18: 30 dk


def _anahtar() -> bytes:
    """İmza anahtarı; yoksa üretilip data/jwt_secret dosyasına yazılır (paylaşılmaz)."""
    p = settings.paths.data_dir / "jwt_secret"
    if not p.exists():
        p.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        log.info("JWT imza anahtarı üretildi: %s", p)
    return p.read_text(encoding="utf-8").strip().encode()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# --------------------------------------------------------------------------- tanıtım hesabı
# README'de herkese açık yazılı hesap; gizli değildir. Sunucu yalnızca bu bilgisayara açıkken geçerlidir.
TANITIM_EPOSTA, TANITIM_PAROLA = "admin@gmail.com", "admin123"


def yerel_sunucu() -> bool:
    """Sunucu yalnızca bu bilgisayardan mı erişilebilir?"""
    return settings.host in ("127.0.0.1", "localhost", "::1")


def tanitim_acik() -> bool:
    return bool(settings.tanitim_giris) and yerel_sunucu()


def tanitim_dogrula(eposta: str, parola: str) -> bool:
    """Veri tabanı yokken README'deki hesapla giriş (projeyi indirip deneyen kişi için)."""
    return (tanitim_acik() and eposta.strip().lower() == TANITIM_EPOSTA
            and hmac.compare_digest(parola.encode("utf-8"), TANITIM_PAROLA.encode("utf-8")))


# --------------------------------------------------------------------------- parola
def parola_ozeti(parola: str) -> str:
    if bcrypt is None:
        raise RuntimeError("bcrypt kurulu değil: py -3.13 -m pip install bcrypt")
    if len(parola) < 8:
        raise ValueError("Parola en az 8 karakter olmalıdır.")
    return bcrypt.hashpw(parola.encode("utf-8"), bcrypt.gensalt()).decode()


def parola_dogrula(parola: str, ozet: str) -> bool:
    if bcrypt is None or not ozet:
        return False
    try:
        return bcrypt.checkpw(parola.encode("utf-8"), ozet.encode())
    except ValueError:
        return False


# --------------------------------------------------------------------------- token
def token_uret(eposta: str, ad_soyad: str, rol: str, jti: str | None = None, iat: float | None = None) -> str:
    now = time.time()
    govde = {"sub": eposta, "ad": ad_soyad, "rol": rol, "iat": int(iat or now),
             "exp": int((iat or now) + TOKEN_OMRU_SN), "sl": int(now),
             "jti": jti or secrets.token_urlsafe(12)}
    bas = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    gov = _b64(json.dumps(govde, separators=(",", ":")).encode())
    imza = _b64(hmac.new(_anahtar(), f"{bas}.{gov}".encode(), hashlib.sha256).digest())
    return f"{bas}.{gov}.{imza}"


def token_coz(token: str) -> dict | None:
    """Geçerliyse gövdeyi döndürür; imza/süre/işlemsizlik hatasında None."""
    try:
        bas, gov, imza = token.split(".")
        beklenen = _b64(hmac.new(_anahtar(), f"{bas}.{gov}".encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(imza, beklenen):
            return None
        p = json.loads(_b64d(gov))
    except Exception:  # noqa: BLE001
        return None
    now = time.time()
    if now > p.get("exp", 0):
        return None
    if now - p.get("sl", 0) > ISLEMSIZLIK_SN:      # FOG-18
        return None
    return p


def token_tazele(p: dict) -> str:
    """Aynı oturumu (jti, iat) koruyarak son işlem damgasını yeniler."""
    return token_uret(p["sub"], p.get("ad", ""), p["rol"], p.get("jti"), p.get("iat"))


def cerez_ayarla(response, token: str, https: bool | None = None):
    response.set_cookie(OTURUM_COOKIE, token, httponly=True, samesite="strict",
                        secure=bool(settings.https if https is None else https),
                        max_age=TOKEN_OMRU_SN, path="/")


def cerez_sil(response):
    response.delete_cookie(OTURUM_COOKIE, path="/")
