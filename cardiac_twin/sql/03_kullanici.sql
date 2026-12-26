-- Kullanıcı hesapları, roller, oturum iptali, bildirim giden kutusu, yükleme raporu, sistem ayarları.
-- Gereksinimler: VTG-28 (hesap + rol), FG-28/29/38/39/40, FOG-10/18/19 (rol kısıtı, tuzlanmış özet,
-- 30 dk zaman aşımı, KVKK: e-posta yalnızca kimlik doğrulama için), FG-31/32/34/35/37.

CREATE TABLE IF NOT EXISTS rol (
    rol_kodu    TEXT PRIMARY KEY,
    aciklama    TEXT NOT NULL
);
INSERT INTO rol(rol_kodu, aciklama) VALUES
    ('hekim',    'Birincil kullanıcı: simülasyon, sorgu ve not işlemleri'),
    ('yonetici', 'Teknik sorumlu: veri yükleme, yapılandırma, kullanıcı yönetimi')
ON CONFLICT (rol_kodu) DO NOTHING;

CREATE TABLE IF NOT EXISTS kullanici (
    kullanici_id    SERIAL PRIMARY KEY,
    eposta          TEXT NOT NULL UNIQUE,                -- KVKK: yalnızca kimlik doğrulama (FOG-19)
    ad_soyad        TEXT NOT NULL,
    parola_ozeti    TEXT NOT NULL,                       -- bcrypt (tuzlanmış); düz metin asla (FOG-18)
    rol_kodu        TEXT NOT NULL REFERENCES rol(rol_kodu),
    aktif           BOOLEAN NOT NULL DEFAULT TRUE,
    olusturma       TIMESTAMPTZ NOT NULL DEFAULT now(),
    son_giris       TIMESTAMPTZ NULL,
    basarisiz_giris INT NOT NULL DEFAULT 0,
    CHECK (position('@' in eposta) > 1),
    CHECK (parola_ozeti NOT LIKE '%parola%')             -- kaba düz metin koruması
);

-- Google ile giriş (OpenID Connect): hesabın kalıcı Google kimliği (`sub`). E-posta değişebilir, `sub`
-- değişmez; ilk girişte bağlanır. Google'ın verdiği erişim/kimlik belirteçleri hiçbir tabloda saklanmaz.
ALTER TABLE kullanici ADD COLUMN IF NOT EXISTS google_sub TEXT NULL UNIQUE;

-- Çıkışta geçersiz kılınan token kimlikleri (FG-40). Süresi dolanlar periyodik silinir.
CREATE TABLE IF NOT EXISTS iptal_token (
    jti         TEXT PRIMARY KEY,
    kullanici   TEXT NOT NULL,
    iptal       TIMESTAMPTZ NOT NULL DEFAULT now(),
    gecerlilik  TIMESTAMPTZ NOT NULL
);

-- E-posta / SMS giden kutusu. Kritik uyarılar buraya yazılır, gönderim arka planda yapılır.
CREATE TABLE IF NOT EXISTS bildirim (
    bildirim_id BIGSERIAL PRIMARY KEY,
    olusma      TIMESTAMPTZ NOT NULL DEFAULT now(),
    kanal       TEXT NOT NULL CHECK (kanal IN ('eposta','sms')),
    alici       TEXT NOT NULL,
    konu        TEXT NULL,
    govde       TEXT NOT NULL,
    uyari_id    BIGINT NULL REFERENCES uyari(uyari_id) ON DELETE SET NULL,
    hasta_id    INT NULL REFERENCES kaynak_hasta(hasta_id) ON DELETE SET NULL,
    durum       TEXT NOT NULL DEFAULT 'kuyrukta'
                CHECK (durum IN ('kuyrukta','gonderildi','hata','yapilandirilmamis')),
    gonderim    TIMESTAMPTZ NULL,
    hata_metni  TEXT NULL,
    deneme      INT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_bildirim_durum ON bildirim(durum, olusma);

-- Veri aktarımı raporu: kaç kayıt yüklendi, hangileri neden atlandı (FG-34, FG-35)
CREATE TABLE IF NOT EXISTS yukleme_raporu (
    rapor_id        BIGSERIAL PRIMARY KEY,
    baslangic       TIMESTAMPTZ NOT NULL DEFAULT now(),
    bitis           TIMESTAMPTZ NULL,
    kaynak          TEXT NOT NULL,                       -- PTB-XL / ECGRDVQ / ilac_etki ...
    kullanici       TEXT NOT NULL DEFAULT 'sistem',
    toplam          INT NOT NULL DEFAULT 0,
    yuklenen        INT NOT NULL DEFAULT 0,
    atlanan         INT NOT NULL DEFAULT 0,
    ilerleme_yuzde  REAL NOT NULL DEFAULT 0 CHECK (ilerleme_yuzde BETWEEN 0 AND 100),
    durum           TEXT NOT NULL DEFAULT 'calisiyor'
                    CHECK (durum IN ('calisiyor','tamamlandi','hata')),
    atlanan_detay   JSONB NOT NULL DEFAULT '[]',         -- [{kayit, neden}]
    ozet            JSONB NULL
);

-- Çalışma zamanı ayarları (FG-32): QTc sınırı, HNSW arama parametresi vb.
CREATE TABLE IF NOT EXISTS sistem_ayari (
    anahtar     TEXT PRIMARY KEY,
    deger       TEXT NOT NULL,
    aciklama    TEXT NOT NULL,
    guncelleme  TIMESTAMPTZ NOT NULL DEFAULT now(),
    kullanici   TEXT NOT NULL DEFAULT 'sistem'
);
INSERT INTO sistem_ayari(anahtar, deger, aciklama) VALUES
    ('qtc_limit_ms',    '500', 'QTcF güvenli sınırı (FG-46). Tetikleyici bu değeri kullanır.'),
    ('hnsw_ef_search',  '100', 'pgvector HNSW arama genişliği (FG-32).'),
    ('delta_qtc_uyari_ms', '60', 'İlaç sonrası bazala göre ΔQTcF uyarı eşiği.')
ON CONFLICT (anahtar) DO NOTHING;
