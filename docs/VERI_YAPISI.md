# Veri Yapısı Tasarımı – Son Hâl ve Revizyonlar

> Kalp Dijital İkizi ve Vektörel Tabanlı İlaç Yanıtı Benzerlik Analizi Sistemi
> Veri tabanı: **PostgreSQL 19 + pgvector 0.8.7** (ilişkisel + vektör tek sistemde).
> Şema dosyaları: `cardiac_twin/sql/01_cekirdek.sql`, `02_ilac.sql`, `03_kullanici.sql`,
> `04_fonksiyon.sql` (saklı yordamlar), `05_tetikleyici.sql`, `06_sorgu.sql` (görünüm/fonksiyon).
> Kurulum: `py -3.13 -m scripts.build_archive` veya sunucu açılışında otomatik tamamlanır.

---

## 1. Adım 0 / Adım 1 geri beslemeleri sonrası yapılan revizyonlar

| # | Önceki tasarım (ilk rapor) | Son hâl | Gerekçe |
|---|---|---|---|
| R1 | İlişkisel VTYS olarak hem "PostgreSQL" (böl. 1.0) hem "MSSQL" (böl. 2.5) geçiyordu | **PostgreSQL** | Çelişki giderildi; pgvector aynı sunucuda çalışıyor |
| R2 | Vektör VTYS: **Qdrant** (ayrı sunucu) | **pgvector** (aynı veritabanı) | Vektör ile klinik veri tek transaction'da yazılıyor (K-05); benzer vakanın hasta/tanı bilgisi tek JOIN ile geliyor (VTG-03); ek sunucu yok (K-06) |
| R3 | Vektör ile parçanın bağı belirsizdi | `sinyal_embedding.parca_id` → `ekg_parca.parca_id` **birincil + yabancı anahtar** | VTG-06; parça silinince vektör de siliniyor |
| R4 | Ham EKG'nin nerede duracağı net değildi | Tabloda yalnızca `ekg_kayit.dosya_yolu`; hiçbir tabloda dalga biçimi yok | FOG-17, VTG-14 |
| R5 | "28 boyutlu vektör" tanımsızdı | `vector(28)` + `yontem`, `yontem_surumu` alanları | FG-13 (yöntem adı ve sürümü kayıtlı) |
| R6 | Hasta kimliği | `sentetik_ad`, `sentetik_soyad` NOT NULL; gerçek kimlik alanı yok | FOG-08, VTG-07/09/10 |
| R7 | İlaç verisi tabloları yoktu (ilk teslimde kapsam dışıydı) | **`ilac`, `ilac_etki`** tabloları eklendi | VTG-19, VTG-20 |
| R8 | Simülasyon sonuçları yalnızca bellekteydi | **`ilac_senaryosu`, `senaryo_parca`** eklendi; süreç kapansa da kalıyor | VTG-21, FG-05/FG-06 |
| R9 | Hekim kararı saklanmıyordu | **`hekim_karari`** + `ilac_senaryosu.etiket_durumu` ('etiketsiz'/'etiketli') | VTG-22, VTG-23, VTG-30, FG-30 |
| R10 | Kullanıcı/rol yoktu | **`rol`, `kullanici`, `iptal_token`** (bcrypt özeti, JWT iptali) | VTG-28, FG-28/29/38/39/40, FOG-18 |
| R11 | Uyarılar yalnızca uygulama kodunda üretiliyordu | **`trg_parca_qt_uyari` tetikleyicisi** QTc sınırı aşımında kaydı kendisi oluşturuyor | VTG-24 ("otomatik oluşturulacak risk kayıtları"), FG-46 |
| R12 | Eşikler koda gömülüydü | **`sistem_ayari`** tablosu (QTc sınırı, ef_search, ΔQTc eşiği) | FG-32 (yönetici yapılandırması) |
| R13 | Veri yükleme raporu dosyadaydı | **`yukleme_raporu`** tablosu (ilerleme + atlananlar JSONB) | FG-34, FG-35 |
| R14 | Bildirim yoktu | **`bildirim`** tablosu (e-posta/SMS giden kutusu) | Rapor 12 "Diğer Entegrasyonlar" |
| R15 | Yalnızca parola ile giriş vardı | `kullanici.google_sub` (UNIQUE, boş olabilir): Google ile girişte hesabın bağlandığı kalıcı kimlik | FG-29, OAuth 2.0 / OpenID Connect |

---

## 2. Varlıklar ve ilişkiler (son hâl)

![ER diyagramı](img/er-diyagrami.png)

Diyagram elle çizilmez; `py -3.13 -m scripts.er_diyagrami` onu canlı veri tabanının kataloğundan üretir
(21 tablo, 194 sütun, 26 yabancı anahtar). Şema değişince betik yeniden çalıştırılır; `--denetle` ve
`tests/test_vtys.py::test_er_diyagrami_guncel` diyagramın geride kalıp kalmadığını kontrol eder.

**İlişkiler**

| Üst tablo (1) | Alt tablo ve sütun | Tür | Üst satır silinince |
|---|---|---|---|
| `ekg_kayit` | `ekg_parca.kayit_id` | 1–N | CASCADE |
| `ekg_kayit` | `ilac_senaryosu.kayit_id` | 1–N | CASCADE |
| `ekg_kayit` | `izlem_oturumu.kayit_id` | 1–N | CASCADE |
| `ekg_kayit` | `kayit_tani.kayit_id` | 1–N | CASCADE |
| `ekg_parca` | `senaryo_parca.parca_id` | 1–N | SET NULL |
| `ekg_parca` | `sinyal_embedding.parca_id` | 1–1 | CASCADE |
| `ekg_parca` | `uyari.parca_id` | 1–N | SET NULL |
| `ilac` | `ilac_etki.ilac_kodu` | 1–N | CASCADE |
| `ilac` | `ilac_senaryosu.ilac_kodu` | 1–N | NO ACTION |
| `ilac_senaryosu` | `hekim_karari.senaryo_id` | 1–N | CASCADE |
| `ilac_senaryosu` | `senaryo_parca.senaryo_id` | 1–N | CASCADE |
| `izlem_oturumu` | `dijital_ikiz.oturum_id` | 1–1 | CASCADE |
| `izlem_oturumu` | `ekg_parca.oturum_id` | 1–N | CASCADE |
| `izlem_oturumu` | `hekim_karari.oturum_id` | 1–N | CASCADE |
| `izlem_oturumu` | `ilac_senaryosu.oturum_id` | 1–N | SET NULL |
| `izlem_oturumu` | `uyari.oturum_id` | 1–N | CASCADE |
| `kaynak_hasta` | `bildirim.hasta_id` | 1–N | SET NULL |
| `kaynak_hasta` | `dijital_ikiz.hasta_id` | 1–N | CASCADE |
| `kaynak_hasta` | `ekg_kayit.hasta_id` | 1–N | CASCADE |
| `kaynak_hasta` | `ilac_senaryosu.hasta_id` | 1–N | CASCADE |
| `kaynak_hasta` | `izlem_oturumu.hasta_id` | 1–N | CASCADE |
| `kaynak_hasta` | `uyari.hasta_id` | 1–N | CASCADE |
| `rol` | `kullanici.rol_kodu` | 1–N | NO ACTION |
| `tani` | `kayit_tani.tani_kodu` | 1–N | NO ACTION |
| `uyari` | `bildirim.uyari_id` | 1–N | SET NULL |
| `uyari` | `hekim_karari.uyari_id` | 1–N | SET NULL |

`kayit_tani`, `ekg_kayit` ile `tani` arasındaki N:M ilişkinin ara tablosudur.

`denetim_kaydi`, `hekim_karari`, `iptal_token`, `sistem_ayari` ve `yukleme_raporu` tablolarındaki `kullanici`
sütunu yabancı anahtar değildir: hesabın e-postasını ya da `sistem` gibi bir hesaba bağlı olmayan
değeri metin olarak tutar, hesap silinse de geçmiş kayıt bozulmaz.

**Gereksinim raporundaki ilk ER diyagramına göre farklar**

| Rapordaki diyagram | Son hâl |
|---|---|
| `ilac_senaryosu`, `ilac`, `ilac_etkisi`, `kullanici`, `hekim_notu` "planlanan" | Beşi de kurulu |
| `ilac_etkisi` | `ilac_etki` adıyla |
| `hekim_notu` (`not_metni`, `puan`) | `hekim_karari` (`teshis`, `bulgu_notu`, `geri_bildirim`); teşhis `ilac_senaryosu`'ndan buraya taşındı |
| `kullanici.rol`, `kullanici.sifre_hash` | `kullanici.rol_kodu` → `rol` tablosu, `kullanici.parola_ozeti` |
| `kullanici` → `denetim_kaydi`, `kullanici` → `hekim_notu` ilişkileri | Kaldırıldı (yukarıdaki açıklama) |
| Yok | `rol`, `senaryo_parca`, `bildirim`, `iptal_token`, `sistem_ayari`, `yukleme_raporu` eklendi |

### 2.1 Tablo özeti

| Tablo | Amaç | Öne çıkan kısıtlar |
|---|---|---|
| `kaynak_hasta` | Veri setindeki anonim kişi + sentetik kimlik | `UNIQUE(veri_seti, kaynak_kod)`, `yas BETWEEN 0 AND 120`, `cinsiyet IN ('M','F')`, boy/kilo aralık CHECK'leri |
| `tani` | Tanı sözlüğü (PTB-XL SCP) | `PRIMARY KEY(tani_kodu)`, `kritik` bayrağı (FG-45) |
| `ekg_kayit` | Kayıt üst verisi + **dosya yolu** | `sure_sn > 0`, `ornekleme_hz > 0`, `UNIQUE(veri_seti, kaynak_kayit_kodu)` |
| `kayit_tani` | Kayıt ↔ tanı (N:M), olasılıkla | bileşik PK |
| `izlem_oturumu` | Bir canlı izleme oturumu | kayda ve hastaya FK, `ON DELETE CASCADE` (VTG-16) |
| `ekg_parca` | 10 sn'lik parçanın **türetilmiş ölçümleri** | `kaynak_tur IN ('referans','canli')`; ham sinyal alanı yok |
| `sinyal_embedding` | 28 boyutlu vektör + filtre alanları | `parca_id` PK/FK (VTG-06), HNSW `vector_l2_ops` (VTG-04), `ust_siniflar` GIN (VTG-05) |
| `dijital_ikiz` | İkizin güncel durumu (JSONB) + sürüm | `UNIQUE(oturum_id)` |
| `uyari` | Risk/uyarı kayıtları | `kaynak`: kural / istatistik / vektor / **tetikleyici** (VTG-01/24/25) |
| `denetim_kaydi` | İşlem geçmişi | zaman ve işlem indeksli (VTG-29, FG-33) |
| `ilac` | Simülasyonda kullanılabilecek ilaçlar | PK `ilac_kodu`, `kaynak_calisma` zorunlu (VTG-19/20) |
| `ilac_etki` | İlaç × saat → ΔΔQTcF / ΔΔHR (± SD) | `PRIMARY KEY(ilac_kodu, saat)`, `saat BETWEEN 0 AND 48` |
| `ilac_senaryosu` | Senaryo parametreleri ve sonucu | `UNIQUE(senaryo_kodu)`, `etiket_durumu IN ('etiketsiz','etiketli')`, `parametreler JSONB` (FG-06) |
| `senaryo_parca` | Parça bazında hedef ↔ ölçülen + Δz | PK `(senaryo_id, parca_sirasi)`, `degisim_vektoru vector(28)` |
| `hekim_karari` | Teşhis, bulgu notu, geri bildirim | `geri_bildirim IN ('yararli','yararsiz','belirsiz')`, en az biri dolu |
| `rol` / `kullanici` | Roller ve hesaplar | e-posta `UNIQUE` + biçim CHECK, bcrypt özeti (FOG-18), `google_sub` `UNIQUE` |
| `iptal_token` | Çıkışta geçersizleşen JWT kimlikleri | PK `jti` |
| `bildirim` | E-posta/SMS giden kutusu | `kanal IN ('eposta','sms')`, `durum` CHECK |
| `yukleme_raporu` | Veri aktarımı ilerleme + atlananlar | `ilerleme_yuzde BETWEEN 0 AND 100` |
| `sistem_ayari` | Çalışma zamanı ayarları | PK `anahtar`; değişiklik denetim kaydına yazılır |

### 2.2 İndeksler

| İndeks | Tablo | Tür | Amaç |
|---|---|---|---|
| `ix_emb_hnsw` | `sinyal_embedding` | **HNSW (vector_l2_ops), m=16, ef_construction=64** | kNN benzerlik araması (VTG-04) |
| `ix_emb_siniflar` | `sinyal_embedding` | GIN (TEXT[]) | üst sınıf filtresi (hibrit arama) |
| `ix_emb_veri_seti`, `ix_emb_oturum` | `sinyal_embedding` | B-tree | arşiv/oturum ayrımı |
| `ix_parca_kayit`, `ix_parca_oturum` | `ekg_parca` | B-tree | kayıt ve oturum geçmişi (VTG-18) |
| `ix_uyari_hasta` | `uyari` | B-tree (hasta_id, olusma_zamani) | hasta bazlı uyarı geçmişi |
| `ix_denetim_zaman`, `ix_denetim_islem` | `denetim_kaydi` | B-tree | günlük kullanım istatistikleri (FG-37) |

`hnsw.ef_search` oturum düzeyinde 100'e ayarlanır ve `sistem_ayari` üzerinden değiştirilebilir (FG-32).

---

## 3. Bütünlük ve gizlilik kuralları

* **Tek transaction (K-05, VTG-06):** `sp_canli_parca_kaydet` yordamı parça + vektörü birlikte yazar;
  biri başarısız olursa ikisi de geri alınır.
* **Silme (VTG-16):** `kaynak_hasta` silinince kayıtlar, parçalar, vektörler, oturumlar, ikiz, uyarılar
  ve senaryolar `ON DELETE CASCADE` ile silinir.
* **Ham sinyal (FOG-17, VTG-14):** hiçbir tabloda `bytea`/dizi sinyal alanı yoktur; yalnızca dosya yolu
  ve türetilmiş ölçümler saklanır.
* **Gizlilik (FOG-08, VTG-07/09/10):** gerçek ad, kimlik, iletişim alanı yoktur; sentetik ad-soyad
  zorunludur, tetikleyici ile ayrıca denetlenir. Kullanıcı e-postası yalnızca kimlik doğrulama
  içindir (FOG-19).
* **Yanlılığı önleme (VTG-26):** benzerlik aramasında sorgulanan hastanın kendi kayıtları
  `p_haric_hasta` parametresiyle dışarıda bırakılabilir (arayüzde varsayılan açık).

---

## 4. Doğrulama

`py -3.13 -m pytest -q tests/test_vtys.py` şunları kontrol eder: nesnelerin kurulu olması, parça+vektör
atomikliği, QTc tetikleyicisinin uyarı üretmesi, hata çevirisi, dört karmaşık sorgunun çalışması,
senaryo/hekim kararı etiket akışı ve ilaç tablolarının yüklü olması.

Yedekleme ve geri yükleme: `docs/ENTEGRASYONLAR.md` §4 ve `data/yedek_raporu.json`.
