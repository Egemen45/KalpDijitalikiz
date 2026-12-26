-- SAKLI YORDAMLAR (PL/pgSQL). Rapor 12.3: "Saklı yordam + EXCEPTION bloğu".
-- Her yordam kendi EXCEPTION bloğunda hata sınıflarını yakalar ve RAISE EXCEPTION ile Türkçe,
-- kullanıcıya gösterilebilir bir mesaj üretir (FOG-11). Mesajlar P0001 (raise_exception) ile döner;
-- cardiac_twin/db_errors.py bunları arayüz mesajına çevirir ve denetim kaydına yazar (FOG-12).

-- 1) Canlı parça + vektörü TEK işlemde yazar (K-05, VTG-06, VTG-17).
--    Fonksiyon gövdesi tek transaction'dır: ikinci INSERT hata verirse birincisi de geri alınır.
CREATE OR REPLACE FUNCTION sp_canli_parca_kaydet(
    p_kayit_id      INT,
    p_oturum_id     INT,
    p_hasta_id      INT,
    p_baslangic_sn  REAL,
    p_sure_sn       REAL,
    p_olcumler      JSONB,
    p_ritim         JSONB,
    p_embedding     vector(__DIM__),
    p_yas           INT,
    p_cinsiyet      CHAR(1),
    p_yontem        TEXT,
    p_yontem_surumu TEXT
) RETURNS BIGINT
LANGUAGE plpgsql AS $$
DECLARE
    v_parca_id BIGINT;
BEGIN
    INSERT INTO ekg_parca(kayit_id, oturum_id, kaynak_tur, baslangic_sn, sure_sn, hr_bpm, rr_median_ms,
                          sdnn_ms, rmssd_ms, qrs_ms, qt_ms, qtcf_ms, st_ii_mv, st_v2_mv, st_v5_mv,
                          vuru_sayisi, v_sayisi, ritim_kodu)
    VALUES (p_kayit_id, p_oturum_id, 'canli', p_baslangic_sn, p_sure_sn,
            (p_olcumler->>'hr_bpm')::REAL, (p_olcumler->>'rr_median_ms')::REAL,
            (p_olcumler->>'sdnn_ms')::REAL, (p_olcumler->>'rmssd_ms')::REAL,
            (p_olcumler->>'qrs_ms')::REAL, (p_olcumler->>'qt_ms')::REAL, (p_olcumler->>'qtcf_ms')::REAL,
            (p_olcumler->>'st_II_mv')::REAL, (p_olcumler->>'st_V2_mv')::REAL, (p_olcumler->>'st_V5_mv')::REAL,
            (p_olcumler->>'beat_count')::REAL::INT, (p_ritim->>'v_count')::REAL::INT, p_ritim->>'code')
    RETURNING parca_id INTO v_parca_id;

    INSERT INTO sinyal_embedding(parca_id, embedding, veri_seti, hasta_id, oturum_id, yas, cinsiyet,
                                 ritimler, yontem, yontem_surumu)
    VALUES (v_parca_id, p_embedding, 'INCART-CANLI', p_hasta_id, p_oturum_id, p_yas, p_cinsiyet,
            ARRAY[COALESCE(p_ritim->>'code', 'UNK')], p_yontem, p_yontem_surumu);

    RETURN v_parca_id;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'Bu parça zaten kayıtlı (oturum %, başlangıç % sn).', p_oturum_id, p_baslangic_sn
            USING ERRCODE = 'P0001', HINT = 'Parça yeniden yazılmak istendi; akış sıfırlanmış olabilir.';
    WHEN foreign_key_violation THEN
        RAISE EXCEPTION 'Parçanın bağlanacağı kayıt veya oturum bulunamadı (kayit_id=%, oturum_id=%).',
            p_kayit_id, p_oturum_id USING ERRCODE = 'P0001';
    WHEN check_violation THEN
        RAISE EXCEPTION 'Parça ölçümleri veri tabanı kısıtlarını ihlal ediyor: %', SQLERRM
            USING ERRCODE = 'P0001';
    WHEN numeric_value_out_of_range OR invalid_text_representation THEN
        RAISE EXCEPTION 'Parça ölçümlerinde geçersiz sayısal değer var: %', SQLERRM
            USING ERRCODE = 'P0001';
END;
$$;

-- 2) Hibrit benzer vaka araması (FG-15/16/17, VTG-03/26). Vektör kNN + ilişkisel filtreler + JOIN.
--    p_denetim=TRUE ise çağrı denetim kaydına yazılır (FG-33); canlı akışta FALSE kullanılır.
CREATE OR REPLACE FUNCTION sp_benzer_vaka_ara(
    p_embedding     vector(__DIM__),
    p_k             INT DEFAULT 10,
    p_cinsiyet      CHAR(1) DEFAULT NULL,
    p_yas_min       INT DEFAULT NULL,
    p_yas_max       INT DEFAULT NULL,
    p_ust_sinif     TEXT DEFAULT NULL,
    p_haric_hasta   INT DEFAULT NULL,
    p_max_fold      INT DEFAULT NULL,
    p_denetim       BOOLEAN DEFAULT FALSE,
    p_kullanici     TEXT DEFAULT 'sistem'
) RETURNS TABLE (
    parca_id BIGINT, hasta_id INT, yas INT, cinsiyet CHAR(1), ust_siniflar TEXT[], ritimler TEXT[],
    kritik BOOLEAN, strat_fold INT, dist REAL, ecg_id TEXT, sentetik_ad TEXT, sentetik_soyad TEXT,
    tanilar TEXT
) LANGUAGE plpgsql AS $$
DECLARE
    v_t0 TIMESTAMPTZ := clock_timestamp();
    v_n  INT;
BEGIN
    IF p_k IS NULL OR p_k < 1 OR p_k > 100 THEN
        RAISE EXCEPTION 'k değeri 1 ile 100 arasında olmalıdır (verilen: %).', p_k USING ERRCODE = 'P0001';
    END IF;

    RETURN QUERY
    WITH nn AS (
        SELECT e.parca_id, e.hasta_id, e.yas, e.cinsiyet, e.ust_siniflar, e.ritimler, e.kritik,
               e.strat_fold, (e.embedding <-> p_embedding)::REAL AS dist
        FROM sinyal_embedding e
        WHERE e.veri_seti = 'PTB-XL'
          AND (p_cinsiyet   IS NULL OR e.cinsiyet = p_cinsiyet)
          AND (p_yas_min    IS NULL OR e.yas >= p_yas_min)
          AND (p_yas_max    IS NULL OR e.yas <= p_yas_max)
          AND (p_ust_sinif  IS NULL OR p_ust_sinif = ANY(e.ust_siniflar))
          AND (p_haric_hasta IS NULL OR e.hasta_id <> p_haric_hasta)   -- VTG-26
          AND (p_max_fold   IS NULL OR e.strat_fold <= p_max_fold)
        ORDER BY dist
        LIMIT p_k)
    SELECT nn.parca_id, nn.hasta_id, nn.yas, nn.cinsiyet, nn.ust_siniflar, nn.ritimler, nn.kritik,
           nn.strat_fold, nn.dist, k.kaynak_kayit_kodu, h.sentetik_ad, h.sentetik_soyad,
           (SELECT string_agg(kt.tani_kodu || ':' || COALESCE(kt.olasilik::INT::TEXT, ''), ','
                              ORDER BY kt.olasilik DESC)
              FROM kayit_tani kt WHERE kt.kayit_id = p.kayit_id)
    FROM nn
    JOIN ekg_parca p    ON p.parca_id = nn.parca_id
    JOIN ekg_kayit k    ON k.kayit_id = p.kayit_id
    JOIN kaynak_hasta h ON h.hasta_id = nn.hasta_id
    ORDER BY nn.dist;

    IF p_denetim THEN
        GET DIAGNOSTICS v_n = ROW_COUNT;
        INSERT INTO denetim_kaydi(kullanici, islem, detay)
        VALUES (p_kullanici, 'benzer_vaka_sorgu',
                jsonb_build_object('k', p_k, 'sonuc', v_n, 'cinsiyet', p_cinsiyet, 'yas_min', p_yas_min,
                                   'yas_max', p_yas_max, 'ust_sinif', p_ust_sinif,
                                   'haric_hasta', p_haric_hasta,
                                   'sure_ms', round(extract(epoch FROM clock_timestamp() - v_t0)::NUMERIC * 1000, 2)));
    END IF;
EXCEPTION
    WHEN undefined_table THEN
        RAISE EXCEPTION 'Vektör arşivi tabloları yok; önce arşiv yüklenmelidir.' USING ERRCODE = 'P0001';
END;
$$;

-- 3) Senaryo başlatma (VTG-21, FG-05/06). Aynı kod ikinci kez gelirse açıkça reddedilir.
CREATE OR REPLACE FUNCTION sp_senaryo_baslat(
    p_senaryo_kodu  TEXT,
    p_oturum_id     INT,
    p_hasta_id      INT,
    p_kayit_id      INT,
    p_ilac_kodu     TEXT,
    p_kayit_zamani_sn REAL,
    p_sikistirma    REAL,
    p_bazal_qtcf    REAL,
    p_bazal_hr      REAL,
    p_bazal_parcalar INT[],
    p_parametreler  JSONB
) RETURNS BIGINT
LANGUAGE plpgsql AS $$
DECLARE
    v_id BIGINT;
BEGIN
    INSERT INTO ilac_senaryosu(senaryo_kodu, oturum_id, hasta_id, kayit_id, ilac_kodu, kayit_zamani_sn,
                               sikistirma_sn_saat, bazal_qtcf_ms, bazal_hr_bpm, bazal_parcalar, parametreler)
    VALUES (p_senaryo_kodu, p_oturum_id, p_hasta_id, p_kayit_id, p_ilac_kodu, p_kayit_zamani_sn,
            p_sikistirma, p_bazal_qtcf, p_bazal_hr, COALESCE(p_bazal_parcalar, '{}'),
            COALESCE(p_parametreler, '{}'))
    RETURNING senaryo_id INTO v_id;

    INSERT INTO denetim_kaydi(islem, detay)
    VALUES ('senaryo_baslat', jsonb_build_object('senaryo_id', v_id, 'senaryo_kodu', p_senaryo_kodu,
                                                 'ilac', p_ilac_kodu, 'sikistirma', p_sikistirma));
    RETURN v_id;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'Bu senaryo kodu zaten kayıtlı: %', p_senaryo_kodu USING ERRCODE = 'P0001';
    WHEN foreign_key_violation THEN
        RAISE EXCEPTION 'Senaryo için ilaç (%), hasta (%) veya kayıt (%) bulunamadı. İlaç tablosu yüklü mü?',
            p_ilac_kodu, p_hasta_id, p_kayit_id
            USING ERRCODE = 'P0001', HINT = 'py -3.13 -m scripts.ilaclari_yukle';
END;
$$;

-- 4) Senaryo bitişi: sonuç özeti + parça sonuçları (VTG-21, FG-04).
CREATE OR REPLACE FUNCTION sp_senaryo_bitir(
    p_senaryo_kodu  TEXT,
    p_bitis_nedeni  TEXT,
    p_sonuc_ozeti   JSONB
) RETURNS BIGINT
LANGUAGE plpgsql AS $$
DECLARE
    v_id BIGINT;
BEGIN
    UPDATE ilac_senaryosu
       SET bitis_zamani = now(), bitis_nedeni = p_bitis_nedeni, sonuc_ozeti = p_sonuc_ozeti
     WHERE senaryo_kodu = p_senaryo_kodu
    RETURNING senaryo_id INTO v_id;

    IF v_id IS NULL THEN
        RAISE EXCEPTION 'Bitirilecek senaryo bulunamadı: %', p_senaryo_kodu USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO denetim_kaydi(islem, detay)
    VALUES ('senaryo_bitir', jsonb_build_object('senaryo_id', v_id, 'neden', p_bitis_nedeni));
    RETURN v_id;
EXCEPTION
    WHEN check_violation THEN
        RAISE EXCEPTION 'Senaryo bitiş bilgisi veri tabanı kısıtlarını ihlal ediyor: %', SQLERRM
            USING ERRCODE = 'P0001';
    WHEN invalid_text_representation OR datatype_mismatch THEN
        RAISE EXCEPTION 'Senaryo sonuç özeti okunamadı (JSON bekleniyor): %', SQLERRM
            USING ERRCODE = 'P0001';
END;
$$;

-- 5) Hekim kararı / bulgu notu (VTG-22/23/30, FG-30).
CREATE OR REPLACE FUNCTION sp_hekim_karari_kaydet(
    p_senaryo_kodu  TEXT,
    p_oturum_id     INT,
    p_kullanici     TEXT,
    p_teshis        TEXT,
    p_bulgu_notu    TEXT,
    p_geri_bildirim TEXT
) RETURNS BIGINT
LANGUAGE plpgsql AS $$
DECLARE
    v_senaryo BIGINT;
    v_id      BIGINT;
BEGIN
    IF p_senaryo_kodu IS NOT NULL THEN
        SELECT senaryo_id INTO v_senaryo FROM ilac_senaryosu WHERE senaryo_kodu = p_senaryo_kodu;
        IF v_senaryo IS NULL THEN
            RAISE EXCEPTION 'Karar eklenecek senaryo bulunamadı: %', p_senaryo_kodu USING ERRCODE = 'P0001';
        END IF;
    END IF;
    IF COALESCE(btrim(p_teshis), '') = '' AND COALESCE(btrim(p_bulgu_notu), '') = '' THEN
        RAISE EXCEPTION 'Teşhis veya bulgu notu alanlarından en az biri doldurulmalıdır.'
            USING ERRCODE = 'P0001';
    END IF;

    INSERT INTO hekim_karari(senaryo_id, oturum_id, kullanici, teshis, bulgu_notu, geri_bildirim)
    VALUES (v_senaryo, p_oturum_id, p_kullanici, NULLIF(btrim(p_teshis), ''),
            NULLIF(btrim(p_bulgu_notu), ''), NULLIF(btrim(p_geri_bildirim), ''))
    RETURNING karar_id INTO v_id;

    INSERT INTO denetim_kaydi(kullanici, islem, detay)
    VALUES (p_kullanici, 'hekim_karari', jsonb_build_object('karar_id', v_id, 'senaryo', p_senaryo_kodu,
                                                            'teshis_var', p_teshis IS NOT NULL));
    RETURN v_id;
EXCEPTION
    WHEN check_violation THEN
        RAISE EXCEPTION 'Geri bildirim değeri yararli / yararsiz / belirsiz olmalıdır (verilen: %).',
            p_geri_bildirim USING ERRCODE = 'P0001';
END;
$$;

-- 6) Kullanıcı oluşturma (FG-38). Parola özeti dışarıda (bcrypt) üretilir; buraya düz parola GELMEZ.
CREATE OR REPLACE FUNCTION sp_kullanici_olustur(
    p_eposta    TEXT,
    p_ad_soyad  TEXT,
    p_ozet      TEXT,
    p_rol       TEXT,
    p_ekleyen   TEXT DEFAULT 'sistem'
) RETURNS INT
LANGUAGE plpgsql AS $$
DECLARE
    v_id INT;
BEGIN
    IF p_ozet IS NULL OR length(p_ozet) < 20 THEN
        RAISE EXCEPTION 'Parola özeti geçersiz; düz metin parola saklanamaz (FOG-18).' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO kullanici(eposta, ad_soyad, parola_ozeti, rol_kodu)
    VALUES (lower(btrim(p_eposta)), p_ad_soyad, p_ozet, p_rol)
    RETURNING kullanici_id INTO v_id;
    RETURN v_id;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'Bu e-posta adresiyle bir kullanıcı zaten var: %', p_eposta USING ERRCODE = 'P0001';
    WHEN foreign_key_violation THEN
        RAISE EXCEPTION 'Geçersiz rol: % (hekim veya yonetici olmalı).', p_rol USING ERRCODE = 'P0001';
    WHEN check_violation THEN
        RAISE EXCEPTION 'Kullanıcı bilgileri kısıtları ihlal ediyor (e-posta biçimi?): %', SQLERRM
            USING ERRCODE = 'P0001';
END;
$$;

-- 7) Google ile giriş (OpenID Connect). Kimlik belirteci dışarıda (Python) doğrulanır; burada hesap bulunur,
--    ilk girişte Google kimliğine bağlanır ve son giriş yazılır (tek işlemde). Yeni hesap AÇILMAZ (FG-38).
--    Beklenen redler hata değil `durum` ile döner; arayüz her birine ayrı açıklama gösterir.
--    p_eposta_guvenilir: Google bu adresin sahibini kesin biliyor mu (gmail.com veya Workspace alanı).
CREATE OR REPLACE FUNCTION sp_google_giris(
    p_sub               TEXT,
    p_eposta            TEXT,
    p_eposta_guvenilir  BOOLEAN
) RETURNS TABLE (durum TEXT, eposta TEXT, ad_soyad TEXT, rol_kodu TEXT, yeni_baglanti BOOLEAN)
LANGUAGE plpgsql AS $$
DECLARE
    v       kullanici%ROWTYPE;
    v_yeni  BOOLEAN := FALSE;
BEGIN
    IF COALESCE(btrim(p_sub), '') = '' THEN
        RAISE EXCEPTION 'Google kimliği boş olamaz.' USING ERRCODE = 'P0001';
    END IF;

    SELECT k.* INTO v FROM kullanici k WHERE k.google_sub = p_sub FOR UPDATE;
    IF NOT FOUND THEN
        SELECT k.* INTO v FROM kullanici k WHERE k.eposta = lower(btrim(p_eposta)) FOR UPDATE;
        IF NOT FOUND THEN
            RETURN QUERY SELECT 'hesap_yok'::TEXT, NULL::TEXT, NULL::TEXT, NULL::TEXT, FALSE;
            RETURN;
        END IF;
        IF v.google_sub IS NOT NULL THEN        -- hesap başka bir Google kimliğine bağlı
            RETURN QUERY SELECT 'baska_kimlik'::TEXT, NULL::TEXT, NULL::TEXT, NULL::TEXT, FALSE;
            RETURN;
        END IF;
        IF p_eposta_guvenilir IS NOT TRUE THEN
            RETURN QUERY SELECT 'eposta_guvenilmez'::TEXT, NULL::TEXT, NULL::TEXT, NULL::TEXT, FALSE;
            RETURN;
        END IF;
        v_yeni := TRUE;
    END IF;
    IF NOT v.aktif THEN
        RETURN QUERY SELECT 'pasif'::TEXT, NULL::TEXT, NULL::TEXT, NULL::TEXT, FALSE;
        RETURN;
    END IF;

    UPDATE kullanici k SET google_sub = p_sub, son_giris = now(), basarisiz_giris = 0
     WHERE k.kullanici_id = v.kullanici_id;
    RETURN QUERY SELECT 'tamam'::TEXT, v.eposta, v.ad_soyad, v.rol_kodu, v_yeni;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'Bu Google hesabı başka bir kullanıcıya bağlı.' USING ERRCODE = 'P0001';
END;
$$;

-- 7b) Google kimliğine bağlı yeni hesap: gizli anahtarsız yerel kurulumda, ilk Google girişinde çağrılır.
--     Rol parametre değildir; bu yolla yönetici hesabı açılamaz. Özet, kimsenin bilmediği rastgele paroladandır.
CREATE OR REPLACE FUNCTION sp_google_hesap_ac(
    p_sub       TEXT,
    p_eposta    TEXT,
    p_ad_soyad  TEXT,
    p_ozet      TEXT
) RETURNS INT
LANGUAGE plpgsql AS $$
DECLARE
    v_id INT;
BEGIN
    IF COALESCE(btrim(p_sub), '') = '' THEN
        RAISE EXCEPTION 'Google kimliği boş olamaz.' USING ERRCODE = 'P0001';
    END IF;
    IF p_ozet IS NULL OR length(p_ozet) < 20 THEN
        RAISE EXCEPTION 'Parola özeti geçersiz; düz metin parola saklanamaz (FOG-18).' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO kullanici(eposta, ad_soyad, parola_ozeti, rol_kodu, google_sub)
    VALUES (lower(btrim(p_eposta)), p_ad_soyad, p_ozet, 'hekim', p_sub)
    RETURNING kullanici_id INTO v_id;
    RETURN v_id;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'Bu e-posta veya Google hesabıyla bir kullanıcı zaten var.' USING ERRCODE = 'P0001';
END;
$$;

-- 8) Sayısal sistem ayarını okur (tetikleyiciler ve API kullanır).
CREATE OR REPLACE FUNCTION fn_ayar_sayi(p_anahtar TEXT, p_varsayilan REAL)
RETURNS REAL LANGUAGE plpgsql STABLE AS $$
DECLARE
    v TEXT;
BEGIN
    SELECT deger INTO v FROM sistem_ayari WHERE anahtar = p_anahtar;
    IF v IS NULL THEN
        RETURN p_varsayilan;
    END IF;
    RETURN v::REAL;
EXCEPTION
    WHEN invalid_text_representation THEN
        RETURN p_varsayilan;     -- bozuk ayar sistemi durdurmaz, varsayılana düşer (FOG-11)
END;
$$;
