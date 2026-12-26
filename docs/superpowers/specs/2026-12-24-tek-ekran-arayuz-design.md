# Tek ekranlık arayüz: tasarım

Tarih: 2026-12-24. Durum: **onaylandı** (kullanıcı, 2026-12-24; ilaç simülasyonu sona bırakıldı).

## 1. Amaç

Kullanıcının iki önceliği aynı anda, tek ekranda görünsün:

1. Canlı EKG verisinin 3B kalp üzerinde atım olarak gösterilmesi.
2. Vektör veri tabanından gelen benzer vakalar.

Arayüz çok daha sade olsun ve hazır şablon ya da yapay zekâ üretimi gibi durmasın.

### Kitle (kullanıcı belirledi)
Sistem hekimlere karar desteği için geliştiriliyor, ama **sunumu izleyenler bilgisayar mühendisi**: ders hocası ve
öğrenciler. Her şey tıp bilgisi olmadan ilk bakışta anlaşılmalı. Ekran projeksiyonda gösterilecek.

### Hedefler
- Ekrana ilk bakan biri 5 saniyede şunu anlasın: bu bir hastanın kalbi, şu ritimle atıyor, şu vakalara benziyor.
- Ana ekranda aynı anda en çok 8 kontrol görünsün (bugün EKG sayfasında 51).
- Rapordaki arayüz gereksinimlerinin hiçbiri kaybolmasın (§6).

### Hedef olmayanlar
- Sunucu, veri tabanı şeması ve sinyal işleme değişmez. Yeni API ucu gerekmez.
- Telefon için ayrı tasarım yapılmaz; dar ekranda düzen alt alta dizilir ve kullanılabilir kalır.

### Başarısızlık sayılacak durumlar
- Kalbin EKG çizgisiyle farklı anda atması.
- Ayrıntıların ana ekrana geri sızması (rozet, kod, gereksinim numarası, kart yığını).

## 1a. Sade dil kuralları

Kaynak: ABD Sağlık Bakanlığı sağlık okuryazarlığı kılavuzu ve AAFP. Açıklama terimin yanında durur; sözlüğe veya
fareyle üzerine gelmeye bırakılmaz.

1. Her tıbbi adın yanında, hastanın da anlayacağı tek cümle **her zaman görünür**. Önce sade cümle, altında tıptaki adı.
2. Sayı tek başına bırakılmaz: "dakikada 79 atım, olağan aralıkta (60-100)".
3. EKG'de erken atımlar çizginin üstünde renk **ve** "erken atım" yazısıyla gösterilir.
4. Kısaltma ve kod (PVC, BIGU, QTcF) ana ekranda geçmez; ayrıntı panelinde açıklamasıyla geçer.
5. Benzer vaka araması bilgisayar mühendisinin diliyle anlatılır: 10 saniye, 28 sayı, en yakın komşu, süre.
6. Sade cümle teşhis koymaz ve korkutmaz; gördüğünü söyler ("erken atım var"), sonucunu söylemez.

Metinlerin tamamı `web/sozluk.json` dosyasındadır; eksik karşılık kalmadığını `tests/test_sozluk.py` denetler.
Metinleri bir hekim gözden geçirmedi.

## 1b. "Yapay zekâ yapımı" durmaması için denetim listesi

Kaynaklar: supercharge.design "60+ signs of AI slop", Kosta Canatselis "Spot the Slop", pixelslop kalıp kataloğu,
yage.ai denetim listesi. Hepsinin ortak sonucu: liste hatayı eler, karakter vermez; karakter konudan gelmeli.

| # | Belirti | Bu projede ne yapıyoruz |
|---|---|---|
| 1 | Inter, Roboto gibi varsayılan yazı tipi | **Hasköy** (İstanbul semtinin adını taşıyan açık lisanslı yazı tipi) |
| 2 | Mor-mavi geçiş, neon, koyu "gösterge paneli" | Düz renk; EKG kâğıdı ve anatomi atlası renkleri |
| 3 | Rengin süs olması | Kırmızı: atım ve uyarı. Mavi: tıklanabilir. Başka vurgu rengi yok |
| 4 | Her şey yuvarlak köşeli, gölgeli kart | Kart yok; boşluk ve gerekli yerde tek çizgi |
| 5 | Kartın sol kenarında renkli şerit | Kullanılmaz |
| 6 | Aynı ölçüde, simetrik kutular | Kalp baskın, vakalar ikincil, EKG tam genişlik şerit |
| 7 | Büyük sayı + küçük etiket + yan istatistikler | Nabız bir cümlenin içinde okunur |
| 8 | Emoji ve süs simgeleri, rozetler | Yok |
| 9 | Tamamı büyük harf, aralıklı etiketler; her başlığın üstünde etiket | Cümle düzeninde yazı |
| 10 | `·`, `—` ve `→` ile dizilmiş metin | Virgül ve tam cümle |
| 11 | Her ürüne uyan genel slogan | Ekranda yalnızca o hastaya ait somut cümle |
| 12 | Açık gri, okunmayan yazı | En az 4,5:1 kontrast, en küçük yazı 15 px |
| 13 | Her öğede aynı belirme animasyonu | Yalnızca kalp, EKG ve açılan panel hareket eder |
| 14 | Her şeyin aynı anda görünmesi | Ayrıntı istenince açılır |
| 15 | Boş, yükleniyor, hata durumlarının unutulması | Hepsi yazılır: hasta seçilmedi, ilk 10 sn, benzer yok, bağlantı koptu, veri tabanı kapalı |

## 2. Değerlendirilen yaklaşımlar

| Yaklaşım | Artısı | Eksisi |
|---|---|---|
| **A. Tek ekran + "Teknik" menüsü (seçildi)** | İki öncelik hep birlikte; en az gezinme | Ayrıntılar bir tık arkada |
| B. Üç sekme: Kalp / Vakalar / İlaç | Her sekme çok boş ve rahat | Kalp ile vakalar yine ayrılır; bugünkü asıl sorun sürer |
| C. Adım adım sunum akışı | Anlatımı kolay | Sunum dışında kullanışsız; serbest gezinme zor |

Kullanıcı A'yı seçti. Kalp modelini ve hareketini `web/deneme/` sayfasında gördü ve **"bu haliyle kalsın"** dedi.

## 3. Ana ekran

```
Nur Aydın, 65 yaş  [Hasta değiştir]     [Duraklat]                       Teknik
┌──────────────────────────────────────┬─────────────────────────────┐
│                                      │ En benzer vakalar           │
│                                      │                             │
│              3B KALP                 │ 28 yaşında erkek  %64 benzer│
│                                      │                             │
│  Dakikada 79 atım                    │ Her normal atımı bir erken  │
│  Olağan aralıkta (60-100)            │ atım izliyor                │
│  Her normal atımı bir erken atım     │ Tıptaki adı: bigemine       │
│  izliyor                             │ 66 yaşında kadın  ...       │
│  Tıptaki adı: ventriküler bigemine   │ 10 vakanın tümü             │
├──────────────────────────────────────┴─────────────────────────────┤
│ EKG kâğıdı: tek derivasyon, kalem sağda           [12 derivasyon]  │
└────────────────────────────────────────────────────────────────────┘
Kayıtlı veridir, canlı hasta değildir. Bu sistem teşhis koymaz.
```

- **Kalp:** onaylanan deneme davranışı aynen: kesit model, yumuşatılmış renkler, kulakçık 0,16 sn önde (temsilî),
  erken karıncık vurusunda kulakçık kasılmaz, fareyle döndürülür, kendi kendine dönmez. Hareket güçlendirilmez.
- **Nabza tıklanınca** nabız ve ritim geçmişi alttan açılır (FG-25).
- **Uyarı satırı** yalnızca son önemli uyarıyı gösterir; tıklanınca tüm uyarılar, zamanı ve nedeniyle açılır (FG-47).
  Uyarı yoksa satır hiç görünmez.
- **Benzer vakalar:** üç vaka; yaş, cinsiyet, Türkçe tanı/ritim adı ve benzerlik. PTB-XL kodları (`BIGU`, `STTC`)
  ana ekranda gösterilmez. En yakın vaka eşiğin altındaysa liste yerine önce "Yeterince benzer vaka yok" yazar
  ve en yakınlar soluk gösterilir (FG-45). Listenin içinde eşiğin altında kalan tek tek vakalar da soluktur.
  Eşik bugün 0,60; doğrulamada parçaların yaklaşık %31'i bu eşiğin altında kaldı, yani bu durum sık görülecek.
- **"10 vakanın tümü"** sağdan panel açar: tek sorgu formu (FG-27), tanı dağılımı oran olarak (FG-20/22),
  nabız istatistiği (FG-21), az örnek uyarısı (FG-24), hastanın kendi geçmişine benzerlik, dışa aktarma.
  FG-21/24 değerleri var olan `benzer_vaka_dagilim` sorgusundan gelir; veri tabanı kapalıysa bu iki satır gizlenir.
- **EKG:** varsayılan II. derivasyon. Ölçek, son 6 saniyedeki en yüksek vuruya göre 10 veya 5 mm/mV seçilir;
  çizgi şeritten taşmaz. "12 derivasyon" şeridi büyütür; filtre, kazanç, referans işaretleri,
  ölçümler (R-R, QRS, QTcF, RMSSD) ve geçmiş 10 saniyelik parçalar orada.
- **Hasta seçimi:** panelde 32 hasta ve 75 kayıt; ad, yaş ve kaydın sade Türkçe açıklaması. Açıklama veri setinin
  kendi notundan gelir ve öyle etiketlenir; algoritmaya girmez. Seçilince akış kendiliğinden başlar.
  Hız (1x-10x), kayıtta ileri/geri gitme ve baştan başlatma da bu paneldedir.

### İlaç kipi (sona bırakıldı)
Kullanıcı kararı: ilaç simülasyonunun mantığı en son ele alınacak. O zamana kadar bugünkü ilaç sayfası Teknik
menüsünde çalışır durumda kalır. Aşağıdaki öneri o aşamada yeniden konuşulacak.

"İlaç uygula" ilaç ve süre seçtirir. Uygulanınca aynı ekranda:
- Sağ sütun "İlacın etkisi"ne döner: QT değişimi grafiği ve benzer gerçek ilaç yanıtları.
- Kalp, ilaç etkisi uygulanmış akışla atmayı sürdürür (FG-26).
- Üstte sürekli "Simülasyon: ortalama ilaç etkisi, bu hastanın gerçek yanıtı değildir" yazar (K-09).
- Bitince hekim kararı ve bulgu notu istenir (FG-30, VTG-22/30).

30 saniyelik ilaç öncesi kayıt dolmadan düğme pasiftir ve kalan süreyi yazar.

### Teknik menüsü
Sorgular, Doğrulama ve performans, Yönetim (yalnızca yönetici), Uyarı ve bildirim geçmişi, Kaynaklar ve lisanslar.
İçerikleri korunur; yeni renk, yazı ve boşluk düzenine geçer, başlıklardan gereksinim kodları çıkar.

## 4. Görsel dil

Çıkış noktası konunun kendi malzemesi: **EKG kâğıdı ve anatomi atlası**.

| Rol | Renk |
|---|---|
| Zemin | `#EEF2F3` |
| Mürekkep (yazı, EKG çizgisi) | `#1D2B36` |
| İkincil yazı | `#5D6F7A` |
| Atardamar (uyarı, kalem ucu, seçili) | `#A3262A` |
| Toplardamar (bağlantı, bilgi) | `#2C5F94` |
| EKG kâğıdı / ızgara | `#FDF3F1` / `#E9B1AA` |

- **Yazı:** Hasköy (SIL OFL 1.1, değişken kalınlık, 44 KB), `web/vendor/` içinden gelir; internet gerekmez.
  Boyutlar 40 / 23 / 18 / 15.
- **Düzen:** kart, gölge ve kutu yok; bölümleri boşluk ve tek ince çizgi ayırır. Karakteri kalp ve EKG kâğıdı taşır.
- **Yapılmayacaklar:** tamamı büyük harf başlık, `·` ile dizilmiş bilgi, rozet, emoji, neon, tek kelimesi renkli başlık.
- **Hareket:** yalnızca kalp, EKG ve açılan paneller. `prefers-reduced-motion` açıksa paneller hareketsiz açılır.
- **Erişilebilirlik:** klavye odağı görünür, yazı kontrastı en az 4,5:1, renk tek başına anlam taşımaz.

## 5. Teknik kararlar (öneri, bana ait)

- **Tek saat:** ekranda çizilen örnek indeksi (`bas`). Kalp ve EKG yalnızca bunu okur; mesajın geliş anı kullanılmaz.
  Gecikme 1x hızda yaklaşık 1,3 sn. İlaç kipinde veri vuru vuru toplu geldiği için gecikme son paket büyüklüğüne göre artar.
- **Bölünme:** `web/app.js` durum ve WebSocket'i tutar; saat, kalp, EKG ve ana ekran ayrı dosyalara ayrılır.
  `monitor`, `kalp3b`, `vakalar`, `ilac` ve `olaylar` sayfaları kaldırılır, işlevleri yeni ekrana taşınır.
- **Model dosyası:** `kalp.glb` 17,4 MB. Kullanılmayan iki doku atılır, kalanlar küçültülür; hedef 4 MB altı, görünüm aynı.
- **Three.js eklentileri** (`GLTFLoader`, `BufferGeometryUtils`, r169) `web/vendor/` altına taşınır; `web/deneme/` silinir.
- **WebGL veya model yoksa** kalbin yerinde nabızla atan sade bir işaret ve açıklama görünür; diğer her şey çalışır.
- **Veri tabanı yoksa** benzer vakaların altında "Veri tabanı kapalı, bellekte aranıyor" yazar (FOG-04).

## 6. Gereksinimlerin yeni yeri

| Gereksinim | Yeni yeri |
|---|---|
| FG-15…22, 24, 27 (benzer vaka) | Sağ sütun ve "10 vakanın tümü" paneli |
| FG-23 (teşhis koymaz), K-09 | Her ekranda alt satır; ilaç kipinde üst şerit |
| FG-25 (nabız/ritim grafiği) | Nabza tıklanınca açılan geçmiş |
| FG-26 (3B kalp) | Ana ekran, ilaç kipi dahil |
| FG-01…06, 30, 42…44 (ilaç, hekim notu) | İlaç kipi |
| FG-28, 29, 38…40, FOG-10 (giriş, roller) | Sade giriş ekranı; çıkış ve kullanıcı Teknik menüsünde |
| FG-31…35, 37, FOG-07 | Teknik: Yönetim |
| FG-45…47 (uyarılar) | Uyarı satırı ve listesi; Teknik: geçmiş |
| Rapor 13.3 (karmaşık sorgular) | Teknik: Sorgular |
| FOG-01, K-06, K-12 | Teknik: Doğrulama ve performans |
| FOG-16 (lisanslar) | Teknik: Kaynaklar ve lisanslar (kalp modeli, CC BY; bkz. aşağıdaki not) |

**Lisans notu:** `kalp.glb` içinde yazar veya lisans bilgisi yok. Önerilen Sketchfab sayfası (yükleyen soufianeoujihi,
asıl yazar Dreamwasabducted, CC BY) kaynak kabul edildi; dosya başka sayfadan indirildiyse künye değişmelidir.

## 7. Kabul ölçütleri

- I01, I36 ve I42'de 1x, I01'de 10x hızda atlanan vuru 0; kasılma ile EKG kalemi arasındaki fark en çok 1 kare (17 ms).
- Vuru aralığı hatasının ortancası 10 ms altında; ilaç senaryosu çalışırken de.
- Ana ekran 1440×900 ve 1920×1080'de kaydırma gerektirmez; en çok 8 kontrol görünür.
- 10x hızda geciken parça olmaz.
- Mevcut 35 test geçer; §6'daki her satır tarayıcıda tek tek denenir.
- `docs/ARAYUZ.md`, ekran görüntüleri ve `docs/DEGISIKLIKLER.md` güncellenir.
