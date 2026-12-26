# Kalp Dijital İkizi – Gerçek Zamanlı Veri Akışı Emülatörü: Aşama Raporu

Tarih: 2026-11-28 · Referans: `Vyts_Gereksinim_Raporu.docx` (FG-01…47, FOG-01…19, VTG-01…30, K-01…12)

> Bu sistem teşhis koymaz. Akış dosya tabanlı yeniden oynatmadır; canlı hasta verisi değildir.
> Algoritmik çıktılar klinik olarak doğrulanmamıştır (K-12).

---

## Aşama 1 – Gereksinim raporu ve klasör analizi

**Klasör yapısı (başlangıç):** yalnızca gereksinim raporu ve üç veri seti vardı; mevcut kod tabanı yoktu.
`incartdb-1.0.0/` (75 kayıt), `ptb-xl-…-1.0.1/` (21.837 kayıt), `ecgcipa/` (CiPA ilaç çalışması).

### Rapordan çıkarılan ana gereksinimler (bu görevle ilgili olanlar)

| Grup | Gereksinim | Bu görevdeki karşılığı |
|---|---|---|
| Canlı akış | FG-41: INCART kaydı 10 sn sabit parçalarla, cihazdan geliyormuş gibi akıtılır, her parça ön işleme + vektör hattına girer | `emulator.py` + `pipeline.py` |
| Sinyal işleme | FG-08 (HR, HRV, RR öznitelikleri), FG-09 (sabit pencere), FG-10 (pencere başına vektör) | `signal_processing.py` |
| Vektör | FG-12 (bir kez üret, sakla), FG-13 (yöntem adı/sürümü), FG-15…19 (k-NN, k seçimi, hibrit filtre, skor, eşik altı işaret) | `vector_search.py`, `repository.py` |
| Sonuç sunumu | FG-20/22 (etiket dağılımı oran olarak), FG-23 (teşhis uyarısı), FG-24 (düşük örneklem uyarısı), FG-25 (etkileşimli zaman serisi) | arayüz |
| Uyarı | FG-45 (kritik tanıya benzerlik / hiçbir vakaya benzememe), FG-46 (QT güvenli sınır), FG-47 (uyarı hasta/zaman/neden ile kaydı) | `anomaly.py`, `uyari` tablosu |
| Fonksiyonel olmayan | FOG-11/12 (hata mesajı, loglama), FOG-13 (≤3 sn sonuç), FOG-17 (ham sinyal diske/DB'ye yazılmaz), K-06 (parça işleme < 10 sn, 16 GB dizüstü) | `pipeline.py` metrikleri, `logs/` |
| Veri tabanı | VTG-01…06, 13…18, 24…26, 29 | `repository.py` şeması |
| Gizlilik | FOG-08, VTG-07/09/10: sentetik ad-soyad, gerçek kimlik yok | `synthetic_names.py` |

Fonksiyonel olmayan performans hedefleri: parça başına işleme < 10 sn (hızlandırılmış akışta 10 sn/hız),
sonuç ≤ 3 sn (FOG-13), 100 bin ve 1 milyon vektörlü havuzla ölçek testi (rapor 2.7).

### Belirsizlikler, çelişkiler ve bu görevde verilen kararlar

| Konu | Raporda | Karar |
|---|---|---|
| İlişkisel VT | Bölüm 1.0 "PostgreSQL", bölüm 2.5/FOG-17/Senaryo 2 "MSSQL" | **PostgreSQL** (kullanıcı kararı) |
| Vektör VT | Qdrant (Milvus ile karşılaştırma) | **pgvector** (kullanıcı kararı). Tek sistemde ilişkisel + vektör: VTG-06 kimlik bağı gerçek bir yabancı anahtar oldu (K-05'teki iki sistem arası tutarlılık riski ortadan kalktı). FG-14/FOG-03…06 (iki vektör VT karşılaştırması) bu görevde yapılmadı. |
| İlaç veri seti | ECGRDVQ (dofetilid, kinidin, ranolazin, verapamil) | Klasörde **ECGRDVQ yok**; `ecgcipa` = CiPA Faz I (ranolazin, verapamil, klorokin, lopinavir+ritonavir, dofetilid, diltiazem+dofetilid, plasebo; 60 gönüllü). FG-42/43 ilaç simülasyonu bu görevin kapsamı dışında; ECGCIPA uzman ölçümleri öznitelik çıkarımının doğrulanmasında kullanıldı. |
| "28 boyutlu ölçeklenmiş vektör" | Öznitelikler tanımlı değil | 28 el yapımı öznitelik tanımlandı (K-04: ML yok), PTB-XL eğitim katlarıyla robust z-ölçekleme |
| QT "güvenli sınır" | Değer verilmemiş | QTcF 500 ms (yaygın klinik eşik), `CT_QTC_LIMIT_MS` ile değiştirilebilir |
| Benzerlik eşiği | Değer verilmemiş | PTB-XL test katlarında en yakın komşu benzerliğinin 5. yüzdeliği (veriden kalibre) |
| 3B kalp modeli (FG-26) | Three.js / Babylon.js | Bu görevde yapılmadı (model varlığı klasörde yok) |
| Kimlik doğrulama, roller, HTTPS (FG-28/29/38-40, FOG-10/14/18) | Var | Bu görevin kapsamı dışında; prototip yalnızca 127.0.0.1'de dinler |

### Veri setleriyle karşılanamayan / sınırlı gereksinimler

* **Sinüs ritmi doğrulaması:** P dalgası tespit edilmiyor; "sinüs" denmez, "düzenli ritim" denir.
* **INCART ritim anotasyonu çok sınırlı:** 75 kaydın yalnızca 6'sında ritim notu (`(AFIB`, `(PREX`, `(WPWAF`) var;
  AF tespitinin anotasyonla doğrulanması istatistiksel olarak anlamlı yapılamaz. Vuru anotasyonları (N/V/A/F/…) ise zengindir.
* **INCART'ta QT / ST referansı yok:** QT ve ST yalnızca ECGCIPA (QT, QRS, HR) ile doğrulanabildi; ST için referans yok.
* **INCART tanıları serbest metin, PTB-XL SCP kodlu** (K-10): benzer vaka etiketinin canlı hastanın gerçek tanısıyla örtüşmesi otomatik ölçülemez.
* **Tam normal INCART kaydı yok:** tüm hastalar aritmi kohortundan; "normale en yakın" kayıtlar (ektopi < %1): I61, I15, I24, I12, I59, I60 vb.

---

## Aşama 2 – Veri setlerinin incelenmesi

Tüm incelemeler parçalı okuma ile yapıldı (wfdb `sampfrom/sampto`; 10 sn okuma ≈ 3 ms).

| | INCART | PTB-XL | ECGCIPA |
|---|---|---|---|
| Kayıt | 75 kayıt / 32 hasta | 21.837 kayıt / 18.885 hasta | 11.498 EKG (raw 1000 Hz + median), 60 gönüllü |
| Süre | 30 dk (462.600 örnek) | 10 sn | 10 sn |
| fs | 257 Hz | 500 Hz (records500) / 100 Hz | 1000 Hz (raw) |
| Kanal | 12 (I…V6) | 12 (aynı sıra) | 12 (+ median dosyada VCG) |
| Birim / tür | mV, 16 bit, kazanç kayda göre | mV, 16 bit, 1000/mV | µV, 32 bit |
| Anotasyon | `.atr` vuru bazlı: N 150.410, V 20.013, R 3.174, A 1.944, F 219, j 92, n 32, S 16, Q 6, B 1; ritim notu 6 kayıtta | `scp_codes` (olasılıklı), 5 üst sınıf (NORM 9452, CD 5763, STTC 5543, MI 5230, HYP 2412), ritim kodları (SR 16782, AFIB 1514, STACH 826, …), 10 stratifiye kat | `adeg.csv` uzman ölçümleri (HR, RR, PR, QRS, QT, QTcF, JTpc, Tpe) EKG kimliğiyle (EGREFID) |
| Kimlik | `patient N` (başlık), yaş/cinsiyet/tanı başlıkta | `patient_id`, yaş (>89 → 300 anonimleştirme), cinsiyet, boy/kilo (eksik) | USUBJID, yaş/cinsiyet (adsl) |

INCART'ta gözlenen sinyal özellikleri: büyük DC ofset (≈ −4.5 mV) ve taban kayması (I19: 2 mV kayma), Holter gürültüsü,
farklı morfolojili PVC'ler, trigemine/bigemine örüntüleri, RBBB vuruları (I16/I17). Bu yüzden taban hattı kaldırma
zorunludur, tek derivasyon yerine çok derivasyonlu QRS enerjisi kullanılmıştır.

**Seçilen örnek kayıtlar:** normale yakın **I61** (1453 N, 1 A), **I15** (2632 N, 3 V);
aritmi **I30** (VT notu; 756 V), **I19** (trigemine), **I43** (V %50, ventriküler ritim), **I49/I50** (AF notu),
**I33/I34** (SVEB/PSVT), **I71** (paroksismal AF + WPW).

**Gerçek zamanlı aktarım analizi:** 257 Hz × 12 kanal = 3084 örnek/sn. 32 örneklik paket (≈125 ms) → 1x'te 8 paket/sn,
10x'te 80 paket/sn. Paketler sıra numarası, mutlak örnek indeksi ve CRC32 taşır; böylece kayıp, sıra bozulması ve
içerik bozulması alıcı tarafta tespit edilebilir.

---

## Aşama 3 – Mimari

```
                    ┌──────────────────────────── Backend (Python, tek süreç) ──────────────────────────────┐
 INCART .dat ──►  Dataset Manager ──► Data Stream Emulator ──(paket kuyruğu)──► Processor iş parçacığı
 (dosya, blok okuma)  (katalog, blok      (örnekleme saatine bağlı,                 1 paket alma
                       okuyucu, .atr)      paket/CRC/sıra no)                       2 bütünlük + format kontrolü
                                                                                    3 halka tampon (yalnız bellek, 30 sn)
                                                                                    4 ekran filtresi (nedensel)
                                                                                    5 akışlı QRS + vuru sınıflandırma
                                                                                    6 Digital Twin (vuru) + anlık olaylar
                                                                                    7 10 sn sınırı ──(parça kuyruğu)──┐
                                                                                                                      ▼
                                       Segment Worker: ön işleme → 28 öznitelik → ölçekleme → pgvector kNN (PTB-XL)
                                       → ikizin geçmişine benzerlik → Anomaly Engine → Digital Twin (parça) → PostgreSQL
                    LiveEvaluator ◄── yalnızca burada: INCART anotasyonları (algoritmaya girdi değildir)
                    Starlette REST + WebSocket ──► Frontend Dashboard (Canvas)
                    └───────────────────────────────────────────────────────────────────────────────────────┘
```

Teknoloji: Python (rapor), PostgreSQL 19 + pgvector 0.8.7 (kullanıcı kararı), web arayüzü (rapor).
Eklenen kütüphaneler ve gerekçesi: `psycopg` (PostgreSQL sürücüsü – zorunlu). Starlette/uvicorn ortamda kuruluydu
(REST+WebSocket için). Grafikler harici kütüphanesiz Canvas ile çizildi.

---

## Aşama 4 – Veri akışı emülatörü (`emulator.py`)

* Gerçek örnekler kronolojik oynatılır (rastgele değer üretimi yok); her pakette `source="file-replay"`.
* Zamanlama: hedef zaman = t₀ + gönderilen_örnek / (fs · hız) – mutlak zamanlama, kayma birikmez.
* Kontroller: başlat, duraklat, devam, sıfırla, istenen zamana atla, hız 1x/2x/5x/10x, kayıt/hasta değiştirme.
* Kuyruk dolarsa paket düşürülür ve sayılır; test için yapay kayıp enjeksiyonu (`drop_probability`).

## Aşama 5 – Sinyal işleme ve dijital ikiz

**Ön işleme (veri setine göre):** analiz için iki aşamalı medyan taban hattı (200/600 ms; doğrusal HP filtrenin ST
çarpıtması yok), 50 Hz çentik (INCART Rusya, PTB-XL Almanya; ECGCIPA ABD → 60 Hz), 100 Hz alçak geçiren, sıfır faz.
257/500/1000 Hz → 250 Hz polifaz yeniden örnekleme (K-02). 0.5–40 Hz bant yalnızca ekran içindir.

**QRS tespiti:** 8 bağımsız derivasyonun normalize türev enerjisi (5–25 Hz), 100 ms pencere, uyarlanır eşik;
akışta 5 sn kayan pencere, 0.5 sn adım, 0.35 sn ileri bakış.

**Vuru sınıflandırma (kural tabanlı):** baskın morfoloji şablonu (iki küme varsa dar QRS'li küme normal kabul edilir),
şablon korelasyonu + QRS genişlik oranı + erkenlik → N / V (ventriküler ektopi şüphesi) / S (supraventriküler erken vuru şüphesi).

**Parça analizi (10 sn):** medyan vuru, uzaysal hız eğrisinden QRS başlangıç/bitiş, RMS eğrisinde teğet yöntemiyle T sonu,
QTcF (Fridericia), J+60 ms ST, T genliği; ritim kuralları (VT dizisi, düzensiz/AF şüphesi, bigemine, trigemine, sık ektopi,
taşikardi, bradikardi, duraklama).

**28 öznitelik:** `hr_mean, rr_median, sdnn, rmssd, pnn50, rr_cv, rr_irregularity, rr_max_ratio, rr_min_ratio,
premature_fraction, ectopic_morph_fraction, template_corr_mean, qrs, qt, qtcf, r_amp_II, s_amp_II, qrs_p2p_V1, qrs_p2p_V5,
net_qrs_I, net_qrs_aVF, net_qrs_V2, st_II, st_V2, st_V5, t_amp_II, t_amp_V2, t_amp_V5`. Canlı parçalar ve PTB-XL arşivi
**aynı fonksiyonla** vektörleştirilir.

**Dijital ikiz:** kimlik (sentetik ad, kaynak hasta kodu, yaş/cinsiyet, veri seti/kayıt), simülasyon zamanı, güncel
parametreler, vuru geçmişi (20k), parça geçmişi (1000), ritim değişimleri, olaylar, bellek içi son 120 sinyal kesiti,
sürüm sayacı. Her parametrenin kaynağı (`PROVENANCE`) arayüzde gösterilir.

## Aşama 6 – Anomali tespiti ve vektör veri tabanı

Üç bağımsız algoritmik kaynak, olaylarda ayrı kategoriyle:
1. **Kural:** HR eşikleri, duraklama, QTcF > 500 ms (FG-46), VT dizisi (akışta anlık + parçada), ritim ailesi değişimi
   (2 ardışık parça onaylı histerezis).
2. **İstatistik (ikizin kendi geçmişi):** HR sıçraması (son 1 dk medyanına göre), RMSSD robust z-skoru.
3. **Vektör (pgvector):** arşivde en yüksek benzerlik < kalibre eşik → "benzer örnek yok – potansiyel anomali";
   komşuların ≥ %60'ı MI → kritik tanıya benzerlik (FG-45); ikizin önceki parçalarına benzerlik μ−3σ altına düşerse "yeni örüntü".

Veri seti anotasyonları anomali motoruna girmez; her olaya, ilgili pencerenin referans anotasyon özeti **ayrı alan** olarak eklenir.

**Şema (PostgreSQL):** `kaynak_hasta`, `tani`, `ekg_kayit` (dosya yolu), `kayit_tani`, `izlem_oturumu`, `ekg_parca`
(türetilmiş ölçümler), `sinyal_embedding` (`vector(28)`, HNSW `vector_l2_ops`, filtre alanları: veri_seti, üst sınıf,
yaş, cinsiyet, kat), `dijital_ikiz` (JSONB durum, sürüm), `uyari`, `denetim_kaydi`. Ham dalga biçimi hiçbir tabloya yazılmaz.

---

## Aşama 7 – Gösterge paneli

EKG monitörü (süpürme modu, 12 derivasyondan seçim, ham/ekran filtresi, kazanç, zaman ekseni, 1 mV kalibrasyon, algoritma
R işaretleri ve ayrı renkte referans anotasyonları), hasta durum paneli, simülasyon kontrolü (hasta/kayıt seçimi,
başlat/duraklat/devam/sıfırla, 1/2/5/10x, zaman kaydırıcı), olay paneli (zaman, tür, kategori, skor/benzerlik, referans
anotasyon, ilgili sinyal kesiti), HR/RR geçmişi (algoritma vs referans HR), ritim zaman çizelgesi (algoritma / referans /
olaylar satırları), benzer vakalar (skor, etiket oranları, eşik bayrakları, hibrit filtreler), doğrulama ve performans panelleri.

---

## Aşama 8 – Test sonuçları

(bkz. aşağıdaki "Ölçülen sonuçlar" bölümü – her çalıştırmada `data/*.json` dosyalarına yazılır)

### Ölçülen sonuçlar (2026-11-28, 16 çekirdek / 32 GB Windows 11, Python 3.13)

#### 8.1 Otomatik bütünleşik testler – `python -m pytest` → **11/11 geçti** (61 sn)

| Test | Sonuç |
|---|---|
| Akış dosyadaki örneklerle birebir aynı, sıra no ve örnek indeksi kesintisiz (I61) | geçti – `np.array_equal` |
| Örnek hızı = fs × hız (1x, 2x, 5x, 10x; tolerans 2 paket + %1) | geçti (4/4) |
| Duraklatmada konum ve paket sayısı sabit, kuyruk boş; devam edince ilerliyor | geçti |
| Zamana atlama (600 sn) ve hız değişimi | geçti |
| Normal kayda yakın I61 (300. sn'den, 10x): ikiz sürümü her 0.5 sn artıyor, QRS Se/+P ≥ %99, HR MAE < 3, tüm parçalar süre bütçesinde, VT olayı yok, kayıp 0 | geçti |
| Aritmili I30: V Se/+P ≥ %80, parça V sayısı referansa ±%30, ektopi ritmi tespit, 10 komşu, olaylar referans alanıyla | geçti |
| Duraklatılmış oturumda yeni ekran verisi gelmiyor | geçti |
| %5 yapay paket kaybı enjeksiyonu → bütünlük kontrolü kaybı sayıyor (±1) | geçti |

**Geliştirme sırasında bulunan ve düzeltilen hatalar (gizlenmeden):**
1. İlk hız testi 1x'te 266.6 vs 257 örnek/sn verdi → paket kuantalama hatası (3 sn pencerede 1 paket = %4); test mutlak zamanlamaya göre yeniden yazıldı. Emülatör kodu değişmedi.
2. İlk parçada vektör araması 980 ms (bellek içi indeksin geç yüklenmesi) → 10x bütçesini (1000 ms) aştı. Oturum açılışında ısınma + modül düzeyi önbellek eklendi.
3. **Uzun süreli testte 20x hızda işlemci yetişemedi:** paket gecikmesi 19 sn, 3010 paket (%26) kayboldu, QRS Se %77.7'ye düştü. Profil: zamanın %89'u akış yolundaki gereksiz medyan taban filtresinde. Kaldırıldı (bant geçiren filtreler taban hattını zaten kaldırıyor). Sonrasında maksimum işlem hızı ≫ 20x, kayıp 0.
4. **Bellek içi yedek aramada yaşı eksik (NaN) PTB-XL kayıtlarında çökme** → 180 parçanın 37'si sessizce işlenmedi. Düzeltildi; metriklere `segment_errors` sayacı eklendi.
5. Ritim etiketinin FREQV ↔ TRIGEM arasında salınması her 10 sn'de "ritim değişimi" olayı üretiyordu → ritim aileleri + 2 parça onaylı histerezis.

#### 8.2 Algoritma doğrulaması – INCART referans anotasyonlarına karşı (`scripts/validate_incart.py`)
75 kaydın **tamamı**, 13.500 parça (10 sn), 168.961 referans vuru, eşleşme toleransı 150 ms:

| Ölçüt | Değer |
|---|---|
| QRS duyarlılık / pozitif öngörü | **%99.83 / %99.28** (kaçan 280, yanlış 1227) |
| Ventriküler (V) vuru duyarlılık / +P | **%90.2 / %84.5** (19.224 V vurusundan 17.345 doğru) |
| Parça "V var mı" duyarlılık / özgüllük | %96.8 / %86.4 |
| 10 sn HR ortalama mutlak hata | **1.37 /dk** |
| Parça analiz süresi (ortalama) | 167 ms |

Zayıf noktalar: V oranı ≥ %50 olan kayıtlarda (I43, I52, I62) ve gürültülü kayıtlarda (I66: +P %92) daha düşük; S (supraventriküler) etiketi doğrulanmadı (INCART'ta A/S sayısı az).

#### 8.3 Ölçüm doğrulaması – ECGCIPA uzman (core-lab) ölçümlerine karşı (`scripts/validate_measurements.py`)
Parametreler ayrı bir ayar örnekleminde (200 EKG) seçildi; sonuçlar **ayrık** doğrulama örnekleminde (400 EKG, 60 gönüllü):

| | Önce (ilk sürüm) | Sonra | Pearson r |
|---|---|---|---|
| HR | MAE 0.25 /dk | MAE 0.25 /dk | 1.00 |
| QRS | sapma −34.1, MAE 34.1 ms | sapma +2.9, MAE **7.0 ms** | 0.64 |
| QT | sapma −14.5, MAE 35.3, SD 51 ms | sapma −2.8, MAE **12.3 ms**, SD 33.5 ms | 0.60 |
| QTcF | MAE 36.9 ms | MAE 13.2 ms, SD 37.7 ms | 0.67 |

QT'de aykırı değerler hâlâ var (SD 33 ms). Bu yüzden QTc > 500 ms uyarısı "otomatik ölçüm, doğrulanmamış" ibaresiyle sunulur (K-12).

#### 8.4 Vektör arşivi kalibrasyonu (PTB-XL; sorgu kat 9–10 = 4396, arşiv kat 1–8 = 17.441, aynı hasta hariç)
| | |
|---|---|
| 21.837 kayıt işlendi / atlanan | 21.837 / 0 (237 sn, 14 süreç) |
| Üst sınıf precision@10 | **%64.7** (rastgele taban çizgisi %35.1) |
| En yakın komşu üst sınıf isabeti / çoğunluk oyu | %68.1 / %72.8 |
| "Yeterince benzer örnek yok" eşiği (5. yüzdelik) | 0.601 |
| Bellek içi kesin arama gecikmesi (21.8k) | p50 ≈ 3 ms |

#### 8.5 Uzun süreli çalışma – I30'un tamamı (30 dk) 20x hızda (`scripts/soak_test.py`)
| | |
|---|---|
| Paket gönderilen/işlenen/kayıp | 14.457 / 14.457 / **0**; bütünlük ve CRC hatası 0 |
| Paket gecikmesi (üretim → işlenme) | p50 0.71 ms, p95 5.1 ms, maks 8.2 ms |
| Parça işleme | 180/180, hata 0, p50 83 ms, p95 103 ms; bütçe (500 ms @20x) aşımı **0** |
| Canlı doğrulama (tüm kayıt) | QRS Se/+P %99.88 / %97.11, V Se/+P %99.74 / %89.64, HR MAE 3.0 /dk |
| Bellek (RSS) | 188.6 → 243.5 MB; artış 120 kesit sınırına ulaşınca yavaşlıyor (son 200 sn: +3 MB). Tamamen düz bir plato bu testte gösterilemedi; daha uzun (çok kayıtlı) test önerilir. |
| CPU | %28–50 (16 çekirdekli makinede süreç toplamı) |

#### 8.6 Arayüz
Tarayıcıda (gömülü tarayıcı paneli) doğrulandı: süpürme modlu EKG (veri seti örnekleri), algoritma/referans işaretleri, HR/RR geçmişi,
ritim zaman çizelgesi, olay paneli (referans anotasyon ayrı satırda), benzer vakalar, doğrulama ve performans panelleri,
I30 (5x) ve I49 (10x, 900. sn'ye atlama) senaryoları. Atlama sonrası kayıp/hata 0.

#### 8.7 PostgreSQL + pgvector (PG 19.0, pgvector 0.8.7, HNSW m=16, ef_construction=64, ef_search=100)

**Kurulum:** pgvector kaynaktan MSVC ile derlendi. Yönetici yetkisi olmadığından dosyalar `C:\ProgramData\pgvector-0.8.7`
altına kondu ve PG18+ özelliği ile sunucuya tanıtıldı (kullanıcı onayıyla):
`ALTER SYSTEM SET extension_control_path='$system;C:/ProgramData/pgvector-0.8.7/share'`,
`ALTER SYSTEM SET dynamic_library_path='$libdir;C:/ProgramData/pgvector-0.8.7/lib'`, `pg_reload_conf()`.
Geri alma: `ALTER SYSTEM RESET extension_control_path; ALTER SYSTEM RESET dynamic_library_path;`.
Proje kullanıcısı `cardiac_twin`, veritabanı `kalp_dijital_ikiz`.

**Arşiv yükleme (Senaryo 2):** 21.837 hasta-kayıt-parça-vektör COPY ile 31.3 sn, HNSW indeksi 8.0 sn.
**Hibrit sorgu (aynı hasta hariç + kat filtresi + ilişkisel JOIN), 1000 sorgu:** recall@10 **0.9996**, p50 1.6 ms, p95 3.1 ms.

**Ölçek testi** (`scripts/benchmark_vector.py`, 300 sorgu; sentetik nokta = gerçek vektör + N(0, 0.35²); hibrit = cinsiyet + 20 yıllık yaş aralığı):

| Nokta | Yükleme | HNSW | Boyut | kNN p50 / p95 / p99 | kNN recall@10 | Hibrit p50 / p95 / p99 | Hibrit recall@10 | Kesin numpy p50 (kNN) |
|---|---|---|---|---|---|---|---|---|
| 21.837 | 0.2 sn | 3.7 sn | 13.5 MB | 0.87 / 1.78 / 2.03 ms | 0.9993 | 1.32 / 3.49 / 4.0 ms | 1.000 | 2.1 ms |
| 100.000 | 1.4 sn | 4.3 sn | 60.5 MB | 1.50 / 2.46 / 2.72 ms | 1.000 | 1.91 / 3.84 / 5.08 ms | 0.996 | 15.1 ms |
| 1.000.000 | 14.9 sn | 72.6 sn | 601 MB | 6.96 / 12.1 / 15.4 ms | 1.000 | 10.7 / **50.0 / 108** ms | **0.980** | 132.7 ms |

Değerlendirme: 100 bin ölçeğinde tüm sorgular < 6 ms; K-06 (parça < 10 sn) ve FOG-13 (≤ 3 sn) hedeflerinin çok altında.
1 milyonda filtreli (hibrit) sorguda kuyruk gecikmesi (p99 108 ms) ve recall düşüşü (0.98) görülüyor –
seçici filtrelerde HNSW'nin bilinen davranışı; yine de hedeflerin altında.

**Canlı oturum kalıcılığı (I30, 10x, 14 parça):** 14 `ekg_parca` (kaynak_tur='canli') + 14 `sinyal_embedding` (aynı parca_id),
2 `uyari` (QTc kuralı, vektör öz-yenilik), `dijital_ikiz` sürüm 163, 3 `denetim_kaydi`; DB yazım hatası 0.
Parça başına DB süresi ≈ 7.6 ms (yazma + öz-geçmiş pgvector araması). Şemada ham sinyal / bytea sütunu **yok** (FOG-17 kontrolü).
`/api/db/history` (VTG-18) türetilmiş ölçümleri DB'den döndürüyor. Arayüz API yanıtları: sorgu filtresi 3 ms, DB geçmişi 21 ms.

**Testler DB açıkken:** `pytest` 12/12 geçti.

#### 8.8 Tüm kayıtların hat taraması (`scripts/scan_all_records.py`)
DB ile canlı test sırasında **yeni bir hata** bulundu: bütünlük kontrolü |x| ≥ 30 mV içeren paketi tümüyle reddediyordu;
I03'te bir derivasyon doygun (31.5 mV) olduğundan **hiçbir paket işlenmiyordu** (1402 bütünlük hatası). 75 kaydın 26'sında
> 10 mV değerler var (I02: 107 mV). Genlik artık reddedilmiyor, `amplitude_warnings` kalite sayacına yazılıyor; yeni test eklendi.
Düzeltme sonrası 75 kaydın her birinin ilk 60 sn'si tam hattan geçirildi: **sorunlu kayıt 0** (bütünlük/parça hatası 0,
QRS Se ≥ %95); genlik uyarısı 4 kayıtta.

#### Kapsam dışı kalanlar (bu görev)
İlaç senaryosu simülasyonu (FG-01…06, 11, 42…44), 3B kalp modeli (FG-26), kimlik doğrulama/roller/HTTPS
(FG-28/29/38…40, FOG-10/14/18), iki vektör VT karşılaştırması (FG-14, FOG-03…06), yedekleme (FOG-07, VTG-27).
