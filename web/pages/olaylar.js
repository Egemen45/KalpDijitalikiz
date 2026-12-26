/* Teknik sayfa: uyarı kayıtları – canlı uyarılar, veri tabanındaki geçmiş (tetikleyici dahil) ve bildirim
   giden kutusu. Gereksinimler: FG-45/46/47, VTG-01/24/25, rapor 12. */
"use strict";
PAGES.olaylar = {
  html: () => `
<section class="teknik"><h1>Uyarı kayıtları</h1>
<p class="muted">Uyarılar algoritmanın dikkat çektiği anlardır, teşhis değildir.</p>
<div class="grid2">
  <div class="bolum">
    <div class="row"><h2 class="grow">Bu oturum</h2><label>Kaynak<select id="evFilter"><option value="">Hepsi</option><option value="kural">Kural</option>
      <option value="istatistik">İstatistik</option><option value="vektör">Vektör benzerliği</option><option value="simülasyon">İlaç simülasyonu</option></select></label></div>
    <ol id="events" class="uyarilar"></ol>
  </div>
  <div class="bolum">
    <div class="row"><h2 class="grow">Veri tabanındaki geçmiş</h2><button id="btnUyariYenile">Yenile</button></div>
    <p class="muted">Kaynağı "tetikleyici" olan satırları, ölçüm sınırı aşınca veri tabanının kendisi yazar.</p>
    <div id="uyariTablo"></div>
    <div class="row"><h2 class="grow">E-posta ve SMS bildirimleri</h2><button id="btnBildirimYenile">Yenile</button></div>
    <div id="bildirimDurum" class="kv small"></div><div id="bildirimTablo"></div>
    <p class="muted">Alıcı ve sunucu bilgileri yalnızca .env dosyasındadır; parola hiçbir ekranda gösterilmez.</p>
  </div>
</div></section>`,
  ac() {
    $("evFilter").value = S.evFilter;
    $("evFilter").onchange = () => { S.evFilter = $("evFilter").value; this.tazele("olay"); };
    $("btnUyariYenile").onclick = uyarilariYukle;
    $("btnBildirimYenile").onclick = bildirimleriYukle;
    uyarilariYukle(); bildirimleriYukle();
  },
  tazele(ne) { if (ne === "olay" || ne === "hepsi") $("events").innerHTML = uyariListesi(S.hist.events.filter((e) => !S.evFilter || e.category === S.evFilter)); },
};

async function uyarilariYukle() {
  try {
    // oturum yoksa 404 döner; bu beklenen bir durum olduğu için üst banda uyarı basmıyoruz
    const r = await fetch("/api/db/history");
    if (!r.ok) throw new Error("oturum yok");
    const j = await r.json();
    const a = (j.alerts || []).slice().reverse();
    $("uyariTablo").innerHTML = tablo(a.map((u) => ({
      zaman: u.olusma_zamani, "sim sn": u.sim_zamani_sn, tür: u.tur, kaynak: u.kaynak,
      önem: u.onem, neden: (u.neden || "").slice(0, 70),
    })));
  } catch (e) {
    $("uyariTablo").innerHTML = `<div class="muted">Veri tabanı uyarı geçmişi yok (oturum veya DB bulunamadı).</div>`;
  }
}

async function bildirimleriYukle() {
  try {
    const j = await api("/api/bildirim");
    const d = j.durum || {};
    $("bildirimDurum").innerHTML = kv({
      "Bildirim etkin": d.etkin ? "evet" : "hayır (.env: CT_BILDIRIM_ENABLED)",
      "E-posta hazır": d.eposta_hazir ? `evet (${d.smtp_host})` : "hayır",
      "SMS hazır": d.sms_hazir ? "evet" : "hayır",
      "Alıcı (oturum sahibi)": d.sahip_haric ? `${d.oturum_sahibi} (gönderim kapalı)` : d.oturum_sahibi || (d.alici_eposta || []).join(", ") || "yok",
      "Gönderilen / hata / bastırılan": `${d.gonderilen} / ${d.hata} / ${d.bastirilan}`,
      "Son hata": d.son_hata || "yok",
    });
    $("bildirimTablo").innerHTML = tablo((j.kayitlar || []).map((b) => ({
      id: b.bildirim_id, zaman: b.olusma, kanal: b.kanal, alıcı: b.alici,
      konu: (b.konu || "").slice(0, 44), durum: b.durum, hata: (b.hata_metni || "").slice(0, 40),
    })));
  } catch (e) { $("bildirimTablo").innerHTML = `<div class="muted">Bildirim kaydı okunamadı.</div>`; }
}
