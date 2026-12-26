-- KARMAŞIK SORGULAR (rapor 13.3). Arayüzdeki "Sorgular" sayfası bu nesnelerin tanımını
-- doğrudan veri tabanından (pg_get_functiondef / pg_get_viewdef) okuyup gösterir ve çalıştırır.
--   S1  fn_benzer_vaka_dagilim   : hibrit kNN + JOIN + pencere fonksiyonları (FG-15…22, VTG-03/26)
--   S2  fn_senaryo_zaman_serisi  : senaryonun zaman serisi, LAG + hareketli ortalama (FG-04, VTG-18/21)
--   S3  vw_gunluk_kullanim       : günlük kullanım istatistikleri (FG-37, FG-33)
--   S4  vw_risk_panosu           : LATERAL ile hasta başına risk özeti (VTG-01/24/25)

-- S1: Benzer vaka listesi + etiket dağılımı + komşu istatistikleri tek sorguda.
CREATE OR REPLACE FUNCTION fn_benzer_vaka_dagilim(
    p_embedding     vector(__DIM__),
    p_k             INT DEFAULT 10,
    p_cinsiyet      CHAR(1) DEFAULT NULL,
    p_yas_min       INT DEFAULT NULL,
    p_yas_max       INT DEFAULT NULL,
    p_ust_sinif     TEXT DEFAULT NULL,
    p_haric_hasta   INT DEFAULT NULL
) RETURNS JSONB
LANGUAGE sql STABLE AS $$
    WITH nn AS (                                   -- vektör katmanı: HNSW kNN (pgvector)
        SELECT e.parca_id, e.hasta_id, e.yas, e.cinsiyet, e.ust_siniflar, e.kritik,
               (e.embedding <-> p_embedding)::REAL AS uzaklik,
               exp(-((e.embedding <-> p_embedding) ^ 2) / (2 * __DIM__))::REAL AS benzerlik
        FROM sinyal_embedding e
        WHERE e.veri_seti = 'PTB-XL'
          AND (p_cinsiyet    IS NULL OR e.cinsiyet = p_cinsiyet)          -- hibrit filtreler (FG-17)
          AND (p_yas_min     IS NULL OR e.yas >= p_yas_min)
          AND (p_yas_max     IS NULL OR e.yas <= p_yas_max)
          AND (p_ust_sinif   IS NULL OR p_ust_sinif = ANY(e.ust_siniflar))
          AND (p_haric_hasta IS NULL OR e.hasta_id <> p_haric_hasta)      -- sorgulanan hasta hariç (VTG-26)
        ORDER BY uzaklik
        LIMIT p_k),
    zengin AS (                                    -- ilişkisel katman: klinik bilgiler JOIN (VTG-03)
        SELECT nn.parca_id, nn.hasta_id, nn.yas, nn.cinsiyet, nn.ust_siniflar, nn.kritik,
               nn.uzaklik, nn.benzerlik,
               k.kaynak_kayit_kodu AS ecg_id,
               h.sentetik_ad || ' ' || h.sentetik_soyad AS hasta,
               p.hr_bpm, p.qtcf_ms, p.ritim_kodu,
               rank() OVER (ORDER BY nn.uzaklik) AS sira,
               (SELECT string_agg(t.tani_kodu, ',' ORDER BY kt.olasilik DESC)
                  FROM kayit_tani kt JOIN tani t ON t.tani_kodu = kt.tani_kodu
                 WHERE kt.kayit_id = p.kayit_id) AS tanilar
        FROM nn
        JOIN ekg_parca p    ON p.parca_id = nn.parca_id
        JOIN ekg_kayit k    ON k.kayit_id = p.kayit_id
        JOIN kaynak_hasta h ON h.hasta_id = nn.hasta_id),
    dagilim AS (                                   -- etiket dağılımı ORAN olarak (FG-20/22)
        SELECT s AS ust_sinif, count(*) AS adet,
               round(count(*)::NUMERIC / NULLIF((SELECT count(*) FROM zengin), 0), 3) AS oran
        FROM zengin z,
             unnest(CASE WHEN cardinality(z.ust_siniflar) = 0 THEN ARRAY['ETIKETSIZ']
                         ELSE z.ust_siniflar END) AS s
        GROUP BY s)
    SELECT jsonb_build_object(
        'komsular',  (SELECT jsonb_agg(to_jsonb(z) ORDER BY z.sira) FROM zengin z),
        'dagilim',   (SELECT jsonb_agg(jsonb_build_object('ust_sinif', ust_sinif, 'adet', adet,
                                                          'oran', oran) ORDER BY adet DESC)
                        FROM dagilim),
        'istatistik',(SELECT jsonb_build_object(
                          'komsu_sayisi', count(*),
                          'en_yuksek_benzerlik', round(max(benzerlik)::NUMERIC, 4),
                          'hr_ortalama', round(avg(hr_bpm)::NUMERIC, 1),                 -- FG-21
                          'hr_sd', round(COALESCE(stddev_samp(hr_bpm), 0)::NUMERIC, 1),
                          'hr_araligi', jsonb_build_array(round(min(hr_bpm)::NUMERIC, 1),
                                                          round(max(hr_bpm)::NUMERIC, 1)),
                          'qtcf_ortanca', round(percentile_cont(0.5) WITHIN GROUP
                                                (ORDER BY qtcf_ms)::NUMERIC, 1),
                          'kritik_oran', round(avg(CASE WHEN kritik THEN 1 ELSE 0 END)::NUMERIC, 3))
                        FROM zengin),
        'ornek_uyarisi', (SELECT count(*) < 5 FROM zengin),                              -- FG-24
        'ibare', 'Sonuçlar benzer vakalardaki orandır, olasılık değildir. Bu sistem teşhis koymaz.');
$$;

-- S2: Bir ilaç senaryosunun zaman serisi; hedef ↔ ölçülen, bir önceki parçaya göre fark,
-- 3 parçalık hareketli ortalama ve parçada üretilen uyarı sayısı.
CREATE OR REPLACE FUNCTION fn_senaryo_zaman_serisi(p_senaryo_kodu TEXT)
RETURNS TABLE (
    parca_sirasi INT, ilac_saati REAL, hedef_ddqtcf_ms REAL, olculen_dqtcf_ms REAL,
    onceki_olculen_ms REAL, fark_ms REAL, hareketli_ort_ms REAL, hata_ms REAL,
    olculen_dhr_bpm REAL, uyari_sayisi BIGINT
) LANGUAGE sql STABLE AS $$
    WITH s AS (SELECT senaryo_id FROM ilac_senaryosu WHERE senaryo_kodu = p_senaryo_kodu)
    SELECT sp.parca_sirasi, sp.ilac_saati, sp.hedef_ddqtcf_ms, sp.olculen_dqtcf_ms,
           lag(sp.olculen_dqtcf_ms) OVER w AS onceki_olculen_ms,
           (sp.olculen_dqtcf_ms - lag(sp.olculen_dqtcf_ms) OVER w)::REAL AS fark_ms,
           (avg(sp.olculen_dqtcf_ms) OVER (ORDER BY sp.parca_sirasi
                                           ROWS BETWEEN 2 PRECEDING AND CURRENT ROW))::REAL AS hareketli_ort_ms,
           sp.hata_ms, sp.olculen_dhr_bpm,
           (SELECT count(*) FROM uyari u WHERE u.parca_id = sp.parca_id) AS uyari_sayisi
    FROM senaryo_parca sp
    JOIN s ON s.senaryo_id = sp.senaryo_id
    WINDOW w AS (ORDER BY sp.parca_sirasi)
    ORDER BY sp.parca_sirasi;
$$;

-- S3: Günlük kullanım istatistikleri (FG-37): denetim kaydından FILTER + date_trunc ile.
CREATE OR REPLACE VIEW vw_gunluk_kullanim AS
SELECT date_trunc('day', zaman)::DATE                                        AS gun,
       count(*)                                                             AS toplam_islem,
       -- benzerlik sorgusu iki yoldan gelir: saklı yordamın kendi denetim kaydı (p_denetim=TRUE) ve
       -- arayüzdeki "Sorgular" sayfasından çalıştırılan hibrit sorgu (islem='karmasik_sorgu').
       count(*) FILTER (WHERE islem = 'benzer_vaka_sorgu'
                           OR (islem = 'karmasik_sorgu'
                               AND detay->>'kod' IN ('benzer_vaka_dagilim', 'benzer_vaka_ara')))
                                                                            AS benzerlik_sorgusu,
       count(*) FILTER (WHERE islem LIKE 'senaryo%')                         AS senaryo_islemi,
       count(*) FILTER (WHERE islem LIKE 'ilac%')                            AS ilac_islemi,
       count(*) FILTER (WHERE islem LIKE 'kullanici%' OR islem = 'giris')    AS kullanici_islemi,
       count(*) FILTER (WHERE islem IN ('arsiv_yukleme', 'veri_yukleme'))    AS veri_yukleme,
       count(*) FILTER (WHERE islem LIKE '%hata%')                           AS hata_kaydi,
       count(DISTINCT kullanici)                                             AS kullanici_sayisi,
       round(avg((detay->>'sure_ms')::NUMERIC) FILTER (WHERE detay ? 'sure_ms'), 2) AS ort_sorgu_ms
FROM denetim_kaydi
GROUP BY 1
ORDER BY 1 DESC;

-- S4: Risk panosu – hasta başına uyarı özeti ve en yüksek QTcF (LATERAL + FILTER).
CREATE OR REPLACE VIEW vw_risk_panosu AS
WITH u AS (          -- önce uyarısı olan hastalar (18 binlik hasta tablosunu taramamak için)
    SELECT hasta_id,
           count(*)                                                   AS toplam_uyari,
           count(*) FILTER (WHERE onem IN ('kritik', 'uyarı'))        AS onemli_uyari,
           max(olusma_zamani)                                         AS son_uyari_zamani,
           (array_agg(tur ORDER BY uyari_id DESC))[1]                 AS son_uyari_turu
    FROM uyari GROUP BY hasta_id)
SELECT h.hasta_id,
       h.sentetik_ad || ' ' || h.sentetik_soyad AS hasta,
       h.yas, h.cinsiyet, h.veri_seti,
       u.toplam_uyari, u.onemli_uyari, u.son_uyari_zamani, u.son_uyari_turu,
       q.en_yuksek_qtcf_ms, q.canli_parca_sayisi, q.son_ritim
FROM u
JOIN kaynak_hasta h USING (hasta_id)
LEFT JOIN LATERAL (
    SELECT max(p.qtcf_ms)                                             AS en_yuksek_qtcf_ms,
           count(*)                                                   AS canli_parca_sayisi,
           (array_agg(p.ritim_kodu ORDER BY p.parca_id DESC))[1]      AS son_ritim
    FROM ekg_parca p
    JOIN izlem_oturumu o ON o.oturum_id = p.oturum_id
    WHERE o.hasta_id = h.hasta_id AND p.kaynak_tur = 'canli') q ON TRUE
ORDER BY u.onemli_uyari DESC, u.son_uyari_zamani DESC;
