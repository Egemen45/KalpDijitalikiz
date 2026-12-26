/* Sayfa: Karmaşık sorgular (rapor 13.3) – her sorgunun tanımı veri tabanından okunur
   (pg_get_functiondef / pg_get_viewdef), çalıştırılır ve sonucu süresiyle birlikte gösterilir. */
"use strict";
PAGES.sorgular = {
  html: () => `
<section class="teknik">
<div class="bolum">
  <h1>Sorgular</h1>
  <div class="small muted">Sorgular PostgreSQL 19 + pgvector üzerinde çalışır. SQL metni doğrudan veri
    tabanındaki nesne tanımından okunur, yani ekranda gördüğünüz kod çalışan koddur.</div>
  <div id="sorguListe" class="sorgular">Yükleniyor...</div>
</div>
<div class="bolum">
  <div class="row"><h2 class="grow" id="sonucBaslik">Sonuç</h2><span id="sonucBilgi" class="small muted"></span></div>
  <div id="sonucEk" class="small"></div>
  <div id="sonucTablo" class="small muted">Bir sorgu seçip "Çalıştır" deyin.</div>
</div></section>`,

  ac() { sorgulariYukle(); },
};

async function sorgulariYukle() {
  let j;
  try { j = await api("/api/sorgu/liste"); } catch (e) { $("sorguListe").textContent = "Sorgu listesi alınamadı."; return; }
  $("sorguListe").innerHTML = j.sorgular.map((s) => `
    <div class="sorgu">
      <div class="row">
        <div class="grow"><b>${esc(s.ad)}</b>
          <div class="small muted">${esc(s.aciklama)}</div>
          <div class="small muted">Nesne: <code>${esc(s.nesne)}</code> (${esc(s.tur)}), parametreler: ${s.parametreler.map(esc).join(", ")}</div></div>
        <button class="primary" data-k="${s.kod}">Çalıştır</button>
      </div>
      <details><summary>SQL tanımını göster</summary><pre class="sql">${esc(s.sql || "(veri tabanı yok)")}</pre></details>
      <div class="row small">
        ${s.kod === "benzer_vaka_dagilim" ? `<label>k<input type="number" id="sq_k" value="10" min="1" max="50"></label>
          <label>Cinsiyet<select id="sq_sex"><option value="">hepsi</option><option value="F">K</option><option value="M">E</option></select></label>
          <label>Üst sınıf<select id="sq_sup"><option value="">hepsi</option><option>NORM</option><option>MI</option><option>STTC</option><option>CD</option><option>HYP</option></select></label>` : ""}
        ${s.kod === "senaryo_zaman_serisi" ? `<label>Senaryo<select id="sq_sen"><option value="">(ölçümü olan en son senaryo)</option></select></label>` : ""}
      </div>
    </div>`).join("");
  $("sorguListe").querySelectorAll("button[data-k]").forEach((b) => b.onclick = () => sorguCalistir(b.dataset.k));
  senaryoSecenekleri();
}

/** S2'nin senaryo listesi: yalnızca ölçümü (parçası) olan senaryolar; boş senaryo seçilip boş tablo gelmesin. */
async function senaryoSecenekleri() {
  if (!has("sq_sen")) return;
  try {
    const j = await api("/api/senaryolar?en_az_parca=1");
    $("sq_sen").innerHTML = `<option value="">(ölçümü olan en son senaryo)</option>` +
      (j.senaryolar || []).map((s) => `<option value="${esc(s.senaryo_kodu)}">${esc(s.senaryo_kodu)} – ${esc(s.ilac)}, ${s.parca} parça</option>`).join("");
  } catch (e) { /* liste alınamazsa varsayılan seçenek kalır */ }
}

async function sorguCalistir(kod) {
  const g = { kod };
  if (kod === "benzer_vaka_dagilim") {
    g.k = +($("sq_k")?.value || 10);
    if ($("sq_sex")?.value) g.cinsiyet = $("sq_sex").value;
    if ($("sq_sup")?.value) g.ust_sinif = $("sq_sup").value;
  }
  if (kod === "senaryo_zaman_serisi" && $("sq_sen")?.value) g.senaryo_kodu = $("sq_sen").value;
  $("sonucTablo").textContent = "Çalışıyor...";
  let j;
  try { j = await api("/api/sorgu/calistir", g); }
  catch (e) { $("sonucTablo").innerHTML = `<span class="flag">${esc(e.message)}</span>`; return; }
  $("sonucBaslik").textContent = j.ad;
  $("sonucBilgi").textContent = `${j.satir_sayisi} satır, ${j.sure_ms} ms`;
  let ek = "";
  if (j.dagilim) {
    ek += `<div class="ratio">` + j.dagilim.map((d) =>
      `<div class="r"><span>${esc(d.ust_sinif)}</span><div class="bar"><i style="width:${d.oran * 100}%"></i></div><span>%${fmt(d.oran * 100)}</span></div>`).join("") + `</div>`;
    ek += `<div class="kv small">` + kv(j.istatistik || {}) + `</div>`;
    if (j.ornek_uyarisi) ek += `<div class="flag small">Örneklem az – güvenilirlik düşük</div>`;
    ek += `<div class="small muted">${esc(j.ibare || "")}</div>`;
  }
  if (j.senaryo_kodu) ek += `<div class="small muted">Senaryo: <b>${esc(j.senaryo_kodu)}</b></div>`;
  $("sonucEk").innerHTML = ek;
  $("sonucTablo").innerHTML = tablo(j.satirlar);
}
