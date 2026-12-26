# Diğer Entegrasyonlar

> Rapor 12 ve 13.7: i) istemci–sunucu altyapısı ve **giriş/bağlantı**, ii) **e-posta / GSM mesajı**
> entegrasyonu, iii) **JSON / XLS / XML** dışa–içe aktarma. Hata yönetimi `docs/VTYS_HATA_YONETIMI.md`.

---

## 1. İstemci–sunucu, kimlik doğrulama ve oturum (FG-28/29/38/39/40, FOG-10/14/18/19, VTG-28)

| Katman | Gerçekleme |
|---|---|
| İstemci | HTML5 + CSS3 + JavaScript, Fetch API (JSON) ve WebSocket; harici çatı yok |
| Sunucu | Python + Starlette/uvicorn, REST + WebSocket (`cardiac_twin/server.py`) |
| Parola | **bcrypt** tuzlanmış özet (`cardiac_twin/auth.py`); düz metin hiçbir yerde saklanmaz |
| Oturum | **HS256 JWT**, HttpOnly + SameSite=Strict çerez (`ct_oturum`); JavaScript okuyamaz |
| Süre | Mutlak 12 saat; **30 dk işlemsizlikte oturum kapanır** (her istekte `sl` damgası tazelenir) |
| Çıkış | Token kimliği (`jti`) `iptal_token` tablosuna yazılır, yeniden kullanılamaz |
| Roller | `hekim` (simülasyon, sorgu, not) ve `yonetici` (veri yükleme, yapılandırma, kullanıcı) |
| KVKK | E-posta yalnızca kimlik doğrulama için işlenir, üçüncü tarafla paylaşılmaz, dışa aktarılan dosyalara yazılmaz |

İmza anahtarı `data/jwt_secret` dosyasında tutulur (git dışı); yoksa ilk açılışta üretilir.
JWT kendi kodumuzla (hmac + hashlib) üretilir, ek bağımlılık yoktur.

### Hesap açma

```powershell
py -3.13 -m scripts.kullanici_olustur --eposta yonetici@ornek.com --ad "Ad Soyad" --rol yonetici
py -3.13 -m scripts.kullanici_olustur --liste
```

Parola `getpass` ile sorulur: ekranda görünmez, loglanmaz, komut geçmişine girmez. Yönetici arayüzden
de hesap açabilir (Yönetim → Kullanıcılar).

### Uç noktalar

| Yöntem | Yol | Açıklama |
|---|---|---|
| POST | `/api/auth/login` | e-posta + parola → çerez; hatalı denemede 401 ve ~0,4 sn gecikme |
| POST | `/api/auth/logout` | token iptali + çerez silme |
| GET | `/api/auth/me` | oturum durumu, rol ve Google ile girişin açık olup olmadığı (`google`) |
| GET | `/api/auth/google/basla` | Google'a yönlendirir (state + nonce + PKCE) |
| GET | `/api/auth/google/callback` | Google'dan dönüş: kimlik doğrulanır, oturum açılır |

`KimlikMiddleware` `/`, `/static/*`, `/api/auth/*` ve `/api/status` dışındaki tüm istekleri korur;
oturum yoksa **401** döner. WebSocket bağlantısı da oturumsuz kabul edilmez (kod 1008).
Yönetici uç noktaları `@yonetici_gerek` ile ayrıca korunur (**403**).

### Google ile giriş (OAuth 2.0 + OpenID Connect)

`cardiac_twin/google_giris.py`; giriş ekranında **"Google ile devam et"** düğmesi. Yetkilendirme kodu akışı
sunucuda yürür, tarayıcıya Google belirteci hiç ulaşmaz:

1. `/basla` rastgele `state`, `nonce` ve PKCE doğrulayıcısı üretir, imzalı ve 10 dakikalık bir çereze
   (`ct_google_akis`, HttpOnly + SameSite=Lax) koyar ve Google'a yönlendirir. İstenen kapsam: `openid email`.
2. Google `/callback`'e `code` + `state` ile döner. `state` çerezle karşılaştırılır (CSRF).
3. Sunucu kodu, istemci gizli anahtarı ve PKCE doğrulayıcısıyla belirtece çevirir.
4. Kimlik belirtecinin RS256 imzası (Google'ın yayımladığı anahtarla), `iss`, `aud`, `azp`, `exp` ve `nonce`
   alanları doğrulanır.
5. `sp_google_giris` hesabı bulur; uygulamanın kendi oturumu (yukarıdaki JWT çerezi) açılır.

**Hesap kuralları**

* Bu akışta Google ile **yeni hesap açılmaz** (FG-38): e-posta `kullanici` tablosunda kayıtlı ve aktif olmalıdır. Rol
  Google'dan değil bu tablodan gelir.
* İlk girişte hesap, Google'ın değişmeyen kimliğine (`google_sub`) bağlanır; sonraki girişler ona bakar.
* İlk bağlanma yalnızca `gmail.com` veya Google Workspace adresiyle yapılır: Google başka adreslerin bugünkü
  sahibini garanti etmez. Diğer adresler parolayla girer.
* Google belirteçleri saklanmaz ve loglanmaz. Reddedilen girişte e-posta değil yalnızca neden denetime yazılır.

**Kurulum (bir kez)**

1. [Google Cloud Console](https://console.cloud.google.com/) → proje seçin → OAuth onay ekranını doldurun
   (kapsam: `openid`, `email`). Uygulama "Testing" durumundaysa girecek adresleri test kullanıcısı olarak ekleyin.
2. Kimlik bilgileri → OAuth istemci kimliği → tür **Web uygulaması**. Yetkili yönlendirme adresi, birebir:
   `http://127.0.0.1:8765/api/auth/google/callback` (HTTPS açıksa `https://...`).
3. `.env` dosyasına yazın ve sunucuyu yeniden başlatın:

```ini
CT_GOOGLE_CLIENT_ID=....apps.googleusercontent.com
CT_GOOGLE_CLIENT_SECRET=...                # paylaşılmaz, commit edilmez
# CT_GOOGLE_REDIRECT_URI=...               # yalnızca adres farklıysa
```

4. Girecek kişinin Google e-postasıyla hesap açın (Yönetim → Kullanıcılar veya `scripts.kullanici_olustur`).

Gizli anahtar yoksa aşağıdaki düğme yöntemi kullanılır; parola ile giriş her durumda çalışır. Testler Google'a bağlanmaz, belirteç imzalayan
sahte bir sağlayıcı kullanır: `py -3.13 -m pytest -q tests/test_google_giris.py`.

### Gizli anahtarsız Google düğmesi (projeyi indiren herkes için)

`.env`'de `CT_GOOGLE_CLIENT_SECRET` yoksa ve sunucu yalnızca bu bilgisayara açıksa kullanılır (`google_giris.yontem`).
Google'ın düğmesi (Google Identity Services) kimlik belirtecini tarayıcıya verir, sunucu doğrular:

1. `GET /api/auth/google/nonce` istemci kimliğini ve bu tarayıcının çerezine bağlı, tek kullanımlık `nonce`'u verir.
2. Tarayıcı belirteci `POST /api/auth/google/kimlik` ile iletir. İmza, `iss`, `aud`, `azp`, `exp`, `nonce` kod
   akışındaki işlevle doğrulanır.
3. Hesap yoksa `sp_google_hesap_ac` **hekim** hesabı açar (yönetici açılamaz); veri tabanı yoksa yalnızca oturum açılır.
   Var olan hesaba bağlanma kuralları değişmez.

İstemci kimliği (`config.GOOGLE_GENEL_ISTEMCI`) gizli değildir ve yalnızca konsolda izin verilen adreslerde çalışır.
Google konsolunda **Authorized JavaScript origins**: `http://localhost` ve `http://localhost:8765`; test kullanıcısı
olmayanların girebilmesi için uygulama yayımlanmış ("In production") olmalıdır. Port değişirse düğme çalışmaz.

### HTTPS (FOG-14)

```powershell
py -3.13 -m scripts.sertifika_olustur     # certs/localhost.crt + .key (1 yıl, SAN: localhost, 127.0.0.1, ::1)
$env:CT_HTTPS=1; py -3.13 run.py          # https://127.0.0.1:8765  (WebSocket otomatik wss://)
```

Self-signed sertifika olduğu için tarayıcı bir kez uyarı gösterir; gerçek kurulumda kurum
sertifikası kullanılır (K-12 kapsam notu). HTTPS açıkken oturum çerezi `Secure` olarak işaretlenir.

### Geliştirme kipi

`py -3.13 run.py --auth-kapali` (veya `CT_AUTH_ENABLED=0`) giriş ekranını kapatır; üst çubukta
"Geliştirme kipi (giriş kapalı)" yazar. Testler bu kiple çalışır.

---

## 2. E-posta / GSM mesajı entegrasyonu

Kritik uyarılar (önem = kritik/uyarı) hekime bildirilir: `bildirim` tablosuna yazılır ve arka plan
iş parçacığı **gerçek bir SMTP sunucusuyla** gönderir (`cardiac_twin/bildirim.py`).

### Yapılandırma (yalnızca `.env`)

```ini
CT_BILDIRIM_ENABLED=1
CT_BILDIRIM_ALICI=hekim@ornek.com          # isteğe bağlı yedek: giriş yapmış kullanıcı yokken
CT_SMTP_HOST=smtp.gmail.com
CT_SMTP_PORT=587
CT_SMTP_USER=gonderen@ornek.com
CT_SMTP_PASSWORD=...                       # uygulama şifresi – bu dosya paylaşılmaz, commit edilmez
CT_SMTP_FROM=gonderen@ornek.com
CT_SMTP_TLS=1                              # 465 kullanılacaksa: CT_SMTP_SSL=1
# GSM (sağlayıcıdan bağımsız HTTP geçidi; {"to":..., "message":...} POST edilir)
CT_BILDIRIM_GSM=+90555...
CT_SMS_URL=https://saglayici.example/api/send
CT_SMS_TOKEN=...
```

Parola hiçbir ekranda, logda, denetim kaydında veya dışa aktarılan dosyada görünmez; arayüz yalnızca
"e-posta hazır / hazır değil" bilgisini gösterir. **Ayar yoksa** sistem hata vermez: ileti
`yapilandirilmamis` durumunda giden kutusunda kalır (FOG-04 ile aynı "çalışmaya devam et" ilkesi).

### Davranış

* **Alıcı, izlemenin sahibidir:** kaydı yükleyen, başlatan veya sıfırlayan kullanıcının giriş e-postası.
  Sahip çıkış yaparsa uyarılar ekranı açık olan başka bir kullanıcıya, o da yoksa `CT_BILDIRIM_ALICI`'ya
  geçer. Yalnızca izleyen ikinci kişi sahibi değiştirmez. SMS alıcısı hâlâ `.env`'deki numaradır.
* `CT_BILDIRIM_HARIC`'teki adreslere e-posta gönderilmez; varsayılanı README'deki tanıtım hesabıdır
  (`admin@gmail.com`), çünkü o adres gerçek bir kişiye ait olabilir. Uyarılar ekranda ve `uyari` tablosunda kalır.
* Aynı alıcıya aynı türden uyarı için **5 dakika tekrar bastırma**, izlem başına **en çok 20 uyarı**
  (posta kutusunu doldurmamak için); bastırılan sayısı arayüzde görünür.
* İleti içeriği: sentetik hasta adı, kayıt, simülasyon zamanı, uyarı türü/kategorisi/önemi, açıklama,
  skor/benzerlik ve "Algoritmik bulgudur, teşhis değildir; hasta adları sentetiktir" ibaresi (FOG-08).
* Başlıkta `Auto-Submitted: auto-generated` bulunur.
* Durumlar: `kuyrukta → gonderildi | hata | yapilandirilmamis`; hata metni tabloda saklanır.

### Demo

Yönetim → **Bildirim testi** düğmesi (yalnızca yönetici) test iletisini gönderir; sonuç tablosunda
kanal, alıcı ve durum görünür. Olaylar sayfasındaki "Bildirim" kartı giden kutusunu listeler.
Gönderimi her zaman kullanıcı başlatır; sistem kendiliğinden yalnızca kritik uyarı için ileti üretir.

---

## 3. Dışa ve içe aktarma (rapor 12.2)

### 3.1 Dışa aktarma

`GET /api/export/{icerik}.{bicim}` → `Content-Disposition: attachment`.
Biçimler: **json**, **xml**, **csv**, **xlsx**. (`cardiac_twin/disa_aktarma.py`)

| İçerik | Ne verir | Gereksinim |
|---|---|---|
| `benzer_vaka` | Son parçanın komşuları, etiket dağılımı, eşik | FG-20, FG-21 |
| `senaryo` | Senaryo listesi veya tek senaryonun zaman serisi (`?kod=`) | FG-06, VTG-21 |
| `olcum_gecmisi` | Oturumun parça ölçümleri | VTG-18 |
| `denetim` | Denetim kaydı | FG-33 |
| `kullanim` | Günlük kullanım istatistikleri | FG-37 |
| `risk` | Risk panosu | VTG-24/25 |
| `bildirim` | Giden kutusu | rapor 12 |
| `ilaclar` | İlaç listesi ve tepe etkileri | VTG-19/20 |

Her dosyada başlık, oluşturma zamanı, özet alanları ve şu ibare bulunur:

> "Araştırma/eğitim amaçlı prototip çıktısıdır. Algoritmik bulgulardır, teşhis değildir.
> Hasta adları sentetiktir; ham EKG sinyali saklanmaz ve dışa aktarılmaz." (FOG-08, FOG-17)

**XLSX**, ek bağımlılık olmadan asgari bir OOXML yazıcısıyla üretilir (zipfile + XML, `inlineStr`
hücreler). Excel, LibreOffice ve Google Sheets açar. **CSV** UTF-8 BOM ile yazılır (Excel'de Türkçe
karakterler doğru görünür), ayraç `;`. **XML** kök `<disa_aktarma>` → `<ozet>` + `<satirlar><satir>`.

Doğrulandı (2026-12-24, `kullanim` içeriği): JSON 1.337 B · XML 1.839 B · CSV 469 B · XLSX 2.027 B,
dördü de HTTP 200 ve doğru MIME türüyle; XLSX arşivi `zipfile` ile sınandı (bozuk giriş yok).

### 3.2 İçe aktarma (FG-07, FG-31, FG-34, FG-35)

* **Arayüzden:** Yönetim → "Veri yükleme ve içe aktarma" → JSON ilaç etki tablosu seçilir.
  Okunamayan kayıtlar atlanır ve **nedenleriyle** listelenir; sonuç `yukleme_raporu` tablosuna
  (toplam / yüklenen / atlanan / ilerleme / atlanan detayları JSONB) yazılır.
* **Betikten:** `py -3.13 -m scripts.ilaclari_yukle` (`data/drug_effects.json` → `ilac`, `ilac_etki`),
  `py -3.13 -m scripts.build_archive` (PTB-XL arşivi + HNSW indeksi + kalibrasyon).
* Doğrulama kuralları: ad alanı olmayan ilaç, geçerli etki noktası olmayan ilaç ve sayıya çevrilemeyen
  noktalar atlanır; 0. saat yoksa (etki = 0) eklenir; noktalar saate göre sıralanır.

---

## 4. Yedekleme ve geri yükleme (FOG-07, VTG-27)

```powershell
py -3.13 -m scripts.yedek_al_geri_yukle
py -3.13 -m scripts.yedek_al_geri_yukle --geri-yukle-db kalp_dijital_ikiz_test
```

1. `pg_dump -Fc` ile tam yedek → `backups/kalp_dijital_ikiz-<tarih>.dump`.
2. Doğrulama:
   * **Gerçek geri yükleme** (yetki varsa): hedef veritabanı oluşturulur, `pg_restore` çalıştırılır,
     tüm tabloların satır sayıları kaynakla karşılaştırılır ve geri yüklenen vektörler üzerinde örnek
     bir kNN sorgusu çalıştırılır.
   * **İçerik doğrulaması** (varsayılan): yedek `pg_restore -f -` ile açılır, COPY blokları sayılarak
     her tablonun satır sayısı kaynakla karşılaştırılır.
3. Sonuç `data/yedek_raporu.json`'a yazılır ve denetim kaydına geçer. Arayüz: Yönetim → "Yedek al ve doğrula".

**Ölçülen (2026-12-24):** 4,13 MB yedek, **1,4 sn**; 21 tablo doğrulandı, **fark yok**
(21.848 kayıt, 22.710 parça ve vektör, 61.119 kayıt-tanı satırı dâhil).

> Bu makinede proje kullanıcısının `CREATEDB` yetkisi olmadığından gerçek geri yükleme testi için
> yöneticinin bir kez `CREATE DATABASE kalp_dijital_ikiz_test OWNER cardiac_twin;` çalıştırması
> gerekir; betik bu komutu ekrana yazar ve içerik doğrulamasına düşer.

---

## 5. Kapsam dışı

Hastane sistemleriyle HL7/FHIR veri alışverişi (K-12), çok kullanıcılı eşzamanlı izlem (K-06) ve
tıbbi cihaz onay süreçleri kapsam dışındadır.
