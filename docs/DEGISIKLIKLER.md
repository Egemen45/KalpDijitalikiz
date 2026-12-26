# Değişiklik Günlüğü (devir notu)

> **Kime:** Projeye sonradan katılan geliştiriciye veya yeni bir Claude oturumuna.
> **Neden:** Orijinal geliştirme `docs/RAPOR.md` içinde anlatılıyor (2026-11-28, ilk geliştirici).
> Bu dosya, o rapordan SONRA neyin, neden ve nasıl değiştiğini anlatır.
> **Kural:** Yeni değişiklik yapan oturum bu dosyaya, tarihli yeni bir bölüm ekler.

---

## 0. Hızlı bağlam (önce bunu okuyun)

- **Proje:** Kalp Dijital İkizi. INCART Holter kayıtları gerçek bir cihazdan geliyormuş gibi yeniden
  oynatılır, sinyal işlenir, dijital ikiz güncellenir, anomali aranır ve PTB-XL arşivinde benzer vaka
  aranır. Gereksinimler `Vyts_Gereksinim_Raporu.docx` içinde (FG/FOG/VTG/K kodları kodda referanslı).
- **Bu oturumda eklenen ana özellik:** ECGRDVQ verisine dayalı **ilaç simülasyonu**
  (FG-01…06, FG-42…44, VTG-19/20). Orijinal raporda kapsam dışıydı (RAPOR.md "Kapsam dışı kalanlar").
- **Masaüstündeki `C:\Users\ahmet\Desktop\CLAUDE.md` BU PROJEYE AİT DEĞİLDİR.** Başka bir projeyi
  (EFC Bilişim web sitesi) anlatır; üst klasörde olduğu için her oturumda yüklenir. Yok sayın.
- **Git:** Depo kökü `C:\Users\ahmet` (kullanıcı klasörünün tamamı) ve hiç commit yok. Proje kendi
  deposuna alınmadan commit atılmamalı. Bu oturumda commit atılmadı.

### Ortam (2026-12-04 itibarıyla bu makinede)

| Konu | Durum |
|---|---|
| Python | **3.13 kullanılır** (`py -3.13`). Varsayılan `python` = 3.14 ve paketleri yok. |
| Paketler | `py -3.13 -m pip install numpy scipy pandas wfdb psutil starlette uvicorn websockets "psycopg[binary]" pytest` |
| PostgreSQL | **Kurulu değil.** Sistem bellek içi aramaya düşer ve kalıcılık kapalıdır. Açılışta 5 sn bağlantı zaman aşımı beklenir (normal). Testlerde/betiklerde `CT_DB_ENABLED=0` ile bu bekleme atlanır. |
| Veri setleri | Proje kökünde: `incartdb-1.0.0/`, `ptb-xl-…-1.0.3/`, `ecgrdvq-1.0.0/ecg-effects-of-…-1.0.0/` (iç içe klasör, kod kendisi bulur). `ecgcipa/` yok; artık gerekmiyor (aşağıya bakın). |
| Çalıştırma | `py -3.13 run.py` → http://127.0.0.1:8765 . Önizleme yapılandırması: `C:\Users\ahmet\Desktop\proj\.claude\launch.json` (oturum kökü) ve `proj/.claude/launch.json`. |

---

## 1. Projeyi bu makinede çalıştırmak için yapılan düzeltmeler

| Dosya | Değişiklik | Neden |
|---|---|---|
| `cardiac_twin/config.py` | `Paths.ptbxl` sabit `…-1.0.1` yerine `_ptbxl_dir()` ile en yeni `ptb-xl-…-*` klasörünü bulur | Kullanıcıdaki sürüm 1.0.3 |
| `cardiac_twin/dataset_manager.py` | `load_incart_catalog()`: önbellekteki (`data/incart_catalog.json`) mutlak `path` yok sayılır, `paths.incart / record_id` ile yeniden kurulur | Önbellek ilk geliştiricinin makinesindeki yolları içeriyordu (`C:\Users\egeme\...`) |
| `cardiac_twin/vector_search.py` | `_memory_index()`: `ptbxl_features.npz` içinde olup güncel PTB-XL meta verisinde olmayan kayıtlar atlanır (log'a yazılır) | PTB-XL 1.0.2/1.0.3 sürümlerinde 38 mükerrer kayıt silindi; öznitelik tablosu 1.0.1 ile üretilmişti (21.837 → 21.799). Öznitelikler ve ölçekleyici YENİDEN ÜRETİLMEDİ; ilk geliştiricinin ölçüm sonuçları geçerliliğini korur. |
| `README.md` | Kurulum komutu: `py -3.13`, `websockets` eklendi | WebSocket kütüphanesi olmadan uvicorn `/ws` isteklerini reddediyordu (README listesinde yoktu) |
| `.claude/launch.json` | `py -3.13 run.py` | `python` 3.14'e gidiyordu |
| `cardiac_twin/server.py` | `/` yanıtına `Cache-Control: no-cache`; `web/index.html` içinde `app.js?v=3`, `style.css?v=3` | Tarayıcı güncellenmiş arayüz yerine eski JS/HTML'i önbellekten gösteriyordu. **JS/CSS değiştiğinde `?v=` numarasını artırın.** |
| `cardiac_twin/pipeline.py` | Kayıp paket boşluğu artık doğrudan halka tampona değil, `_gap_fill` ile paketin önüne sıfır olarak eklenir ve normal yoldan işlenir | İlaç dönüştürücüsü araya girdiğinde tüm örneklerin aynı yoldan geçmesi gerekiyor. Yan etki: boşluk ekranda NaN yerine düz çizgi görünür. |

**ECGCIPA neden artık gerekmiyor:** İlk geliştirici ECGCIPA'yı (CiPA Faz I) yalnızca QT/QRS ölçüm
parametrelerini ayarlamak ve doğrulamak için kullandı (`scripts/tune_delineation.py`,
`scripts/validate_measurements.py`). Seçilen parametreler `signal_processing.py` içine sabitlendi ve
sonuçlar `data/validation_measurements.json` dosyasında. Uygulama çalışırken ECGCIPA'yı okumaz.
Gereksinim raporu ilaç verisi olarak ECGRDVQ'yu öngörür; ECGRDVQ da uzman ölçümleri içerdiğinden,
ileride QT doğrulaması ECGRDVQ ile yapılabilir (bkz. §5).

---

## 2. İlaç simülasyonu: veri ve kararlar

### 2.1 ECGRDVQ'da ne var (incelendi)
- 22 sağlıklı gönüllü, çapraz tasarım: her gönüllü 5 kolun hepsini alır, her kolda **tek sabit doz**:
  Dofetilid 500 µg, Kinidin sülfat 400 mg, Ranolazin 1500 mg, Verapamil HCl 120 mg, Plasebo.
- Her kolda bazal (−0,5 sa) + 15 zaman noktası (0,5…24 sa), her noktada 3'lü EKG.
  Ham EKG'ler 1000 Hz, 10 sn, 12 derivasyon (`raw/`); medyan vurular + referans işaretleri (`medians/`, `.atr`).
- `SCR-002.Clinical.Data.csv`: 5.232 EKG için core-lab ölçümleri (RR, PR, QT, QRS, JTpeak, Tpeak-Tend…),
  ilaç, doz, zaman noktası, kandaki ilaç konsantrasyonu. Sütun açıklamaları `…Description.txt` içinde.

### 2.2 Onaylanan kararlar (kullanıcı onayı: 2026-12-04)
1. **Etki modeli:** ilaç × zaman noktası başına gönüllüler arası ortalama **plasebo düzeltmeli ΔΔQTcF ve
   ΔΔHR**; zaman noktaları arası doğrusal; 0 sa → 0; 24 sa sonrası senaryo biter. Gönüllüler arası SD
   arayüzde bant olarak gösterilir. (Plasebo kolunda bile HR ≈ +8/dk artıyor: günlük döngü; ilaca yazılmamalı.)
2. **Sinyale uygulama:** vuru bazında ST-T zaman esnetme (QRS ve P aynen kalır; fark T-P'den karşılanır);
   hedef QT Fridericia ile; HR etkisi T-P ile.
3. **Senaryo:** bir ilaç, çalışmadaki sabit doz (doz seçimi yok, K-08), akışın o anki kayıt zamanında
   uygulanır; ilaç öncesi kayıt = son 6 parçanın (1 dk) ölçümleri (FG-03).
4. **Zaman sıkıştırma:** varsayılan 1 ilaç saati = 60 sn kayıt zamanı (24 sa ≈ 24 dk, 30 dk'lık INCART'a
   sığar); seçenekler 30/60/120 sn (FG-44).
5. **Uyarılar:** mevcut QTcF > 500 ms + yeni **bazala göre ΔQTcF > 60 ms** (kural, "uyarı").
6. **Başarı ölçütleri:** §4'e bakın.
7. **Vektör tarafı (FG-11/15/17):** ECGRDVQ'nun arşive eklenmesi, değişim vektörü, benzer senaryo
   araması → **yapıldı, bellek içi** (§7).

### 2.3 ECGRDVQ'dan çıkan etkiler (`data/drug_effects.json`)

| İlaç | Tepe ΔΔQTcF | Tepe zamanı | ΔΔHR | Not |
|---|---|---|---|---|
| Dofetilid 500 µg | +79 ms | 2,5 sa | ≈ 0 | saf QT uzatıcı |
| Kinidin 400 mg | +78 ms | 2 sa | +9/dk (1–2 sa) | QT + kalp hızı |
| Ranolazin 1500 mg | +13 ms | 7 sa | +2…4 | hafif |
| Verapamil 120 mg | +5 ms | 1 sa | +7…9 (0,5–1 sa) | QT etkisi yok denecek kadar az |
| Plasebo | 0 (tanım gereği) | — | 0 | negatif kontrol |

---

## 3. İlaç simülasyonu: uygulama (yeni ve değişen kod)

### 3.1 Yeni dosyalar
| Dosya | İçerik |
|---|---|
| `cardiac_twin/drug_effects.py` | `build_table()`: ECGRDVQ CSV → gönüllü bazında eşleştirilmiş ΔΔQTcF/ΔΔHR (3'lü EKG ortalaması, Fridericia). `DrugEffectTable.effect(drug, hours)` doğrusal interpolasyon. Tablo `data/drug_effects.json` dosyasına önbelleklenir (`TABLE_VERSION` değişince yeniden üretilir). İlaç anahtarları: `dofetilid, kinidin, ranolazin, verapamil, plasebo`. |
| `cardiac_twin/drug_simulation.py` | `DrugScenario` (parametreler + parça bazında sonuçlar), `DrugSignalTransformer` (akışlı vuru bazında zaman esnetme), `WarpedAnnotations` (referans anotasyonlarını simüle eksene taşır). Yöntemin ayrıntılı açıklaması dosyanın başındaki docstring'de. |
| `tests/test_drug_simulation.py` | 5 test: etki tablosu farmakolojiyle tutarlı; plasebo dönüştürücüsü **bit bit aynı** çıkış verir; zaman eşlemesi monoton ve tersinir; uçtan uca dofetilid oturumu (MAE ≤ 10 ms, tepe 1,5–3,5 sa, QRS Se/+P ≥ %99, ΔQTc uyarısı); bazal yoksa reddetme ve zamana atlamada senaryonun bitmesi. |
| `scripts/validate_drug_sim.py` | Başarı ölçütlerinin kayıt × ilaç ölçeğinde ölçümü → `data/validation_drug_sim.json`. |

### 3.2 Veri akışı (ilaç etkinken)
```
Emülatör ─paket (kayıt ekseni)─► _check_integrity ─► _handle_packet
                                                       │ drug_tr varsa:
                                                       ▼
                                   DrugSignalTransformer.push(x)   ← kendi QRS dedektörü (giriş sinyalinde)
                                   ~1 RR + 0,85 sn gecikmeli, ilaç etkili örnekler (çıkış ekseni)
                                                       ▼
                                   _ingest(out_start, y)  = eski yolun aynısı: halka tampon, ekran filtresi,
                                   akışlı QRS, ikiz, 10 sn parça → analyze_segment → vektör → anomali
```
- **İki zaman ekseni:** *giriş/kayıt* (`expected_sample`, emülatör konumu, ilaç saati) ve *çıkış/işleme*
  (`ring.end`, ikiz zamanı, ekran, parça indeksleri). İlaç yokken ikisi aynıdır. Kalp hızı değişince
  çıkış ekseni kayar (kinidin 8 saatte birkaç dakika). Zaman kaydırıcısı kayıt zamanını, ikiz saati
  çıkış zamanını gösterir.
- `WarpedAnnotations`, `evaluator.ann` yerine konur. Böylece canlı doğrulama (QRS Se/+P), olay
  referansları, ekran anotasyonları ve kesitler simülasyon sırasında da doğru hizalanır.
- Senaryo durdurulunca (`stop_drug` veya 24 sa) dönüştürücü **sıfır etkiyle devam eder**: kalp hızı
  ofseti nedeniyle eksenler artık örtüşmez. Zamana atlama veya sıfırlama ise dönüştürücüyü tamamen
  kaldırır (`_reset_processing`).
- Senaryo başlatma/durdurma, işlemci iş parçacığında uygulanır (`_reset_pending_drug`, mevcut
  `_reset_pending` deseniyle aynı); API iş parçacığı yalnızca isteği bırakır.

### 3.3 Değişen dosyalar (özet)
| Dosya | Değişiklik |
|---|---|
| `config.py` | `Paths.ecgrdvq` (`_ecgrdvq_dir()` iç içe klasörü bulur), `DrugSimConfig` (sıkıştırma, bazal parça sayısı, ΔQTc eşiği, esnetme sınırları, bazal kararlılık sınırı) |
| `pipeline.py` | `start_drug/stop_drug/_activate_drug/_end_scenario/_drug_state/_segment_drug_info`; `_handle_packet` → `_ingest` ayrımı; samples mesajında `source: "simulated-drug"`; twin mesajında `drug`; parça sözlüğünde `drug`; metriklerde `drug_transformer` |
| `anomaly.py` | "İlaç sonrası QTc artışı" kuralı (ΔQTcF > 60 ms); yeni olay kategorisi `simülasyon` |
| `twin.py` | `drug` alanı + `set_drug()`; parça geçmişinde `drug`; `PROVENANCE["drug_simulation"]` |
| `server.py` | `GET /api/drugs`, `POST /api/drug/start {drug, compression_s_per_h}`, `POST /api/drug/stop`, `GET /api/drug/state` |
| `web/*` | Sol sütunda "İlaç simülasyonu" kartı; orta sütunda "İlaç etkisi: QTcF değişimi" grafiği (hedef ± SD bandı, ölçülen noktalar, 60 ms eşiği); senaryo boyunca turuncu SİMÜLASYON bandı (K-09); olay filtresinde "simülasyon". **Not:** banner için `.sim` sınıf adı kullanılamaz; benzer vaka satırlarının `.sim` stiliyle çakışır (`.simbanner` kullanıldı). |

### 3.4 Bilinçli sınırlamalar
- Etki ortalama bir sağlıklı gönüllüdeki etkidir; doz seçimi, kişiye özel yanıt ve konsantrasyon
  modeli yoktur (K-08/09/11).
- QT'nin vurudaki yeri bazal QTcF'den tahmin edilir (vuru vuru T sonu bulunmaz).
- Esnetme sınırları (`DrugSimConfig`): QRS korunan bölge R+60 ms; P koruması sonraki R−200 ms;
  en kısa T-P 40 ms. Sınıra takılan vurular `clipped_beats` olarak sayılır; bölgeler yerleşmezse
  vuru yalnızca düzgün ölçeklenir (`skipped_beats`).
- **Bazal kararlılık kontrolü:** bazal parçaların QTcF aralığı (maks−min) 50 ms'yi aşarsa senaryo
  başlatılmaz (ör. I24: 400–609 ms; algoritmanın T sonu bu kayıtta iki dalga arasında gidip geliyor).
- Senaryolar veritabanına yazılmaz (PostgreSQL yok; VTG-21/22/23 için tablolar yok). Senaryo
  parametreleri ve sonuçları bellekte tutulur (`past_scenarios`, son 10).

---

## 4. Doğrulama sonuçları (2026-12-04)

`py -3.13 -m pytest` → **19/19 geçti** (12 orijinal + 7 ilaç testi; §7 dahil, 141 sn).

`py -3.13 -m scripts.validate_drug_sim` (60 sn bazal, sonra 8 ilaç saati, 1 sa = 60 sn; zamanlamasız):

| Kayıt | Bazal QTcF | Plasebo ort. ΔQTcF | Ham MAE (ilaçlar) | Plasebo eşleştirmeli MAE | Durum |
|---|---|---|---|---|---|
| I61 | 425 | −0,1 | 2,5–4,3 | 1,6–3,8 | tüm ölçütler geçti |
| I59 | 412 | +0,8 | 4,1–5,0 | 2,6–3,4 | tüm ölçütler geçti |
| I15 | 384 | −1,3 | 6,5–13,9 | 2,3–9,1 | kinidin ham MAE 13,9 (HR 87/dk, kısa RR'de 83/760 vuru kırpıldı) |
| I60 | 411–414 | −7,0 | 10,5–12,7 | 5,2–8,0 | doğal QT kayması nedeniyle ham MAE > 10; eşleştirmeli geçti |
| I12 | 421 | +8,2 | 22–93 | 10–81 | **başarısız**: algoritmanın QT ölçümü bu kayıtta kararsız (plasebo koşusunda bile) |
| I24 | — | — | — | — | **reddedildi**: bazal QTcF kararsız (400–609 ms) |

- **Plasebo eşleştirmeli MAE:** aynı kayıttaki plasebo koşusunun ölçtüğü Δ çıkarılır. Böylece
  doğal QT değişimi ve ölçüm davranışı ayrılır, yalnızca dönüştürücünün uyguladığı etki kalır
  (ECGRDVQ'nun ΔΔ mantığı). Bu ölçüt plana sonradan eklendi: ham ölçüt, dönüştürücünün doğruluğunu
  INCART'ın doğal QT değişiminden ayıramıyordu.
- QRS Se/+P ölçütü (≥ %99) I12 ve I60'ta **plasebo koşusunda da** sağlanmıyor. Bu, dedektörün bu
  kayıtlardaki mevcut davranışıdır; simülasyonun bozduğu bir şey değildir. V vuru oranı tüm koşularda
  plasebo koşusuyla aynı kaldı (ritim korunuyor).
- Teşhis: kalan hataların kaynağı dönüştürücü değil, `signal_processing._delineate` içindeki QT
  ölçümünün bazı kayıtlardaki kararsızlığıdır. Bu, RAPOR.md §8.3'te de belirtilen bilinen bir sınırdır.

Ayrıntılar: `data/validation_drug_sim.json` (`criteria` alanında hangi kayıt/ilaç hangi ölçütü geçemedi).

---

## 5. Sıradaki işler (öneri sırasıyla; güncel liste §7.6'dadır)
1. ~~Karar 7 – vektör tarafı~~ → yapıldı (§7).
2. ~~QT ölçüm doğrulaması ECGRDVQ ile~~ → ölçüldü (§7.4); iyileştirme hâlâ açık iş.
3. **PostgreSQL kurulumu** (`tools/setup_postgres.ps1`) + ilaç/senaryo/hekim kararı tabloları (VTG-19…23).
4. Hekimin simülasyon sonrası teşhis girişi (VTG-22/23) – arayüz + tablo.
5. Proje için ayrı git deposu ve projeye özel CLAUDE.md (Masaüstündeki EFC dosyasıyla karışmasın).

## 7. İlaç yanıtı vektör arşivi ve benzer senaryo araması (karar 7; 2026-12-04, aynı oturumun 2. adımı)

### 7.1 Ne yapıldı
- **ECGRDVQ öznitelikleri:** `scripts/extract_ecgrdvq_features.py`, 5.232 ham EKG'yi (1000 Hz) canlı akış
  ve PTB-XL ile AYNI `analyze_segment` ile işler (60 Hz çentik; ABD verisi). Çıktı
  `data/ecgrdvq_features.npz` (öznitelikler + ilaç/saat/bazal/yaş/cinsiyet + algoritma ve core-lab
  QT/QRS/HR). Süre ~160 sn (12 süreç). Atlanan kayıt yok. Aynı betik QT doğrulamasını da yazar
  (`data/ecgrdvq_ingest_report.json`).
- **Değişim vektörü arşivi (FG-11):** `cardiac_twin/drug_response_search.py`, `build_archive()`.
  - Gönüllü × ilaç × saat için 3'lü EKG z-ortalaması alınır; Δz = (o saat) − (aynı kolun bazali).
  - İlaç kolları için ΔΔz = Δz_ilaç − Δz_plasebo (aynı gönüllü, aynı saat).
  - Plasebo kayıtları: gönüllünün ortalama plasebo Δz'sinden sapma ("etkisiz" örüntü).
  - Toplam 1.635 vektör: 4 ilaç × 22 gönüllü × 15 saat + plasebo (kinidinde bir gönüllü eksik).
  - Arşiv sunucu açılışında belleğe kurulur (~6 sn); veritabanı yok.
- **Canlı sorgu:** Senaryo sırasında her parça için Δz_canlı = z(parça) − ortalama z(ilaç öncesi bazal
  parçalar). Bazal vektörler `MonitoringSession._seg_z` (son 200 parça) üzerinden alınır.
  - Arama: L2 kNN, kesin. Filtreler: ilaç (`/api/drug/query`), cinsiyet/yaş/k (mevcut `/api/session/query`).
  - Sonuç: komşular (ilaç, saat, sentetik adlı gönüllü, core-lab ΔΔQTcF/ΔΔHR, benzerlik), ilaç
    dağılımı oran olarak (FG-20/22), komşuların ortalama değişimi (FG-21), örneklem uyarısı (FG-24),
    eşik altı bayrağı (FG-19).
- **Geçmiş senaryolar (FG-15):** Biten her senaryonun parça Δz'leri `add_simulation()` ile "simülasyon"
  kaynağı olarak aranabilir olur. **Yalnızca bellekte**; sunucu kapanınca silinir. Senaryonun kendi
  parçaları kendi aramasından dışlanır.
- **API:** `POST /api/drug/query {drug, include_simulations}`, `GET /api/drug/archive` (boyut + kalibrasyon).
  `GET /api/drug/state` artık `last_similar` döndürür. Segment mesajında `drug.similar` var. Ham Δz
  yayınlanmaz (`sc.results` içinde tutulur).
- **Arayüz:** "İlaç etkisi" kartının altında "Benzer ilaç yanıtları" bölümü: ilaç filtresi,
  "geçmiş simülasyonlar dahil" seçeneği, ilaç oran çubukları, komşu listesi.

### 7.2 Kalibrasyon (`scripts/calibrate_drug_response.py` → `data/drug_response_calibration.json`)
Gönüllü bazında birini-dışarıda-bırak (sorgunun kendi gönüllüsü aramaya katılmaz), k = 10:

| Ölçüt | Değer |
|---|---|
| İlaç etiketi precision@10 (tümü) | %39,3 (rastgele %20,1) |
| Güçlü etki penceresi (dofetilid/kinidin, 1–5. sa) precision@10 / çoğunluk oyu | %49,2 / %59,9 |
| İlaç bazında precision@10 | plasebo %73, kinidin %40, dofetilid %35, ranolazin %26, verapamil %22 |
| "Bilinen ilaç yanıtlarına benzemiyor" eşiği (top-1 benzerliğin 5. yüzdeliği) | 0,810 |

Dofetilid ile kinidin birbirine karışıyor; ikisi de QT'yi benzer biçimde uzatıyor. Ranolazin ve
verapamil plaseboya yakın; etkileri küçük olduğundan ayırt edilmeleri zor.

### 7.3 Canlı simülasyonda görülen (I61, I59)
- Dofetilid senaryosunun 1,5–3,5. saatlerinde komşuların %50–80'i dofetilid, kalanı çoğunlukla
  kinidin. Komşuların core-lab ΔΔQTcF ortalaması ölçülen ΔQTcF'ye yakın (ör. I59 4,1. sa: 52 ↔ 48 ms).
- **Kinidin simülasyonu da en çok dofetilide benziyor.** Simülasyon yalnızca QT süresini ve nabzı
  değiştirir. Gerçek ilaçların T dalgası biçiminde bıraktığı ize özgü değişiklikleri (genlik,
  asimetri, çentik) üretmez. Bu yüzden simüle sinyalden iki QT uzatıcı ayırt edilemez. Bu, dönüştürücü
  yönteminin bilinen sınırıdır; T dalgası morfolojisini de uygulamak ileride bir iyileştirme olabilir.
- Arama süresi ~1–2 ms/parça.

### 7.4 QT ölçümü: ECGRDVQ core-lab'a karşı (`data/ecgrdvq_ingest_report.json`)
| | Sapma | MAE | r |
|---|---|---|---|
| HR | +0,3/dk | 0,4/dk | 0,95 |
| QRS | −10,2 ms | 11,5 ms | 0,34 |
| QT | −15,5 ms | 18,3 ms | 0,82 |
| QTcF | −15,2 ms | 19,2 ms | 0,77 |
| **ΔΔQTcF (ilaç etkisi, gönüllü×ilaç×saat)** | **−2,4 ms** | **8,4 ms** | **0,77** |

- Önerilen "QT MAE ≤ 15 ms" ölçütü mutlak QT'de karşılanmadı. Algoritma QT'yi sistematik olarak
  ~15 ms kısa ölçüyor; ECGCIPA'da ayarlanmıştı (MAE 12,3).
- **İlacın yarattığı değişim ise iyi ölçülüyor (MAE 8,4 ms).** Simülasyon ve uyarılar bazala göre
  farka dayandığından, sistematik sapma büyük ölçüde birbirini götürür.

### 7.5 Yeni / değişen dosyalar
| Dosya | Değişiklik |
|---|---|
| `cardiac_twin/drug_response_search.py` | YENİ: arşiv, arama, kalibrasyon, `get_drug_response_search()` (npz yoksa None → özellik sessizce kapalı) |
| `scripts/extract_ecgrdvq_features.py` | YENİ |
| `scripts/calibrate_drug_response.py` | YENİ |
| `cardiac_twin/pipeline.py` | `_seg_z`, `_baseline_z`, `drug_query`, `set_drug_query()`; `_segment_drug_info(…, z)` Δz + arama; `_end_scenario` biten senaryoyu arşive ekler; senaryo kimliği `S<n>-<kayıt>-<ilaç>` |
| `cardiac_twin/twin.py` | İkiz geçmişinde `drug.similar` saklanmaz (bellek) |
| `cardiac_twin/server.py` | 2 yeni uç nokta; açılışta arşiv hazırlanır (açılış ~6 sn uzadı) |
| `tests/test_drug_simulation.py` | +2 test: arşiv ve filtreli arama; canlı oturumda benzer yanıtlar + geçmiş senaryo |
| `web/*` | Benzer ilaç yanıtları paneli; `?v=4` |

### 7.6 Güncel açık işler
1. PostgreSQL + tablolar: ilaç listesi/etkileri, senaryolar, senaryo parçaları ve Δz, hekim kararı
   (VTG-19…23). Geçmiş simülasyonlar şu an süreç kapanınca kayboluyor.
2. Hekimin simülasyon sonrası teşhis girişi; girilmezse "etiketsiz" (VTG-22/23).
3. QT ölçümündeki sistematik sapma (−15 ms) ve bazı INCART kayıtlarındaki (I12, I24) T sonu
   kararsızlığı: `signal_processing._delineate`.
4. (İsteğe bağlı) T dalgası morfolojisini de ilaca göre değiştirmek; dofetilid ile kinidini simüle
   sinyalde ayırt edilebilir kılar.
5. Ayrı git deposu ve projeye özel CLAUDE.md.

## 8. Hata düzeltmesi: ilaç simülasyonunda EKG ekranı tepeler arasında atlıyordu (2026-12-04)

**Belirti:** İlaç senaryosu başlatıldıktan sonra EKG monitörü akıcı süpürmüyor; duruyor, sonra bir
vuru ileri sıçrıyor (1x–2x hızda belirgin, 10x'te görünmüyor).

**Kök neden (ölçüldü):**
- `DrugSignalTransformer`, bir vuruyu ancak sonraki R tepesini görünce üretebilir. Bu yüzden ilaç
  etkinken `samples` mesajları ~63 ms'de bir 32–64 örnek yerine, 500–750 ms'de bir ~300 örneklik
  (tam bir vuru) paketler hâlinde gelir.
- `web/app.js` `frame()` düzenli akış varsayıyordu: tampondaki fazla veri
  `fs·max(0,6; 0,15·hız)` eşiğini aşınca ekran başını en sona atlatıyordu. Veri bitince de duruyordu.

**Düzeltme (yalnızca `web/app.js`; sunucu değişmedi):**
- Ekran için uyarlanır oynatma tamponu (jitter buffer) eklendi.
- Ekran başı, son veriden `ld = max(0,15 sn·hız, 1,25 × son paket büyüklüğü)` kadar geride sabit
  hızla ilerler. Paket büyüklüğü `S.burst` ile izlenir: yavaş sönen tepe, mesaj başına ×0,98.
- Gecikme hedeften saparsa hız yalnızca ±%8 ayarlanır.
- Sert atlama sadece gerçek kopuklukta yapılır (gecikme > ld + max(1 sn, 0,3 sn·hız); ör. zamana
  atlama, arka planda kalan sekme).
- Yan etki: ilaç etkinken ekran ~1 vuru (~1,2 sn) geride çizer. İlaçsız akışta gecikme eskisi gibi
  ~0,25 sn.

**Doğrulama:** Sunucudan kaydedilen gerçek mesaj geliş izleri (I61; 1x/2x/10x; ilaçlı/ilaçsız) üzerinde
eski ve yeni `frame()` mantığı 60 kare/sn'de birebir canlandırıldı:

| İz | Eski: sıçrama / duran kare | Yeni: sıçrama / duran kare |
|---|---|---|
| 1x ilaçlı | 4 / %89 | 0 / %0 |
| 2x ilaçlı | 9 / %79 | 0 / %0 |
| 10x ilaçlı, tüm ilaçsız izler | 0 / ~%5 | 0 / ~%5 |

**Not (tekrar etmek isteyenler için):** Tarayıcı ölçümü, önizleme paneli arka plandayken güvenilir
değildir. `requestAnimationFrame` kısılır; bu oturumda 6 sn'de yalnızca 20 kare çizildi. Bu yüzden
canlandırma kullanıldı. `web/index.html` → `?v=5`.

## 9. Projeye özel CLAUDE.md (2026-12-24)

- **Yeni dosya:** proje kökünde `CLAUDE.md` (komutlar, veri/yapılandırma, mimari, bozulmaması gereken
  kurallar). §5 madde 5 ve §7.6 madde 5'in CLAUDE.md kısmı tamamlandı; ayrı git deposu hâlâ açık iş.
  Uygulama kodu değişmedi.
- **Bu makinedeki ortam §0'daki tablodan farklı:** PostgreSQL 19 kurulu ve çalışıyor (sunucu
  PostgreSQL+pgvector ile açılıyor); PTB-XL sürümü 1.0.1; `ecgcipa/` var; `ecgrdvq-1.0.0/` yok.
- **Testler (`CT_DB_ENABLED=0`):** 16 geçti, 3 hata. Hatalar, `table` fixture'ını kullanan ilaç
  testlerinde: ham ECGRDVQ CSV dosyası bu makinede olmadığından `FileNotFoundError`. Veritabanı
  açıkken testler çalıştırılmadı.
- İki test dosyası ayrı süreçlerde aynı anda çalıştırılabilir (~2 dk yerine ~1 dk, aynı sonuç).

## 10. Eksik gereksinimlerin tamamlanması: VTYS katmanı, giriş, entegrasyonlar, sayfalı arayüz (2026-12-24)

> Bu bölüm, gereksinim raporundaki (`Vyts_Gereksinim_Raporu(10).docx`) gerçeklenmemiş maddelerin
> tamamlanmasını anlatır. Ayrıntılı belgeler: `docs/VERI_YAPISI.md`, `docs/SORGULAR.md`,
> `docs/VTYS_HATA_YONETIMI.md`, `docs/ARAYUZ.md`, `docs/ENTEGRASYONLAR.md`.

### 10.1 Kullanıcı kararları (bu oturumda soruldu)
- **Milvus karşılaştırması (FG-14, FOG-03/05/06): kapsam dışı bırakıldı** – dokunulmadı.
- **E-posta/SMS: gerçek SMTP.** Kimlik bilgileri yalnızca `.env`'de; kodda, logda, dokümanda yok.
- **Arayüz: tek sunucu, üst menüden geçilen sayfalar** (akış ve WebSocket sayfa değişiminde kopmaz).
- **3B kalp (FG-26) ve yedekleme/geri yükleme (FOG-07, VTG-27) kapsama alındı.**

### 10.2 Veri tabanı katmanı
- DDL `repository.py` içinden `cardiac_twin/sql/*.sql` dosyalarına taşındı: `01_cekirdek` (mevcut 10
  tablo, davranış değişmedi), `02_ilac`, `03_kullanici`, `04_fonksiyon`, `05_tetikleyici`, `06_sorgu`.
  `Repository.connect()` eksik nesne görürse şemayı sessizce tamamlar (eski veri tabanları için).
- **Yeni tablolar:** `ilac`, `ilac_etki` (VTG-19/20), `ilac_senaryosu`, `senaryo_parca`, `hekim_karari`
  (VTG-21/22/23/30), `rol`, `kullanici`, `iptal_token` (VTG-28), `bildirim`, `yukleme_raporu`,
  `sistem_ayari` (FG-32/34/35).
- **Saklı yordamlar (7):** `sp_canli_parca_kaydet` (parça+vektör tek işlemde – K-05/VTG-06),
  `sp_benzer_vaka_ara`, `sp_senaryo_baslat/bitir`, `sp_hekim_karari_kaydet`, `sp_kullanici_olustur`,
  `fn_ayar_sayi`. Hepsinde `EXCEPTION` bloğu ve Türkçe `RAISE EXCEPTION` mesajı var.
- **Tetikleyiciler (5):** `trg_parca_qt_uyari` (QTcF sınırı aşılınca otomatik uyarı – VTG-24/FG-46),
  `trg_hasta_dogrula` (VTG-10/11), `trg_karar_etiket` (etiketsiz/etiketli – VTG-23),
  `trg_denetim_kullanici`, `trg_ayar_denetim` (FG-33).
- **Hata yönetimi:** `cardiac_twin/db_errors.py` SQLSTATE → Türkçe mesaj + HTTP durumu, hatayı
  `denetim_kaydi`'na yazar (FOG-11/12). Tüm yeni uç noktalar bu çeviriciden geçiyor.
- **Karmaşık sorgular (4):** `fn_benzer_vaka_dagilim` (hibrit kNN + JOIN + pencere fonksiyonları),
  `fn_senaryo_zaman_serisi` (LAG + hareketli ortalama), `vw_gunluk_kullanim` (FILTER + date_trunc),
  `vw_risk_panosu` (LATERAL). Arayüz SQL tanımlarını veri tabanından okuyup gösteriyor.
  Risk panosu ilk hâlinde 573 ms sürüyordu; `uyari` tablosunu önce gruplayan CTE ile **16 ms**'ye indi.

### 10.3 Uygulama tarafı
- `pipeline.py`: senaryo başlatma/bitirme ve her parça (hedef ↔ ölçülen + Δz) artık veri tabanına
  yazılıyor; kritik uyarılarda bildirim üretiliyor. Senaryolar süreç kapansa da kalıyor (VTG-21).
- **Yeni modüller:** `auth.py` (bcrypt + kendi HS256 JWT'miz, 30 dk işlemsizlik, jti iptali),
  `bildirim.py` (SMTP + HTTP SMS geçidi, tekrar bastırma, giden kutusu),
  `disa_aktarma.py` (JSON/XML/CSV + bağımlılıksız asgari XLSX yazıcı, içe aktarma doğrulaması),
  `db_errors.py`.
- `server.py`: `KimlikMiddleware` + 20 yeni uç nokta (auth, karar, senaryolar, sorgu, export,
  bildirim, admin, hata demosu, yedek). `_clean` artık `datetime`/`Decimal` de dönüştürüyor.
- **Yeni betikler:** `ilaclari_yukle`, `kullanici_olustur` (parolayı `getpass` ile sorar),
  `sertifika_olustur` (HTTPS – FOG-14), `yedek_al_geri_yukle` (FOG-07/VTG-27).
- `run.py --auth-kapali` geliştirme kipi; `.claude/launch.json` önizlemede bunu kullanıyor.
- **Yeni Python bağımlılığı yok** (bcrypt ve cryptography zaten kuruluydu). Tek yeni dosya
  `web/vendor/three.module.js` (r169, MIT, lisansıyla birlikte).

### 10.4 Arayüz
Tek sayfalık 14 panel, üst menülü **9 sayfaya** bölündü (`web/pages/*.js` + çekirdek `web/app.js`):
EKG monitörü, İlaç simülasyonu, Benzer vakalar, Olaylar ve uyarılar, Sorgular, 3B kalp,
Doğrulama ve performans, Yönetim, Giriş. WebSocket ve akış sayfa değişiminde kopmuyor; yalnızca
görünen sayfanın canvas'ı çiziliyor. `?v=6`. Ekran görüntüleri: `docs/img/`.
**3B kalp (FG-26):** Three.js ile prosedürel kalp; her R tepesinde kasılıyor, ritim/ilaç durumuna göre
renk değiştiriyor.

### 10.5 Ölçülen sonuçlar (2026-12-24, bu makine)
| Konu | Sonuç |
|---|---|
| Testler | `test_system` 12/12, `test_drug_simulation` 4 geçti + **3 hata** (ECGRDVQ ham verisi yok – mevcut durum), `test_vtys` 7/7, `test_entegrasyon` 9/9 |
| Canlı oturum (I30, 10x) | QRS Se/+P %100 / %99.63, V Se/+P %96.7 / %98.3, HR MAE 2.28/dk, parça işleme p50/p95 78.9 / 103.2 ms (bütçe 1000 ms) |
| İlaç senaryosu (I61 + dofetilid) | 56 parça, ort. hata **7.5 ms**, en yüksek ölçülen ΔQTcF 80.4 ms; DB'de 56 `senaryo_parca` satırı ve 56 Δz vektörü |
| Karmaşık sorgular | S1 17–31 ms, S2 21 ms, S3 3.5 ms, S4 16 ms |
| Dışa aktarma | JSON/XML/CSV/XLSX dördü de üretildi; XLSX arşivi `zipfile` ile sınandı |
| Yedekleme | 4.13 MB, 1.4 sn, 21 tablo doğrulandı, **fark yok** |

### 10.6 Açık işler
1. Gerçek geri yükleme testi için `CREATE DATABASE kalp_dijital_ikiz_test OWNER cardiac_twin;`
   (proje kullanıcısında `CREATEDB` yetkisi yok).
2. ECGRDVQ ham veri seti bu makinede yok; 3 ilaç testi ve `extract_ecgrdvq_features` çalışmıyor.
3. QT ölçümündeki sistematik sapma (−15 ms) ve bazı kayıtlardaki T sonu kararsızlığı (§7.6).
4. FG-14 / FOG-03/05/06 (Milvus karşılaştırması) kullanıcı kararıyla kapsam dışı.
5. Proje için ayrı git deposu hâlâ açık.

## 11. PostgreSQL'in yönetici yetkisi olmadan kurulması ve arşiv yükleme düzeltmesi (2026-12-24, ikinci makine)

- **Kurulum:** PostgreSQL 19.0 (EDB `postgresql-19.0-2-windows-x64-binaries.zip`) `%USERPROFILE%\PostgreSQL\19`
  altına açıldı; veri dizini `data/`. pgvector 0.8.7 dosyaları `tools/pgvector-0.8.7`'den kopyalandı.
  Yalnızca `localhost` dinlenir. `postgres` hesabı Windows oturumuyla (SSPI) açılır, parolası yoktur;
  `cardiac_twin` `.env`'deki parolayla (SCRAM) bağlanır. Yerel ayar `C.UTF-8`.
- **Başlatma:** Windows hizmeti DEĞİLDİR; bilgisayar yeniden açılınca elle başlatılır:
  `powershell -ExecutionPolicy Bypass -File tools\postgres_baslat.ps1` (durdurma: `-Durdur`).
- **Hata düzeltmesi (`scripts/build_archive.py`):** Öznitelik tablosu PTB-XL 1.0.1'den (21.837 kayıt) üretilmişti;
  1.0.3'te çıkarılmış 38 mükerrer kayıt yüzünden betik `KeyError` ile duruyordu. Bu kayıtlar artık atlanıyor
  (bellek içi yedekle aynı kural).
- **Ölçülen:** 21.799 vektör; HNSW recall@10 0,9999; p50 3,6 ms / p95 7,2 ms; üst sınıf precision@10 0,6474
  (değişmedi); düşük benzerlik eşiği 0,6013 → 0,6014.
- **Eksik Python paketleri:** `bcrypt` (parolalı giriş) ve `httpx2` (Starlette 1.10 test istemcisi) kuruldu, README kurulum
  komutuna eklendi. `test_entegrasyon` 9/9, `test_vtys` 7/7.
- **Verisetleri** proje köküne klasör bağlantısı (junction) olarak eklendi; `Remove-Item -Recurse` ile silinmemeli.

## 12. Yeni kalp modeli denemesi ve tek ekranlık arayüz tasarımı (2026-12-24)

- **Sorun:** `web/pages/kalp3b.js` kasılmayı mesajın geliş anında başlatıyor ve toplu gelen vurulardan yalnızca
  sonuncusunu kullanıyor. I36'da 39 vurunun 10'u, I01 10x'te 96 vurunun 19'u ekranda hiç görünmüyordu.
- **Deneme (geçici):** `web/deneme/kalp.html` (`/static/deneme/kalp.html`). İskeletli model `web/vendor/kalp.glb`,
  Three.js r169 `GLTFLoader` ve `BufferGeometryUtils` (MIT). Kalp ve EKG tek saati (`bas`) okur; ekran 1x'te ~1,3 sn geriden gelir.
- **Ölçülen:** atlanan vuru I01 1x 0/18, I36 1x 0/32, I42 1x 0/12, I01 10x 0/112; aralık hatası ortancası 4-7 ms;
  kasılma EKG kaleminden en çok 17 ms sonra. İlaç senaryosuyla henüz denenmedi.
- **Karar:** Kullanıcı kalbi ve hareketini bu haliyle onayladı (güçlendirme yok). Asıl arayüz değişmedi.
- **Tasarım:** `docs/superpowers/specs/2026-12-24-tek-ekran-arayuz-design.md` (onay bekliyor).

## 13. Tek ekranlık arayüz (2026-12-24)

§12'deki tasarım kullanıcı onayıyla uygulandı. İzleyici kitlesi hekim değil, bilgisayar mühendisliği sınıfı ve hocası.
**Yapılmayan:** ilaç simülasyonunun akışı; kullanıcı en sona bıraktı, eski sayfa Teknik altında çalışıyor.

- **Yeni:** `web/pages/ana.js`, `web/pages/kaynaklar.js`, `web/kalp.js`, `web/ekg.js`, `web/sozluk.json`, `web/sozluk.js`,
  `tests/test_sozluk.py`, `scripts/kalp_modeli_hazirla.py` (`kalp.glb` 17,4 MB, `kalp-web.glb` 2,9 MB), Hasköy yazı tipi (SIL OFL 1.1).
- **Yeniden yazılan:** `web/app.js`, `web/index.html`, `web/style.css`; teknik sayfalar yeni biçime geçirildi. Sunucu, veri
  tabanı ve sinyal işleme değişmedi.
- **Silinen:** `web/pages/monitor.js`, `vakalar.js`, `kalp3b.js`, `web/deneme/`. Yedek: `backups/web-eski-arayuz-2026-12-24.zip`
  (`kalp.glb` ve `sozluk.json` hariç). Eski ekran görüntüleri `docs/img/eski-arayuz/`.
- **Sözlük:** her tanı, ritim, olay ve kayıt için "sade cümle + tıptaki adı". Yeni bir olay türü sözlüğe eklenmezse test
  kırılır. Metinleri **bir hekim gözden geçirmedi**.

Ölçülen (yeni ekran, bu makine; "kalem farkı" kasılmanın EKG kaleminden en çok ne kadar sonra başladığıdır):

| Kayıt | Vuru | Atlanan | Kalem farkı (en çok) | Aralık hatası p50 / p95 |
|---|---|---|---|---|
| I01 1x | 16 | 0 | 16 ms | 5 / 10 ms |
| I36 1x | 27 | 0 | 17 ms | 3 / 13 ms |
| I01 10x | 112 | 0 | 17 ms | 6 / 12 ms |
| I01 1x, Dofetilid | 17 | 0 | 14 ms | 15 / 61 ms |

- İlaçlı akışta vurular toplu geldiği için ekran 2,3 sn geriden gelir (ilaçsız 1,3 sn).
- Ana ekran 1280x720, 1440x900 ve 1920x1080'de kaydırmasız sığıyor; 390 px genişlikte alt alta diziliyor.
- Testler: sistem 12, ilaç 7, VTYS 7, entegrasyon 9, sözlük 7; hepsi geçti. Giriş açık ve veri tabanı kapalı kipler tarayıcıda denendi.
- Açılıştan sonraki ilk vektör araması soğuk başlangıç yüzünden yavaş (81-97 ms), sonrakiler 3-7 ms.

## 14. İlaç simülasyonunun incelenmesi ve ölçülmesi (2026-12-24)

Kod değişmedi (yalnızca `drug_simulation.py` başlığındaki "T-P en az 80 ms" ifadesi `min_tp_ms`=40 ms ile
uyumlu hâle getirildi). Amaç: mevcut davranışı ölçmek.

**Açık döngü denetimi** (`scratchpad/ilac_acik_dongu.py`, canlı hat yok; sabit hedef etki uygulanıp giriş ve
çıkış aynı `analyze_segment` ile ölçülür) – uygulanan etkinin ne kadarı geri okunuyor:

| Kayıt | +20 ms | +40 ms | +80 ms | ΔHR +10/dk | Not |
|---|---|---|---|---|---|
| I61 | −0,5 | −2,1 | −6,2 | hata 0,0 | temiz |
| I15 | −0,1 | +0,1 | −1,2 | hata −1,2 | temiz |
| I01 | −0,4 | −1,3 | −4,8 | hata +1,4 | 21/187 vuruda T-P kırpıldı |
| I12 | −2,5 | −5,2 | −8,2 | **+260,5** | QT ölçümü iki kararlı değer arasında gidip geliyor |
| I42 | −20,1 | −40,1 | −82,3 | **+130,9** | bazal QTcF 616 ms; esnetme yerleşmiyor, etki uygulanamıyor |

- Etki 0 iken çıkış girişle bit bit aynı (testte de var). Uygulanan QT etkisinin **≈ %92'si** geri okunuyor;
  eksik kalan kısım, esnetmenin T sonunu `bazal QTcF · ∛RR` varsayımına göre konumlandırmasından geliyor.
- ΔHR etkisi RR üzerinden doğru uygulanıyor (hata ≤ 1,4/dk); QTcF, hız düzeltmesi sayesinde sabit kalıyor.
- **Zayıf nokta:** kalp hızı artınca T-P aralığı kısalır; T sonu ile sonraki P dalgası yaklaşınca sınır
  belirleyici bazı kayıtlarda T sonunu geç işaretliyor ve ölçülen QTcF 200 ms'den fazla sıçrıyor
  (I12'de ΔHR ≥ +5/dk: T-sonu–R arası 343 → 85 ms, QT 378 → 603 ms). Kinidin (HR'yi artıran ilaç) bu yüzden
  en kötü sonuçları veriyor.

**Uçtan uca doğrulama** (`py -3.13 -m scripts.validate_drug_sim`, bu makine, 5 ilaç × 6 kayıt, 8 ilaç saati):
ham MAE 14,8 ms, plasebo eşleştirmeli 12,0 ms. Kayıt bazında: I61 2,4–4,3 ms, I59 3,8–5,0, I15 6,1–13,9,
I60 9,7–14,4, **I12 17,5–93,3** (kinidinde ölçülen ΔQTcF 139 ms). I24'te senaryo reddedildi. Ölçüt sonuçları:
plasebo ≤5 ms 4/5, ham MAE ≤10 ms 15/25, eşleştirilmiş ≤10 ms 16/20, tepe ±1 sa 8/10, QRS Se/+P ≥%99 16/25,
V oranı ±5 puan 25/25. Hataların kaynağı dönüştürücü değil, QT ölçümünün kendisi: ECGCIPA'ya karşı
QTcF MAE 13,2 ms, uyum sınırları ±75 ms (`data/validation_measurements.json`).

**Canlı akışta** (I61, 10x, dofetilid, 91 parça): MAE 4,5 ms, en yüksek ölçülen ΔQTcF 71,4 ms (hedef tepe 79),
752/754 vuru esnetildi. Senaryo reddi arayüzde Türkçe mesajla çalışıyor (I42: "Bazal QTcF ölçümü kararsız…").

**Kaç kayıtta çalışır:** 75 INCART kaydının **54'ünde** senaryo başlatılabiliyor (bazal QTcF yayılımı ≤ 50 ms).
Reddedilen 21 kaydın arasında sunum listesindeki I42 ve I36 da var.

**Benzer ilaç yanıtı araması** (`data/drug_response_calibration.json`): ilaç isabeti @10 = %39 (rastgele %20),
güçlü etkide %49. Yani "hangi ilaç" tahmini zayıf; ΔΔQTcF tahmini daha iyi (r = 0,77, MAE 8,4 ms).

## 15. İlaç simülasyonu: doğruluk düzeltmeleri ve ana ekran arayüzü (2026-12-25)

Tasarım: `docs/superpowers/specs/2026-12-24-ilac-simulasyonu-design.md`. §14'teki ölçümlerin üzerine kuruldu.
Sinyal işleme, ölçekleyici ve vektör arşivleri değişmedi.

### 15.1 Üç düzeltme

1. **Kalibrasyon katsayısı** (`settings.drug.gain` = 1,07). Esnetilen T dalgasının sonunu sınır belirleyici
   biraz erken işaretlediği için uygulanan etkinin ~%7'si ölçümde kayboluyordu. `effect_at` hedefi
   (karşılaştırma değeri) verir, `applied_effect_at` sinyale uygulanan değeri; ikisi karıştırılmamalı.
2. **Ölçüm sıçraması filtresi.** 10 saniyede QTcF'nin 100 ms'den fazla sıçraması fizyolojik değil;
   o parça `measurement_outlier` işaretlenir, hedef–ölçülen hatasına ve yazılı sonuca katılmaz (sinyal ve
   ikiz değişmez). I12'de 12 parçanın birinde QTcF 712 ms okunuyordu; eski kodda bu doğrudan hataya giriyordu.
3. **Bazal kapısı.** Pencere 6 parçadan 12 parçaya (2 dk) çıktı; en az 5 ölçülmüş parça, en çok 1 sıçrama,
   kabul edilenlerin yayılımı ≤ 50 ms. Reddedilen kayıtta arayüz sebebi Türkçe yazar.
4. **"Esnetmeye yer var mı" kapısı.** Nabız çok hızlıysa T dalgasının sonu ile sonraki atım arasında pay
   kalmaz ve dönüştürücü vuruları atlar. I36'da 300. saniyede (dakikada 167 atım) 598 vurunun 587'si
   atlanıyordu ama ekranda ΔQTcF +90…+112 ms yazıyordu (hedef 57). Artık senaryo baştan reddediliyor:
   `qt0 ≥ RR − p_guard − 20 ms + qrs_onset` ise "bu hastanın nabzı şu an çok hızlı" denir.

**Denendi ve geri alındı – kapalı döngü:** uygulanan etkiyi her parçada ölçülen sonuca göre düzelten
geri besleme yazıldı, ölçüldü, kaldırıldı. 3 kayıt × 2 ilaçta ortalama MAE: sabit katsayı **5,17 ms**,
k = 0,2 ile 5,73 ms, k = 0,35 ile 6,9 ms. Düzeltilmesi gereken eksiklik kayıttan kayıta çok değişmediği
için geri besleme yalnızca ölçüm gürültüsünü kovalıyor.

### 15.2 Ölçülen sonuç (`py -3.13 -m scripts.validate_drug_sim`, 5 ilaç × 6 kayıt, 8 ilaç saati)

| | önce (§14) | sonra |
|---|---|---|
| Ham MAE (ortalama) | 14,83 ms | **6,18 ms** |
| Plasebo eşleştirmeli MAE | 11,97 ms | **3,75 ms** |
| Plasebo ≤ 5 ms | 4/5 | **5/5** |
| Ham MAE ≤ 10 ms | 15/25 | **21/25** |
| Eşleştirilmiş MAE ≤ 10 ms | 16/20 | **20/20** |
| Tepe zamanı ±1 saat | 8/10 | **10/10** |
| V oranı ±5 puan | 25/25 | 25/25 |

Kayıt bazında ham MAE: I61 2,4–2,9 · I59 3,7–5,3 · I12 4,9–6,0 · I15 6,3–8,9 · I60 9,7–12,8. Kalan tek
başarısız kayıt I60; **plasebosu bile 9,7 ms**, yani kaydın kendi QT ölçümü kayıyor, simülasyon değil.
QRS Se/+P ≥ %99 ölçütü 16/25: I12 ve I60 ilaçsız hâlde de bu eşiğin altında (I12 +P %98,4), yani
anotasyon tarafında eski bir sınır; sinyale uygulanan etkiyle ilgisi yok.

Canlı akışta (I61, 10x, dofetilid, tarayıcıda): ölçülen tepe **+77 ms**, beklenen 78; 24/24 parça ölçüldü.

### 15.3 Ana ekran arayüzü

- Üst çubukta **"İlaç ver"**: beş ilaç sade açıklamalarıyla; etki süresi seçilir (1 ilaç saati = 30/60/120 sn,
  varsayılan 60 sn → en güçlü etki 2,5 dakikada).
- EKG'nin üstünde **ilerleme şeridi**: geçen ilaç saati, tepeye kalan süre (ilaç saati + ekran saniyesi),
  ilerleme çubuğu, toparlanma süresinin bazale göre durumu, "Sonucu göster" ve "İlacı durdur".
- Tepe etkide **yazılı sonuç** kendiliğinden açılır (sonra da açılabilir): ölçülen ve beklenen değişim,
  kalp hızı, güvenli sınır, ölçülemeyen parça sayısı, kalibrasyon katsayısı ve "bu bir simülasyondur".
- Yeni/değişen dosyalar: `web/pages/ana.js`, `web/style.css`, `web/index.html` (`?v=19`), `web/sozluk.json`
  (+`ilac` bölümü), `web/sozluk.js`; arka uçta `cardiac_twin/{config,drug_simulation,pipeline}.py`.
  Teknik sayfadaki ilaç ekranı (grafik, benzer yanıtlar, hekim kararı) olduğu gibi duruyor.
- Testler: `test_applied_effect_is_calibrated`, `test_unstable_record_is_refused`,
  `test_her_ilacin_sade_aciklamasi_var` eklendi; uçtan uca testin eşiği MAE ≤ 7 ms, tepe ≥ 65 ms'e çekildi.

### 15.4 Bilinen sınırlar

- Kalibrasyon katsayısı beş kayıtta ölçüldü; başka kayıtlarda uygulanan etki ±%5 sapabilir.
- Hastanın kendi QT kaymasını simülasyon düzeltemez (I60 örneği).
- Uygunluk **zamana bağlıdır**: kayıt başındaki 2 dakikaya bakıldığında 75 kaydın 47'si uygun (I61, I01, I12
  dahil; I42 ve I36 değil). Başka bir saniyeden başlanırsa sonuç değişebilir; kapı o anki ölçüme bakar.
- İlaç yanıtı benzerlik araması değişmedi: ilaç isabeti @10 hâlâ %39 (rastgele %20).

## 16. ER diyagramının veri tabanıyla eşitlenmesi (2026-12-25)

- **Sorun:** Rapordaki ER diyagramı elle çizilmişti ve geride kalmıştı: 15 tablo gösteriyordu (5'i "planlanan"),
  veri tabanında 21 tablo var; iki tablonun adı ve iki ilişki de farklıydı.
- **Yeni:** `scripts/er_diyagrami.py`, diyagramı canlı veri tabanından üretir (`docs/img/er-diyagrami.png`).
  Yeni bir tablo eklenirse `YERLESIM`'e yeri yazılmalıdır; yazılmazsa betik hata verir.
- **Denetim:** `--denetle` ve `test_er_diyagrami_guncel`, PNG'nin içindeki şema bilgisini veri tabanıyla karşılaştırır.
- `docs/VERI_YAPISI.md` §2: metin şeması yerine diyagram, ilişki listesi ve ilk diyagrama göre farklar.
- `Vyts_Gereksinim_Raporu(10)-ER-guncel.docx`: raporun yalnızca Şekil 1'i değiştirilmiş kopyası; asıl dosya aynı.
- Veri tabanı şeması değişmedi. Diyagram için `matplotlib` ve `pillow` gerekir (README kurulum komutuna eklendi).

## 17. Üç katmanlı hata yönetimi, dört kusur düzeltmesi ve organ incelemesi (2026-12-25)

Hocanın gereksinim listesi madde madde denendi; bulunan dört kusur düzeltildi ve "error handling"
veri tabanı / uygulama / arayüz katmanlarının üçünde de tamamlandı. **Veri tabanı şeması (tablolar,
sütunlar, ilişkiler) değişmedi** — ER diyagramı aynı kalır; yalnızca bir tetikleyici ve bir görünüm
tanımı eklendi/değişti.

### 17.1 Düzeltilen dört kusur

| # | Kusur | Düzeltme | Test |
|---|---|---|---|
| 1 | S3 görünümündeki `benzerlik_sorgusu` her zaman 0'dı: yalnızca `islem='benzer_vaka_sorgu'` sayılıyordu, o kaydı ise `sp_benzer_vaka_ara(p_denetim=TRUE)` yazar ve uygulama hiç öyle çağırmaz | Görünüm arayüzden çalıştırılan hibrit sorguyu da sayıyor (`karmasik_sorgu` + `detay->>'kod'`) | `test_gunluk_kullanim_gorunumu_benzerlik_sorgusunu_sayar` |
| 2 | S2 demosunda senaryo kodu boş bırakılınca en son senaryo seçiliyordu; bu, parçasız (boş tablo) veya ölçümü kötü bir senaryo olabiliyordu | `Repository.senaryolar(..., en_az_parca=1)`; sunucu parçası olan en son senaryoyu seçer, arayüzde serbest metin yerine parça sayılı **açılır liste** | `test_bos_senaryo_varsayilan_zaman_serisi_olarak_secilmez` |
| 3 | İçe aktarma raporunda `yuklenen`/`atlanan` hep 0 kalıyordu; ayrıca içe aktarılan tablo simülasyonda kullanılmıyordu (dosya önbelleği okunuyordu) | `yukleme_bitir` sayıları da yazıyor; içe aktarma bitince `drug_effects.tabloyu_vt_den_tazele()` tabloyu `ilac`/`ilac_etki`'den yeniden kuruyor | `test_ice_aktarma_raporu_yuklenen_sayisini_yazar`, `test_ice_aktarilan_ilac_simulasyonda_kullanilir` |
| 4 | "Geçersiz yaş (CHECK)" düğmesi aslında CHECK kısıtına değil, ondan önce çalışan `trg_hasta_dogrula` tetikleyicisine takılıyordu (iki düğme aynı yolu gösteriyordu) | CHECK düğmesi artık `boy_cm` kısıtını deniyor (`23514`), tetikleyici düğmesi yaşı (`P0001`) | `test_hata_demo_check_kisiti_dondurur` |

### 17.2 Veri tabanı katmanı

- **Yeni tetikleyici `trg_ayar_dogrula`** (`sistem_ayari`, BEFORE INSERT/UPDATE): sayısal ayara metin
  veya aralık dışı değer yazılamaz (`qtc_limit_ms` 300–700, `hnsw_ef_search` 10–1000). Daha önce
  metin yazılabiliyordu; `fn_ayar_sayi` bozuk değerde sessizce varsayılana düştüğü için yöneticinin
  girdiği değerin yok sayıldığı hiçbir yerde görünmüyordu. (Bu kusuru, testin ilk kırmızı turunda
  `qtc_limit_ms` gerçekten `beş yüz` olarak yazılınca fark ettik; değer 500'e geri alındı.)
- `sp_senaryo_bitir`'e EXCEPTION bloğu (CHECK ve JSON dönüşüm hataları Türkçeleşiyor).
- Denetim yazan iki tetikleyici (`trgf_denetim_kullanici`, `trgf_ayar_denetim`) artık hatayı yutup
  `RAISE WARNING` veriyor: denetim kaydı yazılamazsa hesap/ayar işlemi engellenmiyor. İş kuralı
  uygulayan tetikleyiciler hata yutmuyor.
- Nesne sayısı: **7 saklı yordam/fonksiyon + 6 tetikleyici + 2 görünüm**.
- `_semayi_dogrula`, yeni tetikleyiciyi de arar; eski veri tabanı açılışta kendini günceller.

### 17.3 Uygulama katmanı

- **`HataMiddleware`** (en dıştaki ara katman): her istek artık Türkçe JSON ile sonuçlanır.
  Bozuk istek gövdesi `400`, veri tabanı hatası çevrilmiş mesaj, beklenmeyen hata `500` +
  **8 karakterlik izleme numarası**; ayrıntı yalnızca log'da ve `denetim_kaydi`'nda
  (`islem='uygulama_hatasi'`). 404/405/401/403 de JSON döner (`http_hatasi`).
- `_body` bozuk JSON'u sessizce `{}` saymıyor; `IstekHatasi` fırlatıyor.
- Yönetim sayfasına uygulama katmanı demosu (bozuk gövde, beklenmeyen hata, bilinmeyen adres).

### 17.4 Arayüz katmanı

- `window.onerror` + `unhandledrejection` → üst şeritte Türkçe uyarı (önceden yalnızca konsola
  yazılıyordu); sayfa çizim hatasında "Sayfa açılamadı" kutusu; WebSocket mesajı `try/catch` içinde.
- `api()` hata mesajına izleme numarasını ekliyor; okunamayan yanıt da yakalanıyor.
- Ayar formu, tetikleyicinin Türkçe mesajını alanın yanında gösteriyor ("Hata" yazısı yerine).
- Yönetim sayfasındaki demo üç başlığa ayrıldı: veri tabanı (6 düğme), uygulama (3), arayüz (2).
- Tüm web dosyalarında `?v=19` → `?v=20`.

### 17.5 Organ düzeyinde açık kaynak inceleme

Yeni belge: **`docs/ORGAN_DIJITAL_IKIZ.md`** — openCARP (Academic Public License 1.1), Chaste (BSD),
SimVascular (BSD), Pulse Physiology Engine (Apache-2.0), The Virtual Brain (GPLv3), OpenCOR/CellML
(Apache-2.0); hangisi ne yapar, neden bu projede kullanılmadı (hepsi fizik tabanlı benzetim, hasta-özel
parametre kestirimi ve küme hesabı ister; bu sistemin 10 sn'lik parça için 1 sn bütçesi var) ve
gelecek iş olarak nerede kullanılabilirler. Özeti arayüzde **Kaynaklar** sayfasına da eklendi.

### 17.6 Hâlâ eksik / bilinen durum

- **OAuth (sosyal medya ile giriş) ve e-posta/SMS gönderimi** bu turda ele alınmadı (kullanıcı
  kapsam dışı bıraktı). E-posta altyapısı hazır, `.env` ayarı yok: bildirimler giden kutusunda
  `yapilandirilmamis` durumunda bekliyor.
- Canlı veri kaynağı yok; akış INCART dosyalarının yeniden oynatılmasıdır (`/api/status` bunu yazar).
- S2'nin varsayılanı hâlâ "en son ölçümlü senaryo"dur; ölçüm kalitesine göre seçim yapılmaz —
  sunumda listeden iyi bir senaryo seçilmelidir (ör. `S3-I61-dofetilid`, ortalama hata 4,5 ms).

## 18. Google ile giriş (OAuth 2.0 + OpenID Connect) (2026-12-25)

§17.6'da kapsam dışı bırakılan OAuth eklendi. Akış, hesap kuralları ve kurulum: `docs/ENTEGRASYONLAR.md` §1.

- **`cardiac_twin/google_giris.py`** (yeni): yetkilendirme kodu akışı + PKCE, state/nonce, RS256 kimlik belirteci
  doğrulaması. Yeni paket yok; `cryptography` zaten sertifika betiğinde kullanılıyordu, README'ye eklendi.
- **Veri tabanı:** `kullanici.google_sub` sütunu ve `sp_google_giris` yordamı. Eski veri tabanı açılışta kendini
  günceller. ER diyagramı yeniden üretildi (194 sütun); `.docx` içindeki kopya güncellenmedi.
- **Sunucu:** `/api/auth/google/basla` ve `/callback`. `KimlikMiddleware` artık giriş/çıkış yanıtının yazdığı
  oturum çerezini eski oturumla ezmiyor.
- **Arayüz:** giriş ekranında düğme (yalnızca `.env` ayarlıysa) ve hata açıklamaları; `?v=20` → `?v=21`.
- **Kararlar:** Google ile kendiliğinden hesap açılmaz; ilk bağlanma yalnızca gmail.com/Workspace adresiyle.
- **Test:** `tests/test_google_giris.py` (20 test, sahte sağlayıcı).
- **Gerçek deneme (2026-12-25):** gerçek Google hesabıyla iki giriş başarılı; ilki hesabı bağladı, ikincisi `google_sub` ile buldu.

## 19. Uyarı e-postası oturum sahibine gider (2026-12-25)

Önceden alıcı yalnızca `.env`'deki sabit adresti. Kurallar: `docs/ENTEGRASYONLAR.md` §2.

- **`bildirim.py`:** `sahip` ve `sahip_ayarla`. Tekrar bastırma artık alıcıya özel; 20 ileti sınırı sunucu
  ömrü yerine izlem başına sayılıyor. `eposta_hazir` için `CT_BILDIRIM_ALICI` gerekmiyor.
- **`server.py`:** yükleme/başlatma/sıfırlama sahibi belirler; çıkışta ve sahip bağlı değilken devredilir.
  Yönetim sayfasındaki test iletisi, düğmeye basan yöneticinin adresine gider.
- **Arayüz:** alıcı satırı oturum sahibini gösterir; `?v=21` → `?v=22`.
- **Test:** `tests/test_bildirim.py` (7 test, sahte SMTP). I08 kaydının gerçek akışında 3 uyarı sahte SMTP'ye ulaştı.
- **Açık iş:** `.env`'de SMTP ayarı yok, gerçek e-posta gönderilmedi. Tetikleyicinin yazdığı QTc uyarısı
  (`kaynak='tetikleyici'`) e-posta üretmez.

## 20. README'de hızlı giriş hesabı (2026-12-26)

- Kullanıcının isteğiyle README'ye tanıtım amaçlı yönetici hesabı yazıldı ("parola dokümana yazılmaz"
  kuralının bilinçli istisnası). Proje yerel makine dışında yayımlanacaksa şifre değiştirilmeli.
- Bu hesaba e-posta gönderilmez: `CT_BILDIRIM_HARIC` (varsayılan `admin@gmail.com`), süzme `kuyruga_al` içinde.
  Arayüzde "gönderim kapalı" yazar; `?v=22` → `?v=23`.

## 21. Projeyi indiren kişi admin ile girebilsin (2026-12-26)

Depoda `.env` ve veri tabanı olmadığından giriş 503 veriyordu.

- **`auth.py` / `server.py`:** veri tabanı yokken README'deki hesapla yönetici girişi (`tanitim_dogrula`); hiç
  kullanıcısı olmayan veri tabanında aynı hesap açılışta oluşur (`tanitim_hesabi_ac`). İkisi de yalnızca sunucu
  bu bilgisayara açıkken çalışır; `CT_TANITIM_GIRIS=0` kapatır.
- **Test:** `tests/test_tanitim_giris.py` (8 test). Temiz kopyada, veri tabanısız: giriş çalıştı; I08 ve iki PTB-XL
  CSV dosyası eklenince kayıt yüklendi ve akış başladı. Boş veri tabanında açılma yalnızca birim testle denendi.
- **Örnek veri:** GitHub deposuna I08 kaydı ve iki PTB-XL CSV dosyası eklendi (~18 MB). Dosyası olmayan kayıt
  seçilince artık dosya yolu yerine açıklama gösterilir (404).

## 22. Gizli anahtarsız Google girişi (2026-12-26)

Projeyi indiren herkes "Google ile devam et"i kullanabilsin diye; ayrıntı `docs/ENTEGRASYONLAR.md` §1.

- **`google_giris.py` / `server.py`:** `yontem()` "kod" (gizli anahtar varsa, değişmedi) veya "dugme" döner;
  `/api/auth/google/nonce` ve `/kimlik` eklendi. `/api/auth/me` içindeki `google` artık yöntemin adıdır.
- **Veri tabanı:** `sp_google_hesap_ac` (yalnızca hekim rolü). Tablo değişmedi.
- **Arayüz:** Google'ın düğmesi; 127.0.0.1'de açılan sayfa önce localhost'a geçer. `?v=23` → `?v=24`.
- **Test:** `tests/test_google_giris.py` 26 test (sahte sağlayıcı); biri kaynakta gizli anahtar arar.
- **Açık iş:** Google konsolunda `http://localhost:8765` izinli adres değildi (403), gerçek hesapla denenmedi.

## 6. Sık kullanılan komutlar
```powershell
py -3.13 -m scripts.extract_ecgrdvq_features             # ECGRDVQ öznitelikleri + QT doğrulaması (~3 dk, bir kez)
py -3.13 -m scripts.calibrate_drug_response              # ilaç yanıtı arşivi kalibrasyonu (~10 sn)
py -3.13 run.py                                          # arayüz: http://127.0.0.1:8765
$env:CT_DB_ENABLED=0; py -3.13 -m pytest -q              # tüm testler (~2 dk)
py -3.13 -m pytest -q tests/test_drug_simulation.py      # yalnız ilaç testleri (~45 sn)
py -3.13 -m scripts.validate_drug_sim                    # ilaç simülasyonu doğrulaması (~2 dk)
py -3.13 -c "from cardiac_twin.drug_effects import DrugEffectTable; DrugEffectTable.load(rebuild=True)"   # etki tablosunu yeniden üret
py -3.13 -m scripts.ilaclari_yukle                       # ilaç + saatlik etki tablolarını DB'ye yaz (VTG-19/20)
py -3.13 -m scripts.kullanici_olustur --eposta ... --rol yonetici   # hesap aç (parola getpass ile sorulur)
py -3.13 -m scripts.sertifika_olustur                    # HTTPS sertifikası (FOG-14)
py -3.13 -m scripts.yedek_al_geri_yukle                  # yedek al + içerik doğrulaması (FOG-07)
py -3.13 run.py --auth-kapali                            # giriş ekranı olmadan (geliştirme/önizleme)
py -3.13 -m pytest -q tests/test_vtys.py tests/test_entegrasyon.py   # VTYS + entegrasyon (~15 sn, DB gerekir)
py -3.13 -m scripts.er_diyagrami                         # ER diyagramını yeniden üret (şema değişince)
py -3.13 -m scripts.er_diyagrami --denetle               # diyagram ile canlı şemayı karşılaştır
```
