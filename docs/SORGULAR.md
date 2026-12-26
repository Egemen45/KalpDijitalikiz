# Karmaşık Sorgular (Advanced Query)

> Rapor 13.3. Sorguların tamamı **PostgreSQL 19 + pgvector 0.8.7** üzerinde çalışır; vektör araması
> HNSW indeksiyle (`vector_l2_ops`), ilişkisel filtreler aynı sorgu içinde SQL ile uygulanır
> (**hibrit arama**). Tanımlar `cardiac_twin/sql/06_sorgu.sql` dosyasındadır.
>
> **Demo:** arayüzde **Sorgular** sayfası. Her sorgunun SQL metni doğrudan veri tabanından
> (`pg_get_functiondef` / `pg_get_viewdef`) okunur — ekranda görünen kod, çalışan koddur. "Çalıştır"
> düğmesi sorguyu çalıştırır, sonucu tablo olarak ve **ölçülen süreyle** gösterir.
> Aşağıdaki çıktılar 2026-12-24'te bu makinede (21.848 kayıt, 22.710 vektör) alınmıştır.

## Kullanılan teknolojiler

| Katman | Teknoloji | Notlar |
|---|---|---|
| İlişkisel + vektör VTYS | PostgreSQL 19, pgvector 0.8.7 | tek veritabanı, tek transaction (K-05) |
| Vektör indeksi | HNSW, `m=16`, `ef_construction=64`, `ef_search=100` | `sistem_ayari` üzerinden değiştirilebilir (FG-32) |
| Sorgu arayüzü | psycopg 3 (sunucu tarafı), Fetch API + JSON (istemci) | `cardiac_twin/repository.py` |
| SQL özellikleri | CTE, `LATERAL`, pencere fonksiyonları (`rank`, `lag`, hareketli ortalama), `FILTER`, `percentile_cont`, `jsonb_build_object`, dizi işlemleri | |

---

## S1 – Hibrit benzer vaka araması + etiket dağılımı

**Karşıladığı gereksinimler:** FG-15 (k komşu), FG-16 (k seçimi), FG-17 (hibrit filtre), FG-18
(benzerlik skoru), FG-20/22 (etiket dağılımı oran olarak), FG-21 (komşu istatistikleri),
FG-24 (örneklem uyarısı), VTG-03 (klinik bilgi JOIN), VTG-26 (kendi hastasını hariç tutma).

**Ne yapar:** Canlı 10 sn'lik parçanın 28 boyutlu vektörüne en yakın k kaydı pgvector ile bulur;
aynı sorguda cinsiyet/yaş/üst sınıf filtrelerini uygular, hasta–kayıt–tanı tablolarını birleştirir,
pencere fonksiyonlarıyla sıra numarası ve komşu istatistiklerini üretir, üst sınıf dağılımını **oran**
olarak döndürür.

```sql
CREATE OR REPLACE FUNCTION fn_benzer_vaka_dagilim(
    p_embedding vector(28), p_k INT DEFAULT 10, p_cinsiyet CHAR(1) DEFAULT NULL,
    p_yas_min INT DEFAULT NULL, p_yas_max INT DEFAULT NULL, p_ust_sinif TEXT DEFAULT NULL,
    p_haric_hasta INT DEFAULT NULL
) RETURNS JSONB LANGUAGE sql STABLE AS $$
    WITH nn AS (                                   -- vektör katmanı: HNSW kNN
        SELECT e.parca_id, e.hasta_id, e.yas, e.cinsiyet, e.ust_siniflar, e.kritik,
               (e.embedding <-> p_embedding)::REAL AS uzaklik,
               exp(-((e.embedding <-> p_embedding) ^ 2) / (2 * 28))::REAL AS benzerlik
        FROM sinyal_embedding e
        WHERE e.veri_seti = 'PTB-XL'
          AND (p_cinsiyet    IS NULL OR e.cinsiyet = p_cinsiyet)
          AND (p_yas_min     IS NULL OR e.yas >= p_yas_min)
          AND (p_yas_max     IS NULL OR e.yas <= p_yas_max)
          AND (p_ust_sinif   IS NULL OR p_ust_sinif = ANY(e.ust_siniflar))
          AND (p_haric_hasta IS NULL OR e.hasta_id <> p_haric_hasta)      -- VTG-26
        ORDER BY uzaklik LIMIT p_k),
    zengin AS (                                    -- ilişkisel katman: JOIN (VTG-03)
        SELECT nn.*, k.kaynak_kayit_kodu AS ecg_id,
               h.sentetik_ad || ' ' || h.sentetik_soyad AS hasta,
               p.hr_bpm, p.qtcf_ms, p.ritim_kodu,
               rank() OVER (ORDER BY nn.uzaklik) AS sira,
               (SELECT string_agg(t.tani_kodu, ',' ORDER BY kt.olasilik DESC)
                  FROM kayit_tani kt JOIN tani t ON t.tani_kodu = kt.tani_kodu
                 WHERE kt.kayit_id = p.kayit_id) AS tanilar
        FROM nn JOIN ekg_parca p ON p.parca_id = nn.parca_id
                JOIN ekg_kayit k ON k.kayit_id = p.kayit_id
                JOIN kaynak_hasta h ON h.hasta_id = nn.hasta_id),
    dagilim AS (                                   -- etiket dağılımı ORAN olarak (FG-20/22)
        SELECT s AS ust_sinif, count(*) AS adet,
               round(count(*)::NUMERIC / NULLIF((SELECT count(*) FROM zengin), 0), 3) AS oran
        FROM zengin z, unnest(CASE WHEN cardinality(z.ust_siniflar) = 0 THEN ARRAY['ETIKETSIZ']
                                   ELSE z.ust_siniflar END) AS s
        GROUP BY s)
    SELECT jsonb_build_object(
        'komsular',   (SELECT jsonb_agg(to_jsonb(z) ORDER BY z.sira) FROM zengin z),
        'dagilim',    (SELECT jsonb_agg(jsonb_build_object('ust_sinif', ust_sinif, 'adet', adet,
                                                           'oran', oran) ORDER BY adet DESC) FROM dagilim),
        'istatistik', (SELECT jsonb_build_object(
                           'komsu_sayisi', count(*),
                           'en_yuksek_benzerlik', round(max(benzerlik)::NUMERIC, 4),
                           'hr_ortalama', round(avg(hr_bpm)::NUMERIC, 1),              -- FG-21
                           'hr_sd', round(COALESCE(stddev_samp(hr_bpm), 0)::NUMERIC, 1),
                           'hr_araligi', jsonb_build_array(round(min(hr_bpm)::NUMERIC, 1),
                                                           round(max(hr_bpm)::NUMERIC, 1)),
                           'qtcf_ortanca', round(percentile_cont(0.5) WITHIN GROUP
                                                 (ORDER BY qtcf_ms)::NUMERIC, 1),
                           'kritik_oran', round(avg(CASE WHEN kritik THEN 1 ELSE 0 END)::NUMERIC, 3))
                         FROM zengin),
        'ornek_uyarisi', (SELECT count(*) < 5 FROM zengin),                            -- FG-24
        'ibare', 'Sonuçlar benzer vakalardaki orandır, olasılık değildir. Bu sistem teşhis koymaz.');
$$;
```

**Çalıştırma ve çıktı** (k = 10, filtre yok; **31 ms**):

| sıra | ecg_id | hasta (sentetik) | yaş/cins | üst sınıf | benzerlik | QTcF |
|---|---|---|---|---|---|---|
| 1 | 13151 | Emre Kaya | 64 E | MI | 0.765 | 405 ms |
| 2 | 15962 | Tuba Şahin | 70 K | MI | 0.733 | 393 ms |
| 3 | 14213 | Yasemin Arslan | 41 K | NORM | 0.726 | 381 ms |

```
dagilim    : MI %70 (7/10) · NORM %30 (3/10)
istatistik : komşu 10 · en yüksek benzerlik 0.765 · HR ort. 69.1 ± 4.6 (61.9–75.5)
             QTcF ortanca 392.8 ms · kritik tanı oranı 0.70
ibare      : "Sonuçlar benzer vakalardaki orandır, olasılık değildir. Bu sistem teşhis koymaz."
```

> Kritik tanı oranı %60'ı aştığı için arayüz FG-45 uyarısını da üretir ("komşuların çoğu kritik tanılı").

---

## S2 – İlaç senaryosunun zaman serisi (ilaç öncesi ↔ sonrası)

**Karşıladığı gereksinimler:** FG-04 (zaman serisi ölçümler), VTG-18 (geriye dönük görüntüleme),
VTG-21 (senaryo kaydı), FG-02/03 (senaryo ve ilaç öncesi kayıt).

**Ne yapar:** Bir senaryonun parçalarını sırayla getirir; `LAG` ile bir önceki parçaya göre değişimi,
`ROWS BETWEEN 2 PRECEDING` penceresiyle 3 parçalık hareketli ortalamayı, hedef ile ölçülen arasındaki
hatayı ve o parçada üretilen uyarı sayısını birlikte döndürür.

```sql
CREATE OR REPLACE FUNCTION fn_senaryo_zaman_serisi(p_senaryo_kodu TEXT)
RETURNS TABLE (parca_sirasi INT, ilac_saati REAL, hedef_ddqtcf_ms REAL, olculen_dqtcf_ms REAL,
               onceki_olculen_ms REAL, fark_ms REAL, hareketli_ort_ms REAL, hata_ms REAL,
               olculen_dhr_bpm REAL, uyari_sayisi BIGINT)
LANGUAGE sql STABLE AS $$
    WITH s AS (SELECT senaryo_id FROM ilac_senaryosu WHERE senaryo_kodu = p_senaryo_kodu)
    SELECT sp.parca_sirasi, sp.ilac_saati, sp.hedef_ddqtcf_ms, sp.olculen_dqtcf_ms,
           lag(sp.olculen_dqtcf_ms) OVER w,
           (sp.olculen_dqtcf_ms - lag(sp.olculen_dqtcf_ms) OVER w)::REAL,
           (avg(sp.olculen_dqtcf_ms) OVER (ORDER BY sp.parca_sirasi
                                           ROWS BETWEEN 2 PRECEDING AND CURRENT ROW))::REAL,
           sp.hata_ms, sp.olculen_dhr_bpm,
           (SELECT count(*) FROM uyari u WHERE u.parca_id = sp.parca_id)
    FROM senaryo_parca sp JOIN s ON s.senaryo_id = sp.senaryo_id
    WINDOW w AS (ORDER BY sp.parca_sirasi)
    ORDER BY sp.parca_sirasi;
$$;
```

**Çalıştırma ve çıktı** (`S1-I61-dofetilid`, 56 parça, **21 ms**):

| parça | ilaç saati | hedef ΔΔQTcF | ölçülen ΔQTcF | öncekine fark | hareketli ort. | hata | uyarı |
|---|---|---|---|---|---|---|---|
| 9 | 1.51 | 45.5 ms | 36.5 ms | +2.9 | 33.4 | −9.0 | 0 |
| 10 | 1.68 | 51.3 ms | 48.2 ms | +11.7 | 39.4 | −3.1 | 1 |
| 11 | 1.85 | 57.0 ms | 58.8 ms | +10.6 | 47.8 | +1.8 | 0 |
| 12 | 2.01 | 62.7 ms | 60.5 ms | +1.7 | 55.8 | −2.2 | 1 |

> **Arayüz (25.12.2026):** senaryo kodu artık elle yazılmıyor; açılır liste yalnızca **ölçümü (parçası)
> olan** senaryoları gösterir ve her birinin parça sayısı yazar. Kod verilmezse sunucu da parçası olan
> en son senaryoyu seçer (`Repository.senaryolar(..., en_az_parca=1)`), böylece demoda boş tablo gelmez.
> Testi: `test_bos_senaryo_varsayilan_zaman_serisi_olarak_secilmez`.

> Senaryonun tamamında ortalama mutlak hata **7.5 ms**, en yüksek ölçülen ΔQTcF **80.4 ms**
> (başarı ölçütü ≤ 10 ms – `docs/DEGISIKLIKLER.md` §4). "uyarı" sütunu, QTc eşiğini aşan parçalarda
> tetikleyicinin ürettiği kayıtları gösterir.

---

## S3 – Günlük kullanım istatistikleri

**Karşıladığı gereksinimler:** FG-37 (kullanım istatistikleri), FG-33 (denetim kaydı).

```sql
CREATE OR REPLACE VIEW vw_gunluk_kullanim AS
SELECT date_trunc('day', zaman)::DATE                                        AS gun,
       count(*)                                                             AS toplam_islem,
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
FROM denetim_kaydi GROUP BY 1 ORDER BY 1 DESC;
```

> **Düzeltme (25.12.2026):** `benzerlik_sorgusu` sütunu yalnızca `islem='benzer_vaka_sorgu'` satırlarını
> sayıyordu; bu kaydı ise sadece `sp_benzer_vaka_ara` yordamı `p_denetim=TRUE` ile çağrılınca yazar ve
> uygulamada böyle bir çağrı yok. Sütun bu yüzden her zaman 0 görünüyordu. Artık arayüzdeki "Sorgular"
> sayfasından çalıştırılan hibrit sorgu (`islem='karmasik_sorgu'`, `detay->>'kod'='benzer_vaka_dagilim'`)
> da sayılıyor. Testi: `test_gunluk_kullanim_gorunumu_benzerlik_sorgusunu_sayar`.

**Çıktı** (**3.5 ms**):

| gün | toplam | senaryo | ilaç | kullanıcı | hata | kullanıcı sayısı | ort. sorgu |
|---|---|---|---|---|---|---|---|
| 2026-12-24 | 102 | 9 | 5 | 26 | 8 | 5 | 117.17 ms |
| 2026-12-06 | 2 | 0 | 0 | 0 | 0 | 1 | — |
| 2026-12-04 | 45 | 0 | 0 | 0 | 0 | 1 | — |

---

## S4 – Hasta risk panosu (LATERAL)

**Karşıladığı gereksinimler:** VTG-01 (uyarı kayıt yapısı), VTG-24/25 (risk kayıtları, neden/zaman).

```sql
CREATE OR REPLACE VIEW vw_risk_panosu AS
WITH u AS (          -- önce uyarısı olan hastalar (18 binlik hasta tablosunu taramamak için)
    SELECT hasta_id, count(*) AS toplam_uyari,
           count(*) FILTER (WHERE onem IN ('kritik', 'uyarı')) AS onemli_uyari,
           max(olusma_zamani) AS son_uyari_zamani,
           (array_agg(tur ORDER BY uyari_id DESC))[1] AS son_uyari_turu
    FROM uyari GROUP BY hasta_id)
SELECT h.hasta_id, h.sentetik_ad || ' ' || h.sentetik_soyad AS hasta, h.yas, h.cinsiyet, h.veri_seti,
       u.toplam_uyari, u.onemli_uyari, u.son_uyari_zamani, u.son_uyari_turu,
       q.en_yuksek_qtcf_ms, q.canli_parca_sayisi, q.son_ritim
FROM u JOIN kaynak_hasta h USING (hasta_id)
LEFT JOIN LATERAL (
    SELECT max(p.qtcf_ms) AS en_yuksek_qtcf_ms, count(*) AS canli_parca_sayisi,
           (array_agg(p.ritim_kodu ORDER BY p.parca_id DESC))[1] AS son_ritim
    FROM ekg_parca p JOIN izlem_oturumu o ON o.oturum_id = p.oturum_id
    WHERE o.hasta_id = h.hasta_id AND p.kaynak_tur = 'canli') q ON TRUE
ORDER BY u.onemli_uyari DESC, u.son_uyari_zamani DESC;
```

**Çıktı** (**16 ms**):

| hasta (sentetik) | yaş/cins | toplam uyarı | önemli | son uyarı türü | en yüksek QTcF | canlı parça | son ritim |
|---|---|---|---|---|---|---|---|
| Pınar Güneş | 41 K | 167 | 156 | QTc güvenli sınır aşıldı | 710.9 ms | 229 | FREQV |
| Nur Aydın | 65 K | 68 | 62 | Ventriküler vuru dizisi (anlık) | 718.0 ms | 222 | FREQV |
| Seda Bozkurt | 49 K | 95 | 58 | Arşivde benzer örnek yok | 504.8 ms | 224 | BRADY |

> İlk sürümde bu görünüm `kaynak_hasta` tablosundan başlıyordu ve 18.896 hasta için LATERAL
> değerlendirmesi yapıldığından **573 ms** sürüyordu; önce `uyari` tablosunu gruplayan CTE eklenince
> **16 ms**'ye düştü. (Ölçüm: aynı makine, aynı veri.)

---

## Performans özeti

| Sorgu | Süre | Not |
|---|---|---|
| S1 hibrit kNN + JOIN (k=10) | 31 ms (ilk çağrı), tekrarında ~3–5 ms | FOG-13 (≤ 3 sn) ve K-06 (parça başına 10 sn) hedeflerinin çok altında |
| S2 senaryo zaman serisi (56 parça) | 21 ms | |
| S3 günlük kullanım | 3.5 ms | |
| S4 risk panosu | 16 ms | eniyileme öncesi 573 ms |

Ölçekli ölçümler (21.8 bin / 100 bin / 1 milyon vektör, recall ve p95 gecikme) `docs/RAPOR.md` §8.7'dedir.
