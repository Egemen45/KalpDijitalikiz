/* Sayfa: İlaç simülasyonu – senaryo kontrolü, QTcF hedef/ölçüm grafiği, benzer ilaç yanıtları,
   hekim kararı (teşhis + bulgu notu) ve veri tabanındaki geçmiş senaryolar.
   Gereksinimler: FG-01…06, FG-11, FG-15…24, FG-30, FG-42…44, VTG-19…23, VTG-30. */
"use strict";
PAGES.ilac = {
  html: () => `
<section class="teknik"><h1>İlaç simülasyonu</h1><p class="muted">Seçilen ilacın sağlıklı gönüllülerde ölçülen ortalama etkisi, akan sinyale uygulanır.</p>
<div class="grid2">
  <aside class="col">
    <section class="bolum drugcard">
      <h2>İlaç seçin</h2>
      <label>İlaç (ECGRDVQ, tek doz)<select id="drugSel"></select></label>
      <div id="drugNote" class="small muted"></div>
      <label>Zaman sıkıştırma<select id="drugComp"></select></label>
      <div class="btnrow">
        <button id="btnDrugStart" class="primary">İlacı uygula</button>
        <button id="btnDrugStop">Durdur</button>
      </div>
      <div id="drugStatus" class="small muted">Kayıt yükleyip akışı başlatın; ilaç öncesi kayıt için en az 30 sn akış gerekir.</div>
      <div class="small warnline">Simülasyon: sağlıklı gönüllülerdeki ortalama etki – bu hastanın gerçek yanıtı değildir, tedavi önerisi değildir.</div>
    </section>

    <section class="bolum">
      <h2>Hekim kararı ve bulgu notu</h2>
      <div class="small muted">Senaryo bitince teşhis girilmezse kayıt <b>etiketsiz</b> kalır.</div>
      <label>Senaryo<select id="krSenaryo"></select></label>
      <label>Teşhis<input id="krTeshis" type="text" placeholder="ör. ilaca bağlı QT uzaması"></label>
      <label>Bulgu notu<textarea id="krNot" rows="3" placeholder="Gözlem ve yorum"></textarea></label>
      <label>Geri bildirim<select id="krGeri">
        <option value="">Seçilmedi</option><option value="yararli">Benzer vakalar yararlı</option>
        <option value="yararsiz">Yararsız</option><option value="belirsiz">Belirsiz</option></select></label>
      <button id="btnKarar" class="primary">Kararı kaydet</button>
      <div id="krSonuc" class="small muted"></div>
    </section>
  </aside>

  <section class="col">
    <section class="bolum">
      <div class="row"><h2 class="grow">İlaç etkisi: QTcF değişimi</h2><span id="drugChartInfo" class="small muted">Senaryo yok</span></div>
      <canvas id="drugChart" class="chart drug"></canvas>
      <div class="legend small">
        <span><i class="sw" style="background:#2c5f94"></i> Hedef ΔΔQTcF (ECGRDVQ ortalaması ± SD)</span>
        <span><i class="sw" style="background:#1d2b36"></i> Algoritmanın simüle sinyalde ölçtüğü ΔQTcF</span>
        <span><i class="sw" style="background:#a3262a"></i> Uyarı eşiği</span>
      </div>
      <h3>Benzer ilaç yanıtları (değişim vektörü: parça − ilaç öncesi bazal)</h3>
      <div class="row">
        <label>İlaç filtresi<select id="dqDrug"><option value="">hepsi</option></select></label>
        <label class="chk"><input type="checkbox" id="dqSims" checked> Geçmiş simülasyonlar dahil</label>
        <button id="btnDq">Uygula</button>
      </div>
      <div id="dsMeta" class="small muted">Senaryo çalışırken her parça için ECGRDVQ'daki gerçek ilaç yanıtları aranır.</div>
      <div class="dsgrid">
        <div id="dsRatio" class="ratio"></div>
        <div id="dsList" class="simlist"></div>
      </div>
    </section>

    <section class="bolum">
      <div class="row"><h2 class="grow">Veri tabanındaki senaryolar</h2>
        <button id="btnSenYenile" class="small">Yenile</button>
        <a href="/api/export/senaryo.json" download>JSON</a>
        <a href="/api/export/senaryo.xlsx" download>XLSX</a></div>
      <div id="senaryoTablo" class="small muted">Yükleniyor...</div>
    </section>
  </section>
</div></section>`,

  ac() {
    const t = S.drugTable;
    if (t) {
      $("drugSel").innerHTML = Object.entries(t.drugs).map(([k, d]) =>
        `<option value="${k}">${esc(d.name)}${d.dose ? " " + esc(d.dose) : ""}, tepe ΔΔQTcF ${fmt(d.peak_ddqtcf_ms)} ms @ ${d.peak_h} sa</option>`).join("");
      $("drugComp").innerHTML = t.compressions_s_per_h.map((c) =>
        `<option value="${c}" ${c === t.default_compression_s_per_h ? "selected" : ""}>1 ilaç saati = ${c} sn akış (24 sa ≈ ${fmt(24 * c / 60)} dk)</option>`).join("");
      const note = () => { const d = t.drugs[$("drugSel").value]; $("drugNote").textContent = d ? d.note : ""; drawDrug(); };
      $("drugSel").onchange = note; note();
      $("dqDrug").innerHTML = `<option value="">hepsi</option>` + Object.entries(t.drugs).map(([k, d]) => `<option value="${k}">${esc(d.name)}</option>`).join("");
    } else {
      $("drugStatus").textContent = "İlaç etki tablosu yüklenemedi (ECGRDVQ klasörü / data/drug_effects.json).";
    }
    $("btnDq").onclick = () => api("/api/drug/query", { drug: $("dqDrug").value || null, include_simulations: $("dqSims").checked })
      .then(() => { $("dsMeta").textContent = "Filtre uygulandı; sonraki parçadan itibaren geçerli."; }).catch(() => { });
    $("btnDrugStart").onclick = () => api("/api/drug/start", { drug: $("drugSel").value, compression_s_per_h: +$("drugComp").value })
      .then((j) => { $("drugStatus").textContent = `Başlatılıyor... bazal QTcF ${fmt(j.baseline.qtcf_ms)} ms, HR ${fmt(j.baseline.hr_bpm)}/dk`; }).catch(() => { });
    $("btnDrugStop").onclick = () => api("/api/drug/stop", {}).catch(() => { });
    $("btnKarar").onclick = kararKaydet;
    $("btnSenYenile").onclick = senaryolariYukle;
    senaryolariYukle();
  },
  tazele(ne) {
    if (ne === "olcum" || ne === "olay") return;
    renderDrugStatus();
    if (ne !== "ikiz") { drawDrug(); renderDrugSimilar(S.drugSimilar, S.drugResults.at(-1)); }
  },
};

async function senaryolariYukle() {
  try {
    const j = await api("/api/senaryolar");
    const sen = j.senaryolar || [];
    $("krSenaryo").innerHTML = `<option value="">(oturuma genel not)</option>` +
      sen.map((s) => `<option value="${esc(s.senaryo_kodu)}">${esc(s.senaryo_kodu)}, ${esc(s.ilac)}, ${esc(s.etiket_durumu)}</option>`).join("");
    $("senaryoTablo").innerHTML = (j.not ? `<div class="muted small">${esc(j.not)}</div>` : "") + tablo(sen.map((s) => ({
      senaryo: s.senaryo_kodu, ilaç: s.ilac, hasta: s.hasta, parça: s.parca,
      başlangıç: s.uygulama_zamani, bitiş: s.bitis_nedeni || "yok", etiket: s.etiket_durumu,
      teşhis: s.teshis || "yok", "bazal QTcF": s.bazal_qtcf_ms,
      "ort. hata ms": s.sonuc_ozeti?.mae_ms ?? "yok",
    })));
  } catch (e) { $("senaryoTablo").innerHTML = `<div class="muted small">Senaryo listesi alınamadı.</div>`; }
}

async function kararKaydet() {
  const g = { senaryo_kodu: $("krSenaryo").value || null, teshis: $("krTeshis").value,
              bulgu_notu: $("krNot").value, geri_bildirim: $("krGeri").value || null };
  try {
    const j = await api("/api/karar", g);
    $("krSonuc").innerHTML = `<span class="ok">Kaydedildi (karar #${j.karar_id}).</span> Senaryo etiketi tetikleyiciyle güncellendi.`;
    $("krTeshis").value = ""; $("krNot").value = "";
    senaryolariYukle();
  } catch (e) { $("krSonuc").innerHTML = `<span class="flag">${esc(e.message)}</span>`; }
}

// ------------------------------------------------------------------ senaryo durumu ve çizimi
async function loadDrugState() {
  try {
    const j = await api("/api/drug/state");
    if (j.active) { S.drug = j.active; S.drugResults = j.active.results || []; S.drugSimilar = j.active.last_similar; }
    else if (j.past && j.past.length) { S.drugEnded = j.past[j.past.length - 1]; S.drugResults = S.drugEnded.results || []; S.drugSimilar = S.drugEnded.last_similar; }
  } catch (e) { }
  tazele("ilac");
}
function renderDrugStatus() {
  if (!has("drugStatus")) return;
  const card = document.querySelector(".drugcard");
  const p = S.drug?.params, live = S.drugLive;
  if (card) card.classList.toggle("active", !!p);
  if (has("btnDrugStart")) { $("btnDrugStart").disabled = !!p || !S.rec; $("btnDrugStop").disabled = !p; }
  const res = S.drugResults, err = res.filter((r) => r.error_ms != null).map((r) => Math.abs(r.error_ms));
  const mae = err.length ? (err.reduce((a, b) => a + b, 0) / err.length) : null;
  const last = [...res].reverse().find((r) => r.measured_dqtcf_ms != null);
  if (p) {
    const e = live?.effect;
    $("drugStatus").innerHTML = `<b>${esc(p.drug_name)} ${esc(p.dose || "")}</b>, ilaç saati <b>${fmt(live?.hours, 2)}</b> / 24<br>
      Bazal (ilaç öncesi ${p.baseline.segments.length} parça): QTcF ${fmt(p.baseline.qtcf_ms)} ms, HR ${fmt(p.baseline.hr_bpm)}/dk<br>
      Uygulanan etki: ΔΔQTcF ${fmt(e?.ddqtcf_ms, 1)} ms, ΔΔHR ${fmt(e?.ddhr_bpm, 1)}/dk<br>
      Ölçülen (son parça): ΔQTcF ${last ? fmt(last.measured_dqtcf_ms, 1) : "--"} ms, hedef–ölçüm ort. hata ${fmt(mae, 1)} ms (${res.length} parça)`;
  } else if (S.drugEnded) {
    const sm = S.drugEnded.summary || {};
    $("drugStatus").innerHTML = `Son senaryo: <b>${esc(S.drugEnded.params.drug_name)}</b> – ${esc(S.drugEnded.end_reason || "bitti")}<br>
      ${sm.segments} parça, ort. hata ${fmt(sm.mae_ms, 1)} ms, en yüksek ölçülen ΔQTcF ${fmt(sm.max_measured_dqtcf_ms, 0)} ms`;
  } else if (S.rec) {
    $("drugStatus").textContent = "Akış başladıktan ≥ 30 sn sonra bir ilaç seçip uygulayın (ilaç öncesi kayıt otomatik alınır).";
  } else {
    $("drugStatus").textContent = "Önce kalp ekranında bir hasta seçin.";
  }
}
function renderDrugSimilar(si, d) {
  if (!has("dsList")) return;
  if (si) S.drugSimilar = si;
  if (!si) { $("dsRatio").innerHTML = ""; $("dsList").innerHTML = ""; return; }
  const f = Object.entries(si.filters || {}).map(([k, v]) => `${k}=${v}`).join(", ");
  $("dsMeta").innerHTML = `${d ? `İlaç saati ${fmt(d.hours, 1)}, ölçülen ΔQTcF ${fmt(d.measured_dqtcf_ms, 0)} ms, ` : ""}`
    + `arşiv ${si.archive_size} ECGRDVQ yanıtı + ${si.simulations} simülasyon parçası, k=${si.k}${f ? ", filtre: " + esc(f) : ""}, ${fmt(si.latency_ms, 1)} ms<br>`
    + `En yüksek benzerlik <b>${fmt(si.top_similarity, 3)}</b> (eşik ${fmt(si.threshold, 3)})`
    + `${si.low_similarity ? ` <span class="flag">· bilinen ilaç yanıtlarına yeterince benzemiyor</span>` : ""}`
    + `${si.reliability_warning ? ` <span class="flag">· örneklem az</span>` : ""}`
    + `, komşuların core-lab ΔΔQTcF ort. <b>${fmt(si.neighbor_mean_ddqtcf_ms, 0)}</b> ms`
    + (si.neighbor_ddqtcf_range_ms ? ` (${fmt(si.neighbor_ddqtcf_range_ms[0], 0)}...${fmt(si.neighbor_ddqtcf_range_ms[1], 0)})` : "")
    + `, ΔΔHR ${fmt(si.neighbor_mean_ddhr_bpm, 1)}/dk`;
  $("dsRatio").innerHTML = Object.entries(si.drug_ratio || {}).map(([k, v]) => `<div class="r"><span>${esc(k)}</span><div class="bar"><i style="width:${v * 100}%"></i></div><span>%${fmt(v * 100)}</span></div>`).join("")
    + `<div class="small muted">${esc(si.note)}</div>`;
  $("dsList").innerHTML = (si.neighbors || []).map((n) => `<div class="ds ${n.below_threshold ? "low" : ""}">
      <span><b>${esc(n.drug_name)}</b><br>${fmt(n.hours, 1)}. saat</span>
      <div><div class="bar"><i style="width:${n.similarity * 100}%"></i></div><span class="small muted">${n.source === "simülasyon"
        ? `<span class="srcsim">simülasyon</span>, ${esc(n.record)}, ölçülen ΔQTcF ${fmt(n.ref_ddqtcf_ms, 0)} ms`
        : `ECGRDVQ, ${esc(n.synthetic_name)} ${n.age}${n.sex === "F" ? "K" : "E"}, core-lab ΔΔQTcF ${fmt(n.ref_ddqtcf_ms, 0)} ms, ΔΔHR ${fmt(n.ref_ddhr_bpm, 1)}`}</span></div>
      <span class="small">${fmt(n.similarity, 3)}</span></div>`).join("");
}
function drawDrug() {
  if (!has("drugChart")) return;
  const [ctx, w, h] = fitCanvas($("drugChart"));
  const t = S.drugTable; if (!t) return;
  const key = S.drug?.params.drug || S.drugEnded?.params.drug || $("drugSel")?.value;
  const d = t.drugs[key]; if (!d) return;
  const res = S.drugResults.filter((r) => r.drug === key);
  const hNow = Math.max(0, ...res.map((r) => r.hours), S.drugLive?.hours || 0);
  const x1 = Math.min(24, Math.max(8, Math.ceil(hNow + 1))), y0 = -20, y1 = 110, pad = { l: 40, r: 8, t: 12, b: 24 };
  ctx.clearRect(0, 0, w, h);
  const X = (v) => pad.l + (w - pad.l - pad.r) * v / x1, Y = (v) => pad.t + (h - pad.t - pad.b) * (1 - (Math.min(y1, Math.max(y0, v)) - y0) / (y1 - y0));
  ctx.strokeStyle = RENK.cizgi; ctx.fillStyle = RENK.soluk; ctx.font = '15px Haskoy, sans-serif'; ctx.lineWidth = 1;
  for (let v = -20; v <= 100; v += 20) { ctx.beginPath(); ctx.moveTo(pad.l, Y(v)); ctx.lineTo(w - pad.r, Y(v)); ctx.stroke(); ctx.fillText(v, 2, Y(v) + 3); }
  for (let hh = 0; hh <= x1; hh += x1 > 12 ? 4 : 1) ctx.fillText(hh + "sa", X(hh) - 10, h - 4);
  const pts = d.points.filter((p) => p.h <= x1);
  ctx.fillStyle = "rgba(44,95,148,.16)"; ctx.beginPath();
  pts.forEach((p, i) => { const x = X(p.h), y = Y(p.ddqtcf_ms + p.ddqtcf_sd); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  [...pts].reverse().forEach((p) => ctx.lineTo(X(p.h), Y(p.ddqtcf_ms - p.ddqtcf_sd))); ctx.closePath(); ctx.fill();
  ctx.strokeStyle = RENK.toplar; ctx.lineWidth = 2; ctx.beginPath();
  pts.forEach((p, i) => { const x = X(p.h), y = Y(p.ddqtcf_ms); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }); ctx.stroke();
  ctx.strokeStyle = RENK.atar; ctx.setLineDash([5, 4]); ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(pad.l, Y(t.delta_qtc_alert_ms)); ctx.lineTo(w - pad.r, Y(t.delta_qtc_alert_ms)); ctx.stroke(); ctx.setLineDash([]);
  ctx.fillStyle = RENK.atar; ctx.fillText(`ΔQTc > ${t.delta_qtc_alert_ms} ms uyarısı`, w - 170, Y(t.delta_qtc_alert_ms) - 3);
  ctx.fillStyle = RENK.murekkep;
  for (const r of res) if (r.measured_dqtcf_ms != null) { ctx.beginPath(); ctx.arc(X(r.hours), Y(r.measured_dqtcf_ms), 2.6, 0, 7); ctx.fill(); }
  if (S.drugLive?.hours != null && S.drug) { ctx.strokeStyle = RENK.soluk; ctx.beginPath(); ctx.moveTo(X(S.drugLive.hours), pad.t); ctx.lineTo(X(S.drugLive.hours), h - pad.b); ctx.stroke(); }
  if (has("drugChartInfo")) $("drugChartInfo").textContent = `${d.name}${d.dose ? " " + d.dose : ""}, ${S.drug ? "çalışıyor" : S.drugEnded ? "bitti" : "önizleme (hedef eğri)"}, ${res.length} parça`;
}

