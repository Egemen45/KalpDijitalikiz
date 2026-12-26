"""Backend/API: REST kontrol uç noktaları + WebSocket ile gerçek zamanlı yayın (Starlette/uvicorn).

İş parçacıklarından gelen mesajlar asyncio olay döngüsüne `call_soon_threadsafe` ile aktarılır;
yavaş istemciler için istemci başına sınırlı kuyruk (taşarsa en eski ekran paketi düşer, sayılır).
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import decimal
import json
import logging
import math
import secrets
import time
import uuid

import numpy as np
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import auth as kimlik
from . import db_errors, disa_aktarma, google_giris
from .bildirim import get_bildirim
from .config import settings
from .dataset_manager import BEAT_SYMBOL_DESC, get_dataset_manager
from .logging_setup import setup_logging
from .pipeline import SessionManager
from .repository import get_repository
from .signal_processing import FEATURE_NAMES

setup_logging()
log = logging.getLogger("server")
manager = SessionManager()
clients: set["Client"] = set()
loop: asyncio.AbstractEventLoop | None = None
ws_stats = {"sent": 0, "dropped": 0}


def _clean(o):
    """JSON için NaN/numpy/veri tabanı tipi (datetime, Decimal) temizliği."""
    if isinstance(o, (datetime.datetime, datetime.date)):
        return o.isoformat(sep=" ", timespec="seconds") if isinstance(o, datetime.datetime) else o.isoformat()
    if isinstance(o, decimal.Decimal):
        f = float(o)
        return int(f) if f.is_integer() else round(f, 6)
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.ndarray):
        return _clean(o.tolist())
    return o


def J(data, status=200):
    return JSONResponse(_clean(data), status_code=status)


class Client:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.q: asyncio.Queue = asyncio.Queue(maxsize=400)
        self.eposta: str | None = None       # giriş yapmış kullanıcı (uyarı e-postası için)

    def offer(self, text: str, droppable: bool):
        if self.q.full():
            if droppable:
                ws_stats["dropped"] += 1
                return
            try:
                self.q.get_nowait()
                ws_stats["dropped"] += 1
            except asyncio.QueueEmpty:
                pass
        self.q.put_nowait(text)


def publish(msg: dict):
    if loop is None or not clients:
        return
    text = json.dumps(_clean(msg), ensure_ascii=False, separators=(",", ":"))
    droppable = msg.get("type") == "samples"

    def _send():
        for c in list(clients):
            c.offer(text, droppable)
    loop.call_soon_threadsafe(_send)


manager.publish = publish


# --------------------------------------------------------------------------- REST
async def api_status(request: Request):
    repo = get_repository()
    s = manager.session
    return J({"db": {"available": repo.available, "error": repo.last_error,
                     "backend": "PostgreSQL + pgvector"},
              "session": None if not s else {"record_id": s.rec.record_id, "state": s.state},
              "data_source": "Dosya tabanlı yeniden oynatma (INCART). Canlı hasta verisi DEĞİLDİR.",
              "disclaimer": "Bu sistem teşhis koymaz. Araştırma/eğitim amaçlı karar destek prototipidir."})


async def api_patients(request: Request):
    dm = get_dataset_manager()
    out = []
    for p in dm.incart_patients():
        recs = [dm.incart_record(r) for r in sorted(p.records)]
        out.append({"patient_code": p.patient_code, "synthetic_name": f"{p.synthetic_first} {p.synthetic_last}",
                    "age": p.age, "sex": p.sex, "dataset_diagnoses": p.diagnoses,
                    "records": [{"record_id": r.record_id, "duration_s": r.duration_s, "fs": r.fs, "notes": r.notes,
                                 "category": r.category, "beat_counts": r.beat_counts, "rhythm_notes": r.rhythm_notes}
                                for r in recs]})
    return J({"dataset": "INCART", "patients": out, "beat_symbols": BEAT_SYMBOL_DESC})


class IstekHatasi(Exception):
    """İstemciden gelen veri okunamadı/geçersiz (HTTP 400). Hata ara katmanı Türkçe JSON'a çevirir."""

    def __init__(self, mesaj: str):
        super().__init__(mesaj)
        self.mesaj = mesaj


async def _body(request: Request) -> dict:
    """İstek gövdesini okur. Boş gövde {} sayılır; bozuk JSON 400 ile reddedilir (FOG-11)."""
    ham = await request.body()
    if not ham.strip():
        return {}
    try:
        veri = json.loads(ham)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise IstekHatasi(f"İstek gövdesi JSON olarak okunamadı: {e}") from e
    if not isinstance(veri, dict):
        raise IstekHatasi("İstek gövdesi bir JSON nesnesi olmalıdır.")
    return veri


def psycopg_hatasi(e: Exception) -> bool:
    try:
        import psycopg
    except ImportError:  # pragma: no cover
        return False
    return isinstance(e, psycopg.Error)


def _sahiplen(request: Request, yeni_izlem: bool = False):
    """İzlemeyi yükleyen/başlatan kullanıcı, hasta uyarılarının e-posta alıcısı olur."""
    get_bildirim().sahip_ayarla((request.scope.get("kullanici") or {}).get("sub"), yeni_izlem)


def _sahip_devret(cikan: str):
    """Sahip çıkış yaparsa uyarılar, ekranı açık olan başka bir kullanıcıya geçer; yoksa yedek alıcıya."""
    if get_bildirim().sahip == cikan:
        get_bildirim().sahip_ayarla(next((c.eposta for c in list(clients) if c.eposta and c.eposta != cikan), None))


async def api_load(request: Request):
    b = await _body(request)
    try:
        rid = str(b["record_id"])
        speed = float(b.get("speed", 1.0))
        if speed not in settings.stream.allowed_speeds:
            return J({"error": f"hız {settings.stream.allowed_speeds} değerlerinden biri olmalı"}, 400)
        filters = {k: b[k] for k in ("sex", "age_min", "age_max", "superclass") if b.get(k) not in (None, "")}
        s = await asyncio.to_thread(manager.load, rid, float(b.get("start_s", 0)), speed, int(b.get("k", 10)), filters)
        _sahiplen(request, yeni_izlem=True)
        return J({"ok": True, "twin": s.twin.snapshot(), "stream": s.emulator.stats()})
    except KeyError as e:
        return J({"error": f"Geçersiz kayıt: {e}"}, 404)
    except FileNotFoundError as e:
        log.warning("Kayıt dosyası yok: %s", e)
        return J({"error": f"{rid} kaydının dosyası bu bilgisayarda yok. GitHub sürümünde yalnızca I08 (Seda Kurt) "
                           "bulunur; diğerleri için README'deki INCART bağlantısını kullanın."}, 404)
    except Exception as e:  # noqa: BLE001
        log.exception("yükleme hatası")
        return J({"error": f"Kayıt yüklenemedi: {e}"}, 500)


def _control(fn, sahiplen: bool = False):
    async def handler(request: Request):
        b = await _body(request)
        try:
            s = manager.require()
            if sahiplen:
                _sahiplen(request)
            res = fn(s, b)
            return J({"ok": True, "state": s.state, "stream": s.emulator.stats(), **(res or {})})
        except RuntimeError as e:
            return J({"error": str(e)}, 409)
        except (ValueError, KeyError) as e:
            return J({"error": str(e)}, 400)
    return handler


def _speed(s, b):
    v = float(b["speed"])
    if v not in settings.stream.allowed_speeds:
        raise ValueError(f"hız {settings.stream.allowed_speeds} değerlerinden biri olmalı")
    s.set_speed(v)


def _query(s, b):
    s.k = max(1, min(50, int(b.get("k", s.k))))
    s.filters = {k: b[k] for k in ("sex", "age_min", "age_max", "superclass") if b.get(k) not in (None, "")}
    return {"k": s.k, "filters": s.filters}


async def api_reset(request: Request):
    try:
        s = await asyncio.to_thread(manager.reset)
        _sahiplen(request, yeni_izlem=True)
        return J({"ok": True, "state": s.state, "twin": s.twin.snapshot(), "stream": s.emulator.stats()})
    except RuntimeError as e:
        return J({"error": str(e)}, 409)


async def api_twin(request: Request):
    s = manager.session
    if not s:
        return J({"error": "oturum yok"}, 404)
    return J({"twin": s.twin.snapshot(), "history": s.twin.history()})


async def api_snapshot(request: Request):
    s = manager.session
    key = request.path_params["key"]
    if not s or key not in s.twin.snapshots:
        return J({"error": "kesit bulunamadı (yalnızca bellekte son kesitler tutulur)"}, 404)
    return J(s.twin.snapshots[key])


async def api_metrics(request: Request):
    s = manager.session
    base = {"websocket": {"clients": len(clients), **ws_stats}}
    if s:
        base.update(await asyncio.to_thread(s.metrics))
    return J(base)


async def api_db_history(request: Request):
    """VTG-18: türetilmiş ölçümlerin veri tabanından geriye dönük görüntülenmesi."""
    s = manager.session
    repo = get_repository()
    if not s or not repo.available or not s.twin.identity.db_oturum_id:
        return J({"error": "veri tabanı veya oturum yok"}, 404)
    oid = s.twin.identity.db_oturum_id
    return J({"segments": await asyncio.to_thread(repo.session_history, oid),
              "alerts": await asyncio.to_thread(repo.alerts, oid)})


async def api_calibration(request: Request):
    p = settings.paths.data_dir / "vector_calibration.json"
    v = settings.paths.data_dir / "validation_incart.json"
    return J({"vector": json.loads(p.read_text(encoding="utf-8")) if p.exists() else None,
              "incart_offline": json.loads(v.read_text(encoding="utf-8"))["summary"] if v.exists() else None,
              "feature_names": FEATURE_NAMES})


async def api_drugs(request: Request):
    """FG-42 / VTG-19/20: simülasyonda kullanılabilecek ilaçlar ve saatlere göre etki tablosu."""
    from .drug_effects import get_drug_table
    t = await asyncio.to_thread(get_drug_table)
    c = settings.drug
    return J({**t.summary(), "compressions_s_per_h": list(c.allowed_compressions),
              "default_compression_s_per_h": c.default_compression_s_per_h,
              "delta_qtc_alert_ms": c.delta_qtc_alert_ms,
              "disclaimer": "Simülasyon sonuçları ortalama etkidir; gerçek klinik sonuç değildir ve tedavi önerisi içermez."})


async def api_drug_start(request: Request):
    b = await _body(request)
    try:
        s = manager.require()
        res = s.start_drug(str(b.get("drug", "")), b.get("compression_s_per_h"))
        return J({"ok": True, **res})
    except RuntimeError as e:
        return J({"error": str(e)}, 409)
    except ValueError as e:
        return J({"error": str(e)}, 400)


async def api_drug_stop(request: Request):
    try:
        return J(manager.require().stop_drug())
    except RuntimeError as e:
        return J({"error": str(e)}, 409)


async def api_drug_query(request: Request):
    """Benzer ilaç yanıtı aramasının filtreleri (FG-16/17): ilaç, geçmiş simülasyonlar dahil mi.
    Cinsiyet/yaş/k, mevcut /api/session/query filtrelerinden alınır."""
    b = await _body(request)
    try:
        q = manager.require().set_drug_query(b.get("drug") or None, b.get("include_simulations", True))
        return J({"ok": True, "drug_query": q})
    except RuntimeError as e:
        return J({"error": str(e)}, 409)
    except ValueError as e:
        return J({"error": str(e)}, 400)


async def api_drug_archive(request: Request):
    from .drug_response_search import get_drug_response_search
    rs = await asyncio.to_thread(get_drug_response_search)
    if rs is None:
        return J({"error": "ECGRDVQ öznitelikleri yok: py -3.13 -m scripts.extract_ecgrdvq_features"}, 404)
    return J({"archive_size": rs.size, "simulations": len(rs.sim_store), "calibration": rs.calibration})


async def api_drug_state(request: Request):
    s = manager.session
    if not s:
        return J({"error": "oturum yok"}, 404)
    return J({"active": s._drug_state(), "past": s.past_scenarios})


async def index(request: Request):
    # no-cache: arayüz güncellendiğinde tarayıcı eski sayfayı göstermesin (JS/CSS ?v= ile sürümlenir)
    return FileResponse(settings.paths.web_dir / "index.html", headers={
        "Cache-Control": "no-cache",
        "Referrer-Policy": "no-referrer-when-downgrade"})      # Google düğmesi http://localhost'ta bunu ister


# --------------------------------------------------------------------------- kimlik doğrulama
AÇIK_YOLLAR = ("/", "/favicon.ico", "/api/auth/login", "/api/auth/me", "/api/status",
               google_giris.BASLA_YOLU, google_giris.DONUS_YOLU, google_giris.NONCE_YOLU, google_giris.KIMLIK_YOLU)


def kullanici(request: Request) -> dict:
    return request.scope.get("kullanici") or {"sub": "anonim", "rol": "yonetici", "ad": "Geliştirme"}


def _rol(request: Request) -> str:
    return kullanici(request).get("rol", "hekim")


def yonetici_gerek(fn):
    """FOG-10: yalnızca sistem yöneticisi erişebilir."""
    async def sarmal(request: Request):
        if settings.auth_enabled and _rol(request) != "yonetici":
            return J({"error": "Bu işlem için sistem yöneticisi yetkisi gerekir (FOG-10).",
                      "rol": _rol(request)}, 403)
        return await fn(request)
    sarmal.__name__ = getattr(fn, "__name__", "sarmal")
    return sarmal


class KimlikMiddleware(BaseHTTPMiddleware):
    """Çerezdeki JWT'yi doğrular, 30 dk işlemsizlikte oturumu kapatır, damgayı tazeler (FOG-18)."""

    async def dispatch(self, request: Request, call_next):
        if not settings.auth_enabled:
            return await call_next(request)
        yol = request.url.path
        token = request.cookies.get(kimlik.OTURUM_COOKIE)
        p = kimlik.token_coz(token) if token else None
        if p is not None:
            repo = get_repository()
            if repo.available and p.get("jti"):
                try:
                    if repo.token_iptal_mi(p["jti"]):
                        p = None
                except Exception:  # noqa: BLE001
                    pass
        if p is None and not (yol in AÇIK_YOLLAR or yol.startswith("/static/")):
            return JSONResponse({"error": "Oturum gerekli veya süresi doldu.", "kod": "oturum_yok"}, 401)
        request.scope["kullanici"] = p
        yanit = await call_next(request)
        # Uç nokta oturum çerezini kendisi yazdıysa (giriş/çıkış) eski oturumla üzerine yazılmaz.
        if p is not None and not any(v.startswith(kimlik.OTURUM_COOKIE + "=")
                                     for v in yanit.headers.getlist("set-cookie")):
            kimlik.cerez_ayarla(yanit, kimlik.token_tazele(p))     # kayan zaman aşımı
        return yanit


async def api_login(request: Request):
    """FG-29/39: e-posta + parola ile giriş. Parola bcrypt özetiyle karşılaştırılır."""
    b = await _body(request)
    eposta, parola = str(b.get("eposta", "")).strip(), str(b.get("parola", ""))
    repo = get_repository()
    if not repo.available:
        if kimlik.tanitim_dogrula(eposta, parola):
            log.warning("Veri tabanı yok: tanıtım hesabıyla giriş yapıldı")
            k = {"eposta": kimlik.TANITIM_EPOSTA, "ad": "Admin (tanıtım)", "rol": "yonetici"}
            y = J({"ok": True, "kullanici": k})
            kimlik.cerez_ayarla(y, kimlik.token_uret(k["eposta"], k["ad"], k["rol"]))
            return y
        return J({"error": "Veri tabanına bağlanılamadı, bu hesap doğrulanamıyor. .env dosyasındaki CT_PG_* "
                           "ayarlarını kontrol edin veya README'deki tanıtım hesabıyla girin."}, 503)
    if not eposta or not parola:
        return J({"error": "E-posta ve parola gereklidir."}, 400)
    try:
        k = await asyncio.to_thread(repo.kullanici_getir, eposta)
    except Exception as e:  # noqa: BLE001
        g, s = db_errors.api_hata(e, "giris")
        return J(g, s)
    if not k or not k["aktif"] or not kimlik.parola_dogrula(parola, k["parola_ozeti"]):
        await asyncio.to_thread(repo.giris_sonucu, eposta, False)
        await asyncio.sleep(0.4)                                   # kaba kuvvet denemesini yavaşlat
        return J({"error": "E-posta veya parola hatalı."}, 401)
    await asyncio.to_thread(repo.giris_sonucu, eposta, True)
    repo.submit("audit", "giris", {"eposta": k["eposta"], "rol": k["rol_kodu"]}, k["eposta"])
    token = kimlik.token_uret(k["eposta"], k["ad_soyad"], k["rol_kodu"])
    y = J({"ok": True, "kullanici": {"eposta": k["eposta"], "ad": k["ad_soyad"], "rol": k["rol_kodu"]}})
    kimlik.cerez_ayarla(y, token)
    return y


def _google_hata(kod: str) -> Response:
    """Google akışı tarayıcı gezintisidir: JSON yerine giriş ekranına kısa bir kodla dönülür."""
    y = RedirectResponse(f"/?google_hata={kod}#/giris", 303, headers={"Cache-Control": "no-store"})
    y.delete_cookie(google_giris.AKIS_COOKIE, path=google_giris.COOKIE_YOLU)
    return y


async def api_google_basla(request: Request):
    """Google ile giriş, 1. adım: state + nonce + PKCE üretilir, kullanıcı Google'a yönlendirilir."""
    if not settings.google.hazir:
        return _google_hata("yapilandirilmamis")
    # Akış çerezi, Google'ın döneceği adresle aynı ana bilgisayarda yazılmalı (localhost <> 127.0.0.1).
    kok = google_giris.donus_koku()
    if f"{request.url.scheme}://{request.url.netloc}" != kok and "k" not in request.query_params:
        return RedirectResponse(f"{kok}{google_giris.BASLA_YOLU}?k=1", 303, headers={"Cache-Control": "no-store"})
    try:
        adres, akis = await asyncio.to_thread(google_giris.baslat)
    except google_giris.GoogleHata as e:
        log.warning("Google girişi başlatılamadı [%s]: %s", e.kod, e)
        return _google_hata(e.kod)
    y = RedirectResponse(adres, 303, headers={"Cache-Control": "no-store"})
    # Lax: Google'dan dönüş siteler arası bir gezintidir, Strict çerez gönderilmezdi.
    y.set_cookie(google_giris.AKIS_COOKIE, akis, httponly=True, samesite="lax", secure=bool(settings.https),
                 max_age=google_giris.AKIS_OMRU_SN, path=google_giris.COOKIE_YOLU)
    return y


async def api_google_donus(request: Request):
    """Google ile giriş, 2. adım: kod belirtece çevrilir, kimlik doğrulanır, uygulama oturumu açılır."""
    if not settings.google.hazir:
        return _google_hata("yapilandirilmamis")
    repo = get_repository()
    if not repo.available:
        return _google_hata("vt_yok")
    try:
        kim = await asyncio.to_thread(google_giris.tamamla, dict(request.query_params),
                                      request.cookies.get(google_giris.AKIS_COOKIE) or "")
        k = await asyncio.to_thread(repo.google_giris, kim["sub"], kim["eposta"], kim["eposta_guvenilir"])
    except google_giris.GoogleHata as e:
        log.warning("Google girişi tamamlanamadı [%s]: %s", e.kod, e)
        return _google_hata(e.kod)
    except Exception as e:  # noqa: BLE001
        if not psycopg_hatasi(e):
            raise                                                  # HataMiddleware izleme numarası verir
        db_errors.isle(e, "google_giris")
        return _google_hata("vt_hata")
    if k["durum"] != "tamam":
        # KVKK (FOG-19): sistemde hesabı olmayan kişinin e-postası kaydedilmez, yalnızca neden yazılır.
        repo.submit("audit", "google_giris_red", {"neden": k["durum"]})
        return _google_hata(k["durum"])
    repo.submit("audit", "giris", {"eposta": k["eposta"], "rol": k["rol_kodu"], "yontem": "google",
                                   "yeni_baglanti": k["yeni_baglanti"]}, k["eposta"])
    y = RedirectResponse("/", 303, headers={"Cache-Control": "no-store"})
    kimlik.cerez_ayarla(y, kimlik.token_uret(k["eposta"], k["ad_soyad"], k["rol_kodu"]))
    y.delete_cookie(google_giris.AKIS_COOKIE, path=google_giris.COOKIE_YOLU)
    return y


GOOGLE_RED = {"yapilandirilmamis": 404, "ulasilamadi": 502, "vt_hata": 500}      # diğer kodlar 401


def _google_red(kod: str) -> Response:
    y = J({"error": "Google ile giriş tamamlanamadı.", "kod": kod}, GOOGLE_RED.get(kod, 401))
    y.delete_cookie(google_giris.AKIS_COOKIE, path=google_giris.COOKIE_YOLU)       # nonce tek kullanımlıktır
    return y


async def api_google_nonce(request: Request):
    """Gizli anahtarsız Google düğmesi, 1. adım: istemci kimliği ve bu tarayıcıya bağlı nonce."""
    if google_giris.yontem() != "dugme":
        return _google_red("yapilandirilmamis")
    nonce, akis = google_giris.dugme_baslat()
    y = J({"client_id": settings.google.client_id, "nonce": nonce})
    y.headers["Cache-Control"] = "no-store"
    y.set_cookie(google_giris.AKIS_COOKIE, akis, httponly=True, samesite="strict", secure=bool(settings.https),
                 max_age=google_giris.AKIS_OMRU_SN, path=google_giris.COOKIE_YOLU)
    return y


def _google_yerel_hesap(repo, kim: dict) -> dict:
    """Hesabı bulur; yoksa hekim olarak açar. Var olan hesaba bağlanma kuralları kod akışıyla aynıdır."""
    k = repo.google_giris(kim["sub"], kim["eposta"], kim["eposta_guvenilir"])
    if k["durum"] == "hesap_yok":
        repo.google_hesap_ac(kim["sub"], kim["eposta"], kim["ad"], kimlik.parola_ozeti(secrets.token_urlsafe(32)))
        k = repo.google_giris(kim["sub"], kim["eposta"], kim["eposta_guvenilir"])
        k["yeni_baglanti"] = True
    return k


async def api_google_kimlik(request: Request):
    """Gizli anahtarsız Google düğmesi, 2. adım: kimlik belirteci doğrulanır, uygulama oturumu açılır."""
    if google_giris.yontem() != "dugme":
        return _google_red("yapilandirilmamis")
    b = await _body(request)
    repo = get_repository()
    try:
        kim = await asyncio.to_thread(google_giris.dugme_tamamla, str(b.get("credential") or ""),
                                      request.cookies.get(google_giris.AKIS_COOKIE) or "")
        if repo.available:
            k = await asyncio.to_thread(_google_yerel_hesap, repo, kim)
        else:                                   # veri tabanı yok: hesap saklanamaz, yalnızca bu oturum açılır
            k = {"durum": "tamam", "eposta": kim["eposta"], "ad_soyad": kim["ad"], "rol_kodu": "hekim"}
    except google_giris.GoogleHata as e:
        log.warning("Google girişi tamamlanamadı [%s]: %s", e.kod, e)
        return _google_red(e.kod)
    except Exception as e:  # noqa: BLE001
        if not psycopg_hatasi(e):
            raise
        db_errors.isle(e, "google_giris")
        return _google_red("vt_hata")
    if k["durum"] != "tamam":
        repo.submit("audit", "google_giris_red", {"neden": k["durum"]})
        return _google_red(k["durum"])
    if repo.available:
        repo.submit("audit", "giris", {"eposta": k["eposta"], "rol": k["rol_kodu"], "yontem": "google-dugme",
                                       "yeni_baglanti": k["yeni_baglanti"]}, k["eposta"])
    y = J({"ok": True, "kullanici": {"eposta": k["eposta"], "ad": k["ad_soyad"], "rol": k["rol_kodu"]}})
    kimlik.cerez_ayarla(y, kimlik.token_uret(k["eposta"], k["ad_soyad"], k["rol_kodu"]))
    y.delete_cookie(google_giris.AKIS_COOKIE, path=google_giris.COOKIE_YOLU)
    return y


async def api_logout(request: Request):
    """FG-40: çıkış – token kara listeye alınır, çerez silinir."""
    p = request.scope.get("kullanici")
    repo = get_repository()
    if p and repo.available:
        try:
            await asyncio.to_thread(repo.token_iptal, p.get("jti", ""), p.get("sub", ""), p.get("exp", 0))
            repo.submit("audit", "cikis", {"eposta": p.get("sub")}, p.get("sub", "sistem"))
        except Exception:  # noqa: BLE001
            log.debug("Token iptali yazılamadı", exc_info=True)
    if p:
        _sahip_devret(p.get("sub", ""))
    y = J({"ok": True})
    kimlik.cerez_sil(y)
    return y


async def api_me(request: Request):
    if not settings.auth_enabled:
        return J({"oturum": True, "kullanici": {"eposta": "gelistirme", "ad": "Geliştirme kipi",
                                                "rol": "yonetici"}, "auth": False})
    p = request.scope.get("kullanici")
    if not p:
        return J({"oturum": False, "auth": True, "google": google_giris.yontem()}, 401)
    return J({"oturum": True, "auth": True, "google": google_giris.yontem(),
              "kullanici": {"eposta": p["sub"], "ad": p.get("ad"), "rol": p["rol"]},
              "islemsizlik_sn": kimlik.ISLEMSIZLIK_SN})


# --------------------------------------------------------------------------- hekim kararı (FG-30)
async def api_karar(request: Request):
    """VTG-22/23/30: simülasyon sonrası teşhis ve bulgu notu."""
    b = await _body(request)
    repo = get_repository()
    if not repo.available:
        return J({"error": "Veri tabanı yok; karar kaydedilemez."}, 503)
    s = manager.session
    oturum = s.twin.identity.db_oturum_id if s else None
    try:
        kid = await asyncio.to_thread(repo.hekim_karari_kaydet, b.get("senaryo_kodu") or None, oturum,
                                      kullanici(request).get("sub", "sistem"), b.get("teshis"),
                                      b.get("bulgu_notu"), b.get("geri_bildirim"))
    except Exception as e:  # noqa: BLE001
        g, st = db_errors.api_hata(e, "hekim_karari", kullanici(request).get("sub", "sistem"))
        return J(g, st)
    return J({"ok": True, "karar_id": kid})


async def api_kararlar(request: Request):
    repo = get_repository()
    if not repo.available:
        return J({"kararlar": []})
    kod = request.query_params.get("senaryo")
    return J({"kararlar": await asyncio.to_thread(repo.kararlar, kod, 100)})


async def api_senaryolar(request: Request):
    """VTG-21: veri tabanındaki geçmiş senaryolar (süreç kapansa da kalır)."""
    repo = get_repository()
    if not repo.available:
        return J({"senaryolar": [], "not": "Veri tabanı yok; yalnızca bellekteki senaryolar görünür."})
    en_az = int(request.query_params.get("en_az_parca", 0))
    return J({"senaryolar": await asyncio.to_thread(repo.senaryolar, 50, None, en_az)})


async def api_senaryo_seri(request: Request):
    repo = get_repository()
    if not repo.available:
        return J({"error": "veri tabanı yok"}, 503)
    kod = request.path_params["kod"]
    return J({"senaryo_kodu": kod, "seri": await asyncio.to_thread(repo.senaryo_zaman_serisi, kod)})


# --------------------------------------------------------------------------- karmaşık sorgular (13.3)
SORGULAR = {
    "benzer_vaka_dagilim": {
        "ad": "S1 – Hibrit benzer vaka araması ve etiket dağılımı",
        "nesne": "fn_benzer_vaka_dagilim", "tur": "fonksiyon",
        "gereksinim": "FG-15…FG-22, VTG-03, VTG-26",
        "aciklama": "pgvector kNN (HNSW) + ilişkisel filtreler, ardından hasta/kayıt/tanı JOIN'i ve "
                    "pencere fonksiyonlarıyla üst sınıf oranı, komşu HR/QTcF istatistikleri.",
        "parametreler": ["k", "cinsiyet", "yas_min", "yas_max", "ust_sinif", "haric_hasta"]},
    "senaryo_zaman_serisi": {
        "ad": "S2 – İlaç senaryosunun zaman serisi (ilaç öncesi/sonrası)",
        "nesne": "fn_senaryo_zaman_serisi", "tur": "fonksiyon",
        "gereksinim": "FG-04, VTG-18, VTG-21",
        "aciklama": "LAG ve hareketli ortalama ile parça parça ΔQTcF değişimi, hedefle farkı ve o "
                    "parçada üretilen uyarı sayısı.",
        "parametreler": ["senaryo_kodu"]},
    "gunluk_kullanim": {
        "ad": "S3 – Günlük kullanım istatistikleri",
        "nesne": "vw_gunluk_kullanim", "tur": "gorunum",
        "gereksinim": "FG-33, FG-37",
        "aciklama": "Denetim kaydı üzerinde date_trunc + FILTER ile günlük sorgu/işlem sayıları.",
        "parametreler": ["limit"]},
    "risk_panosu": {
        "ad": "S4 – Hasta risk panosu",
        "nesne": "vw_risk_panosu", "tur": "gorunum",
        "gereksinim": "VTG-01, VTG-24, VTG-25",
        "aciklama": "LATERAL alt sorgularla hasta başına uyarı özeti ve en yüksek QTcF.",
        "parametreler": ["limit"]},
}


async def api_sorgu_liste(request: Request):
    repo = get_repository()
    out = []
    for k, v in SORGULAR.items():
        tanim = None
        if repo.available:
            try:
                tanim = await asyncio.to_thread(repo.nesne_tanimi, v["nesne"], v["tur"])
            except Exception:  # noqa: BLE001
                tanim = None
        out.append({"kod": k, **v, "sql": tanim})
    return J({"sorgular": out, "db": repo.available})


async def api_sorgu_calistir(request: Request):
    """Sorgu demosu: seçilen karmaşık sorguyu çalıştırır, süreyi ve satırları döndürür."""
    b = await _body(request)
    kod = str(b.get("kod", ""))
    if kod not in SORGULAR:
        return J({"error": f"bilinmeyen sorgu: {kod}"}, 400)
    repo = get_repository()
    if not repo.available:
        return J({"error": "Veri tabanı yok; karmaşık sorgular PostgreSQL gerektirir."}, 503)
    s = manager.session
    t0 = time.perf_counter()
    try:
        if kod == "benzer_vaka_dagilim":
            vek = b.get("vektor")
            if not vek:
                # canlı oturumdaki son parçanın ölçeklenmiş 28 boyutlu vektörü
                if s is not None and getattr(s, "_seg_z", None):
                    vek = list(next(reversed(s._seg_z.values())))
                if not vek:
                    return J({"error": "Önce bir kayıt yükleyip akışı başlatın (en az bir 10 sn'lik "
                                       "parça gerekir) ya da vektörü elle gönderin."}, 409)
            if len(vek) != settings.vector.dim:
                return J({"error": f"vektör {settings.vector.dim} boyutlu olmalı"}, 400)
            d = await asyncio.to_thread(repo.benzer_vaka_dagilim, np.asarray(vek, float),
                                        int(b.get("k", 10)), b.get("cinsiyet") or None,
                                        b.get("yas_min"), b.get("yas_max"), b.get("ust_sinif") or None,
                                        s.twin.identity.db_hasta_id if (s and b.get("haric_hasta", True)) else None)
            satirlar = d.get("komsular") or []
            ek = {"dagilim": d.get("dagilim"), "istatistik": d.get("istatistik"),
                  "ornek_uyarisi": d.get("ornek_uyarisi"), "ibare": d.get("ibare")}
        elif kod == "senaryo_zaman_serisi":
            kodu = b.get("senaryo_kodu")
            if not kodu:
                # Parçası olmayan senaryo boş tablo gösterir; varsayılan olarak ölçümü olan en son senaryo.
                sen = await asyncio.to_thread(repo.senaryolar, 1, None, 1)
                if not sen:
                    return J({"error": "Ölçümü kaydedilmiş senaryo yok; önce bir ilaç simülasyonu "
                                       "çalıştırın (en az bir 10 sn'lik parça)."}, 409)
                kodu = sen[0]["senaryo_kodu"]
            satirlar = await asyncio.to_thread(repo.senaryo_zaman_serisi, kodu)
            ek = {"senaryo_kodu": kodu}
        elif kod == "gunluk_kullanim":
            satirlar = await asyncio.to_thread(repo.gunluk_kullanim, int(b.get("limit", 30)))
            ek = {}
        else:
            satirlar = await asyncio.to_thread(repo.risk_panosu, int(b.get("limit", 20)))
            ek = {}
    except Exception as e:  # noqa: BLE001
        g, st = db_errors.api_hata(e, f"sorgu:{kod}", kullanici(request).get("sub", "sistem"))
        return J(g, st)
    sure = (time.perf_counter() - t0) * 1000
    get_repository().submit("audit", "karmasik_sorgu",
                            {"kod": kod, "satir": len(satirlar), "sure_ms": round(sure, 2)},
                            kullanici(request).get("sub", "sistem"))
    return J({"kod": kod, "ad": SORGULAR[kod]["ad"], "satirlar": satirlar, "satir_sayisi": len(satirlar),
              "sure_ms": round(sure, 2), **ek})


# --------------------------------------------------------------------------- dışa aktarma (12.2)
async def _export_satirlar(icerik: str, request: Request) -> tuple[str, list[dict], dict]:
    repo = get_repository()
    s = manager.session
    q = request.query_params
    if icerik == "benzer_vaka":
        if not s or not s.twin.segments:
            raise ValueError("Dışa aktarılacak benzer vaka sonucu yok; önce akışı başlatın.")
        seg = s.twin.segments[-1]
        sim = seg.get("similarity") or {}
        satir = [{"sira": i + 1, **{k: v for k, v in n.items() if k != "vector"}}
                 for i, n in enumerate(sim.get("neighbors") or [])]
        return ("benzer-vakalar", satir,
                {"hasta": s.twin.identity.synthetic_name, "kayit": s.rec.record_id,
                 "parca": seg.get("index"), "backend": sim.get("backend"),
                 "etiket_dagilimi": sim.get("label_ratio"), "esik": sim.get("threshold")})
    if icerik == "senaryo":
        kod = q.get("kod")
        if repo.available:
            sen = await asyncio.to_thread(repo.senaryolar, 50)
            if kod:
                sen = [x for x in sen if x["senaryo_kodu"] == kod]
            if kod and sen:
                seri = await asyncio.to_thread(repo.senaryo_zaman_serisi, kod)
                return (f"senaryo-{kod}", seri, {"senaryo": sen[0]})
            return ("senaryolar", sen, {"kaynak": "ilac_senaryosu"})
        if s and s.past_scenarios:
            p = s.past_scenarios[-1]
            return ("senaryo-bellek", p.get("results") or [], {"parametreler": p.get("params")})
        raise ValueError("Senaryo kaydı yok.")
    if icerik == "olcum_gecmisi":
        if s and s.twin.segments:
            satir = [{"parca": x.get("index"), "t_s": x.get("t_start_s"), "hr_bpm": x.get("hr_bpm"),
                      "qrs_ms": x.get("qrs_ms"), "qtcf_ms": x.get("qtcf_ms"), "ritim": x.get("rhythm")}
                     for x in s.twin.segments]
            return ("olcum-gecmisi", satir, {"hasta": s.twin.identity.synthetic_name,
                                             "kayit": s.rec.record_id})
        raise ValueError("Ölçüm geçmişi yok; önce akışı başlatın.")
    if not repo.available:
        raise ValueError("Bu içerik için veri tabanı gerekir.")
    if icerik == "denetim":
        return ("denetim-kaydi", await asyncio.to_thread(repo.denetim, 1000, q.get("islem")), {})
    if icerik == "kullanim":
        return ("kullanim-istatistikleri", await asyncio.to_thread(repo.gunluk_kullanim, 90), {})
    if icerik == "risk":
        return ("risk-panosu", await asyncio.to_thread(repo.risk_panosu, 100), {})
    if icerik == "bildirim":
        return ("bildirimler", await asyncio.to_thread(repo.bildirimler, 200), {})
    if icerik == "ilaclar":
        return ("ilaclar", await asyncio.to_thread(repo.ilaclar), {})
    raise ValueError(f"bilinmeyen içerik: {icerik}")


EXPORT_ICERIK = ("benzer_vaka", "senaryo", "olcum_gecmisi", "denetim", "kullanim", "risk", "bildirim", "ilaclar")


async def api_export(request: Request):
    icerik = request.path_params["icerik"]
    bicim = request.path_params["bicim"].lower()
    try:
        baslik, satirlar, ozet = await _export_satirlar(icerik, request)
        govde, ad = disa_aktarma.disa_aktar(bicim, baslik, satirlar, ozet)
    except ValueError as e:
        return J({"error": str(e)}, 400)
    except Exception as e:  # noqa: BLE001
        g, st = db_errors.api_hata(e, f"export:{icerik}", kullanici(request).get("sub", "sistem"))
        return J(g, st)
    get_repository().submit("audit", "disa_aktar", {"icerik": icerik, "bicim": bicim, "satir": len(satirlar)},
                            kullanici(request).get("sub", "sistem"))
    return Response(govde, media_type=disa_aktarma.MIME[bicim],
                    headers={"Content-Disposition": f'attachment; filename="{ad}"'})


async def api_export_liste(request: Request):
    return J({"icerikler": EXPORT_ICERIK, "bicimler": disa_aktarma.BICIMLER, "ibare": disa_aktarma.IBARE})


# --------------------------------------------------------------------------- bildirim
async def api_bildirim(request: Request):
    repo = get_repository()
    kayit = await asyncio.to_thread(repo.bildirimler, 50) if repo.available else []
    return J({"durum": get_bildirim().durum(), "kayitlar": kayit})


@yonetici_gerek
async def api_bildirim_test(request: Request):
    """Kullanıcının kendi tıklamasıyla test iletisi gönderir (gerçek SMTP/SMS)."""
    b = await _body(request)
    bs = get_bildirim()
    ids = await asyncio.to_thread(
        bs.kuyruga_al, "[Kalp Dijital İkizi] Test iletisi",
        "Bu, bildirim entegrasyonunun çalıştığını doğrulamak için gönderilen test iletisidir.\n\n"
        + disa_aktarma.IBARE + "\n",
        None, None, b.get("eposta") or (request.scope.get("kullanici") or {}).get("sub"), b.get("gsm") or None)
    if not ids and bs.haric_mi(b.get("eposta") or (request.scope.get("kullanici") or {}).get("sub")):
        return J({"error": "Bu hesap için e-posta gönderimi kapalı (.env: CT_BILDIRIM_HARIC). "
                           "Denemek için başka bir yönetici hesabıyla girin."}, 400)
    if not ids:
        return J({"error": "Alıcı tanımlı değil. .env içinde CT_BILDIRIM_ALICI (e-posta) veya "
                           "CT_BILDIRIM_GSM doldurulmalı."}, 400)
    await asyncio.sleep(1.0)       # gönderim arka planda; durumu okumak için kısa bekleme
    kayit = [k for k in await asyncio.to_thread(get_repository().bildirimler, 10) if k["bildirim_id"] in ids]
    return J({"ok": True, "bildirimler": kayit, "durum": bs.durum()})


# --------------------------------------------------------------------------- yönetim (FG-31/32/33/37)
@yonetici_gerek
async def api_admin_ozet(request: Request):
    repo = get_repository()
    if not repo.available:
        return J({"db": False, "error": repo.last_error})
    return J({"db": True,
              "nesneler": await asyncio.to_thread(repo.db_nesneleri),
              "ayarlar": await asyncio.to_thread(repo.ayarlar),
              "kullanicilar": await asyncio.to_thread(repo.kullanicilar),
              "arsiv": await asyncio.to_thread(repo.archive_count),
              "ilaclar": await asyncio.to_thread(repo.ilaclar),
              "yuklemeler": await asyncio.to_thread(repo.yukleme_raporlari, 10),
              "kullanim": await asyncio.to_thread(repo.gunluk_kullanim, 14)})


@yonetici_gerek
async def api_admin_denetim(request: Request):
    repo = get_repository()
    if not repo.available:
        return J({"kayitlar": []})
    n = min(500, int(request.query_params.get("limit", 100)))
    return J({"kayitlar": await asyncio.to_thread(repo.denetim, n, request.query_params.get("islem"))})


@yonetici_gerek
async def api_admin_ayar(request: Request):
    """FG-32: indeks ve eşik ayarlarını değiştirir (tetikleyici de bu değeri kullanır)."""
    b = await _body(request)
    repo = get_repository()
    if not repo.available:
        return J({"error": "veri tabanı yok"}, 503)
    try:
        await asyncio.to_thread(repo.ayar_yaz, str(b.get("anahtar")), str(b.get("deger")),
                                kullanici(request).get("sub", "sistem"))
    except KeyError as e:
        return J({"error": f"Bilinmeyen ayar: {e}"}, 400)
    except Exception as e:  # noqa: BLE001
        g, st = db_errors.api_hata(e, "ayar_degistir", kullanici(request).get("sub", "sistem"))
        return J(g, st)
    if b.get("anahtar") == "hnsw_ef_search":
        settings.vector.hnsw_ef_search = int(float(b.get("deger")))
    if b.get("anahtar") == "qtc_limit_ms":
        settings.alerts.qtc_limit_ms = float(b.get("deger"))
    return J({"ok": True, "ayarlar": await asyncio.to_thread(repo.ayarlar)})


@yonetici_gerek
async def api_admin_kullanici(request: Request):
    """FG-38: yeni hekim/yönetici hesabı. Parola yalnızca bcrypt özeti olarak saklanır."""
    b = await _body(request)
    repo = get_repository()
    if not repo.available:
        return J({"error": "veri tabanı yok"}, 503)
    parola = str(b.get("parola", ""))
    rol = str(b.get("rol", "hekim"))
    if rol not in kimlik.ROLLER:
        return J({"error": f"rol {kimlik.ROLLER} içinden olmalı"}, 400)
    try:
        ozet = kimlik.parola_ozeti(parola)
        kid = await asyncio.to_thread(repo.kullanici_olustur, str(b.get("eposta", "")),
                                      str(b.get("ad_soyad", "")) or str(b.get("eposta", "")).split("@")[0],
                                      ozet, rol, kullanici(request).get("sub", "sistem"))
    except ValueError as e:
        return J({"error": str(e)}, 400)
    except Exception as e:  # noqa: BLE001
        g, st = db_errors.api_hata(e, "kullanici_olustur", kullanici(request).get("sub", "sistem"))
        return J(g, st)
    finally:
        parola = ""
    return J({"ok": True, "kullanici_id": kid,
              "kullanicilar": await asyncio.to_thread(repo.kullanicilar)})


@yonetici_gerek
async def api_admin_ilac_ice_aktar(request: Request):
    """FG-07/31/34/35: JSON ilaç etki tablosunu içe aktarır, atlananları nedeniyle raporlar."""
    b = await _body(request)
    repo = get_repository()
    if not repo.available:
        return J({"error": "veri tabanı yok"}, 503)
    try:
        sonuc = disa_aktarma.ilac_etki_ice_aktar(b.get("veri") if isinstance(b.get("veri"), dict) else b)
    except ValueError as e:
        return J({"error": f"İçe aktarma reddedildi: {e}"}, 400)
    rapor = await asyncio.to_thread(repo.yukleme_baslat, "ilac_etki (JSON)", sonuc["toplam"],
                                    kullanici(request).get("sub", "sistem"))
    try:
        yazim = await asyncio.to_thread(repo.ilaclari_yukle, sonuc["ozet"])
        await asyncio.to_thread(repo.yukleme_bitir, rapor, "tamamlandi", sonuc["atlanan"],
                                {**yazim, "yuklenen": sonuc["yuklenen"], "atlanan": len(sonuc["atlanan"])},
                                sonuc["yuklenen"], len(sonuc["atlanan"]))
    except Exception as e:  # noqa: BLE001
        g, st = db_errors.api_hata(e, "ilac_ice_aktar", kullanici(request).get("sub", "sistem"))
        await asyncio.to_thread(repo.yukleme_bitir, rapor, "hata", sonuc["atlanan"], {"hata": g.get("error")},
                                0, sonuc["toplam"])
        return J(g, st)
    # İçe aktarılan tablo gerçekten kullanılsın: simülasyonun okuduğu etki tablosu veri tabanından tazelenir.
    from .drug_effects import tabloyu_vt_den_tazele
    tablo = await asyncio.to_thread(tabloyu_vt_den_tazele)
    return J({"ok": True, "rapor_id": rapor, "yuklenen": sonuc["yuklenen"],
              "atlanan": sonuc["atlanan"], "ilaclar": await asyncio.to_thread(repo.ilaclar),
              "simulasyon_ilaclari": tablo.drugs})


@yonetici_gerek
async def api_admin_yedek(request: Request):
    """FOG-07 / VTG-27: tam yedek alır ve yedeğin içeriğini doğrular (rapor data/yedek_raporu.json)."""
    repo = get_repository()
    if not repo.available:
        return J({"error": "veri tabanı yok"}, 503)

    def calistir():
        from scripts.yedek_al_geri_yukle import dump_icerigi, satir_sayilari, yedek_al
        kaynak = satir_sayilari(repo)
        dosya, sure = yedek_al(repo)
        icerik = dump_icerigi(dosya)
        eksik = {t: [kaynak[t], icerik.get(t, 0)] for t in kaynak if kaynak[t] != icerik.get(t, 0)}
        return {"dosya": dosya.name, "boyut_mb": round(dosya.stat().st_size / 2 ** 20, 2),
                "sure_sn": round(sure, 1), "tablo": len(icerik), "farklar": eksik,
                "sonuc": "eksiksiz" if not eksik else "fark var", "kaynak_satirlar": kaynak}
    try:
        sonuc = await asyncio.to_thread(calistir)
    except SystemExit as e:
        return J({"error": f"Yedekleme aracı çalıştırılamadı: {e}"}, 500)
    except Exception as e:  # noqa: BLE001
        g, st = db_errors.api_hata(e, "yedekleme", kullanici(request).get("sub", "sistem"))
        return J(g, st)
    (settings.paths.data_dir / "yedek_raporu.json").write_text(
        json.dumps({"zaman": time.strftime("%Y-%m-%d %H:%M:%S"), **sonuc}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    get_repository().submit("audit", "yedekleme", {"dosya": sonuc["dosya"], "boyut_mb": sonuc["boyut_mb"]},
                            kullanici(request).get("sub", "sistem"))
    return J({"ok": True, **sonuc})


@yonetici_gerek
async def api_admin_yuklemeler(request: Request):
    repo = get_repository()
    if not repo.available:
        return J({"raporlar": []})
    return J({"raporlar": await asyncio.to_thread(repo.yukleme_raporlari, 20)})


HATA_DEMO = {
    "check": ("CHECK kısıtı – mantıksız boy (VTG-11)",
              "INSERT INTO kaynak_hasta(veri_seti,kaynak_kod,sentetik_ad,sentetik_soyad,yas,cinsiyet,boy_cm) "
              "VALUES ('DEMO','demo-1','Deneme','Hasta',40,'M',500)"),
    "ayar": ("Tetikleyici – sayısal ayara metin (FG-32)",
             "UPDATE sistem_ayari SET deger='beş yüz' WHERE anahtar='qtc_limit_ms'"),
    "tetikleyici": ("Tetikleyici – mantıksız yaş (VTG-10/11)",
                    "INSERT INTO kaynak_hasta(veri_seti,kaynak_kod,sentetik_ad,sentetik_soyad,yas,cinsiyet) "
                    "VALUES ('DEMO','demo-2','Deneme','Hasta',-5,'F')"),
    "benzersiz": ("UNIQUE kısıtı – aynı kayıt iki kez (VTG-08)",
                  "INSERT INTO rol(rol_kodu,aciklama) VALUES ('hekim','ikinci kez')"),
    "yabanci_anahtar": ("Yabancı anahtar – olmayan kayda tanı (VTG-15)",
                        "INSERT INTO kayit_tani(kayit_id,tani_kodu) VALUES (999999999,'NORM')"),
    "yordam": ("Saklı yordam EXCEPTION bloğu – geçersiz k değeri (FOG-11)",
               "SELECT * FROM sp_benzer_vaka_ara(array_fill(0::real, ARRAY[%d])::vector, 0)" % settings.vector.dim),
}


@yonetici_gerek
async def api_hata_demo(request: Request):
    """VTYS hata yönetimi demosu: hatayı veri tabanına yaptırır, çevrilmiş mesajı döndürür.

    Her ifade başarısız olur ve geri alınır; tabloya hiçbir satır eklenmez.
    """
    b = await _body(request)
    tur = str(b.get("tur", ""))
    if tur == "uygulama":
        # Bilerek yakalanmamış hata: HataMiddleware'in uygulama katmanı davranışını gösterir (FOG-11/12).
        raise RuntimeError("Hata yönetimi demosu: uygulama katmanında bilerek oluşturulan hata")
    if tur not in HATA_DEMO:
        return J({"error": f"bilinmeyen demo: {tur}", "secenekler": list(HATA_DEMO)}, 400)
    repo = get_repository()
    if not repo.available:
        return J({"error": "veri tabanı yok"}, 503)
    baslik, sql = HATA_DEMO[tur]

    def calistir():
        with repo.conn() as c:
            c.execute(sql)
    try:
        await asyncio.to_thread(calistir)
        return J({"baslik": baslik, "sql": sql, "sonuc": "Beklenmedik: hata oluşmadı."}, 500)
    except Exception as e:  # noqa: BLE001
        h = db_errors.isle(e, f"hata_demo:{tur}", kullanici(request).get("sub", "sistem"))
        # Denetim kaydı arka plan yazıcısından geçer; okumadan önce kuyruk boşaltılmazsa
        # ekranda bir önceki demonun kaydı görünür.
        await asyncio.to_thread(get_repository().flush, 3.0)
        son = await asyncio.to_thread(get_repository().denetim, 1, "vtys_hata")
        return J({"baslik": baslik, "sql": sql, "sqlstate": h.sqlstate, "mesaj": h.mesaj,
                  "kisit": h.kisit, "http": h.status, "denetim_kaydi": son[0] if son else None,
                  "not": "İfade başarısız oldu ve geri alındı; tabloya satır eklenmedi."})


# --------------------------------------------------------------------------- hata yönetimi (FOG-11/12)
class HataMiddleware(BaseHTTPMiddleware):
    """Tüm katmanların son hata ağı: hiçbir istek HTML yığın izi veya sessiz 500 ile dönmez.

    * `IstekHatasi`        -> 400, Türkçe açıklama (okunamayan/eksik istek verisi)
    * `VeriTabaniHatasi`   -> db_errors'ın ürettiği mesaj ve durum kodu
    * psycopg hatası       -> SQLSTATE çevrilir, denetim kaydına yazılır (FOG-12)
    * diğer her şey        -> 500 + izleme numarası; ayrıntı log'a ve denetim kaydına, kullanıcıya değil.
    """

    async def dispatch(self, request: Request, call_next):
        try:
            return await call_next(request)
        except IstekHatasi as e:
            return J({"error": e.mesaj, "kaynak": "istek"}, 400)
        except db_errors.VeriTabaniHatasi as e:
            return J(e.payload(), e.status)
        except Exception as e:  # noqa: BLE001
            yol = request.url.path
            if psycopg_hatasi(e):
                g, st = db_errors.api_hata(e, f"istek:{yol}", kullanici(request).get("sub", "sistem"))
                return J(g, st)
            izleme = uuid.uuid4().hex[:8]
            log.exception("Beklenmeyen hata [%s] %s", izleme, yol)
            try:
                repo = get_repository()
                if repo.available:
                    repo.submit("audit", "uygulama_hatasi",
                                {"izleme_no": izleme, "yol": yol, "tur": type(e).__name__,
                                 "mesaj": str(e)[:300]}, kullanici(request).get("sub", "sistem"))
            except Exception:  # noqa: BLE001  – denetim kaydı yazılamazsa asıl hatayı gölgeleme
                log.debug("Hata denetim kaydı yazılamadı", exc_info=True)
            return J({"error": "Beklenmeyen bir uygulama hatası oluştu; işlem tamamlanmadı. "
                               "Teknik ayrıntı kayıt dosyasındadır.",
                      "izleme_no": izleme, "kaynak": "uygulama"}, 500)


async def http_hatasi(request: Request, exc: HTTPException):
    """404/405 gibi durumlarda da Türkçe JSON döner (arayüz her yanıtı JSON olarak okur)."""
    mesajlar = {404: "İstenen adres bulunamadı.", 405: "Bu adres bu yöntemi kabul etmiyor.",
                401: "Oturum gerekli veya süresi doldu.", 403: "Bu işlem için yetkiniz yok.",
                413: "Gönderilen veri çok büyük.", 429: "Çok fazla istek gönderildi."}
    return J({"error": exc.detail if isinstance(exc.detail, str) and exc.status_code not in mesajlar
                       else mesajlar.get(exc.status_code, "İstek tamamlanamadı."),
              "kaynak": "istek", "kod": exc.status_code}, exc.status_code)


# --------------------------------------------------------------------------- WebSocket
async def ws_endpoint(ws: WebSocket):
    p = kimlik.token_coz(ws.cookies.get(kimlik.OTURUM_COOKIE) or "") if settings.auth_enabled else None
    if settings.auth_enabled and p is None:
        await ws.close(code=1008)        # oturumsuz bağlantı kabul edilmez (FOG-10)
        return
    await ws.accept()
    c = Client(ws)
    c.eposta = p["sub"] if p else None
    clients.add(c)
    # Süren izlemenin sahibi artık bağlı değilse uyarılar yeni gelen kullanıcıya gider.
    if c.eposta and get_bildirim().sahip not in {x.eposta for x in clients}:
        get_bildirim().sahip_ayarla(c.eposta)
    s = manager.session
    if s:
        c.offer(json.dumps(_clean({"type": "loaded", "record_id": s.rec.record_id, "twin": s.twin.snapshot(),
                                   "stream": s.emulator.stats(), "history": s.twin.history()}), ensure_ascii=False), False)

    async def sender():
        while True:
            text = await c.q.get()
            await ws.send_text(text)
            ws_stats["sent"] += 1
    task = asyncio.create_task(sender())
    try:
        while True:
            await ws.receive_text()      # istemci ping
    except WebSocketDisconnect:
        pass
    finally:
        task.cancel()
        clients.discard(c)


def tanitim_hesabi_ac(repo):
    """Yeni kurulan (hiç kullanıcısı olmayan) yerel veri tabanında README'deki yönetici hesabını açar."""
    if kimlik.tanitim_acik() and not repo.kullanicilar():
        repo.kullanici_olustur(kimlik.TANITIM_EPOSTA, "Admin", kimlik.parola_ozeti(kimlik.TANITIM_PAROLA), "yonetici")
        log.info("Boş veri tabanı: tanıtım yönetici hesabı açıldı (README)")


async def on_startup():
    global loop
    loop = asyncio.get_running_loop()
    get_dataset_manager()
    from .drug_response_search import get_drug_response_search
    await asyncio.to_thread(get_drug_response_search)     # ilaç yanıtı arşivini açılışta hazırla
    repo = get_repository()
    if repo.available:
        try:                                              # VTG-19/20: ilaç tabloları boşsa doldur
            if not await asyncio.to_thread(repo.ilaclar):
                from .drug_effects import get_drug_table
                await asyncio.to_thread(repo.ilaclari_yukle, get_drug_table().summary())
                log.info("İlaç tabloları veri tabanına yüklendi (VTG-19/20)")
        except Exception as e:  # noqa: BLE001
            log.warning("İlaç tabloları yüklenemedi: %s", e)
        try:
            await asyncio.to_thread(tanitim_hesabi_ac, repo)
        except Exception as e:  # noqa: BLE001
            log.warning("Tanıtım hesabı açılamadı: %s", e)
    get_bildirim()                                        # giden kutusu iş parçacığı
    b = settings.bildirim
    log.info("Sunucu hazır: %s://%s:%s  | DB: %s | kimlik doğrulama: %s | bildirim: %s",
             "https" if settings.https else "http", settings.host, settings.port,
             "PostgreSQL+pgvector" if repo.available else f"YOK ({repo.last_error}) – bellek içi yedek arama",
             "açık" if settings.auth_enabled else "KAPALI (geliştirme)",
             "e-posta hazır" if (b.enabled and b.eposta_hazir) else "yapılandırılmamış")


routes = [
    Route("/", index),
    Route("/api/status", api_status),
    Route("/api/patients", api_patients),
    Route("/api/session/load", api_load, methods=["POST"]),
    Route("/api/session/start", _control(lambda s, b: s.start(), sahiplen=True), methods=["POST"]),
    Route("/api/session/pause", _control(lambda s, b: s.pause()), methods=["POST"]),
    Route("/api/session/resume", _control(lambda s, b: s.resume()), methods=["POST"]),
    Route("/api/session/reset", api_reset, methods=["POST"]),
    Route("/api/session/seek", _control(lambda s, b: s.seek(float(b["t_s"]))), methods=["POST"]),
    Route("/api/session/speed", _control(_speed), methods=["POST"]),
    Route("/api/session/query", _control(_query), methods=["POST"]),
    Route("/api/twin", api_twin),
    Route("/api/snapshot/{key}", api_snapshot),
    Route("/api/metrics", api_metrics),
    Route("/api/db/history", api_db_history),
    Route("/api/calibration", api_calibration),
    Route("/api/drugs", api_drugs),
    Route("/api/drug/start", api_drug_start, methods=["POST"]),
    Route("/api/drug/stop", api_drug_stop, methods=["POST"]),
    Route("/api/drug/state", api_drug_state),
    Route("/api/drug/query", api_drug_query, methods=["POST"]),
    Route("/api/drug/archive", api_drug_archive),
    # --- kimlik doğrulama (FG-29/39/40)
    Route("/api/auth/login", api_login, methods=["POST"]),
    Route(google_giris.BASLA_YOLU, api_google_basla),
    Route(google_giris.DONUS_YOLU, api_google_donus),
    Route(google_giris.NONCE_YOLU, api_google_nonce),
    Route(google_giris.KIMLIK_YOLU, api_google_kimlik, methods=["POST"]),
    Route("/api/auth/logout", api_logout, methods=["POST"]),
    Route("/api/auth/me", api_me),
    # --- hekim kararı ve senaryolar (FG-30, VTG-21/22/23/30)
    Route("/api/karar", api_karar, methods=["POST"]),
    Route("/api/kararlar", api_kararlar),
    Route("/api/senaryolar", api_senaryolar),
    Route("/api/senaryo/{kod}/zaman-serisi", api_senaryo_seri),
    # --- karmaşık sorgular (rapor 13.3)
    Route("/api/sorgu/liste", api_sorgu_liste),
    Route("/api/sorgu/calistir", api_sorgu_calistir, methods=["POST"]),
    # --- dışa aktarma (rapor 12.2)
    Route("/api/export", api_export_liste),
    Route("/api/export/{icerik}.{bicim}", api_export),
    # --- bildirim (e-posta / SMS)
    Route("/api/bildirim", api_bildirim),
    Route("/api/bildirim/test", api_bildirim_test, methods=["POST"]),
    # --- yönetim (FG-31/32/33/37, FOG-10)
    Route("/api/admin/ozet", api_admin_ozet),
    Route("/api/admin/denetim", api_admin_denetim),
    Route("/api/admin/ayar", api_admin_ayar, methods=["POST"]),
    Route("/api/admin/kullanici", api_admin_kullanici, methods=["POST"]),
    Route("/api/admin/ilac-ice-aktar", api_admin_ilac_ice_aktar, methods=["POST"]),
    Route("/api/admin/yuklemeler", api_admin_yuklemeler),
    Route("/api/admin/yedek", api_admin_yedek, methods=["POST"]),
    Route("/api/admin/hata-demo", api_hata_demo, methods=["POST"]),
    WebSocketRoute("/ws", ws_endpoint),
    Mount("/static", StaticFiles(directory=str(settings.paths.web_dir)), name="static"),
]

@contextlib.asynccontextmanager
async def lifespan(app):
    await on_startup()
    yield
    if manager.session:
        manager.session.stop()


app = Starlette(routes=routes, lifespan=lifespan,
                middleware=[Middleware(HataMiddleware),            # en dışta: her hatayı JSON'a çevirir
                            Middleware(GZipMiddleware, minimum_size=2000),
                            Middleware(KimlikMiddleware)],
                exception_handlers={HTTPException: http_hatasi})
