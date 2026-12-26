"""E-posta / SMS bildirimi (rapor 12. Diğer Entegrasyonlar; FG-47 uyarının hekime ulaştırılması).

Alıcı, izlemenin sahibi olan giriş yapmış kullanıcıdır (`sahip`); sahip yoksa .env'deki
CT_BILDIRIM_ALICI kullanılır. Kritik uyarılar `bildirim` tablosuna yazılır ve arka plan iş parçacığı bunları gerçek bir SMTP
sunucusuyla gönderir. Yapılandırma YALNIZCA .env dosyasındadır (CT_SMTP_*, CT_BILDIRIM_*);
parola koda, loga veya dışa aktarılan dosyaya yazılmaz, arayüzde gösterilmez.

Yapılandırma yoksa kayıt 'yapilandirilmamis' durumunda kalır: sistem normal çalışmaya devam eder
ve giden kutusunda ne gönderileceği görülebilir (FOG-04/11 ile aynı "çalışmaya devam et" ilkesi).

Gizlilik: mesajlarda yalnızca sentetik hasta adı ve türetilmiş ölçümler bulunur (FOG-08).
"""
from __future__ import annotations

import logging
import queue
import smtplib
import ssl as ssl_mod
import threading
import time
from email.message import EmailMessage

from .config import settings
from .repository import get_repository

log = logging.getLogger(__name__)

IBARE = ("Bu ileti bir araştırma/eğitim prototipinden otomatik gönderilmiştir. "
         "Algoritmik bulgudur, teşhis değildir; hasta adları sentetiktir.")


class BildirimServisi:
    def __init__(self):
        self.cfg = settings.bildirim
        self._q: queue.Queue = queue.Queue(maxsize=500)
        self._thread: threading.Thread | None = None
        self._son: dict[str, float] = {}        # tür -> son gönderim zamanı (tekrar bastırma)
        self.sahip: str | None = None          # izlemenin sahibi olan kullanıcının e-postası
        self._izlemde = 0                      # bu izlemde üretilen ileti (üst sınır için)
        self.gonderilen = 0
        self.hata = 0
        self.atlanan = 0
        self.son_hata: str | None = None

    # ------------------------------------------------------------------ oturum sahibi
    def sahip_ayarla(self, eposta: str | None, yeni_izlem: bool = False):
        """Uyarıların gideceği kullanıcıyı belirler; None ise .env'deki yedek alıcıya dönülür."""
        self.sahip = eposta if eposta and "@" in eposta else None
        if yeni_izlem:
            self._izlemde = 0

    def haric_mi(self, eposta: str | None) -> bool:
        """Bu adrese e-posta gönderimi kapalı mı? (CT_BILDIRIM_HARIC; tanıtım hesabı gerçek bir kutu olabilir)"""
        haric = {a.strip().lower() for a in self.cfg.haric_eposta.split(",") if a.strip()}
        return bool(eposta) and eposta.strip().lower() in haric

    # ------------------------------------------------------------------ durum
    def durum(self) -> dict:
        c = self.cfg
        return {"etkin": bool(c.enabled), "eposta_hazir": c.eposta_hazir, "sms_hazir": c.sms_hazir,
                "smtp_host": c.smtp_host or None, "gonderen": c.gonderen or None,
                "oturum_sahibi": self.sahip, "sahip_haric": self.haric_mi(self.sahip),
                "alici_eposta": [a for a in c.alici_eposta.split(",") if a.strip()],
                "alici_gsm": [a for a in c.alici_gsm.split(",") if a.strip()],
                "gonderilen": self.gonderilen, "hata": self.hata, "bastirilan": self.atlanan,
                "son_hata": self.son_hata, "kuyruk": self._q.qsize(),
                "not": "Ayarlar .env dosyasındadır; parola hiçbir yerde gösterilmez."}

    def baslat(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._dongu, name="bildirim", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------------ üretim
    def uyari_bildir(self, ev: dict, hasta_adi: str, hasta_id: int | None, kayit: str) -> list[int]:
        """Kritik/uyarı seviyesindeki olayı giden kutusuna koyar. Döndürülen: bildirim kimlikleri."""
        c = self.cfg
        if ev.get("severity") not in ("kritik", "uyarı"):
            return []
        sahip = self.sahip                     # API iş parçacığı değiştirebilir; tek kez okunur
        anahtar = f"{sahip}|{ev.get('type')}|{ev.get('severity')}"
        now = time.time()
        if now - self._son.get(anahtar, 0) < c.tekrar_bastirma_sn:
            self.atlanan += 1
            return []
        if self._izlemde >= c.oturum_ust_sinir:
            self.atlanan += 1
            return []
        self._son[anahtar] = now

        konu = f"[Kalp Dijital İkizi] {ev.get('severity', '').upper()}: {ev.get('type')} – {hasta_adi}"
        govde = (f"Hasta (sentetik ad): {hasta_adi}\nKayıt: {kayit}\n"
                 f"Simülasyon zamanı: {ev.get('sim_time_s')} sn\n"
                 f"Uyarı türü: {ev.get('type')}\nKategori: {ev.get('category_text') or ev.get('category')}\n"
                 f"Önem: {ev.get('severity')}\nAçıklama: {ev.get('message')}\n"
                 f"Skor: {ev.get('score')}  Benzerlik: {ev.get('similarity')}\n\n{IBARE}\n")
        ids = self.kuyruga_al(konu, govde, uyari_id=None, hasta_id=hasta_id, eposta=sahip)
        if ids:
            self._izlemde += 1
        return ids

    def kuyruga_al(self, konu: str, govde: str, uyari_id=None, hasta_id=None,
                   eposta: str | None = None, gsm: str | None = None) -> list[int]:
        repo = get_repository()
        c = self.cfg
        ids = []
        hedefler = [("eposta", a.strip()) for a in (eposta or c.alici_eposta).split(",")
                    if a.strip() and not self.haric_mi(a)]
        hedefler += [("sms", a.strip()) for a in (gsm or c.alici_gsm).split(",") if a.strip()]
        if not hedefler:
            return []
        for kanal, alici in hedefler:
            hazir = c.enabled and (c.eposta_hazir if kanal == "eposta" else c.sms_hazir)
            durum = "kuyrukta" if hazir else "yapilandirilmamis"
            if repo.available:
                try:
                    bid = repo.bildirim_ekle(kanal, alici, konu, govde, uyari_id, hasta_id, durum)
                    ids.append(bid)
                    if hazir:
                        self._q.put_nowait(bid)
                except Exception as e:  # noqa: BLE001
                    log.warning("Bildirim kuyruğa alınamadı: %s", e)
            else:
                log.info("Bildirim (veri tabanı yok, yalnızca log): %s", konu)
        return ids

    # ------------------------------------------------------------------ gönderim
    def _dongu(self):
        while True:
            bid = self._q.get()
            repo = get_repository()
            if not repo.available:
                continue
            try:
                kayitlar = {b["bildirim_id"]: b for b in repo.bekleyen_bildirimler(50)}
                b = kayitlar.get(bid)
                if b is None:
                    continue
                if b["kanal"] == "eposta":
                    self._eposta_gonder(b["alici"], b["konu"], b["govde"])
                else:
                    self._sms_gonder(b["alici"], b["govde"])
                repo.bildirim_durum(bid, "gonderildi")
                self.gonderilen += 1
            except Exception as e:  # noqa: BLE001
                self.hata += 1
                self.son_hata = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
                log.warning("Bildirim gönderilemedi (%s): %s", bid, self.son_hata)
                try:
                    repo.bildirim_durum(bid, "hata", self.son_hata)
                except Exception:  # noqa: BLE001
                    pass

    def _eposta_gonder(self, alici: str, konu: str, govde: str):
        c = self.cfg
        if not c.eposta_hazir:
            raise RuntimeError("SMTP ayarları eksik (.env: CT_SMTP_HOST, CT_SMTP_FROM)")
        m = EmailMessage()
        m["From"] = c.gonderen
        m["To"] = alici
        m["Subject"] = konu
        m["Auto-Submitted"] = "auto-generated"
        m.set_content(govde)
        ctx = ssl_mod.create_default_context()
        if c.smtp_ssl:
            with smtplib.SMTP_SSL(c.smtp_host, c.smtp_port, context=ctx, timeout=20) as s:
                if c.smtp_user:
                    s.login(c.smtp_user, c.smtp_password)
                s.send_message(m)
        else:
            with smtplib.SMTP(c.smtp_host, c.smtp_port, timeout=20) as s:
                s.ehlo()
                if c.smtp_tls:
                    s.starttls(context=ctx)
                    s.ehlo()
                if c.smtp_user:
                    s.login(c.smtp_user, c.smtp_password)
                s.send_message(m)

    def _sms_gonder(self, alici: str, govde: str):
        """Sağlayıcıdan bağımsız HTTP geçidi: {"to":..., "message":...} POST eder."""
        import json
        import urllib.request
        c = self.cfg
        if not c.sms_hazir:
            raise RuntimeError("SMS geçidi ayarlı değil (.env: CT_SMS_URL, CT_BILDIRIM_GSM)")
        veri = json.dumps({"to": alici, "message": govde[:480]}).encode()
        istek = urllib.request.Request(c.sms_url, data=veri, method="POST",
                                       headers={"Content-Type": "application/json"})
        if c.sms_token:
            istek.add_header("Authorization", f"Bearer {c.sms_token}")
        with urllib.request.urlopen(istek, timeout=20) as y:      # noqa: S310 – adres .env'den
            if y.status >= 300:
                raise RuntimeError(f"SMS geçidi {y.status} döndü")


_servis: BildirimServisi | None = None


def get_bildirim() -> BildirimServisi:
    global _servis
    if _servis is None:
        _servis = BildirimServisi()
        _servis.baslat()
    return _servis
