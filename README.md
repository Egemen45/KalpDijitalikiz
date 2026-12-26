# Kalp Dijital İkizi – Gerçek Zamanlı Veri Akışı Emülatörü

INCART Holter kayıtlarını gerçek bir EKG cihazından geliyormuş gibi **dosyadan kronolojik olarak yeniden oynatan**,
sinyali işleyen, hastanın dijital ikizini sürekli güncelleyen, anomali tespit eden ve PTB-XL arşivinde
**PostgreSQL + pgvector** ile benzer vaka arayan prototip.

> Veri kaynağı dosya tabanlıdır; canlı hasta verisi değildir. Sistem teşhis koymaz.

## Hızlı giriş (değerlendirme için)

Giriş için veri tabanı veya `.env` dosyası gerekmez.

1. Python 3.13 ile paketleri kurun (aşağıda "Kurulum" 1. adım) ve başlatın: `py -3.13 run.py`
2. http://localhost:8765 adresini açıp yönetici hesabıyla girin:

| E-posta | Şifre | Rol |
|---|---|---|
| `admin@gmail.com` | `admin123` | Sistem yöneticisi (tüm sayfalar) |

**Google ile devam et** de ayar istemeden çalışır: kendi Google hesabınızla girince bu bilgisayarda size bir hekim
hesabı açılır (veri tabanı yoksa yalnızca o oturum için). Yönetici sayfaları için yukarıdaki hesabı kullanın.
Düğme yalnızca `http://localhost:8765` adresinde çalışır; depoda gizli anahtar yoktur, yalnızca herkese açık istemci kimliği vardır.

**EKG kaydı oynatmak için** hasta listesinden **Seda Kurt**'un kaydını (I08) seçin. Depoda yalnızca bu kayıt ile
benzer hasta araması için iki PTB-XL tablosu vardır; diğer hastaların kayıtları için tam veri setini proje köküne koyun:

- [INCART 1.0.0](https://physionet.org/content/incartdb/1.0.0/) → `incartdb-1.0.0/` (lisans: Open Data Commons Attribution 1.0)
- [PTB-XL 1.0.1](https://physionet.org/content/ptb-xl/1.0.1/) → `ptb-xl-a-large-publicly-available-electrocardiography-dataset-1.0.1/`
  (lisans: CC BY 4.0). Depodaki dosyalar bu kaynaklardan değiştirilmeden alınmıştır.

**Saklı yordam, tetikleyici, karmaşık sorgu ve hata demosu** PostgreSQL ister; aşağıdaki kurulumu izleyin.
Hiç kullanıcısı olmayan yeni veri tabanında yukarıdaki hesap ilk açılışta kendiliğinden oluşur.

Bu hesap yalnızca yerel tanıtım içindir: sunucu dışa açılırsa (`CT_HOST` değişirse) veya
`CT_TANITIM_GIRIS=0` ise veri tabanısız giriş ve kendiliğinden hesap açma çalışmaz.

## Kurulum

1. Python paketleri (Python 3.13):
   ```powershell
   py -3.13 -m pip install numpy scipy pandas wfdb psutil starlette uvicorn websockets "psycopg[binary]" bcrypt cryptography pytest httpx2 matplotlib pillow
   ```
2. PostgreSQL 19 + pgvector (yönetici PowerShell; `postgres` şifresi sorulur, kaydedilmez):
   ```powershell
   powershell -ExecutionPolicy Bypass -File tools\setup_postgres.ps1
   ```
   pgvector 0.8.7 kaynaktan MSVC ile derlendi (`tools/pgvector-0.8.7`). Betik dosyaları PG19 dizinine kopyalar,
   `.env` içindeki proje kullanıcısını (`cardiac_twin`) ve `kalp_dijital_ikiz` veritabanını oluşturur, `vector` eklentisini açar.
   **Bu makinede kullanılan yöntem (yönetici yetkisi olmadan):** dosyalar `C:\ProgramData\pgvector-0.8.7` altında;
   sunucuda `extension_control_path` ve `dynamic_library_path` ALTER SYSTEM ile bu dizini içerecek şekilde ayarlandı
   (geri alma: `ALTER SYSTEM RESET ...`). Ayrıntı: docs/RAPOR.md §8.7.
   Kullanıcı klasörüne (`%USERPROFILE%\PostgreSQL\19`) yönetici yetkisi olmadan kurulduysa sunucu hizmet değildir;
   `powershell -ExecutionPolicy Bypass -File tools\postgres_baslat.ps1` ile başlatılır (docs/DEGISIKLIKLER.md §11).
3. Arşivi hazırla (bir kez):
   ```powershell
   python -m scripts.extract_ptbxl_features     # 21.837 PTB-XL kaydı -> 28 boyutlu öznitelik (~4 dk)
   python -m scripts.build_archive              # PostgreSQL'e yükleme + HNSW indeksi + kalibrasyon
   ```
4. İlaç tablolarını veri tabanına yaz ve en az bir hesap aç:
   ```powershell
   py -3.13 -m scripts.ilaclari_yukle
   py -3.13 -m scripts.kullanici_olustur --eposta yonetici@ornek.com --ad "Ad Soyad" --rol yonetici
   py -3.13 -m scripts.kullanici_olustur --eposta hekim@ornek.com --ad "Hekim" --rol hekim
   ```
   Parola ekranda görünmeden sorulur ve yalnızca bcrypt özeti saklanır.
5. Çalıştır:
   ```powershell
   py -3.13 run.py                 # http://127.0.0.1:8765  (giriş ekranı açık)
   py -3.13 run.py --auth-kapali   # giriş olmadan (yalnızca geliştirme)
   ```
   HTTPS için: `py -3.13 -m scripts.sertifika_olustur` ve `$env:CT_HTTPS=1`.
   Tüm ortam değişkenleri `.env.ornek` dosyasında listelidir (e-posta/SMS bildirimi dâhil).

Veri tabanı erişilemezse sistem çalışmaya devam eder: benzerlik araması aynı vektörler üzerinde bellek içi
kesin aramaya düşer (arayüzde "bellek-içi-yedek" olarak gösterilir) ve kalıcılık devre dışı kalır.

## Testler ve doğrulama

```powershell
py -3.13 -m pytest -v                        # bütünleşik testler
py -3.13 -m pytest -q tests/test_vtys.py     # saklı yordam / tetikleyici / hata yönetimi / sorgular
py -3.13 -m pytest -q tests/test_entegrasyon.py   # giriş, roller, dışa-içe aktarma, bildirim
python -m scripts.validate_incart            # QRS / V vuru / HR – 75 INCART kaydı, anotasyonlara karşı
python -m scripts.validate_measurements      # HR / QRS / QT – ECGCIPA uzman ölçümlerine karşı
python -m scripts.soak_test --record I30     # 30 dk kaydın tamamı, bellek/performans
python -m scripts.benchmark_vector           # pgvector 21.8k / 100k / 1M ölçek testi
python -m scripts.scan_all_records           # 75 kaydın tamamı tam işleme hattından
python -m scripts.validate_drug_sim          # ilaç simülasyonu: hedef ↔ ölçülen ΔQTcF, ritim korunumu
```

## İlaç simülasyonu (ECGRDVQ)

Veri seti proje köküne `ecgrdvq-1.0.0/` olarak konur; ilk kurulumda bir kez
`python -m scripts.extract_ecgrdvq_features` ve `python -m scripts.calibrate_drug_response` çalıştırılır
(benzer ilaç yanıtı araması için). Arayüzde akış en az 50 sn çalıştıktan sonra ana ekrandaki
**"İlaç ver"** düğmesinden ilaç seçilir (teknik sayfadaki "İlaç simülasyonu" ekranı grafik ve hekim
kararı için durur). Son 2 dakikanın ölçümleri ilaç öncesi kayıt olur; QT ölçümü kararsızsa ya da nabız
çok hızlıysa senaryo reddedilir ve nedeni yazılır. ECGRDVQ'daki ortalama etki sinyale kademeli olarak
uygulanır (1 ilaç saati = 30/60/120 sn; varsayılan 60 sn, en güçlü etki 2,5 dakikada), ekranda ilerleme
şeridi ve tepe etkide yazılı sonuç gösterilir.
Sonuç bir **simülasyondur** (ortalama etki, kişiye özel değil). Tasarım, kararlar ve doğrulama
sonuçları: [docs/DEGISIKLIKLER.md](docs/DEGISIKLIKLER.md)

## Modüller (`cardiac_twin/`)

| Modül | Görev |
|---|---|
| `dataset_manager.py` | INCART/PTB-XL/ECGCIPA katalogları, blok okuyucu (büyük dosya belleğe alınmaz), anotasyonlar |
| `emulator.py` | Data Stream Emulator – örnekleme saatine bağlı paket akışı, başlat/duraklat/devam/atla/hız |
| `signal_processing.py` | Filtreler, akışlı QRS dedektörü, vuru sınıflandırma, 10 sn parça analizi, 28 boyutlu vektör |
| `twin.py` | Digital Twin Engine – kimlik, güncel parametreler, geçmiş, ritim değişimleri, olaylar |
| `anomaly.py` | Kural / istatistik / vektör tabanlı olay üretimi (anotasyonlar girdi değildir) |
| `vector_search.py` | pgvector hibrit kNN, benzerlik skoru, eşik, etiket oranları |
| `repository.py` | PostgreSQL şeması ve erişimi (ilişkisel + vektör), arka plan yazıcı |
| `evaluation.py` | Canlı doğrulama: algoritma çıktıları ↔ veri seti anotasyonları |
| `pipeline.py` | İşleme hattı ve oturum yönetimi, performans metrikleri |
| `server.py` | REST + WebSocket API (Starlette/uvicorn) |
| `drug_effects.py` | ECGRDVQ'dan ilaç × saat başına plasebo düzeltmeli ΔΔQTcF/ΔΔHR tablosu (FG-42) |
| `drug_simulation.py` | İlaç etkisinin akışa vuru bazında ST-T zaman esnetmeyle uygulanması (FG-43/44) |
| `drug_response_search.py` | ECGRDVQ değişim vektörü arşivi (ΔΔz) ve benzer ilaç yanıtı / geçmiş senaryo araması (FG-11/15/17) |
| `auth.py` | Kimlik doğrulama: bcrypt parola özeti, HS256 JWT, roller, 30 dk zaman aşımı (FG-28/29/38/39/40) |
| `db_errors.py` | SQLSTATE → anlaşılır Türkçe mesaj + denetim kaydı (FOG-11/12) |
| `bildirim.py` | Kritik uyarıların e-posta (SMTP) / SMS ile bildirimi, giden kutusu |
| `disa_aktarma.py` | JSON / XML / CSV / XLSX dışa aktarma ve içe aktarma doğrulaması (rapor 12.2) |
| `sql/*.sql` | Şema, saklı yordamlar, tetikleyiciler, karmaşık sorgu nesneleri |
| `web/` | Tek ana ekran + teknik sayfalar (Canvas; yalnızca 3B kalp için Three.js) |

## Arayüz sayfaları

Ana ekranda EKG ile birlikte atan kalp, en çok benzeyen hastalar ve EKG şeridi vardır; ayrıntılar panellerde
açılır. Akan hastaya ana ekrandan ilaç verilebilir: etki süresi boyunca ilerleme şeridi, tepe
etkide yazılı sonuç. Teknik bağlantısı altında sorgular, doğrulama, uyarı kayıtları, ilaç simülasyonu, yönetim ve kaynaklar
bulunur. Akış ve WebSocket sayfa değişiminde kopmaz.
Ekran görüntüleri ve devreye alma adımları: [docs/ARAYUZ.md](docs/ARAYUZ.md).

## Belgeler

| Belge | İçerik |
|---|---|
| [docs/RAPOR.md](docs/RAPOR.md) | İlk geliştirmenin analizi, tasarım kararları ve ölçülen sonuçlar |
| [docs/DEGISIKLIKLER.md](docs/DEGISIKLIKLER.md) | Rapordan sonra yapılan her değişiklik (tarihli) ve açık işler |
| [docs/VERI_YAPISI.md](docs/VERI_YAPISI.md) | Veri yapısının son hâli, tablolar, indeksler, revizyonlar |
| [docs/SORGULAR.md](docs/SORGULAR.md) | Dört karmaşık sorgu: tanım, SQL, çıktı, süre |
| [docs/VTYS_HATA_YONETIMI.md](docs/VTYS_HATA_YONETIMI.md) | Saklı yordam, tetikleyici, hata ayıklama ve demoları |
| [docs/ARAYUZ.md](docs/ARAYUZ.md) | Kullanıcı arayüzü, ekran görüntüleri, devreye alma |
| [docs/ENTEGRASYONLAR.md](docs/ENTEGRASYONLAR.md) | Giriş/HTTPS, e-posta/SMS, dışa-içe aktarma, yedekleme |
