# Kullanıcı Arayüzü (User Interface)

> Rapor 10 ve 13.4. Web tabanlı arayüz (FG-36): HTML5, CSS3, JavaScript ve Canvas; yalnızca 3B kalp için
> Three.js (MIT). Sunucuyla iletişim Fetch API (JSON) ve WebSocket üzerindendir (rapor 12.1).
>
> **Tam devreye alma:** `py -3.13 run.py`, sonra `http://127.0.0.1:8765` (giriş ekranı açık).
> Geliştirme/önizleme: `py -3.13 run.py --auth-kapali`. HTTPS: `docs/ENTEGRASYONLAR.md` §1.
> Tasarım gerekçesi: `docs/superpowers/specs/2026-12-24-tek-ekran-arayuz-design.md`.

## 0. Düzen

Arayüz **tek ana ekran** ve arkasında **Teknik** bağlantısıyla açılan altı sayfadan oluşur. Ana ekran izleyiciye,
teknik sayfalar geliştiriciye ve ders sunumuna yöneliktir. Akış ve WebSocket sayfa değişince kopmaz.

```
web/index.html          kabuk: üst çubuk, <main id="view">, alt satır ("Bu sistem teşhis koymaz", her sayfada)
web/app.js              durum (S), API, WebSocket, yönlendirici, tek saat (S.bas), ortak yardımcılar
web/kalp.js             3B kalp (ES modülü); S.bas'ın saf işlevi
web/ekg.js              EKG çizimi: ana şerit, 12 derivasyon, geçmiş kesiti
web/sozluk.json/.js     tıbbi terim -> sade cümle + tıptaki adı
web/pages/ana.js        ana ekran ve açılan panelleri
web/pages/{sorgular,dogrulama,olaylar,ilac,yonetim,kaynaklar}.js    teknik sayfalar
web/pages/giris.js      giriş
```

## 1. Ana ekran (FG-25, FG-26, FG-41, FG-15…24)

![Ana ekran](img/01-ana-ekran.jpg)

* **Kalp**, EKG çizgisiyle aynı saati okur. Her karede "şu an çizilen örnek" bellidir; kalbin duruşu bu örneğe ve
  vuru listesine göre hesaplanır, bu yüzden vuru atlanmaz. Kulakçık kasılması R'den 0,16 sn önce başlar; bu süre
  temsilidir, ölçülmez.
* **Solda** nabız, ritmin sade anlatımı, tıptaki adı ve son uyarı. **Sağda** en çok benzeyen üç hasta.
* **Altta** EKG şeridi. Erken atımlar kırmızıdır. Algoritma ilk 10 atımda hastanın normal atım şablonunu çıkarır;
  o sırada erken atım işaretlenmez ve şeridin üstünde bu yazar.
* İlaç senaryosu çalışırken üstte simülasyon bandı çıkar (K-09) ve EKG'nin üstünde **ilerleme şeridi**
  belirir: ilacın verilişinden bu yana geçen ilaç saati, en güçlü etkiye kalan süre (hem ilaç saati hem
  ekran saniyesi), ilerleme çubuğu ve toparlanma süresinin bazale göre durumu.

## 1a. İlaç verme ve yazılı sonuç (FG-01…06, FG-42…44)

![İlaç verme](img/13-ilac-ver.jpg)
![İlacın etkisi](img/14-ilac-sonuc.jpg)

* Üst çubuktaki **"İlaç ver"** düğmesi beş ilacı sade açıklamalarıyla listeler (ECGRDVQ'daki tek doz);
  etki süresi seçilir (bir ilaç saati = 30/60/120 sn; varsayılan 60 sn, en güçlü etki 2,5 dakikada).
* İlaç hemen etki etmez: etki saatlere yayılı eğriden okunur, ilerleme şeridinde izlenir.
* En güçlü etkiye ulaşınca **yazılı sonuç** kendiliğinden açılır: ilacın ne yaptığı, ölçülen ve beklenen
  değişim, kalp hızı, güvenli sınırın aşılıp aşılmadığı, kaç parçanın ölçülemediği ve "bu bir
  simülasyondur" ibaresi. Senaryo bittikten sonra da "Sonucu göster" ile açılabilir.
* QT ölçümü kararsız olan kayıtlarda senaryo reddedilir ve nedeni panelde yazar.

## 2. Benzer hastalar paneli (FG-15…24, FG-27)

![Benzer hastalar](img/02-benzer-hastalar.jpg)

28 boyutlu vektörün çubukları, bulgu dağılımı (FG-20/22), cinsiyet/yaş/bulgu/k süzgeci (FG-27), bütün komşular ve
dışa aktarma. Süzgeç bir sonraki 10 saniyelik parçada uygulanır. Eşik altı sonuçlar soluktur (FG-19), örneklem azsa
uyarı çıkar (FG-24).

## 3. 12 açıdan EKG

![12 derivasyon](img/03-on-iki-aci.jpg)

12 derivasyon, ekran filtresi, yükseklik (5/10/20 mm/mV) ve istenirse veri setinin etiketleri (ayrı katman,
algoritmaya girdi değildir). Altta R-R, QRS, QTcF ve RMSSD.

## 4. Nabız geçmişi (nabza tıklayınca)

![Nabız geçmişi](img/04-nabiz-gecmisi.jpg)

Her nokta bir atım. Bir ana tıklayınca o 10 saniyenin II/V1/V5 kesiti açılır (yalnızca bellekten, FOG-17).

## 5. Hasta seçimi

![Hasta seçimi](img/05-hasta-secimi.jpg)

Sunuma uygun beş kayıt, kayıtta ilerleme, akış hızı (1x-10x) ve 32 hastanın 75 kaydı.

## 6. Sorgular (rapor 13.3)

![Sorgular](img/06-sorgular.jpg)

Dört karmaşık sorgu, veri tabanından okunan SQL metni, sonuç ve ölçülen süre. Ayrıntı: `docs/SORGULAR.md`.

## 7. Doğrulama ve performans (FOG-01, FOG-13, K-06)

![Doğrulama](img/07-dogrulama.jpg)

Canlı oturumun ve 75 kaydın uzman etiketleriyle karşılaştırması, vektör arşivi ölçümleri, akış/parça/sistem
performansı ve parametre kaynakları.

## 8. Uyarı kayıtları (FG-45, FG-46, FG-47)

![Uyarı kayıtları](img/08-uyari-kayitlari.jpg)

Bu oturumun uyarıları, `uyari` tablosundaki geçmiş (`tetikleyici` satırlarını veri tabanı yazar, VTG-24) ve
e-posta/SMS giden kutusu. Son uyarılar ana ekrandan da panel olarak açılır.

## 9. İlaç simülasyonu, yönetim, kaynaklar, giriş

![İlaç simülasyonu](img/09-ilac-simulasyonu.jpg)
![Yönetim](img/10-yonetim.jpg)
![Hata yönetimi demosu](img/15-hata-yonetimi.jpg)
![Kaynaklar](img/11-kaynaklar.jpg)
![Giriş](img/12-giris.jpg)

* **İlaç simülasyonu** (FG-01…06, FG-42…44, FG-30): ilaç seçimi, QTcF eğrisi, benzer ilaç yanıtları, hekim kararı.
  Yalnızca görünümü yeni arayüze uyduruldu; akışı ayrıca ele alınacak.
* **Yönetim** (FG-31…35, FG-37, FG-38, FOG-07): veri tabanı nesneleri, **üç katmanlı hata yönetimi
  demosu** (veri tabanı / uygulama / arayüz), ayarlar, kullanıcılar, içe aktarma, denetim kaydı,
  yedekleme. Yalnızca `yonetici` rolü (FOG-10); hekim **403** alır. Ayar formu, veri tabanı
  tetikleyicisinin ürettiği mesajı (ör. "Ayar değeri sayı olmalıdır") alanın yanında gösterir.
* **Kaynaklar:** veri setleri, kalp modeli ve yazı tipi lisansları.
* **Giriş** (FG-29, FG-39, FG-40): parola veya (`.env`'de ayarlıysa) "Google ile devam et". Oturum: HttpOnly + SameSite=Strict çerezde JWT, 30 dk işlemsizlikte kapanır (FOG-18).
  Çıkış düğmesi Yönetim sayfasındadır.

Önceki arayüzün görüntüleri `docs/img/eski-arayuz/` altındadır.

---

## 10. Devreye alma adımları (demo sırası)

```powershell
py -3.13 -m scripts.kullanici_olustur --eposta yonetici@ornek.com --ad "Ad Soyad" --rol yonetici
py -3.13 -m scripts.kullanici_olustur --eposta hekim@ornek.com --ad "Hekim" --rol hekim
py -3.13 run.py                       # http://127.0.0.1:8765
```

1. **Giriş** → hekim hesabı.
2. **Ana ekran**: "Hasta seç", sunum kayıtlarından "Bir normal, bir erken atım". Kalbin EKG ile birlikte attığını göster.
3. **Benzer hastalar**: "10 hastanın tümü ve nasıl bulundukları". Vektör çubuklarını ve süzgeci göster.
4. **12 açıdan göster** ve nabza tıklayıp **nabız geçmişi**.
5. **Teknik > Sorgular**: dört sorguyu çalıştır, SQL tanımlarını aç.
6. **Teknik > Uyarı kayıtları**: `kaynak='tetikleyici'` satırını göster.
7. **Teknik > İlaç simülasyonu**: 30-60 sn akıştan sonra Dofetilid uygula; ana ekranda simülasyon bandını göster.
8. **Yönetim** (yönetici hesabıyla) → üç katmanlı hata demoları (önce veri tabanı, sonra uygulama,
   sonra arayüz düğmeleri), ayar değişikliği (`qtc_limit_ms` alanına "beş yüz" yazıp Kaydet: tetikleyici
   reddeder), kullanıcı ekleme, içe aktarma, yedek alma, kullanım istatistikleri.

**Arayüzün hata ağı (FOG-11):** her API hatası üstteki kırmızı şeritte Türkçe görünür; sunucudan gelen
izleme numarası varsa mesaja eklenir. Yakalanmayan JavaScript hataları ve tamamlanmayan işlemler
(`window.onerror`, `unhandledrejection`) de aynı şeride düşer, sayfa çalışmaya devam eder. Bir sayfa
çizilemezse "Sayfa açılamadı" kutusu gösterilir; WebSocket'ten gelen bozuk bir mesaj akışı durdurmaz.
