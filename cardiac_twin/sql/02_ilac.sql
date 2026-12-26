-- İlaç listesi, saatlik ilaç etkisi, simülasyon senaryoları ve hekim kararı.
-- Gereksinimler: VTG-19 (ilaç listesi), VTG-20 (saatlik etki + kaynak çalışma), VTG-21 (senaryo kaydı),
-- VTG-22/23 (hekim kararı, etiketsiz), VTG-30 (bulgu notu), FG-01…06, FG-30, FG-42…44.

CREATE TABLE IF NOT EXISTS ilac (
    ilac_kodu       TEXT PRIMARY KEY,                    -- dofetilid, kinidin, ranolazin, verapamil, plasebo
    ad              TEXT NOT NULL,
    kaynak_ad       TEXT NULL,                           -- veri setindeki adı (EXTRT)
    doz             TEXT NULL,                           -- çalışmadaki tek sabit doz (K-08: doz seçimi yok)
    not_metni       TEXT NULL,
    kaynak_calisma  TEXT NOT NULL,                       -- VTG-20: etkinin alındığı klinik çalışma
    yontem          TEXT NOT NULL,                       -- etki hesaplama yöntemi
    tablo_surumu    TEXT NOT NULL,
    gonullu_sayisi  INT NULL CHECK (gonullu_sayisi IS NULL OR gonullu_sayisi > 0),
    guncelleme      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ilac_etki (
    ilac_kodu       TEXT NOT NULL REFERENCES ilac(ilac_kodu) ON DELETE CASCADE,
    saat            REAL NOT NULL CHECK (saat >= 0 AND saat <= 48),
    ddqtcf_ms       REAL NOT NULL,                       -- plasebo düzeltmeli ΔΔQTcF
    ddqtcf_sd_ms    REAL NULL,
    ddhr_bpm        REAL NOT NULL,
    ddhr_sd_bpm     REAL NULL,
    dqtcf_ms        REAL NULL,                           -- plasebo düzeltmesiz (karşılaştırma için)
    gonullu_sayisi  INT NULL,
    PRIMARY KEY (ilac_kodu, saat)
);

CREATE TABLE IF NOT EXISTS ilac_senaryosu (
    senaryo_id          BIGSERIAL PRIMARY KEY,
    senaryo_kodu        TEXT NOT NULL UNIQUE,            -- S<n>-<kayit>-<ilac> (FG-06: tekrar üretilebilirlik)
    oturum_id           INT NULL REFERENCES izlem_oturumu(oturum_id) ON DELETE SET NULL,
    hasta_id            INT NOT NULL REFERENCES kaynak_hasta(hasta_id) ON DELETE CASCADE,
    kayit_id            INT NOT NULL REFERENCES ekg_kayit(kayit_id) ON DELETE CASCADE,
    ilac_kodu           TEXT NOT NULL REFERENCES ilac(ilac_kodu),
    uygulama_zamani     TIMESTAMPTZ NOT NULL DEFAULT now(),
    kayit_zamani_sn     REAL NOT NULL,                   -- FG-05: akıştaki uygulama anı (kayıt ekseni)
    sikistirma_sn_saat  REAL NOT NULL CHECK (sikistirma_sn_saat > 0),   -- FG-44
    bazal_qtcf_ms       REAL NULL,
    bazal_hr_bpm        REAL NULL,
    bazal_parcalar      INT[] NOT NULL DEFAULT '{}',     -- FG-03: ilaç öncesi kayıt
    parametreler        JSONB NOT NULL DEFAULT '{}',     -- FG-06: tüm simülasyon parametreleri
    sonuc_ozeti         JSONB NULL,                      -- bitişte: MAE, tepe ΔQTcF, parça sayısı
    bitis_zamani        TIMESTAMPTZ NULL,
    bitis_nedeni        TEXT NULL,
    etiket_durumu       TEXT NOT NULL DEFAULT 'etiketsiz'
                        CHECK (etiket_durumu IN ('etiketsiz','etiketli')),   -- VTG-23
    simulasyon          BOOLEAN NOT NULL DEFAULT TRUE    -- K-09: gerçek klinik sonuç değildir
);
CREATE INDEX IF NOT EXISTS ix_senaryo_hasta ON ilac_senaryosu(hasta_id);
CREATE INDEX IF NOT EXISTS ix_senaryo_ilac ON ilac_senaryosu(ilac_kodu);

-- Senaryonun 10 sn'lik parçaları: hedef etki ↔ simüle sinyalde ölçülen değişim (FG-04, VTG-17)
CREATE TABLE IF NOT EXISTS senaryo_parca (
    senaryo_id          BIGINT NOT NULL REFERENCES ilac_senaryosu(senaryo_id) ON DELETE CASCADE,
    parca_sirasi        INT NOT NULL,
    parca_id            BIGINT NULL REFERENCES ekg_parca(parca_id) ON DELETE SET NULL,
    ilac_saati          REAL NOT NULL,
    hedef_ddqtcf_ms     REAL NULL,
    hedef_ddhr_bpm      REAL NULL,
    olculen_dqtcf_ms    REAL NULL,
    olculen_dhr_bpm     REAL NULL,
    hata_ms             REAL NULL,
    degisim_vektoru     vector(__DIM__) NULL,            -- FG-11: Δz (parça − ilaç öncesi bazal)
    benzer_ust_ilac     TEXT NULL,                       -- aramada en çok çıkan ilaç
    benzer_skor         REAL NULL,
    PRIMARY KEY (senaryo_id, parca_sirasi)
);

CREATE TABLE IF NOT EXISTS hekim_karari (
    karar_id        BIGSERIAL PRIMARY KEY,
    senaryo_id      BIGINT NULL REFERENCES ilac_senaryosu(senaryo_id) ON DELETE CASCADE,
    oturum_id       INT NULL REFERENCES izlem_oturumu(oturum_id) ON DELETE CASCADE,
    uyari_id        BIGINT NULL REFERENCES uyari(uyari_id) ON DELETE SET NULL,
    kullanici       TEXT NOT NULL,
    teshis          TEXT NULL,                           -- VTG-22 (boş bırakılabilir -> etiketsiz)
    bulgu_notu      TEXT NULL,                           -- VTG-30, FG-30
    geri_bildirim   TEXT NULL CHECK (geri_bildirim IS NULL OR geri_bildirim IN ('yararli','yararsiz','belirsiz')),
    zaman           TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (senaryo_id IS NOT NULL OR oturum_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_karar_senaryo ON hekim_karari(senaryo_id);
