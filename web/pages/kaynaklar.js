/* Teknik sayfa: kullanılan veri setleri, model, yazı tipi ve lisansları (FOG-09, FOG-16). */
"use strict";
const KAYNAKLAR = [
  ["Canlı akış", "INCART 12 derivasyonlu aritmi veri tabanı", "75 kayıt, 32 hasta. Uzman etiketleri yalnızca karşılaştırma için kullanılır.", "https://physionet.org/content/incartdb/1.0.0/"],
  ["Benzer hastalar", "PTB-XL 1.0.3", "Tanıları yazılmış 21.799 EKG kaydı. Benzerlik araması bu arşivde yapılır.", "https://physionet.org/content/ptb-xl/1.0.3/"],
  ["İlaç etkisi", "ECGRDVQ", "Sağlıklı gönüllülerde ilaçların EKG'ye etkisini ölçen çalışma.", "https://physionet.org/content/ecgrdvq/1.0.0/"],
  ["3B kalp modeli", "Beating heart 3D", "Asıl yapan Dreamwasabducted, yükleyen soufianeoujihi. Creative Commons Atıf (CC BY). Renkleri değiştirildi, dosyası küçültüldü.", "https://sketchfab.com/3d-models/85d48e7526dd4e73aaf2f22f22f169db"],
  ["3B çizim", "Three.js r169", "MIT lisansı.", "https://threejs.org"],
  ["Yazı tipi", "Hasköy", "SIL Açık Yazı Tipi Lisansı 1.1.", "https://github.com/ertekinno/haskoy"],
];
// Organ düzeyinde dijital ikiz için incelenen açık kaynak çözümler (ayrıntı: docs/ORGAN_DIJITAL_IKIZ.md).
const ORGANLAR = [
  ["Kalp (elektrofizyoloji)", "openCARP", "Academic Public License 1.1 (ticari kullanım ayrı)", "Doku düzeyinde uyarılma yayılımı; hasta-özel parametre kestirimi ister.", "https://opencarp.org/"],
  ["Kalp, doku, akciğer", "Chaste", "BSD 3-Clause", "Kardiyak elektrofizyoloji, hücre tabanlı doku ve Lung Chaste ile akciğer.", "https://chaste.github.io/"],
  ["Damar sistemi", "SimVascular", "BSD", "Görüntüden damar geometrisi ve kan akışı (CFD).", "https://simvascular.github.io/"],
  ["Tüm vücut fizyolojisi", "Pulse Physiology Engine", "Apache-2.0", "Dolaşım, solunum, böbrek, endokrin ve farmakokinetik; BioGears'tan çatallandı.", "https://pulse.kitware.com/"],
  ["Beyin", "The Virtual Brain", "GPLv3", "Bağlantı ağı üzerinden bütün beyin dinamiği.", "https://thevirtualbrain.org/"],
  ["Model altyapısı", "OpenCOR / CellML", "Apache-2.0", "ODE/DAE hücre ve organ modellerini çalıştırma ortamı.", "https://opencor.ws/"],
];

PAGES.kaynaklar = {
  html: () => `
<section class="teknik"><h1>Kaynaklar</h1>
<p>Bu sistem hekimlere karar desteği için geliştirilen bir ders projesidir. Ölçümler onaylı bir tıbbi yazılımla doğrulanmadı. Sade açıklamaları bir hekim gözden geçirmedi.</p>
<div class="tabloSar" style="max-height:none"><table><thead><tr><th>Ne için</th><th>Kaynak</th><th>Bilgi</th></tr></thead><tbody>
${KAYNAKLAR.map(([n, ad, b, u]) => `<tr><td>${n}</td><td><a href="${u}" target="_blank" rel="noopener">${ad}</a></td><td>${b}</td></tr>`).join("")}
</tbody></table></div>
<h2>Organ düzeyinde diğer açık kaynak ikizler</h2>
<p>Bu projedeki ikiz organ seviyesindedir (kalp). Aşağıdaki açık kaynak çözümler incelendi; hepsi
fizik tabanlı benzetim yapar, hasta-özel parametre kestirimi ve küme hesabı ister. Bu sistem ise
hastanın gerçek sinyalinden ölçüm üretir, bu yüzden hiçbiri kullanılmadı. Ayrıntı:
<code>docs/ORGAN_DIJITAL_IKIZ.md</code>.</p>
<div class="tabloSar" style="max-height:none"><table><thead><tr><th>Organ</th><th>Proje</th><th>Lisans</th><th>Ne yapar</th></tr></thead><tbody>
${ORGANLAR.map(([o, ad, lis, b, u]) => `<tr><td>${o}</td><td><a href="${u}" target="_blank" rel="noopener">${ad}</a></td><td>${lis}</td><td>${b}</td></tr>`).join("")}
</tbody></table></div></section>`,
};
