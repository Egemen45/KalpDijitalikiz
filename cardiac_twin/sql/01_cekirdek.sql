-- Çekirdek şema: kaynak hasta, EKG kaydı, tanı, izlem oturumu, parça, vektör, ikiz, uyarı, denetim.
-- Gereksinimler: VTG-01…18, VTG-24…26, VTG-29, FOG-17 (ham sinyal yazılmaz), K-05 (tek veritabanı).
-- __DIM__ yer tutucusu yüklenirken settings.vector.dim ile değiştirilir (repository.load_sql).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS kaynak_hasta (
    hasta_id        SERIAL PRIMARY KEY,
    veri_seti       TEXT NOT NULL,
    kaynak_kod      TEXT NOT NULL,
    sentetik_ad     TEXT NOT NULL,
    sentetik_soyad  TEXT NOT NULL,
    yas             INT  NOT NULL CHECK (yas BETWEEN 0 AND 120),
    yas_ust_sinir   BOOLEAN NOT NULL DEFAULT FALSE,      -- PTB-XL anonimleştirmesi (>=90 -> 90)
    cinsiyet        CHAR(1) NOT NULL CHECK (cinsiyet IN ('M','F')),
    boy_cm          REAL NULL CHECK (boy_cm IS NULL OR boy_cm BETWEEN 30 AND 250),
    kilo_kg         REAL NULL CHECK (kilo_kg IS NULL OR kilo_kg BETWEEN 2 AND 350),
    UNIQUE (veri_seti, kaynak_kod)
);

CREATE TABLE IF NOT EXISTS tani (
    tani_kodu   TEXT PRIMARY KEY,
    aciklama    TEXT NOT NULL,
    sinif       TEXT NULL,          -- PTB-XL üst sınıf (NORM/MI/STTC/CD/HYP) veya 'RHYTHM'/'FORM'
    kritik      BOOLEAN NOT NULL DEFAULT FALSE,
    kaynak      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ekg_kayit (
    kayit_id            SERIAL PRIMARY KEY,
    hasta_id            INT NOT NULL REFERENCES kaynak_hasta(hasta_id) ON DELETE CASCADE,
    veri_seti           TEXT NOT NULL,
    kaynak_kayit_kodu   TEXT NOT NULL,
    dosya_yolu          TEXT NOT NULL,                  -- ham dosya diskte, burada yalnızca yol (VTG-14)
    kayit_zamani        TIMESTAMP NULL,
    sure_sn             REAL NOT NULL CHECK (sure_sn > 0),
    ornekleme_hz        REAL NOT NULL CHECK (ornekleme_hz > 0),
    kanal_sayisi        INT NOT NULL,
    strat_fold          INT NULL,
    notlar              TEXT NULL,
    UNIQUE (veri_seti, kaynak_kayit_kodu)
);

CREATE TABLE IF NOT EXISTS kayit_tani (
    kayit_id    INT NOT NULL REFERENCES ekg_kayit(kayit_id) ON DELETE CASCADE,
    tani_kodu   TEXT NOT NULL REFERENCES tani(tani_kodu),
    olasilik    REAL NULL,
    PRIMARY KEY (kayit_id, tani_kodu)
);

CREATE TABLE IF NOT EXISTS izlem_oturumu (
    oturum_id       SERIAL PRIMARY KEY,
    hasta_id        INT NOT NULL REFERENCES kaynak_hasta(hasta_id) ON DELETE CASCADE,
    kayit_id        INT NOT NULL REFERENCES ekg_kayit(kayit_id) ON DELETE CASCADE,
    baslangic       TIMESTAMPTZ NOT NULL DEFAULT now(),
    bitis           TIMESTAMPTZ NULL,
    baslangic_sn    REAL NOT NULL DEFAULT 0,
    veri_kaynagi    TEXT NOT NULL DEFAULT 'dosya-tabanli-yeniden-oynatma'
);

CREATE TABLE IF NOT EXISTS ekg_parca (
    parca_id        BIGSERIAL PRIMARY KEY,
    kayit_id        INT NOT NULL REFERENCES ekg_kayit(kayit_id) ON DELETE CASCADE,
    oturum_id       INT NULL REFERENCES izlem_oturumu(oturum_id) ON DELETE CASCADE,
    kaynak_tur      TEXT NOT NULL CHECK (kaynak_tur IN ('referans','canli')),
    baslangic_sn    REAL NOT NULL,
    sure_sn         REAL NOT NULL,
    hr_bpm          REAL NULL, rr_median_ms REAL NULL, sdnn_ms REAL NULL, rmssd_ms REAL NULL,
    qrs_ms          REAL NULL, qt_ms REAL NULL, qtcf_ms REAL NULL,
    st_ii_mv        REAL NULL, st_v2_mv REAL NULL, st_v5_mv REAL NULL,
    vuru_sayisi     INT NULL, v_sayisi INT NULL,
    ritim_kodu      TEXT NULL,               -- ALGORİTMİK tahmin (teşhis değildir)
    olusturma       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_parca_kayit ON ekg_parca(kayit_id);
CREATE INDEX IF NOT EXISTS ix_parca_oturum ON ekg_parca(oturum_id);

CREATE TABLE IF NOT EXISTS sinyal_embedding (
    parca_id        BIGINT PRIMARY KEY REFERENCES ekg_parca(parca_id) ON DELETE CASCADE,
    embedding       vector(__DIM__) NOT NULL,
    veri_seti       TEXT NOT NULL,
    hasta_id        INT NOT NULL,
    oturum_id       INT NULL,
    yas             INT NULL,
    cinsiyet        CHAR(1) NULL,
    ust_siniflar    TEXT[] NOT NULL DEFAULT '{}',
    ritimler        TEXT[] NOT NULL DEFAULT '{}',
    kritik          BOOLEAN NOT NULL DEFAULT FALSE,
    strat_fold      INT NULL,
    yontem          TEXT NOT NULL,           -- FG-13
    yontem_surumu   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_emb_veri_seti ON sinyal_embedding(veri_seti);
CREATE INDEX IF NOT EXISTS ix_emb_oturum ON sinyal_embedding(oturum_id);
CREATE INDEX IF NOT EXISTS ix_emb_siniflar ON sinyal_embedding USING gin(ust_siniflar);

CREATE TABLE IF NOT EXISTS dijital_ikiz (
    ikiz_id         SERIAL PRIMARY KEY,
    oturum_id       INT NOT NULL UNIQUE REFERENCES izlem_oturumu(oturum_id) ON DELETE CASCADE,
    hasta_id        INT NOT NULL REFERENCES kaynak_hasta(hasta_id) ON DELETE CASCADE,
    surum           INT NOT NULL DEFAULT 0,
    son_guncelleme  TIMESTAMPTZ NOT NULL DEFAULT now(),
    durum           JSONB NOT NULL            -- türetilmiş ölçümler, ham sinyal yok
);

CREATE TABLE IF NOT EXISTS uyari (
    uyari_id        BIGSERIAL PRIMARY KEY,
    oturum_id       INT NULL REFERENCES izlem_oturumu(oturum_id) ON DELETE CASCADE,
    hasta_id        INT NOT NULL REFERENCES kaynak_hasta(hasta_id) ON DELETE CASCADE,
    parca_id        BIGINT NULL REFERENCES ekg_parca(parca_id) ON DELETE SET NULL,
    sim_zamani_sn   REAL NOT NULL,
    olusma_zamani   TIMESTAMPTZ NOT NULL DEFAULT now(),
    tur             TEXT NOT NULL,
    kaynak          TEXT NOT NULL,           -- kural / istatistik / vektor / tetikleyici
    onem            TEXT NOT NULL,
    neden           TEXT NOT NULL,
    skor            REAL NULL,
    benzerlik       REAL NULL
);
CREATE INDEX IF NOT EXISTS ix_uyari_hasta ON uyari(hasta_id, olusma_zamani);

CREATE TABLE IF NOT EXISTS denetim_kaydi (
    log_id      BIGSERIAL PRIMARY KEY,
    zaman       TIMESTAMPTZ NOT NULL DEFAULT now(),
    kullanici   TEXT NOT NULL DEFAULT 'sistem',
    islem       TEXT NOT NULL,
    detay       JSONB NULL
);
CREATE INDEX IF NOT EXISTS ix_denetim_zaman ON denetim_kaydi(zaman);
CREATE INDEX IF NOT EXISTS ix_denetim_islem ON denetim_kaydi(islem);
