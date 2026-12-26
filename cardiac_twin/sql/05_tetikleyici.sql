-- TETİKLEYİCİLER. Rapor 12.3: "QT aralığı güvenli sınırı aşınca uyarı kaydı otomatik eklenir"
-- (VTG-24, FG-46) ve denetim kaydı (FG-33), VTG-10/11 doğrulaması, VTG-23 etiketsiz işareti.
-- Not: Uygulama katmanındaki kural motoru da QTc uyarısı üretir; ikisi `uyari.kaynak` alanıyla
-- ayrılır ('kural' = Python, 'tetikleyici' = burası). Böylece VTYS tarafının ürettiği kayıt görülebilir.

-- 1) Güvenli sınırı aşan QTcF için otomatik risk kaydı (VTG-24, FG-46, FG-47)
CREATE OR REPLACE FUNCTION trgf_parca_qt_uyari() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    v_limit   REAL := fn_ayar_sayi('qtc_limit_ms', 500);
    v_hasta   INT;
BEGIN
    IF NEW.qtcf_ms IS NULL OR NEW.qtcf_ms <= v_limit THEN
        RETURN NULL;                       -- AFTER tetikleyicide dönüş değeri yok sayılır
    END IF;
    SELECT hasta_id INTO v_hasta FROM izlem_oturumu WHERE oturum_id = NEW.oturum_id;
    IF v_hasta IS NULL THEN
        RETURN NULL;
    END IF;

    INSERT INTO uyari(oturum_id, hasta_id, parca_id, sim_zamani_sn, tur, kaynak, onem, neden, skor)
    VALUES (NEW.oturum_id, v_hasta, NEW.parca_id, NEW.baslangic_sn,
            'QTc güvenli sınır aşıldı', 'tetikleyici', 'uyarı',
            format('Ölçülen QTcF %s ms, güvenli sınır %s ms (otomatik ölçüm, doğrulanmamış – K-12). Teşhis değildir.',
                   round(NEW.qtcf_ms::NUMERIC, 0), round(v_limit::NUMERIC, 0)),
            round((NEW.qtcf_ms - v_limit)::NUMERIC, 1));
    RETURN NULL;
EXCEPTION
    WHEN OTHERS THEN
        -- Uyarı yazılamazsa canlı akış durmamalı; hata denetim kaydına düşer (FOG-04/11/12).
        INSERT INTO denetim_kaydi(islem, detay)
        VALUES ('tetikleyici_hata', jsonb_build_object('tetikleyici', 'trg_parca_qt_uyari',
                                                       'parca_id', NEW.parca_id, 'sqlstate', SQLSTATE,
                                                       'mesaj', SQLERRM));
        RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_parca_qt_uyari ON ekg_parca;
CREATE TRIGGER trg_parca_qt_uyari
    AFTER INSERT ON ekg_parca
    FOR EACH ROW
    WHEN (NEW.kaynak_tur = 'canli' AND NEW.oturum_id IS NOT NULL AND NEW.qtcf_ms IS NOT NULL)
    EXECUTE FUNCTION trgf_parca_qt_uyari();

-- 2) Hasta kaydı doğrulaması: sentetik kimlik zorunlu, mantıksız değer yasak (VTG-10, VTG-11, FOG-08)
CREATE OR REPLACE FUNCTION trgf_hasta_dogrula() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF COALESCE(btrim(NEW.sentetik_ad), '') = '' OR COALESCE(btrim(NEW.sentetik_soyad), '') = '' THEN
        RAISE EXCEPTION 'Sentetik ad ve soyad olmadan hasta kaydı oluşturulamaz (VTG-10).'
            USING ERRCODE = 'P0001';
    END IF;
    IF NEW.cinsiyet IS NULL OR NEW.cinsiyet NOT IN ('M', 'F') THEN
        RAISE EXCEPTION 'Cinsiyet bilgisi M veya F olmalıdır (verilen: %).', NEW.cinsiyet
            USING ERRCODE = 'P0001';
    END IF;
    IF NEW.yas < 0 OR NEW.yas > 120 THEN
        RAISE EXCEPTION 'Yaş 0 ile 120 arasında olmalıdır (verilen: %).', NEW.yas USING ERRCODE = 'P0001';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_hasta_dogrula ON kaynak_hasta;
CREATE TRIGGER trg_hasta_dogrula
    BEFORE INSERT OR UPDATE ON kaynak_hasta
    FOR EACH ROW EXECUTE FUNCTION trgf_hasta_dogrula();

-- 3) Hekim kararı girilince senaryo "etiketli" olur, silinince "etiketsiz"e döner (VTG-22, VTG-23)
CREATE OR REPLACE FUNCTION trgf_karar_etiket() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    v_senaryo BIGINT;
BEGIN
    -- DELETE'te NEW atanmamıştır; alanına erişmek hata verir, bu yüzden TG_OP'a bakılır.
    IF TG_OP = 'DELETE' THEN
        v_senaryo := OLD.senaryo_id;
    ELSE
        v_senaryo := NEW.senaryo_id;
    END IF;
    IF v_senaryo IS NULL THEN
        RETURN NULL;
    END IF;
    UPDATE ilac_senaryosu s
       SET etiket_durumu = CASE
             WHEN EXISTS (SELECT 1 FROM hekim_karari k
                           WHERE k.senaryo_id = v_senaryo AND k.teshis IS NOT NULL)
             THEN 'etiketli' ELSE 'etiketsiz' END
     WHERE s.senaryo_id = v_senaryo;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_karar_etiket ON hekim_karari;
CREATE TRIGGER trg_karar_etiket
    AFTER INSERT OR UPDATE OR DELETE ON hekim_karari
    FOR EACH ROW EXECUTE FUNCTION trgf_karar_etiket();

-- 4) Kullanıcı hesabı değişiklikleri denetim kaydına yazılır (FG-33, VTG-29)
CREATE OR REPLACE FUNCTION trgf_denetim_kullanici() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    v_eposta TEXT;
    v_rol    TEXT;
    v_aktif  BOOLEAN;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_eposta := OLD.eposta; v_rol := OLD.rol_kodu; v_aktif := OLD.aktif;
    ELSE
        v_eposta := NEW.eposta; v_rol := NEW.rol_kodu; v_aktif := NEW.aktif;
    END IF;
    INSERT INTO denetim_kaydi(islem, detay)
    VALUES ('kullanici_' || lower(TG_OP),
            jsonb_build_object('eposta', v_eposta, 'rol', v_rol, 'aktif', v_aktif));
    RETURN NULL;
EXCEPTION
    WHEN OTHERS THEN            -- denetim yazılamazsa hesap işlemi engellenmez, uyarı log'a düşer
        RAISE WARNING 'Kullanıcı denetim kaydı yazılamadı (%): %', SQLSTATE, SQLERRM;
        RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_denetim_kullanici ON kullanici;
CREATE TRIGGER trg_denetim_kullanici
    AFTER INSERT OR UPDATE OR DELETE ON kullanici
    FOR EACH ROW EXECUTE FUNCTION trgf_denetim_kullanici();

-- 5) Sistem ayarı değişikliği denetim kaydına yazılır ve zaman damgası güncellenir (FG-32, FG-33)
CREATE OR REPLACE FUNCTION trgf_ayar_denetim() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    NEW.guncelleme := now();
    INSERT INTO denetim_kaydi(kullanici, islem, detay)
    VALUES (COALESCE(NEW.kullanici, 'sistem'), 'ayar_degistir',
            jsonb_build_object('anahtar', NEW.anahtar, 'eski', OLD.deger, 'yeni', NEW.deger));
    RETURN NEW;
EXCEPTION
    WHEN OTHERS THEN            -- denetim yazılamazsa ayar değişikliği engellenmez
        RAISE WARNING 'Ayar denetim kaydı yazılamadı (%): %', SQLSTATE, SQLERRM;
        RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_ayar_denetim ON sistem_ayari;
CREATE TRIGGER trg_ayar_denetim
    BEFORE UPDATE ON sistem_ayari
    FOR EACH ROW WHEN (OLD.deger IS DISTINCT FROM NEW.deger)
    EXECUTE FUNCTION trgf_ayar_denetim();

-- 6) Sistem ayarı doğrulaması (FG-32, FOG-11): sayısal ayara metin veya mantıksız değer yazılamaz.
--    Arayüzdeki Yönetim > Ayarlar formu bu mesajı doğrudan gösterir.
CREATE OR REPLACE FUNCTION trgf_ayar_dogrula() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    v_sayi REAL;
BEGIN
    IF btrim(NEW.deger) !~ '^-?[0-9]+(\.[0-9]+)?$' THEN
        RAISE EXCEPTION 'Ayar değeri sayı olmalıdır (anahtar: %, verilen: %).', NEW.anahtar, NEW.deger
            USING ERRCODE = 'P0001', HINT = 'Örnek: 500';
    END IF;
    v_sayi := NEW.deger::REAL;
    IF NEW.anahtar = 'qtc_limit_ms' AND (v_sayi < 300 OR v_sayi > 700) THEN
        RAISE EXCEPTION 'QTc güvenli sınırı 300 ile 700 ms arasında olmalıdır (verilen: %).', NEW.deger
            USING ERRCODE = 'P0001';
    END IF;
    IF NEW.anahtar = 'hnsw_ef_search' AND (v_sayi < 10 OR v_sayi > 1000) THEN
        RAISE EXCEPTION 'HNSW arama genişliği 10 ile 1000 arasında olmalıdır (verilen: %).', NEW.deger
            USING ERRCODE = 'P0001';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_ayar_dogrula ON sistem_ayari;
CREATE TRIGGER trg_ayar_dogrula
    BEFORE INSERT OR UPDATE ON sistem_ayari
    FOR EACH ROW EXECUTE FUNCTION trgf_ayar_dogrula();
