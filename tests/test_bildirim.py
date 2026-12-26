"""Hasta uyarılarının izlemenin sahibi olan kullanıcıya e-postayla gitmesi.

SMTP sahtedir: hiçbir test gerçek ileti göndermez. Uçtan uca testler PostgreSQL ister.
Çalıştırma: py -3.13 -m pytest -q tests/test_bildirim.py
"""
from __future__ import annotations

import secrets
import time
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from cardiac_twin import auth, bildirim, server
from cardiac_twin.config import BildirimConfig, settings
from cardiac_twin.repository import get_repository

REPO = get_repository()
A, B = "pytest-sahip-a@localhost", "pytest-sahip-b@localhost"
YEDEK = "pytest-yedek@localhost"
OLAY = {"severity": "kritik", "type": "pytest-olay", "message": "deneme", "sim_time_s": 12.0}


@pytest.fixture
def servis(monkeypatch):
    """Sahte SMTP'li, etkin bildirim servisi; giden iletiler `kutu` listesine düşer."""
    kutu = []

    class SahteSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def ehlo(self): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def send_message(self, m): kutu.append((m["To"], m["Subject"]))

    monkeypatch.setattr(bildirim.smtplib, "SMTP", SahteSMTP)
    monkeypatch.setattr(settings, "bildirim", BildirimConfig(
        enabled=True, alici_eposta=YEDEK, alici_gsm="", smtp_host="sahte", gonderen="sistem@localhost",
        smtp_ssl=False, smtp_user="", sms_url="", tekrar_bastirma_sn=300.0, oturum_ust_sinir=3))
    s = bildirim.BildirimServisi()
    s.kutu = kutu
    monkeypatch.setattr(bildirim, "_servis", s)
    return s


@pytest.fixture
def kuyruk(servis, monkeypatch):
    """Veri tabanısız: kuyruğa alınan alıcıları toplar."""
    alicilar = []
    monkeypatch.setattr(servis, "kuyruga_al",
                        lambda *a, eposta=None, **k: alicilar.append(eposta) or [1])
    return alicilar


def _olay(servis, tur="pytest-olay", onem="kritik"):
    return servis.uyari_bildir({**OLAY, "type": tur, "severity": onem}, "Sentetik Ad", None, "I01")


def test_uyari_sahibe_gider_sahip_yoksa_yedege(servis, kuyruk):
    _olay(servis)
    servis.sahip_ayarla(A)
    _olay(servis)
    assert kuyruk == [None, A]                 # None: kuyruga_al .env'deki yedek alıcıyı kullanır


def test_bilgi_seviyesi_ve_tekrar_ileti_uretmez(servis, kuyruk):
    servis.sahip_ayarla(A)
    _olay(servis, onem="bilgi")
    _olay(servis)
    _olay(servis)
    assert kuyruk == [A]
    servis.sahip_ayarla(B)                     # bastırma alıcıya özeldir: yeni sahip habersiz kalmaz
    _olay(servis)
    assert kuyruk == [A, B]


def test_ust_sinir_izlem_basinadir(servis, kuyruk):
    servis.sahip_ayarla(A, yeni_izlem=True)
    for i in range(5):
        _olay(servis, f"t{i}")
    assert len(kuyruk) == 3
    servis.sahip_ayarla(A, yeni_izlem=True)
    _olay(servis, "yeni")
    assert len(kuyruk) == 4


def test_eposta_olmayan_sahip_sayilmaz(servis):
    servis.sahip_ayarla("anonim")
    assert servis.sahip is None


def test_haric_tutulan_hesaba_ve_yedege_ileti_gitmez(servis, monkeypatch):
    """Tanıtım hesabı sahipken e-posta üretilmez, yedek alıcıya da düşmez; diğer hesaplar etkilenmez."""
    eklenen = []
    monkeypatch.setattr(bildirim, "get_repository", lambda: SimpleNamespace(
        available=True, bildirim_ekle=lambda kanal, alici, *a: eklenen.append(alici) or 1))
    servis.sahip_ayarla("Admin@gmail.com")
    assert _olay(servis) == [] and eklenen == []
    assert servis.durum()["sahip_haric"] is True
    servis.sahip_ayarla(A)
    _olay(servis)
    assert eklenen == [A]


# --------------------------------------------------------------------------- uçtan uca (PostgreSQL)
@pytest.fixture
def istemciler(servis, monkeypatch):
    if not REPO.available:
        pytest.skip(f"PostgreSQL yok: {REPO.last_error}")
    monkeypatch.setattr(settings, "auth_enabled", True)
    izlem = SimpleNamespace(state="hazir", start=lambda: None, stop=lambda: None,
                            twin=SimpleNamespace(snapshot=dict, history=list),
                            emulator=SimpleNamespace(stats=dict), rec=SimpleNamespace(record_id="I01"))

    def yukle(*a, **k):
        server.manager.session = izlem
        return izlem
    monkeypatch.setattr(server.manager, "session", None)
    monkeypatch.setattr(server.manager, "load", yukle)
    parola = secrets.token_urlsafe(16)

    def temizle():
        with REPO.conn() as c:
            c.execute("DELETE FROM bildirim WHERE alici = ANY(%s)", ([A, B, YEDEK],))
            c.execute("DELETE FROM kullanici WHERE eposta = ANY(%s)", ([A, B],))
    temizle()
    for e in (A, B):
        REPO.kullanici_olustur(e, "Pytest Sahip", auth.parola_ozeti(parola), "hekim")
    with TestClient(server.app) as ca:
        cb = TestClient(server.app)
        cb.portal = ca.portal                  # aynı olay döngüsü: `clients` kuyrukları paylaşılır
        for c, e in ((ca, A), (cb, B)):
            assert c.post("/api/auth/login", json={"eposta": e, "parola": parola}).status_code == 200
        yield ca, cb
        server.manager.session = None
    temizle()


def test_yukleyen_kullaniciya_ileti_gercekten_gonderilir(servis, istemciler):
    ca, _ = istemciler
    assert ca.post("/api/session/load", json={"record_id": "I01"}).status_code == 200
    servis.baslat()
    bid = _olay(servis)[0]
    son = time.time() + 5
    while not servis.gonderilen and time.time() < son:
        time.sleep(0.05)
    assert [a for a, _ in servis.kutu] == [A], servis.son_hata      # yedek alıcıya gitmez
    k = next(b for b in REPO.bildirimler(50) if b["bildirim_id"] == bid)
    assert (k["alici"], k["durum"]) == (A, "gonderildi")


def test_baslatan_sahip_olur_cikista_birakir(servis, istemciler):
    ca, cb = istemciler
    ca.post("/api/session/load", json={"record_id": "I01"})
    assert servis.sahip == A
    assert cb.post("/api/session/start", json={}).status_code == 200
    assert servis.sahip == B
    ca.post("/api/auth/logout", json={})
    assert servis.sahip == B                   # başkasının çıkışı sahibi değiştirmez
    cb.post("/api/auth/logout", json={})
    assert servis.sahip is None


def test_ekrani_acan_yalniz_bagli_sahip_yoksa_devralir(servis, istemciler):
    ca, cb = istemciler
    with ca.websocket_connect("/ws"):
        assert _bekle(lambda: servis.sahip == A)
        with cb.websocket_connect("/ws"):
            assert _bekle(lambda: len(server.clients) == 2)
            assert servis.sahip == A           # yalnızca izleyen ikinci kişi sahibi değiştirmez
            ca.post("/api/auth/logout", json={})
            assert servis.sahip == B           # sahip çıkınca ekranı açık olan devralır


def _bekle(kosul, sure=3.0):
    son = time.time() + sure
    while not kosul() and time.time() < son:
        time.sleep(0.02)
    return kosul()
