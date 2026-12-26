"""VTYS hata yönetimi (FOG-11, FOG-12): SQLSTATE kodlarını anlaşılır Türkçe mesajlara çevirir.

Veri tabanı katmanında yakalanan hatalar (CHECK, NOT NULL, UNIQUE, yabancı anahtar, saklı yordamın
RAISE EXCEPTION'ı) burada kullanıcıya gösterilecek bir metne dönüşür, denetim kaydına yazılır ve
API'ye `{"error": ..., "sqlstate": ...}` olarak döner. Böylece ham PostgreSQL mesajları arayüze
sızmaz ve her hata izlenebilir kalır.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

try:
    import psycopg
except ImportError:  # pragma: no cover
    psycopg = None

# SQLSTATE -> (kullanıcı mesajı, HTTP durumu)
SQLSTATE_TR: dict[str, tuple[str, int]] = {
    "23502": ("Zorunlu bir alan boş bırakıldı (NOT NULL kısıtı).", 400),
    "23503": ("İlişkili kayıt bulunamadı; önce bağlı olduğu kayıt oluşturulmalı (yabancı anahtar).", 409),
    "23505": ("Bu kayıt zaten var; aynı değerle ikinci kez eklenemez (benzersizlik kısıtı).", 409),
    "23514": ("Girilen değer veri tabanı kurallarına uymuyor (CHECK kısıtı).", 400),
    "22003": ("Sayısal değer izin verilen aralığın dışında.", 400),
    "22P02": ("Geçersiz biçimde bir değer gönderildi (sayı/metin dönüşümü).", 400),
    "P0001": ("", 400),          # saklı yordamın kendi Türkçe mesajı kullanılır
    "40001": ("Eşzamanlı erişim nedeniyle işlem geri alındı; lütfen tekrar deneyin.", 409),
    "40P01": ("Veri tabanında kilit çakışması oluştu; işlem geri alındı.", 409),
    "42P01": ("Gerekli tablo bulunamadı; şema kurulmamış olabilir.", 500),
    "42883": ("Gerekli saklı yordam bulunamadı; şema güncellenmeli.", 500),
    "53300": ("Veri tabanı bağlantı sayısı doldu.", 503),
    "57014": ("Sorgu zaman aşımına uğradı veya iptal edildi.", 504),
    "08000": ("Veri tabanı bağlantısı kurulamadı; sistem bellek içi aramaya devam ediyor.", 503),
    "08003": ("Veri tabanı bağlantısı kapandı.", 503),
    "08006": ("Veri tabanı bağlantısı koptu; sistem bellek içi aramaya devam ediyor.", 503),
}

VARSAYILAN = ("Veri tabanı işlemi tamamlanamadı.", 500)


class VeriTabaniHatasi(Exception):
    """API katmanına taşınan, kullanıcıya gösterilebilir veri tabanı hatası."""

    def __init__(self, mesaj: str, sqlstate: str | None = None, status: int = 400, kisit: str | None = None):
        super().__init__(mesaj)
        self.mesaj = mesaj
        self.sqlstate = sqlstate
        self.status = status
        self.kisit = kisit

    def payload(self) -> dict:
        return {"error": self.mesaj, "sqlstate": self.sqlstate, "kisit": self.kisit,
                "kaynak": "veritabani"}


def _diag(exc) -> tuple[str | None, str | None, str | None, str | None]:
    """(sqlstate, birincil mesaj, kısıt adı, ipucu)"""
    d = getattr(exc, "diag", None)
    if d is None:
        return getattr(exc, "sqlstate", None), str(exc).strip().splitlines()[0] if str(exc) else None, None, None
    return (d.sqlstate, (d.message_primary or "").strip() or None,
            d.constraint_name or d.table_name, (d.message_hint or "").strip() or None)


def ceviri(exc: Exception) -> VeriTabaniHatasi:
    """psycopg hatasını kullanıcıya gösterilebilir Türkçe hataya çevirir."""
    sqlstate, birincil, kisit, ipucu = _diag(exc)
    mesaj, status = SQLSTATE_TR.get(sqlstate or "", VARSAYILAN)
    if sqlstate == "P0001" or not mesaj:
        mesaj = birincil or VARSAYILAN[0]       # saklı yordamın Türkçe mesajı
    elif birincil and sqlstate in ("23514", "23505", "23503", "23502"):
        mesaj = f"{mesaj} ({kisit or birincil})"
    if ipucu:
        mesaj = f"{mesaj} {ipucu}"
    return VeriTabaniHatasi(mesaj, sqlstate, status, kisit)


def isle(exc: Exception, islem: str, kullanici: str = "sistem", detay: dict | None = None) -> VeriTabaniHatasi:
    """Hatayı çevirir, log'a ve denetim kaydına yazar (FOG-12), çağırana döndürür."""
    h = ceviri(exc)
    log.warning("VTYS hatası [%s] %s: %s", h.sqlstate, islem, h.mesaj)
    try:
        from .repository import get_repository
        repo = get_repository()
        if repo.available:
            repo.submit("audit", "vtys_hata", {"islem": islem, "sqlstate": h.sqlstate, "mesaj": h.mesaj,
                                               "kisit": h.kisit, **(detay or {})}, kullanici)
    except Exception:  # noqa: BLE001  – denetim kaydı yazılamazsa asıl hatayı gölgeleme
        log.debug("Denetim kaydı yazılamadı", exc_info=True)
    return h


def api_hata(exc: Exception, islem: str, kullanici: str = "sistem") -> tuple[dict, int]:
    """API uç noktaları için: (gövde, http durumu)."""
    if isinstance(exc, VeriTabaniHatasi):
        return exc.payload(), exc.status
    if psycopg is not None and isinstance(exc, psycopg.Error):
        h = isle(exc, islem, kullanici)
        return h.payload(), h.status
    log.exception("Beklenmeyen hata (%s)", islem)
    return {"error": f"İşlem tamamlanamadı: {type(exc).__name__}", "kaynak": "uygulama"}, 500
