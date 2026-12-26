# Organ Düzeyinde Dijital İkiz: Açık Kaynak Çözümlerin İncelenmesi

> Proje notlarındaki "çeşitli organlara yönelik açık kaynak çözümlerin incelenmesi" maddesinin karşılığı.
> Bu projedeki ikiz **organ seviyesindedir** (kalp ve kalbin elektriksel davranışı, bkz. Gereksinim
> Raporu 2.x). Burada diğer organlar için var olan açık kaynak simülatörler, lisansları ve bu
> projeyle ilişkisi derlenmiştir. Son kontrol: 25 Aralık 2026.

## 1. İki farklı dijital ikiz yaklaşımı

| | **Mekanistik (fizik tabanlı)** | **Veriye dayalı (bu proje)** |
|---|---|---|
| Girdi | Geometri/ağ (mesh), iyon kanalı ve doku parametreleri | Hastanın gerçek EKG akışı |
| Yöntem | Kısmi diferansiyel denklem çözümü (reaksiyon-difüzyon, ODE/DAE) | Sinyal işleme → 28 boyutlu öznitelik → vektör benzerliği |
| Çıktı | Simüle edilmiş doku/organ davranışı | Hastaya ait ölçümler, benzer vakalar, uyarılar |
| Hesap maliyeti | Saatler–günler, çoğu zaman küme (cluster) | Parça başına < 1 sn, tek dizüstü (K-06) |
| Hastaya uyarlama | Parametre kestirimi gerekir, zordur | Doğrudan hastanın kendi kaydından gelir |

Aşağıdaki projelerin hemen hepsi birinci sütundadır. Bu, onları "daha iyi/kötü" yapmaz; **farklı
soruyu** yanıtlarlar: "bu dokuda ne olur?" ile "bu hastada şu an ne oluyor?".

## 2. Organ bazında açık kaynak çözümler

| Organ / alan | Proje | Lisans | Ne yapar |
|---|---|---|---|
| **Kalp (elektrofizyoloji)** | [openCARP](https://opencarp.org/) | Simülatör: Academic Public License 1.1 (**ticari kullanım ayrı lisans**); carputils Apache-2.0; Meshalyzer GPLv3 ([lisans sayfası](https://opencarp.org/download/license)) | Kalp dokusunda uyarılma yayılımının mono/bidomain çözümü; aritmi ve ablasyon çalışmaları |
| **Kalp, doku, akciğer** | [Chaste](https://chaste.github.io/) | BSD 3-Clause (sürüm ≤3.0: LGPL 2.1) ([lisans](https://chaste.github.io/about/license)) | Kardiyak elektrofizyoloji, hücre tabanlı doku modelleme ve "Lung Chaste" ile akciğer havalanması |
| **Damar sistemi** | [SimVascular](https://simvascular.github.io/) | BSD (çözücü: değiştirilmiş BSD; ITK/VTK/Tetgen kendi lisanslarıyla) | Tıbbi görüntüden damar geometrisi çıkarma ve kan akışı (CFD) simülasyonu |
| **Tüm vücut fizyolojisi** (dolaşım, solunum, böbrek, sindirim, endokrin, sinir, farmakokinetik) | [Pulse Physiology Engine](https://pulse.kitware.com/) (Kitware) | Apache-2.0 | Hasta başına tek motor örneği, 20 ms adımla bütüncül fizyoloji; anestezi cihazı/inhaler gibi ekipman modelleri. BioGears 6.1.1'den çatallanmıştır |
| **Tüm vücut (önceki nesil)** | BioGears | GPL + Code Synthesis FLOSS istisnası; bu istisna tescilli eklentileri kısıtladığı için Pulse ekibi ayrılmıştır ([Kitware](https://www.kitware.com/introducing-the-pulse-physiology-engine-open-source-computational-models-for-human-medical-simulation)) | Pulse'un atası; yeni geliştirme Pulse tarafında |
| **Beyin** | [The Virtual Brain](https://thevirtualbrain.org/) | GPLv3 (bazı 3. parti paketler farklı) | Bağlantı ağı üzerinden bütün beyin dinamiğinin benzetimi; EEG/MEG/fMRI ile eşleştirme |
| **Model altyapısı (organdan bağımsız)** | [OpenCOR](https://opencor.ws/) / CellML, Physiome Projesi | Apache-2.0 ([OpenCOR makalesi](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC4319394/)) | CellML ile yazılmış ODE/DAE hücre ve organ modellerini düzenleme, çalıştırma, çözümleme |

İncelenmeyenler: HumMod ve ticari dijital ikiz platformları (Siemens Healthineers, Dassault "Living
Heart") — ilkinin lisans durumu doğrulanamadı, ikinciler açık kaynak değil.

## 3. Bu projede neden kullanılmadılar

1. **Soru farklı.** Bu sistem hastanın **gerçek** sinyalini işler; doku benzetimi yapmaz. Mekanistik
   bir çözücü, hastanın kendi EKG'sinden gelen QT/HR değişimini üretmez; ona hasta-özel parametre
   kestirimi gerekir (K-11'deki bireyselleştirme sınırının ta kendisi).
2. **Gerçek zaman bütçesi.** 10 sn'lik parça için 1 sn'lik işlem bütçesi var (10x hızda, FOG-13).
   Mono/bidomain çözümü bu bütçeye sığmaz.
3. **Lisans.** openCARP'ın simülatör çekirdeği akademik lisanslıdır; ders projesi kapsamında
   kullanılabilir ama "ticari olmayan" kaydı projeye taşınır. Pulse (Apache-2.0), Chaste (BSD) ve
   OpenCOR (Apache-2.0) bu açıdan serbesttir.
4. **Kurulum maliyeti.** Hepsi C++ derleme, ağ (mesh) üretimi ve çoğu zaman MPI ister; tek dizüstü
   prototipi kısıtına (K-06) uymaz.

## 4. Nerede işe yarayabilirler (gelecek iş)

- **Pulse (Apache-2.0)** ilaç simülasyonunu genişletmek için en uygun aday: QT etkisini ECGRDVQ
  ortalamasından almak yerine, kan basıncı/solunum gibi diğer sistemlerle birlikte üretmek.
  Python arayüzü var, lisansı serbest.
- **openCARP**, arşivi zenginleştirmek için *sentetik* EKG üretebilir: bilinen aritmi senaryolarından
  etiketli vektörler üretip PTB-XL arşivine eklemek (ticari olmayan kullanım kaydıyla).
- **Chaste / Lung Chaste**, projeyi "akciğer ikizi"ne genişletmek istenirse hazır bir temeldir.
- **OpenCOR + CellML**, ilaç–iyon kanalı etkisini (hERG blokajı) ortalama tablo yerine hücre
  modelinden türetmek için kullanılabilir; bu, K-11'deki bireyselleştirme sınırını azaltır.

## 5. Sunumda söylenecek tek cümle

> Organ düzeyinde açık kaynak dijital ikiz çözümleri (openCARP, Chaste, SimVascular, Pulse, The
> Virtual Brain, OpenCOR) incelendi; hepsi fizik tabanlı benzetim yapıyor ve hasta-özel parametre
> kestirimi ile küme hesabı gerektirdiği için gerçek zamanlı, veriye dayalı olan bu projede
> kullanılmadı — Pulse ve openCARP, ilaç etkisi ve sentetik veri üretimi için gelecek iş olarak not
> edildi.
