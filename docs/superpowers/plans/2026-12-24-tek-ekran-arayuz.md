# Tek Ekranlık Arayüz Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Adımlar `- [ ]` ile izlenir.

**Goal:** Canlı atan kalbi, benzer vakaları ve EKG'yi tıp bilgisi olmayan birinin anlayacağı tek ekranda toplamak.

**Architecture:** `app.js` durumu, WebSocket'i ve tek oynatma saatini (`S.bas`) tutar. Kalp, EKG ve ana ekran bu saati
okur. Tıbbi metinler koddan ayrı, `sozluk.json` içindedir ve Python testiyle denetlenir.

**Tech Stack:** Saf JavaScript, Canvas, Three.js r169 (yerel), Python 3.13 + pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-tek-ekran-arayuz-design.md`

## Global Constraints

- Sunucu, veri tabanı ve sinyal işleme değişmez; yeni API ucu yok; internetten dosya yüklenmez.
- Her sayfada "Kayıtlı veridir, canlı hasta değildir. Bu sistem teşhis koymaz." yazar.
- Veri seti anotasyonu algoritmaya girmez; ekranda "veri setinin notu" diye ayrılır.
- Her tıbbi adın yanında sade cümlesi görünür. Ana ekranda en çok 8 kontrol. En küçük yazı 15 px.
- Kalbin görünümü ve hareketi onaylanan denemeyle aynıdır. İlaç sayfasının mantığı değişmez.
- `web/index.html` içindeki `?v=` 7 olur. Git'te geçmiş olmadığı için eski `web/` önce `backups/` altına zip'lenir.

## Review Focus

- Kayıt değişince veya başka zamana atlayınca eski vurular kalbi attırmamalı (Görev 3 ölçümü).
- Hiç hasta seçilmemişken ekran boş değil, ne yapılacağını söylemeli (Görev 4).
- Veri tabanı kapalıyken vakaların tanı metni yine sade çıkmalı: `tanilar` boş gelir (Görev 1 testi).
- Benzerlik eşiğin altındayken vakalar "benzer" diye sunulmamalı (Görev 4).
- İlaç akışında veri vuru vuru gelir; kalp yine atım atlamamalı (Görev 6 ölçümü).

### Task 1: Sade dil sözlüğü
**Files:** Create `web/sozluk.json`, `web/sozluk.js`; Test `tests/test_sozluk.py`
**Produces:** `SOZLUK` nesnesi; `taniMetni(komsu) -> {sade, tip, diger}`, `ritimMetni(kod) -> {sade, tip}`,
`olayMetni(olay) -> {sade, tip}`, `kayitMetni(record_id) -> string`, `nabizYorumu(hr) -> string`.
- [ ] Test: PTB-XL'in 71 kodu, 5 üst sınıfı, 10 ritim kodu, `anomaly.py`deki bütün olay türleri ve 75 kayıt sözlükte;
      her girdide dolu `sade` ve `tip`; `sade` içinde kısaltma yok, en çok 90 karakter.
- [ ] Testi çalıştır, başarısız olduğunu gör; sözlüğü yaz; testi geçir.

### Task 2: Varlıklar
**Files:** Create `scripts/kalp_modeli_hazirla.py`, `web/vendor/kalp-web.glb`, `web/vendor/GLTFLoader.js`,
`web/vendor/BufferGeometryUtils.js`, `web/vendor/haskoy.woff2`, `web/vendor/HASKOY-OFL.txt`
- [ ] Model: kullanılmayan iki doku atılır, renk yumuşatma dokuya işlenir, standart malzeme yazılır. Beklenen: < 4 MB.

### Task 3: Saat, kalp ve EKG
**Files:** Rewrite `web/app.js`; Create `web/kalp.js` (ES modülü), `web/ekg.js`
**Produces:** `S.bas`, `saatIlerlet(dt)`; `kalpKur(kap) -> Promise<{ciz(bas), birak()}>`;
`ekgSerit(canvas, {derivasyon, pencereSn, etiket})`.
- [ ] Ölçüm: I01, I36, I42 1x ve I01 10x; atlanan 0, kalem farkı ≤ 17 ms, aralık hatası ortancası < 10 ms.

### Task 4: Ana ekran ve paneller
**Files:** Create `web/pages/ana.js`; Rewrite `web/index.html`, `web/style.css`; Delete `web/pages/monitor.js`,
`web/pages/vakalar.js`, `web/pages/kalp3b.js`, `web/deneme/`
**Consumes:** Görev 1 ve 3'ün işlevleri.
- [ ] Hasta, tüm vakalar, 12 derivasyon, geçmiş ve uyarı panelleri (`<dialog>`); boş/yükleniyor/hata metinleri.
- [ ] Kontrol: 1440×900 ve 1920×1080'de kaydırma yok; görünür kontrol ≤ 8.

### Task 5: Teknik sayfalar
**Files:** Modify `web/pages/{sorgular,dogrulama,yonetim,olaylar,ilac,giris}.js`; Create `web/pages/kaynaklar.js`
- [ ] Ortak görünüme geçir; ekrandaki gereksinim kodlarını kaldır; her sayfanın düğmelerini tarayıcıda dene.

### Task 6: Doğrulama ve belgeler
- [ ] Giriş açıkken ve veri tabanı kapalıyken deneme; ilaç akışında kalp ölçümü; 35 mevcut test + sözlük testi.
- [ ] `docs/ARAYUZ.md`, `docs/img/`, `docs/DEGISIKLIKLER.md`, `CLAUDE.md` (Frontend), `README.md` güncelle.
