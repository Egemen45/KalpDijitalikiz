"""Merkezi yapılandırma.

Tüm eşikler ve yollar burada toplanır; ortam değişkenleriyle geçersiz kılınabilir.
Rapor referansları parantez içinde verilmiştir (FG = fonksiyonel, FOG = fonksiyonel olmayan,
VTG = veri tabanı gereksinimi, K = kısıt).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _ptbxl_dir() -> Path:
    """PTB-XL klasörü: sürüm numarası farklı olabilir (1.0.1, 1.0.3 ...); en yeni sürüm seçilir."""
    found = sorted(PROJECT_ROOT.glob("ptb-xl-a-large-publicly-available-electrocardiography-dataset-*"))
    return found[-1] if found else PROJECT_ROOT / "ptb-xl-a-large-publicly-available-electrocardiography-dataset-1.0.3"


def _ecgrdvq_dir() -> Path:
    """ECGRDVQ klasörü: PhysioNet zip'i iç içe klasörle açılabilir; SCR-002 tablosunu içeren klasör seçilir."""
    for root in sorted(PROJECT_ROOT.glob("ecgrdvq*")):
        hits = sorted(root.rglob("SCR-002.Clinical.Data.csv"))
        if hits:
            return hits[0].parent
    return PROJECT_ROOT / "ecgrdvq-1.0.0"


def _load_dotenv(path: Path) -> None:
    """Basit .env okuyucu (ek bağımlılık olmadan). Var olan ortam değişkenlerini ezmez."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_dotenv(PROJECT_ROOT / ".env")


def _env(name: str, default):
    v = os.environ.get(name)
    if v is None:
        return default
    if isinstance(default, bool):
        return v.lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        return int(v)
    if isinstance(default, float):
        return float(v)
    return v


@dataclass
class Paths:
    root: Path = PROJECT_ROOT
    incart: Path = PROJECT_ROOT / "incartdb-1.0.0"
    ptbxl: Path = field(default_factory=_ptbxl_dir)
    ecgcipa: Path = PROJECT_ROOT / "ecgcipa"
    ecgrdvq: Path = field(default_factory=_ecgrdvq_dir)   # ilaç etkileri (FG-42)
    data_dir: Path = PROJECT_ROOT / "data"           # türetilmiş artefaktlar (öznitelik tablosu, ölçekleyici)
    log_dir: Path = PROJECT_ROOT / "logs"
    web_dir: Path = PROJECT_ROOT / "web"


@dataclass
class StreamConfig:
    # Bir paket kayıt zamanında ~125 ms'lik örnek taşır (INCART 257 Hz -> 32 örnek).
    packet_samples: int = _env("CT_PACKET_SAMPLES", 32)
    queue_max_packets: int = 2000          # emülatör -> işleme kuyruğu (taşma = paket kaybı sayılır)
    allowed_speeds: tuple = (1.0, 2.0, 5.0, 10.0)
    segment_seconds: float = 10.0          # FG-09 / FG-41: 10 sn sabit pencere
    ring_seconds: float = 30.0             # bellek içi ham sinyal halkası (FOG-17: diske yazılmaz)


@dataclass
class ProcessingConfig:
    common_fs: int = 250                   # K-02: ortak örnekleme hızı
    notch_hz: float = 50.0                 # INCART (Rusya) ve PTB-XL (Almanya) şebeke frekansı
    analysis_lowpass_hz: float = 100.0     # morfoloji (QRS/QT/ST) için geniş bant
    monitor_band: tuple = (0.5, 40.0)      # yalnızca ekran (izleme modu) filtresi
    detector_window_s: float = 5.0
    detector_hop_s: float = 0.5
    detector_lookahead_s: float = 0.35


@dataclass
class AlertConfig:
    tachy_bpm: float = 100.0
    brady_bpm: float = 50.0
    qtc_limit_ms: float = _env("CT_QTC_LIMIT_MS", 500.0)   # FG-46 "güvenli sınır" (yaygın klinik eşik)
    pause_s: float = 2.0
    hr_jump_bpm: float = 20.0
    hr_jump_rel: float = 0.25
    # Vektör tabanlı eşikler data/vector_calibration.json'dan yüklenir (PTB-XL test katları ile kalibre).
    critical_label_ratio: float = 0.6      # FG-45: komşuların >= %60'ı kritik tanılı ise uyarı
    min_neighbors_for_stats: int = 5       # FG-24: örneklem düşükse güvenilirlik uyarısı


@dataclass
class DbConfig:
    """İlişkisel + vektör veri tabanı: PostgreSQL 19 + pgvector (proje kararı; rapor 1.0 'PostgreSQL').

    Bağlantı bilgileri proje kökündeki .env dosyasından okunur (git dışı).
    """
    enabled: bool = _env("CT_DB_ENABLED", True)
    host: str = _env("CT_PG_HOST", "localhost")
    port: int = _env("CT_PG_PORT", 5432)
    database: str = _env("CT_PG_DB", "kalp_dijital_ikiz")
    user: str = _env("CT_PG_USER", "cardiac_twin")
    password: str = _env("CT_PG_PASSWORD", "")

    def dsn(self) -> str:
        return (f"host={self.host} port={self.port} dbname={self.database} "
                f"user={self.user} password={self.password} connect_timeout=5")


@dataclass
class VectorConfig:
    # Vektör katmanı: pgvector (HNSW indeksi, L2 mesafesi). Raporun Qdrant planı pgvector ile değiştirildi.
    archive_table: str = "sinyal_embedding"          # PTB-XL referans vektörleri
    live_table: str = "canli_parca_embedding"        # canlı akış parçalarının vektörleri (ham sinyal yok)
    method_name: str = "ct-handcrafted-28"   # FG-13: vektör üretim yöntemi adı
    method_version: str = "1.0.0"
    dim: int = 28
    default_k: int = 10
    hnsw_m: int = 16
    hnsw_ef_construction: int = 64
    hnsw_ef_search: int = 100


@dataclass
class DrugSimConfig:
    """İlaç simülasyonu (FG-42…44). Ayrıntı: docs/DEGISIKLIKLER.md."""
    default_compression_s_per_h: float = 60.0      # 1 ilaç saati = 60 sn kayıt zamanı (FG-44)
    allowed_compressions: tuple = (30.0, 60.0, 120.0)
    baseline_segments: int = 12                     # ilaç öncesi kayıt: son 12 parça (2 dk) (FG-03)
    min_baseline_segments: int = 5                  # en az bu kadarında QT ölçülebilmeli
    delta_qtc_alert_ms: float = 60.0                # bazala göre ΔQTcF > 60 ms uyarısı
    max_baseline_spread_ms: float = 50.0            # bazal parçaların QTcF aralığı (maks−min) bundan büyükse
                                                    # QT ölçümü kararsız kabul edilir, senaryo başlatılmaz
    min_tp_ms: float = 40.0                         # esnetmede korunacak en kısa T-P aralığı
    j_offset_ms: float = 60.0                       # R'den sonra esnetilmeyen bölüm (QRS)
    p_guard_ms: float = 200.0                       # sonraki R'den önce esnetilmeyen bölüm (P + PR ≈ 200 ms)
    qrs_onset_ms: float = 40.0                      # QRS başlangıcı ≈ R − 40 ms (QT, QRS başından ölçülür)
    # Kalibrasyon: esnetilen T dalgasının sonunu sınır belirleyici biraz erken işaretlediği için ölçülen
    # değişim hedefin ~%7 altında kalıyor; uygulanan etki bu katsayıyla çarpılır (DEGISIKLIKLER §15).
    # Ölçüldü: sabit 1,07 -> tepe hatası ortalama +2 ms; geri beslemeli (kapalı döngü) deneme daha kötüydü.
    gain: float = 1.07
    outlier_jump_ms: float = 100.0                  # 10 sn'de bundan büyük QTcF sıçraması = ölçülemedi
    max_baseline_outliers: int = 1                  # bazal penceresinde kaç sıçramaya göz yumulur
                                                    # (0 olsaydı 75 kaydın 40'ı, 1 ile 47'si uygun)


@dataclass
class BildirimConfig:
    """E-posta / SMS bildirimi (rapor 12. Diğer Entegrasyonlar).

    Kimlik bilgileri YALNIZCA .env dosyasından okunur; koda veya dokümana yazılmaz. Hiçbiri
    tanımlı değilse bildirimler 'yapilandirilmamis' durumunda kuyrukta kalır, sistem normal çalışır.
    """
    enabled: bool = _env("CT_BILDIRIM_ENABLED", False)
    alici_eposta: str = _env("CT_BILDIRIM_ALICI", "")       # yedek alıcı: oturum sahibi yoksa (virgülle çok adres)
    haric_eposta: str = _env("CT_BILDIRIM_HARIC", "admin@gmail.com")   # e-posta gönderilmeyen adresler (tanıtım hesabı)
    alici_gsm: str = _env("CT_BILDIRIM_GSM", "")
    smtp_host: str = _env("CT_SMTP_HOST", "")
    smtp_port: int = _env("CT_SMTP_PORT", 587)
    smtp_user: str = _env("CT_SMTP_USER", "")
    smtp_password: str = _env("CT_SMTP_PASSWORD", "")       # uygulama şifresi (kullanıcı yazar)
    smtp_tls: bool = _env("CT_SMTP_TLS", True)              # STARTTLS; 465 için CT_SMTP_SSL=1
    smtp_ssl: bool = _env("CT_SMTP_SSL", False)
    gonderen: str = _env("CT_SMTP_FROM", "")
    sms_url: str = _env("CT_SMS_URL", "")                   # sağlayıcıdan bağımsız HTTP geçidi
    sms_token: str = _env("CT_SMS_TOKEN", "")
    tekrar_bastirma_sn: float = _env("CT_BILDIRIM_BASTIRMA_SN", 300.0)
    oturum_ust_sinir: int = _env("CT_BILDIRIM_UST_SINIR", 20)

    @property
    def eposta_hazir(self) -> bool:
        return bool(self.smtp_host and self.gonderen)       # alıcı: oturum sahibi

    @property
    def sms_hazir(self) -> bool:
        return bool(self.sms_url and self.alici_gsm)


# Projenin herkese açık Google istemci kimliği. Gizli değildir: tarayıcıya zaten gönderilir ve yalnızca
# Google konsolunda izin verilen adreslerde çalışır. Gizli anahtar (client secret) buraya ASLA yazılmaz.
GOOGLE_GENEL_ISTEMCI = "1095239938787-5le24bh1llusnllc1bu08gsd2631t3hv.apps.googleusercontent.com"


@dataclass
class GoogleConfig:
    """Google ile giriş (OpenID Connect). Gizli anahtar YALNIZCA .env dosyasından okunur.

    Gizli anahtar varsa OAuth 2.0 kod akışı, yoksa gizli anahtar istemeyen Google düğmesi kullanılır
    (`google_giris.yontem`). CT_GOOGLE_CLIENT_ID= (boş) Google ile girişi kapatır.
    """
    client_id: str = _env("CT_GOOGLE_CLIENT_ID", GOOGLE_GENEL_ISTEMCI)
    client_secret: str = _env("CT_GOOGLE_CLIENT_SECRET", "")
    redirect_uri: str = _env("CT_GOOGLE_REDIRECT_URI", "")  # boşsa host/port'tan türetilir

    @property
    def hazir(self) -> bool:
        return bool(self.client_id and self.client_secret)


@dataclass
class Settings:
    paths: Paths = field(default_factory=Paths)
    stream: StreamConfig = field(default_factory=StreamConfig)
    proc: ProcessingConfig = field(default_factory=ProcessingConfig)
    alerts: AlertConfig = field(default_factory=AlertConfig)
    db: DbConfig = field(default_factory=DbConfig)
    vector: VectorConfig = field(default_factory=VectorConfig)
    drug: DrugSimConfig = field(default_factory=DrugSimConfig)
    bildirim: BildirimConfig = field(default_factory=BildirimConfig)
    google: GoogleConfig = field(default_factory=GoogleConfig)
    host: str = _env("CT_HOST", "127.0.0.1")
    tanitim_giris: bool = _env("CT_TANITIM_GIRIS", True)   # README'deki admin hesabı (yalnızca yerel sunucuda)
    port: int = _env("CT_PORT", 8765)
    # Kimlik doğrulama (FG-29). Testlerde ve geliştirmede CT_AUTH_ENABLED=0 ile kapatılabilir.
    auth_enabled: bool = _env("CT_AUTH_ENABLED", True)
    https: bool = _env("CT_HTTPS", False)                   # FOG-14 (self-signed sertifika ile)
    cert_dir: Path = PROJECT_ROOT / "certs"


settings = Settings()
for p in (settings.paths.data_dir, settings.paths.log_dir):
    p.mkdir(parents=True, exist_ok=True)
