# Saklı Yordam, Tetikleyici ve Hata Ayıklama (VTYS Hata Yönetimi)

> Rapor 12.3 ve 13.1. Tüm nesneler `cardiac_twin/sql/04_fonksiyon.sql` (saklı yordamlar) ve
> `05_tetikleyici.sql` (tetikleyiciler) dosyalarındadır; SQLSTATE → Türkçe mesaj çevirisi
> `cardiac_twin/db_errors.py` içindedir.
> **Demo:** arayüzde **Yönetim** sayfası → "Hata yönetimi demosu" (üç katman, 11 düğme).
> **Test:** `py -3.13 -m pytest -q tests/test_vtys.py`

## 0. Neden veri tabanı katmanında?

Hatalar mümkün olduğunca veri tabanı düzeyinde yakalanır: geçersiz veri tabloya hiç giremez ve
yarım kayıt kalmaz. Uygulama katmanı çökerse veya başka bir istemci bağlanırsa da kurallar geçerlidir.

| Yöntem | Projedeki kullanımı | Gereksinim |
|---|---|---|
| CHECK kısıtı | yaş 0–120, boy/kilo aralığı, `kaynak_tur`, `etiket_durumu`, `geri_bildirim`, ilerleme yüzdesi | VTG-11 |
| NOT NULL | sentetik ad/soyad/cinsiyet olmadan hasta kaydı açılamaz | VTG-10 |
| PRIMARY KEY / UNIQUE | hasta numarası, `(veri_seti, kaynak_kod)`, `senaryo_kodu`, kullanıcı e-postası | VTG-08 |
| Yabancı anahtar + CASCADE | hasta silinince kayıt/parça/vektör/senaryo da silinir | VTG-16 |
| Transaction + ROLLBACK | parça ve vektörü tek işlemde | K-05, VTG-06 |
| **Saklı yordam + EXCEPTION** | aşağıdaki 8 yordam | FOG-11 |
| **Tetikleyici** | aşağıdaki 6 tetikleyici | VTG-24, FG-46, FG-33 |
| Hata kaydı | SQLSTATE → Türkçe mesaj, `denetim_kaydi`'na yazılır | FOG-11, FOG-12 |
| **Uygulama katmanı ağı** | `HataMiddleware`: her istek; bozuk gövde 400, bilinmeyen hata 500 + izleme no | FOG-11, FOG-12 |
| **Arayüz katmanı ağı** | `window.onerror` / `unhandledrejection` / sayfa çizim hatası → ekranda uyarı | FOG-11 |

---

## 1. Saklı yordamlar (PL/pgSQL)

| Yordam | Amaç | Gereksinim |
|---|---|---|
| `sp_canli_parca_kaydet` | Canlı parça + 28 boyutlu vektörü **tek işlemde** yazar | K-05, VTG-06, VTG-17 |
| `sp_benzer_vaka_ara` | Hibrit kNN araması; `p_denetim` ile çağrıyı denetim kaydına yazar | FG-15/17/33 |
| `sp_senaryo_baslat` | İlaç senaryosunu ve parametrelerini açar | VTG-21, FG-05/06 |
| `sp_senaryo_bitir` | Senaryoyu kapatır, sonuç özetini yazar | VTG-21 |
| `sp_hekim_karari_kaydet` | Teşhis / bulgu notu / geri bildirim | VTG-22/23/30, FG-30 |
| `sp_kullanici_olustur` | Hesap açar; **düz parola kabul etmez** (yalnızca bcrypt özeti) | FG-38, FOG-18 |
| `sp_google_hesap_ac` | Gizli anahtarsız yerel kurulumda ilk Google girişinde hekim hesabı açar | FG-29 |
| `sp_google_giris` | Doğrulanmış Google kimliğiyle hesabı bulur, ilk girişte bağlar; hesap açmaz | FG-29, FG-38 |
| `fn_ayar_sayi` | Sayısal sistem ayarını okur; bozuk değerde varsayılana düşer | FG-32, FOG-11 |

### 1.1 `sp_canli_parca_kaydet` – parça ve vektör tek işlemde

```sql
CREATE OR REPLACE FUNCTION sp_canli_parca_kaydet(
    p_kayit_id INT, p_oturum_id INT, p_hasta_id INT, p_baslangic_sn REAL, p_sure_sn REAL,
    p_olcumler JSONB, p_ritim JSONB, p_embedding vector(28), p_yas INT, p_cinsiyet CHAR(1),
    p_yontem TEXT, p_yontem_surumu TEXT
) RETURNS BIGINT
LANGUAGE plpgsql AS $$
DECLARE v_parca_id BIGINT;
BEGIN
    INSERT INTO ekg_parca(kayit_id, oturum_id, kaynak_tur, baslangic_sn, sure_sn, hr_bpm, ...)
    VALUES (p_kayit_id, p_oturum_id, 'canli', p_baslangic_sn, p_sure_sn,
            (p_olcumler->>'hr_bpm')::REAL, ...)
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
```

Fonksiyon gövdesi tek transaction'dır: ikinci `INSERT` başarısız olursa birincisi de geri alınır,
yani **vektörsüz parça veya parçasız vektör oluşamaz** (K-05). Uygulama tarafı yordamı
`repository.insert_live_segment` içinden çağırır.

**Gerçek bir hata (geliştirme sırasında yakalandı):** `beat_count` JSON'da `12.0` olarak geldiğinde
`::INT` dönüşümü patladı ve yordam şu mesajı üretti:

```
psycopg.errors.RaiseException: Parça ölçümlerinde geçersiz sayısal değer var:
invalid input syntax for type integer: "12.0"
CONTEXT: PL/pgSQL function sp_canli_parca_kaydet(...) line 33 at RAISE
```

Düzeltme `(p_olcumler->>'beat_count')::REAL::INT` oldu — EXCEPTION bloğu hatanın kaynağını doğrudan
gösterdiği için hata birkaç dakikada bulundu.

### 1.2 `sp_hekim_karari_kaydet` – iş kuralı da yordamda

```sql
IF COALESCE(btrim(p_teshis), '') = '' AND COALESCE(btrim(p_bulgu_notu), '') = '' THEN
    RAISE EXCEPTION 'Teşhis veya bulgu notu alanlarından en az biri doldurulmalıdır.'
        USING ERRCODE = 'P0001';
END IF;
...
EXCEPTION
    WHEN check_violation THEN
        RAISE EXCEPTION 'Geri bildirim değeri yararli / yararsiz / belirsiz olmalıdır (verilen: %).',
            p_geri_bildirim USING ERRCODE = 'P0001';
```

---

## 2. Tetikleyiciler

| Tetikleyici | Tablo / olay | Ne yapar | Gereksinim |
|---|---|---|---|
| `trg_parca_qt_uyari` | `ekg_parca` AFTER INSERT (canlı parça, QTcF dolu) | QTcF güvenli sınırı aşarsa `uyari` kaydı **otomatik** oluşturur | **VTG-24, FG-46, FG-47** |
| `trg_hasta_dogrula` | `kaynak_hasta` BEFORE INSERT/UPDATE | Sentetik ad/soyad, cinsiyet ve yaş denetimi; ihlalde `RAISE EXCEPTION` | VTG-10, VTG-11, FOG-08 |
| `trg_karar_etiket` | `hekim_karari` AFTER INSERT/UPDATE/DELETE | Teşhis varsa senaryo `etiketli`, yoksa `etiketsiz` | **VTG-22, VTG-23** |
| `trg_denetim_kullanici` | `kullanici` AFTER INSERT/UPDATE/DELETE | Hesap değişikliklerini denetim kaydına yazar | FG-33, VTG-29 |
| `trg_ayar_denetim` | `sistem_ayari` BEFORE UPDATE | Eski/yeni değeri denetim kaydına yazar, zaman damgasını günceller | FG-32, FG-33 |
| `trg_ayar_dogrula` | `sistem_ayari` BEFORE INSERT/UPDATE | Sayısal ayara metin veya aralık dışı değer yazılmasını engeller | **FG-32, FOG-11** |

### 2.1 QTc tetikleyicisi (raporun 12.3'teki maddesinin birebir karşılığı)

```sql
CREATE OR REPLACE FUNCTION trgf_parca_qt_uyari() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    v_limit REAL := fn_ayar_sayi('qtc_limit_ms', 500);   -- sistem_ayari'ndan, FG-32
    v_hasta INT;
BEGIN
    IF NEW.qtcf_ms IS NULL OR NEW.qtcf_ms <= v_limit THEN RETURN NULL; END IF;
    SELECT hasta_id INTO v_hasta FROM izlem_oturumu WHERE oturum_id = NEW.oturum_id;
    IF v_hasta IS NULL THEN RETURN NULL; END IF;

    INSERT INTO uyari(oturum_id, hasta_id, parca_id, sim_zamani_sn, tur, kaynak, onem, neden, skor)
    VALUES (NEW.oturum_id, v_hasta, NEW.parca_id, NEW.baslangic_sn,
            'QTc güvenli sınır aşıldı', 'tetikleyici', 'uyarı',
            format('Ölçülen QTcF %s ms, güvenli sınır %s ms (otomatik ölçüm, doğrulanmamış – K-12). '
                   'Teşhis değildir.', round(NEW.qtcf_ms::NUMERIC, 0), round(v_limit::NUMERIC, 0)),
            round((NEW.qtcf_ms - v_limit)::NUMERIC, 1));
    RETURN NULL;
EXCEPTION
    WHEN OTHERS THEN           -- uyarı yazılamazsa canlı akış durmaz, hata denetim kaydına düşer
        INSERT INTO denetim_kaydi(islem, detay)
        VALUES ('tetikleyici_hata', jsonb_build_object('tetikleyici', 'trg_parca_qt_uyari',
                'parca_id', NEW.parca_id, 'sqlstate', SQLSTATE, 'mesaj', SQLERRM));
        RETURN NULL;
END;
$$;

CREATE TRIGGER trg_parca_qt_uyari AFTER INSERT ON ekg_parca FOR EACH ROW
    WHEN (NEW.kaynak_tur = 'canli' AND NEW.oturum_id IS NOT NULL AND NEW.qtcf_ms IS NOT NULL)
    EXECUTE FUNCTION trgf_parca_qt_uyari();
```

**Demo (canlı oturumdan alınmış gerçek kayıt):**

```
parca_id 1234 → qtcf_ms = 529 ms  (sınır 500 ms)
uyari  → tur    : 'QTc güvenli sınır aşıldı'
         kaynak : 'tetikleyici'
         onem   : 'uyarı'
         neden  : 'Ölçülen QTcF 529 ms, güvenli sınır 500 ms (otomatik ölçüm, doğrulanmamış – K-12)...'
```

Arayüzde **Olaylar ve uyarılar** sayfasındaki "Veri tabanı uyarı geçmişi" tablosunda `kaynak` sütunu
`tetikleyici` olan satırlar bu tetikleyicinin ürettikleridir. Uygulama katmanındaki kural motoru da
ayrıca `kaynak='kural'` ile uyarı üretir; ikisi bilerek ayrı tutulur, böylece VTYS tarafının katkısı
görünür olur.

### 2.2 Ayar doğrulaması (`trg_ayar_dogrula`, 25.12.2026)

`qtc_limit_ms` değerini **tetikleyici okur**. Daha önce bu alana metin yazılabiliyordu: `fn_ayar_sayi`
bozuk değerde sessizce varsayılana (500) düştüğü için sistem çalışmaya devam ediyor, ama yöneticinin
girdiği değer hiçbir yerde görünmüyordu. Artık değer veri tabanı katmanında doğrulanır:

```sql
CREATE OR REPLACE FUNCTION trgf_ayar_dogrula() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE v_sayi REAL;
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
    ...
```

Mesaj, Yönetim sayfasındaki ayar alanının yanında birebir görünür — yani veri tabanındaki kural
doğrudan kullanıcıya konuşur, uygulama tarafında ikinci bir doğrulama kopyası tutulmaz.

### 2.3 Denetim yazan tetikleyiciler hatayı yutar, iş kuralı yutmaz

`trgf_denetim_kullanici` ve `trgf_ayar_denetim` yalnızca denetim kaydı yazar; bu yazım başarısız
olursa asıl işlem (hesap açma, ayar değiştirme) engellenmez — `EXCEPTION WHEN OTHERS THEN RAISE
WARNING ... RETURN NEW/NULL`. Buna karşılık **iş kuralı** uygulayan tetikleyiciler
(`trg_hasta_dogrula`, `trg_ayar_dogrula`, `trg_karar_etiket`) hata yutmaz: geçersiz veri
yazılmamalıdır. `trgf_parca_qt_uyari` ise canlı akış durmasın diye yutar ve hatayı
`denetim_kaydi`'na `tetikleyici_hata` olarak yazar.

---

## 3. Hata ayıklama: SQLSTATE → kullanıcı mesajı

`cardiac_twin/db_errors.py` psycopg hatasını alır, SQLSTATE'e göre Türkçe mesaj ve HTTP durumu üretir,
hatayı `denetim_kaydi`'na (`islem='vtys_hata'`) yazar ve API'ye döndürür:

```python
SQLSTATE_TR = {
    "23502": ("Zorunlu bir alan boş bırakıldı (NOT NULL kısıtı).", 400),
    "23503": ("İlişkili kayıt bulunamadı; önce bağlı olduğu kayıt oluşturulmalı (yabancı anahtar).", 409),
    "23505": ("Bu kayıt zaten var; aynı değerle ikinci kez eklenemez (benzersizlik kısıtı).", 409),
    "23514": ("Girilen değer veri tabanı kurallarına uymuyor (CHECK kısıtı).", 400),
    "P0001": ("", 400),          # saklı yordamın kendi Türkçe mesajı kullanılır
    "40001": ("Eşzamanlı erişim nedeniyle işlem geri alındı; lütfen tekrar deneyin.", 409),
    "08006": ("Veri tabanı bağlantısı koptu; sistem bellek içi aramaya devam ediyor.", 503),
    ...
}
```

### 3.1 Uygulama demosu (Yönetim sayfası)

![Hata yönetimi demosu](img/15-hata-yonetimi.jpg)


Her düğme veri tabanına bilerek geçersiz bir işlem yaptırır; ifade başarısız olur ve geri alınır,
**tabloya satır eklenmez**. Ekranda SQL, SQLSTATE, çevrilmiş mesaj ve oluşan denetim kaydı görünür.

| Düğme | Çalışan SQL | SQLSTATE | Kullanıcıya gösterilen mesaj |
|---|---|---|---|
| Geçersiz boy (CHECK) | `INSERT INTO kaynak_hasta(... boy_cm) VALUES (...,40,'M',500)` | `23514` | "Girilen değer veri tabanı kurallarına uymuyor (CHECK kısıtı). (kaynak_hasta_boy_cm_check)" |
| Geçersiz yaş (tetikleyici) | `INSERT INTO kaynak_hasta(... yas ...) VALUES (...,-5,'F')` | `P0001` | "Yaş 0 ile 120 arasında olmalıdır (verilen: -5)." |
| Sayısal ayara metin (tetikleyici) | `UPDATE sistem_ayari SET deger='beş yüz' WHERE anahtar='qtc_limit_ms'` | `P0001` | "Ayar değeri sayı olmalıdır (anahtar: qtc_limit_ms, verilen: beş yüz). Örnek: 500" |
| Mükerrer kayıt (UNIQUE) | `INSERT INTO rol(rol_kodu,aciklama) VALUES ('hekim','ikinci kez')` | `23505` | "Bu kayıt zaten var; aynı değerle ikinci kez eklenemez (benzersizlik kısıtı). (rol_pkey)" |
| Olmayan kayıt (FK) | `INSERT INTO kayit_tani(kayit_id,tani_kodu) VALUES (999999999,'NORM')` | `23503` | "İlişkili kayıt bulunamadı; önce bağlı olduğu kayıt oluşturulmalı (yabancı anahtar). (kayit_tani_kayit_id_fkey)" |
| Saklı yordam EXCEPTION | `SELECT * FROM sp_benzer_vaka_ara(..., 0)` | `P0001` | "k değeri 1 ile 100 arasında olmalıdır (verilen: 0)." |

Her denemede `denetim_kaydi`'na şuna benzer bir satır yazılır:

```json
{"islem": "vtys_hata", "detay": {"islem": "hata_demo:check", "sqlstate": "P0001",
 "mesaj": "Yaş 0 ile 120 arasında olmalıdır (verilen: -5).", "kisit": "kaynak_hasta"}}
```

Düğmelerin eski hâlinde "CHECK" etiketli düğme aslında `trg_hasta_dogrula` tetikleyicisine takılıyordu
(BEFORE tetikleyici, CHECK kısıtından önce çalışır), yani iki düğme aynı yolu gösteriyordu. Artık
CHECK düğmesi `boy_cm` kısıtını, tetikleyici düğmesi yaşı deniyor: SQLSTATE'ler de farklı (`23514` ↔ `P0001`).

### 3.2 Uygulama katmanı: `HataMiddleware` (25.12.2026)

Hiçbir istek HTML yığın izi veya sessiz 500 ile dönmez. En dıştaki ara katman şunları yapar
(`cardiac_twin/server.py`):

| Durum | Yanıt | Not |
|---|---|---|
| `IstekHatasi` (bozuk/eksik istek gövdesi) | `400` + "İstek gövdesi JSON olarak okunamadı: …" | Önceden `_body` bozuk gövdeyi `{}` sayıyordu; hata sessizce kayboluyordu |
| `VeriTabaniHatasi` | `db_errors`'ın ürettiği mesaj ve durum | Saklı yordam/kısıt mesajları |
| psycopg hatası (herhangi bir uç noktada) | SQLSTATE çevrilir, denetim kaydına yazılır | Artık tek tek uç noktaları sarmaya gerek yok |
| Diğer her şey | `500` + **izleme numarası** | Teknik ayrıntı yalnızca `logs/cardiac_twin.log` ve `denetim_kaydi` (`islem='uygulama_hatasi'`) |
| 404 / 405 / 401 / 403 | Türkçe JSON (`http_hatasi`) | Arayüz her yanıtı JSON olarak okur |

İzleme numarası (8 karakter), kullanıcıya gösterilen mesajla log kaydını eşleştirir; kullanıcıya
yığın izi veya SQL metni gösterilmez.

### 3.3 Arayüz katmanı (tarayıcı)

* `api()` her hatalı yanıtı üstteki kırmızı şeritte Türkçe gösterir, izleme numarası varsa ekler.
* `window.onerror` ve `unhandledrejection`: yakalanmayan JavaScript hataları da aynı şeride düşer —
  önceden yalnızca konsola yazılıyordu, kullanıcı ekranın neden boş kaldığını göremiyordu.
* Sayfa çizimi (`html()`) hata verirse "Sayfa açılamadı" kutusu gösterilir, uygulama ayakta kalır.
* WebSocket'ten gelen bozuk bir mesaj `try/catch` ile yakalanır; akış durmaz.
* Yönetim sayfasındaki **arayüz demosu** iki düğmeyle bunu gösterir (bilerek atılan hata ve
  tamamlanmayan işlem).

### 3.4 Bağlantı hatası: sistem çalışmaya devam eder (FOG-04)

Veri tabanı erişilemezse `Repository.connect()` hatayı yakalar, `available=False` yapar; benzerlik
araması aynı vektörler üzerinde bellek içi kesin aramaya düşer ve arayüzdeki "DB" rozeti
"yok – bellek içi yedek arama" olur. Kalıcılık durur, akış ve simülasyon çalışmaya devam eder.

---

## 4. Testler

`tests/test_vtys.py` (11 test, PostgreSQL yoksa atlanır):

1. `test_db_nesneleri_kurulu` – 6 yordam, 4 tetikleyici, 2 görünüm kurulu ve tanımları okunabiliyor.
2. `test_sakli_yordam_parca_ve_vektoru_tek_islemde_yazar` – aynı `parca_id` ile iki tabloya yazım.
3. `test_tetikleyici_qtc_sinirinda_uyari_uretir` – sınır + 45 ms → `kaynak='tetikleyici'` uyarı.
4. `test_hata_yonetimi_sqlstate_turkce_mesaja_cevrilir` – 4 hata sınıfı, geri alma doğrulaması.
5. `test_karmasik_sorgular_calisir` – dört sorgu, FOG-13 süre bütçesi.
6. `test_senaryo_ve_hekim_karari_etiketi` – etiketsiz → etiketli tetikleyici akışı.
7. `test_ilac_tablolari_yuklu` – VTG-19/20 içerik kontrolü.
8. `test_er_diyagrami_guncel` – ER diyagramı canlı şemayla birebir aynı.
9. `test_gunluk_kullanim_gorunumu_benzerlik_sorgusunu_sayar` – S3'teki sayım düzeltmesi.
10. `test_ayar_sayisal_olmayan_degeri_reddeder` – `trg_ayar_dogrula`; değer **ham sütundan** okunur
    (`fn_ayar_sayi` bozuk değeri gizlerdi).
11. `test_senaryo_bitir_bilinmeyen_kodu_turkce_reddeder`, `test_bos_senaryo_varsayilan_zaman_serisi_olarak_secilmez`.

`tests/test_entegrasyon.py` içindeki hata yönetimi testleri: `test_hata_demo_check_kisiti_dondurur`,
`test_bozuk_json_govdesi_400_ve_turkce_mesaj_doner`, `test_bilinmeyen_adres_turkce_json_404_doner`,
`test_beklenmeyen_uygulama_hatasi_500_json_ve_denetim_kaydi`.

Sonuç (2026-12-25): `test_vtys.py` **12/12**, `test_entegrasyon.py` **15/15** geçti.
