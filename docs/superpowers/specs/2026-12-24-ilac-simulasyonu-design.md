# İlaç simülasyonu: doğruluk düzeltmeleri ve ana ekran arayüzü

Durum: onaylandı (kullanıcı, 2026-12-24). Önceki tasarım: `2026-12-24-tek-ekran-arayuz-design.md`.
Ölçülen mevcut durum: `docs/DEGISIKLIKLER.md` §14.

## 1. Amaç

Canlı akan hastaya ilaç verilebilsin; ilaç hemen değil, bir etki süresi boyunca yavaşça etki etsin; bu
süre ekranda görünsün; etki tepe noktasına ulaşınca ilacın ne yaptığı **yazıyla** anlatılsın. Hedef
kitle hekim değil, bilgisayar mühendisliği sınıfı.

## 2. Hedefler / hedef olmayanlar

- **Hedef:** uygulanan etkinin ölçülen sonuca eşit çıkması (ham MAE ≤ 10 ms, plasebo ≤ 5 ms);
  bekleme süresinin ve sonucun ana ekranda anlaşılır biçimde görünmesi.
- **Hedef değil:** kişiye özel farmakokinetik, yeni ilaç eklemek, teşhis koymak, `_delineate` veya
  öznitelik vektörünü değiştirmek (ikisi de bütün arşivin yeniden üretilmesini gerektirir).

## 3. Kısıtlar

- Sinyal işleme, ölçekleyici ve vektör arşivi **değişmeyecek** (CLAUDE.md değişmezleri).
- Üretilen sinyal "simulated-drug" olarak işaretli kalacak, "Bu sistem teşhis koymaz" ibaresi duracak.
- Ana ekranda en çok 8 kontrol; tıbbi terimin yanında sade karşılığı.
- Veri tabanı isteğe bağlı kalacak; senaryo kayıtları mevcut saklı yordamlarla yazılacak.

## 4. Yaklaşımlar

1. **Sabit kalibrasyon katsayısı (seçilen):** uygulanan hedefi 1,07 ile çarpmak (ölçülen ortalama
   eksikliğin tersi). Tek satır, arşive dokunmuyor.
2. **Sınır belirleyiciyi düzeltmek:** T sonu arama penceresini RR'ye bağlamak. Asıl sebebi çözer ama
   bütün öznitelik dosyalarının, ölçekleyicinin ve PTB-XL arşivinin yeniden üretilmesini gerektirir.
3. **Kapalı döngü:** uygulanan etki, sistemin kendi ölçtüğü sonuca bakılarak her 10 sn'de düzeltilir.
   Yazıldı ve ölçüldü, sonra **geri alındı**: 3 kayıt × 2 ilaçta MAE ortalaması sabit katsayıyla 5,17 ms,
   kapalı döngüyle 5,73 ms (k = 0,2) ve 6,9 ms (k = 0,35); döngü ölçüm gürültüsünü kovalıyor. Düzeltmesi
   gereken şey kayıttan kayıta pek değişmediği için geri besleme kazandırmıyor.

T-P payını büyütmek denendi ve **reddedildi**: I01'de kırpılan vuru 136/187'den 166/187'ye çıkıyor ve
ölçülen etki +60 ms'den −16 ms'ye düşüyor; I12'deki sıçrama ise paydan bağımsız sürüyor.

## 5. Karar verilenler

### 5.1 Uygulanan etkinin doğruluğu (kalibrasyon)

- `settings.drug.gain` = 1,07; dönüştürücü, hedefi `gain × ΔΔQTcF(t)` olarak uygular (`applied_effect_at`).
  Hedefin kendisi (karşılaştırmada kullanılan değer) değişmez.
- Kalp hızı etkisine dokunulmaz: ölçülen ΔHR zaten hedefi ±1,4/dk ile tutuyor.
- Katsayı senaryo parametrelerinde ve yazılı sonuçta görünür (FG-06 tekrar üretilebilirlik).

### 5.2 Ölçüm sıçramaları

- 10 saniyede QTcF'nin 100 ms'den fazla sıçraması fizyolojik değildir: böyle bir parça
  **"ölçülemedi"** sayılır (`measurement_outlier`), kapalı döngüye girmez, hedef–ölçülen hatasına
  katılmaz, yazılı sonuçta kaç parçanın atlandığı söylenir. Karşılaştırma, kabul edilen son
  parçaların medyanına göre yapılır.
- Sinyal ve ikiz değişmez; yalnızca ilaç karşılaştırması bu parçayı kullanmaz.

### 5.3 Kayıt uygunluğu

- Bazal pencere son 6 parçadan **son 12 parçaya** (2 dk) çıkar; en az 5 ölçülmüş parça gerekir.
- Medyandan 100 ms'den fazla sapan **birden çok** parça varsa ya da kabul edilenlerin yayılımı > 50 ms ise
  senaryo reddedilir (mevcut Türkçe mesaj korunur, sebebi eklenir). Tek sıçramaya göz yumulur: ölçüldü,
  "hiç sıçrama olmasın" kuralı 75 kaydın 40'ını, "en çok bir" kuralı 47'sini uygun bırakıyor ve tek
  sıçrayan kayıtlar (I12) çalışma sırasında doğru sonuç veriyor.
- Ritim çok hızlıysa (T sonu ile sonraki atım arasında esnetme payı kalmıyorsa) senaryo reddedilir;
  yoksa etki sessizce uygulanmadan ekranda değer çıkar.
- Ana ekranda ilaç seçilince uygun değilse neden uygun olmadığı panelde yazar.

### 5.4 Ana ekran arayüzü

İlaçsızken üst çubukta **"İlaç ver"**. Tıklayınca panel: beş ilaç, her biri için sade cümle + tıptaki
adı + dozu; altında "Etkisi kaç dakikada tepe yapsın" (varsayılan 1 ilaç saati = 60 sn → tepe 2,5 dk).

İlaç verildikten sonra ana ekranda, EKG şeridinin üstünde tek satırlık **ilerleme şeridi**:

```
Dofetilid verildi · 1 saat 12 dakika geçti · en güçlü etki 2,5 saatte
[██████████░░░░░░░░░░]   QT 423 → 452 ms (hedefteki yol: 42 ms'nin 29'u)      [Durdur]
```

Tepe saate ulaşıldığında kendiliğinden **yazılı sonuç** paneli açılır (sonradan da açılabilir):

```
Dofetilid 500 µg — 2,5 saat sonra
Kalbin her atımdan sonra toparlanma süresi 423 ms'den 494 ms'ye çıktı (+71 ms).
Beklenen +79 ms idi; aradaki 8 ms ölçüm payıdır.
Kalp hızı 49 → 49/dk (beklenen değişim yok).
500 ms'lik güvenli sınır aşıldı; uyarı üretildi.
Ölçümün güvenilir olmadığı 1 parça hesaba katılmadı.
Bu, 22 sağlıklı gönüllüde ölçülen ortalama etkidir; bu hastanın gerçek yanıtı değildir.
```

Teknik sayfadaki ilaç ekranı (grafik, benzer ilaç yanıtları, hekim kararı) olduğu gibi kalır.

## 6. Builder'a bırakılanlar

Panel yerleşimi, ilerleme şeridinin çizim biçimi, metinlerin tam cümle kuruluşu (sözlük üslubuna uyduğu
sürece), katsayı ve sapma değerlerinin `config.py`'deki isimleri.

## 7. Kabul ölçütleri

1. `scripts.validate_drug_sim`: ham MAE ortalaması ≤ 8 ms, plasebo ≤ 5 ms (I24 gibi reddedilen kayıtlar
   hariç); ölçüt tablosunda 2a en az 20/25. QT ölçümünün kendi kaymasının büyük olduğu kayıtlarda
   (I60: plasebo bile 9,7 ms) ham MAE 10 ms'nin üstünde kalabilir; bu simülasyonun değil ölçümün payıdır.
2. Açık döngü denetimi: +20/+40/+80 ms hedeflerinde hata ≤ 5 ms (I61, I15, I01).
3. I12'deki 712 ms'lik parça "ölçülemedi" sayılır, hataya girmez.
4. Ana ekranda ilaç verme, ilerleme ve yazılı sonuç çalışır; 1440×900'de kaydırma gerekmez.
5. Mevcut 7 ilaç testi geçer; kapalı döngü ve sıçrama için iki yeni test eklenir.
