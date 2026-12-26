/* Sayfa: Yönetim (yalnızca sistem yöneticisi – FOG-10). Veri tabanı nesneleri, ayarlar, kullanıcılar,
   denetim kaydı, kullanım istatistikleri, içe/dışa aktarma, yedekleme ve VTYS hata yönetimi demosu.
   Gereksinimler: FG-31/32/33/34/35/37/38, FOG-07/11/12, VTG-27/28/29. */
"use strict";
PAGES.yonetim = {
  html: () => `
<section class="teknik"><h1>Yönetim</h1><p class="muted">Veri tabanı, kullanıcılar, yedekler ve kayıtlar.</p>
<div class="grid2">
  <section class="col">
    <section class="bolum">
      <div class="row"><h2 class="grow">Veri tabanı nesneleri</h2><button id="ynYenile" class="small">Yenile</button></div>
      <div id="ynNesne" class="kv">Yükleniyor...</div>
    </section>

    <section class="bolum">
      <h2>Hata yönetimi demosu</h2>
      <div class="small muted">Hata üç katmanda da yakalanır. <b>Veri tabanı</b> düğmeleri bilerek
        geçersiz bir işlem yaptırır: ifade başarısız olur ve geri alınır, tabloya satır eklenmez;
        SQLSTATE Türkçe mesaja çevrilip denetim kaydına yazılır. <b>Uygulama</b> düğmeleri sunucudaki
        hata ara katmanını, <b>arayüz</b> düğmesi tarayıcıdaki hata ağını gösterir.</div>
      <h3 class="small">1. Veri tabanı katmanı (kısıt, tetikleyici, saklı yordam)</h3>
      <div class="btnrow4">
        <button data-h="check">Geçersiz boy (CHECK)</button>
        <button data-h="tetikleyici">Geçersiz yaş (tetikleyici)</button>
        <button data-h="ayar">Sayısal ayara metin (tetikleyici)</button>
        <button data-h="benzersiz">Mükerrer kayıt (UNIQUE)</button>
        <button data-h="yabanci_anahtar">Olmayan kayıt (FK)</button>
        <button data-h="yordam">Saklı yordam EXCEPTION</button>
      </div>
      <h3 class="small">2. Uygulama katmanı (sunucu)</h3>
      <div class="btnrow4">
        <button data-u="bozuk_json">Okunamayan istek gövdesi (400)</button>
        <button data-u="beklenmeyen">Beklenmeyen sunucu hatası (500)</button>
        <button data-u="yetki">Yetkisiz uç nokta (404/401)</button>
      </div>
      <h3 class="small">3. Arayüz katmanı (tarayıcı)</h3>
      <div class="btnrow4">
        <button data-j="betik">Yakalanmayan JS hatası</button>
        <button data-j="soz">Yakalanmayan işlem (promise) hatası</button>
      </div>
      <div id="ynHata" class="hatakutu small"></div>
    </section>

    <section class="bolum">
      <h2>Ayarlar</h2>
      <div id="ynAyar" class="small">Yükleniyor</div>
    </section>

    <section class="bolum">
      <h2>Kullanıcılar</h2>
      <div id="ynKullanici" class="small">Yükleniyor</div>
      <div class="row">
        <label class="grow">E-posta<input id="ynEposta" type="email" placeholder="ad@ornek.com"></label>
        <label class="grow">Ad soyad<input id="ynAd" type="text"></label>
      </div>
      <div class="row">
        <label class="grow">Parola (en az 8)<input id="ynParola" type="password" autocomplete="new-password"></label>
        <label>Rol<select id="ynRol"><option value="hekim">hekim</option><option value="yonetici">yonetici</option></select></label>
        <button id="ynEkle" class="primary">Ekle</button>
      </div>
      <div class="small muted">Parola bcrypt ile tuzlanmış özet olarak saklanır; düz metin hiçbir yere yazılmaz.</div>
      <div id="ynKullaniciSonuc" class="small"></div>
    </section>
  </section>

  <section class="col">
    <section class="bolum">
      <h2>Veri yükleme ve içe aktarma</h2>
      <div class="small muted">JSON ilaç etki tablosu içe aktarılır; okunamayan satırlar atlanır ve
        nedenleriyle raporlanır.</div>
      <div class="row">
        <input type="file" id="ynDosya" accept="application/json,.json">
        <button id="ynIceAktar" class="primary">İçe aktar</button>
      </div>
      <div id="ynIceSonuc" class="small"></div>
      <h3>Yükleme raporları</h3>
      <div id="ynYukleme" class="small">Yükleniyor</div>
    </section>

    <section class="bolum">
      <div class="row"><h2 class="grow">Kullanım istatistikleri</h2>
        <a class="dlbtn small" href="/api/export/kullanim.xlsx" download>XLSX</a>
        <a class="dlbtn small" href="/api/export/kullanim.json" download>JSON</a></div>
      <div id="ynKullanim" class="small">Yükleniyor</div>
    </section>

    <section class="bolum">
      <div class="row"><h2 class="grow">Denetim kaydı</h2>
        <a class="dlbtn small" href="/api/export/denetim.csv" download>CSV</a>
        <a class="dlbtn small" href="/api/export/denetim.xml" download>XML</a></div>
      <div id="ynDenetim" class="small">Yükleniyor</div>
    </section>

    <section class="bolum">
      <h2>Yedekleme ve geri yükleme</h2>
      <div class="small muted">pg_dump ile tam yedek alınır ve yedeğin içeriği (tüm tabloların satır
        sayıları) kaynakla karşılaştırılarak doğrulanır. Dosyalar <code>backups/</code> klasöründedir.
        Gerçek geri yükleme testi: <code>py -3.13 -m scripts.yedek_al_geri_yukle --geri-yukle-db kalp_dijital_ikiz_test</code></div>
      <button id="ynYedek" class="primary">Yedek al ve doğrula</button>
      <div id="ynYedekSonuc" class="small"></div>
    </section>

    <section class="bolum">
      <h2>Bildirim testi (e-posta / SMS)</h2>
      <div id="ynBildirim" class="kv small"></div>
      <button id="ynTest" class="primary">Test iletisi gönder</button>
      <div class="small muted">Test iletisi kendi e-posta adresinize gider. Gönderim .env'deki SMTP ayarlarıyla yapılır; parola gösterilmez.
        Ayar yoksa ileti "yapılandırılmamış" olarak giden kutusunda kalır.</div>
      <div id="ynTestSonuc" class="small"></div>
    </section>
  </section>
</div></section>`,

  ac() {
    $("ynYenile").onclick = yonetimYukle;
    $("ynEkle").onclick = kullaniciEkle;
    $("ynIceAktar").onclick = iceAktar;
    $("ynTest").onclick = bildirimTest;
    $("ynYedek").onclick = yedekAl;
    document.querySelectorAll("button[data-h]").forEach((b) => b.onclick = () => hataDemo(b.dataset.h));
    document.querySelectorAll("button[data-u]").forEach((b) => b.onclick = () => uygulamaHataDemo(b.dataset.u));
    document.querySelectorAll("button[data-j]").forEach((b) => b.onclick = () => arayuzHataDemo(b.dataset.j));
    yonetimYukle();
  },
};

async function yonetimYukle() {
  let j;
  try { j = await api("/api/admin/ozet"); }
  catch (e) { $("ynNesne").innerHTML = `<span class="flag">${esc(e.message)}</span>`; return; }
  if (!j.db) { $("ynNesne").innerHTML = `<span class="flag">Veri tabanı yok: ${esc(j.error || "")}</span>`; return; }
  const n = j.nesneler;
  $("ynNesne").innerHTML = kv({
    "Saklı yordam / fonksiyon": n["saklı_yordamlar"].join(", "),
    "Tetikleyici": n["tetikleyiciler"].map((t) => `${t.ad} (${t.tablo})`).join(", "),
    "Görünüm": n["görünümler"].join(", "),
    "PTB-XL arşiv vektörü": j.arsiv,
    "Kayıtlı ilaç": (j.ilaclar || []).map((i) => i.ilac_kodu).join(", "),
  });
  $("ynAyar").innerHTML = (j.ayarlar || []).map((a) => `
    <div class="row ayar">
      <label class="grow">${esc(a.anahtar)} <span class="muted small">${esc(a.aciklama)}</span>
        <input type="text" value="${esc(a.deger)}" data-a="${esc(a.anahtar)}"></label>
      <button data-save="${esc(a.anahtar)}">Kaydet</button>
    </div>`).join("");
  $("ynAyar").querySelectorAll("button[data-save]").forEach((b) => b.onclick = async () => {
    const anahtar = b.dataset.save;
    const deger = $("ynAyar").querySelector(`input[data-a="${anahtar}"]`).value;
    const not = b.parentElement.querySelector(".ayarNot") || Object.assign(document.createElement("div"),
      { className: "ayarNot small" });
    b.parentElement.appendChild(not);
    try {
      await api("/api/admin/ayar", { anahtar, deger });
      b.textContent = "Kaydedildi"; not.innerHTML = `<span class="ok">Kaydedildi.</span>`;
      setTimeout(yonetimYukle, 900);
    } catch (e) {
      // Değer veri tabanındaki trg_ayar_dogrula tetikleyicisinden dönerse mesaj birebir gösterilir.
      b.textContent = "Kaydet"; not.innerHTML = `<span class="flag">${esc(e.message)}</span>`;
    }
  });
  $("ynKullanici").innerHTML = tablo((j.kullanicilar || []).map((k) => ({
    id: k.kullanici_id, eposta: k.eposta, ad: k.ad_soyad, rol: k.rol_kodu,
    aktif: k.aktif ? "evet" : "hayır", "son giriş": k.son_giris || "yok",
  })));
  $("ynKullanim").innerHTML = tablo(j.kullanim || []);
  $("ynYukleme").innerHTML = tablo((j.yuklemeler || []).map((r) => ({
    id: r.rapor_id, kaynak: r.kaynak, durum: r.durum, toplam: r.toplam, yüklenen: r.yuklenen,
    atlanan: r.atlanan, "%": r.ilerleme_yuzde, başlangıç: r.baslangic,
  })));
  denetimYukle();
  bildirimDurumYukle();
}

async function denetimYukle() {
  try {
    const j = await api("/api/admin/denetim?limit=60");
    $("ynDenetim").innerHTML = tablo((j.kayitlar || []).map((d) => ({
      id: d.log_id, zaman: d.zaman, kullanıcı: d.kullanici, işlem: d.islem,
      detay: JSON.stringify(d.detay || {}).slice(0, 90),
    })));
  } catch (e) { $("ynDenetim").textContent = "Denetim kaydı okunamadı."; }
}

async function bildirimDurumYukle() {
  try {
    const j = await api("/api/bildirim");
    const d = j.durum || {};
    $("ynBildirim").innerHTML = kv({
      "Etkin (.env)": d.etkin ? "evet" : "hayır", "E-posta hazır": d.eposta_hazir ? `evet (${d.smtp_host})` : "hayır",
      "Uyarı alıcısı (oturum sahibi)": d.sahip_haric ? `${d.oturum_sahibi} (gönderim kapalı)` : d.oturum_sahibi || (d.alici_eposta || []).join(", ") || "yok", "SMS hazır": d.sms_hazir ? "evet" : "hayır",
      "Gönderilen / hata": `${d.gonderilen} / ${d.hata}`, "Son hata": d.son_hata || "yok",
    });
  } catch (e) { }
}

async function hataDemo(tur) {
  $("ynHata").innerHTML = "Çalışıyor...";
  try {
    const j = await api("/api/admin/hata-demo", { tur });
    $("ynHata").innerHTML = `<b>${esc(j.baslik.replace(/\s*\([A-Z]+-\d+[^)]*\)/g, ""))}</b>
      <pre class="sql">${esc(j.sql)}</pre>
      <div><span>SQLSTATE ${esc(j.sqlstate)}</span>, <span>HTTP ${j.http}</span>
      ${j.kisit ? `, <span>${esc(j.kisit)}</span>` : ""}</div>
      <div class="flag">${esc(j.mesaj)}</div>
      <div class="muted">${esc(j.not)}</div>
      <div class="muted">Denetim kaydı: ${esc(JSON.stringify(j.denetim_kaydi?.detay || {}))}</div>`;
  } catch (e) { $("ynHata").innerHTML = `<span class="flag">${esc(e.message)}</span>`; }
}

async function uygulamaHataDemo(tur) {
  $("ynHata").innerHTML = "Çalışıyor...";
  const yaz = (baslik, istek, durum, govde, aciklama) => {
    $("ynHata").innerHTML = `<b>${esc(baslik)}</b><pre class="sql">${esc(istek)}</pre>
      <div><span>HTTP ${durum}</span>, <span>kaynak: ${esc(govde.kaynak || "bilinmiyor")}</span>
      ${govde.izleme_no ? `, <span>izleme no: ${esc(govde.izleme_no)}</span>` : ""}</div>
      <div class="flag">${esc(govde.error || "")}</div><div class="muted">${esc(aciklama)}</div>`;
  };
  if (tur === "bozuk_json") {
    const r = await fetch("/api/session/load", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{bozuk json" });
    yaz("Uygulama katmanı – okunamayan istek gövdesi", 'POST /api/session/load  gövde: {bozuk json', r.status,
        await r.json().catch(() => ({})), "Sunucu gövdeyi sessizce boş kabul etmez; istek reddedilir.");
  } else if (tur === "beklenmeyen") {
    const r = await fetch("/api/admin/hata-demo", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tur: "uygulama" }) });
    yaz("Uygulama katmanı – yakalanmayan hata", 'POST /api/admin/hata-demo  {"tur":"uygulama"}', r.status,
        await r.json().catch(() => ({})),
        "Teknik ayrıntı kullanıcıya gösterilmez; log'a ve denetim kaydına izleme numarasıyla yazılır.");
  } else {
    const r = await fetch("/api/boyle-bir-sey-yok");
    yaz("Uygulama katmanı – bilinmeyen adres", "GET /api/boyle-bir-sey-yok", r.status,
        await r.json().catch(() => ({})), "Bilinmeyen adres de HTML değil, Türkçe JSON döner.");
  }
  denetimYukle();
}

function arayuzHataDemo(tur) {
  $("ynHata").innerHTML = `<b>Arayüz katmanı – ${tur === "betik" ? "yakalanmayan JS hatası" : "yakalanmayan işlem hatası"}</b>
    <div class="muted">Hata üstteki şeritte görünür ve tarayıcı konsoluna yazılır; sayfa çalışmaya devam eder.</div>`;
  if (tur === "betik") setTimeout(() => { throw new Error("Hata yönetimi demosu: arayüzde bilerek oluşturulan hata"); }, 0);
  else Promise.reject(new Error("Hata yönetimi demosu: tamamlanmayan arayüz işlemi"));
}

async function kullaniciEkle() {
  const g = { eposta: $("ynEposta").value, ad_soyad: $("ynAd").value,
              parola: $("ynParola").value, rol: $("ynRol").value };
  try {
    await api("/api/admin/kullanici", g);
    $("ynParola").value = ""; $("ynEposta").value = ""; $("ynAd").value = "";
    $("ynKullaniciSonuc").innerHTML = `<span class="ok">Kullanıcı eklendi.</span>`;
    yonetimYukle();
  } catch (e) { $("ynKullaniciSonuc").innerHTML = `<span class="flag">${esc(e.message)}</span>`; }
  finally { g.parola = ""; }
}

async function iceAktar() {
  const f = $("ynDosya").files[0];
  if (!f) { $("ynIceSonuc").innerHTML = `<span class="flag">Önce bir JSON dosyası seçin.</span>`; return; }
  let veri;
  try { veri = JSON.parse(await f.text()); }
  catch (e) { $("ynIceSonuc").innerHTML = `<span class="flag">Dosya JSON olarak okunamadı: ${esc(e.message)}</span>`; return; }
  try {
    const j = await api("/api/admin/ilac-ice-aktar", { veri });
    $("ynIceSonuc").innerHTML = `<span class="ok">${j.yuklenen} ilaç yüklendi.</span>
      Atlanan: ${j.atlanan.length}` + (j.atlanan.length ? tablo(j.atlanan.map((a) => ({ kayıt: a.kayit, neden: a.neden }))) : "");
    yonetimYukle();
  } catch (e) { $("ynIceSonuc").innerHTML = `<span class="flag">${esc(e.message)}</span>`; }
}

async function yedekAl() {
  $("ynYedekSonuc").textContent = "Yedek alınıyor...";
  try {
    const j = await api("/api/admin/yedek", {});
    $("ynYedekSonuc").innerHTML = `<span class="${j.sonuc === "eksiksiz" ? "ok" : "flag"}">${esc(j.sonuc)}</span> ·
      ${esc(j.dosya)}, ${j.boyut_mb} MB, ${j.sure_sn} sn, ${j.tablo} tablo
      ${Object.keys(j.farklar || {}).length ? `<div class="flag">Fark: ${esc(JSON.stringify(j.farklar))}</div>` : ""}`;
  } catch (e) { $("ynYedekSonuc").innerHTML = `<span class="flag">${esc(e.message)}</span>`; }
}

async function bildirimTest() {
  $("ynTestSonuc").textContent = "Gönderiliyor...";
  try {
    const j = await api("/api/bildirim/test", {});
    $("ynTestSonuc").innerHTML = tablo((j.bildirimler || []).map((b) => ({
      kanal: b.kanal, alıcı: b.alici, durum: b.durum, hata: b.hata_metni || "yok",
    })));
    bildirimDurumYukle();
  } catch (e) { $("ynTestSonuc").innerHTML = `<span class="flag">${esc(e.message)}</span>`; }
}
