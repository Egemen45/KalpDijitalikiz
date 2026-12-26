/* Ana ekran: canlı atan kalp, en çok benzeyen hastalar ve EKG şeridi. Ayrıntılar <dialog> panellerindedir.
   Gereksinimler: FG-15…27, FG-41, FG-45…47, VTG-03, VTG-18, VTG-26. */
"use strict";
const A = { kalpCiz: null, kalpHata: false, serit: {}, oniki: [], panel: null, oniKi: { filtre: true, kazanc: 0, referans: false },
  pencere: 300, raporAcildi: false, nabizBekle: false };

PAGES.ana = {
  html: () => `
<section class="ana">
  <div class="okuma">
    <div id="bosDurum" hidden>
      <h1>Bir hasta seçin, kalbi atmaya başlasın</h1>
      <p>Kalp, seçtiğiniz hastanın kayıtlı EKG sinyaliyle atar. Aynı anda arşivdeki en benzer hastalar bulunur.</p>
      <button id="btnBasla" class="asil">Hasta seç</button>
    </div>
    <div id="canliDurum" hidden>
      <button id="btnNabiz" class="nabiz" title="Nabız geçmişini aç">Dakikada <b id="nabiz">--</b> atım</button>
      <p id="nabizYorum" class="yorum"></p>
      <p id="ritimSade" class="cumle"></p>
      <p id="ritimTip" class="tip"></p>
      <button id="btnUyari" class="uyari" hidden></button>
    </div>
  </div>
  <div id="kalp" class="kalp" role="img" aria-label="Hastanın EKG'siyle aynı anda atan, içi görünen kalp modeli"></div>
  <aside class="vakalar">
    <h2>En çok benzeyen hastalar</h2>
    <p id="vakaOzet" class="yorum"></p>
    <ol id="vakaListe"></ol>
    <button id="btnTumu" hidden>10 hastanın tümü ve nasıl bulundukları</button>
  </aside>
  <div id="ilacSerit" class="ilacSerit" hidden></div>
  <div class="serit">
    <div class="seritUst"><span id="seritNot">Kalbin elektrik sinyali (EKG). Her sivri tepe bir atım.</span><button id="btnOniki">12 açıdan göster</button></div>
    <canvas id="serit" role="img" aria-label="Akan EKG çizgisi"></canvas>
  </div>
</section>
<dialog id="panel" class="panel"><div class="panelUst"><h2 id="panelBaslik"></h2><button id="panelKapat">Kapat</button></div><div id="panelIc"></div></dialog>`,

  ac() {
    $("btnHasta").onclick = $("btnBasla").onclick = () => panelAc("hasta");
    $("btnOynat").onclick = () => oynatDurdur().catch(() => { });
    $("btnNabiz").onclick = () => panelAc("gecmis");
    $("btnUyari").onclick = () => panelAc("uyari");
    $("btnTumu").onclick = () => panelAc("vakalar");
    $("btnOniki").onclick = () => panelAc("oniki");
    $("btnIlac").onclick = () => panelAc("ilac");
    $("panelKapat").onclick = () => $("panel").close();
    $("panel").onclose = () => { if ($("panel").open) return; A.panel = null; $("panelIc").innerHTML = ""; };   // olay gecikmeli gelir; bu arada başka panel açılmış olabilir
    $("panel").onclick = (e) => { if (e.target === $("panel")) $("panel").close(); };     // dışına tıklayınca kapanır
    A.kalpCiz = null; A.serit = {};
    import("/static/kalp.js?v=24").then((m) => m.kalpKur($("kalp"))).then((ciz) => { if (S.sayfa === "ana") A.kalpCiz = ciz; })
      .catch((e) => { console.error(e); A.kalpHata = true; if (has("kalp")) $("kalp").innerHTML = `<div class="kalpYedek"><i id="kalpNokta"></i><p>3B kalp bu tarayıcıda açılamadı. Nokta, kalbin atımlarını gösteriyor.</p></div>`; });
  },
  birak() { A.kalpCiz = null; A.panel = null; },

  kare() {
    if (A.kalpCiz) {
      const v = A.kalpCiz(S.bas, S.fs, S.vurular);
      if (v && v !== S.sonKasilma) S.sonKasilma = v;
    } else if (has("kalpNokta")) {
      const v = [...S.vurular].reverse().find((b) => b.s <= S.bas), t = v ? (S.bas - v.s) / S.fs : 1;
      $("kalpNokta").style.transform = `scale(${1 + 0.25 * Math.exp(-t * 7)})`;
    }
    seritCiz($("serit"), A.serit);
    if (A.panel === "oniki" && has("oniki")) onikiCiz($("oniki"), A.oniki, A.oniKi);
  },

  tazele(ne) {
    if (ne === "olcum") return;
    if (ne === "hepsi" || ne === "akis") baslikYaz();
    if (ne === "hepsi" || ne === "ikiz" || ne === "parca") okumaYaz();
    if (ne === "hepsi" || ne === "olay") uyariYaz();
    if (ne === "hepsi" || ne === "parca") vakalariYaz();
    if (ne !== "olcum") ilacYaz();
    if (A.panel && (ne === "parca" || ne === "olay" || ne === "boyut" || ne === "akis")) PANEL[A.panel].tazele?.(ne);
  },
};

// ------------------------------------------------------------------ ana ekranın yazıları
function baslikYaz() {
  const i = S.sonTwin?.identity, var_ = !!S.rec;
  $("bosDurum").hidden = var_; $("canliDurum").hidden = !var_;
  yaz("hastaAdi", var_ && i ? `${i.synthetic_name}, ${kisiMetni(i.age, i.sex)}` : "");
  yaz("btnHasta", var_ ? "Hasta değiştir" : "Hasta seç");
  $("btnHasta").hidden = !var_;
  $("btnOynat").hidden = !var_;
  yaz("btnOynat", S.running ? "Durdur" : S.state === "kayıt sonu" ? "Baştan başlat" : "Devam et");
  $("btnOniki").hidden = !var_;
  $("btnIlac").hidden = !var_ || !!S.drugLive;
}

// ------------------------------------------------------------------ ilaç: ilerleme şeridi ve yazılı sonuç
const dozMetni = (s) => String(s || "").replace(/\bug\b/, "µg");
const saatMetni = (h) => {
  const t = Math.max(0, Math.round(h * 60)), s = Math.floor(t / 60), dk = t % 60;
  return s ? `${s} saat${dk ? ` ${dk} dakika` : ""}` : `${dk} dakika`;
};
function ilacYaz() {
  const d = S.drugLive, el = $("ilacSerit");
  if (!has("ilacSerit")) return;
  el.hidden = !d && !S.drugEnded;
  if (!d) {                                   // senaryo bitti: sonuç yine de açılabilsin
    A.raporAcildi = false;
    if (!S.drugEnded) { el.dataset.ilac = ""; return; }
    const b = S.drugEnded, en = b.summary?.max_measured_dqtcf_ms;
    if (el.dataset.ilac !== "bitti-" + b.params.drug) {
      el.dataset.ilac = "bitti-" + b.params.drug;
      el.innerHTML = `<span class="bas">${esc(b.params.drug_name)} bitti</span>
        <span class="sayi">${esc(b.end_reason || "")}${en == null ? "" : ` · en yüksek değişim ${en >= 0 ? "+" : ""}${fmt(en)} ms`}</span>
        <span class="dugmeler"><button id="btnRapor">Sonucu göster</button><button id="btnIlacKapat">Kaldır</button></span>`;
      $("btnRapor").onclick = () => panelAc("sonuc");
      $("btnIlacKapat").onclick = () => { S.drugEnded = null; ilacYaz(); };
    }
    return;
  }
  if (el.dataset.ilac !== d.drug) {        // iskelet bir kez kurulur, sonra yalnızca sayılar değişir
    el.dataset.ilac = d.drug;
    el.innerHTML = `<span class="bas">${esc(d.name)}${d.dose ? ` ${esc(dozMetni(d.dose))}` : ""} verildi</span>
      <span class="sayi" id="ilacGecen"></span>
      <span class="cubuk"><i id="ilacCubuk"></i></span>
      <span class="sayi" id="ilacOlcum"></span>
      <span class="dugmeler"><button id="btnRapor">Sonucu göster</button><button id="btnIlacDur">İlacı durdur</button></span>`;
    $("btnRapor").onclick = () => panelAc("sonuc");
    $("btnIlacDur").onclick = () => api("/api/drug/stop", {}).catch(() => { });
  }
  const tepede = d.hours >= d.peak_h;
  const kalanSn = Math.max(0, (d.peak_h - d.hours) * d.compression_s_per_h / Math.max(1, S.speed));
  yaz("ilacGecen", `${saatMetni(d.hours)} geçti` + (tepede ? " · en güçlü etkiyi geçti, etki azalıyor"
    : ` · en güçlü etki ${saatMetni(d.peak_h)} sonra (ekranda ${Math.round(kalanSn)} saniye)`));
  const c = $("ilacCubuk");
  c.style.width = `${Math.min(100, (tepede ? d.hours / Math.max(d.max_hours, d.peak_h) : d.hours / d.peak_h) * 100)}%`;
  c.className = tepede ? "tepe" : "";
  const son = d.last, q = son && !son.measurement_outlier ? son.measured_qtcf_ms : null;
  $("ilacOlcum").innerHTML = q == null
    ? "Toparlanma süresi ölçülüyor"
    : `Toparlanma süresi ${fmt(d.baseline_qtcf_ms)} → <b>${fmt(q)} ms</b> (${son.measured_dqtcf_ms >= 0 ? "+" : ""}${fmt(son.measured_dqtcf_ms)})`;
  if (!A.raporAcildi && tepede) { A.raporAcildi = true; panelAc("sonuc"); }   // etki süresi doldu: yazılı sonuç
}

/** Yazılı sonuç: sunucunun verdiği sayılardan sade cümleler. */
function raporHtml(r, bitti, neden) {
  if (!r) return `<p>Henüz ilaç verilmedi.</p>`;
  const n = r.now || r.peak, fark = n ? Math.round(n.dqtcf_ms - n.target_ddqtcf_ms) : null;
  const sinir = r.max_qtcf_ms != null && r.max_qtcf_ms > r.qtc_limit_ms;
  const bekHr = r.target_dhr_bpm || 0, olcHr = r.dhr_bpm;
  const hrCum = olcHr == null || Math.abs(olcHr) < 3
    ? `Kalp hızı belirgin değişmedi${Math.abs(bekHr) >= 3 ? ` (bu ilaçtan dakikada ${fmt(Math.abs(bekHr))} atım beklenirdi)` : ""}.`
    : `Kalp hızı dakikada ${fmt(Math.abs(olcHr))} atım ${olcHr > 0 ? "arttı" : "azaldı"}` +
      (Math.abs(bekHr) >= 3 ? ` (bu ilaçtan beklenen ${bekHr > 0 ? "+" : ""}${fmt(bekHr)}).`
        : "; bu ilacın etkisi değil, hastanın kendi değişimi.");
  return `<p class="yorum">${esc(ilacMetni(r.drug || "").sade)}. Tıptaki adı: ${esc(ilacMetni(r.drug || "").tip)}.</p>
    <p class="cumle">${esc(r.drug_name)}${r.dose ? ` ${esc(dozMetni(r.dose))}` : ""} verildi${bitti ? ` ve senaryo bitti (${esc(neden || "")})` : ""}.</p>
    ${r.peak ? `<p class="cumle">${saatMetni(r.peak.hours)} sonra kalbin her atımdan sonra toparlanma süresi
      <b>${fmt(r.baseline_qtcf_ms)} ms'den ${fmt(r.peak.qtcf_ms)} ms'ye</b> çıktı: ${r.peak.dqtcf_ms >= 0 ? "+" : ""}${fmt(r.peak.dqtcf_ms)} ms.</p>
      <p class="cumle">Bu ilaç için beklenen en yüksek değişim ${r.target_peak ? fmt(r.target_peak.ddqtcf_ms) : fmt(r.table_peak_ddqtcf_ms)} ms idi;
      ölçülen ${Math.abs(fark) <= 10 ? "beklenenle uyumlu" : "beklenenden " + (fark > 0 ? "yüksek" : "düşük")} çıktı.</p>` : ""}
    <p class="cumle">${hrCum}</p>
    ${sinir ? `<p class="cumle dikkat">Toparlanma süresi ${fmt(r.max_qtcf_ms)} ms'ye çıkarak güvenli kabul edilen
      ${fmt(r.qtc_limit_ms)} ms sınırını aştı; uyarı üretildi.</p>`
    : `<p class="cumle">Güvenli kabul edilen ${fmt(r.qtc_limit_ms)} ms sınırı aşılmadı.</p>`}
    <dl>
      <dt>İlaç öncesi</dt><dd>toparlanma ${fmt(r.baseline_qtcf_ms)} ms, nabız ${fmt(r.baseline_hr_bpm)}/dk</dd>
      <dt>Şu an</dt><dd>${n ? `${saatMetni(n.hours)}, ${n.dqtcf_ms >= 0 ? "+" : ""}${fmt(n.dqtcf_ms)} ms (beklenen ${n.target_ddqtcf_ms >= 0 ? "+" : ""}${fmt(n.target_ddqtcf_ms)} ms)` : "ölçüm bekleniyor"}</dd>
      <dt>Ölçülen parça</dt><dd>${r.measured_segments} / ${r.segments}${r.outliers ? `, ${r.outliers} parçada ölçüm güvenilir olmadığı için sayılmadı` : ""}</dd>
      <dt>Uygulama katsayısı</dt><dd>${fmt(r.gain, 2)} (ölçümdeki bilinen eksikliği telafi eder)</dd>
      ${r.baseline_spread_ms > 25 ? `<dt>Ölçüm payı</dt><dd>bu kayıtta ölçüm ±${fmt(Math.round(r.baseline_spread_ms / 2))} ms oynuyor, sonucu bu payla okuyun</dd>` : ""}
    </dl>
    <p class="yorum">Bu, ${r.subjects} sağlıklı gönüllüde ölçülen ortalama etkidir (ECGRDVQ çalışması); bu hastanın
      gerçek yanıtı değildir ve tedavi önerisi değildir.</p>`;
}
function okumaYaz() {
  if (!S.rec) return;
  const c = S.sonTwin?.current || {}, hr = c.hr_segment_bpm ?? c.hr_instant_bpm;
  yaz("nabiz", hr == null ? "--" : String(Math.round(hr)));
  yaz("nabizYorum", nabizYorumu(hr == null ? null : Math.round(hr)));
  const r = c.rhythm_code ? ritimMetni(c.rhythm_code) : null;
  yaz("ritimSade", r ? r.sade : "Atış düzeni için ilk 10 saniye ölçülüyor");
  yaz("ritimTip", r ? `Tıptaki adı: ${r.tip}` : "");
  // "U": algoritma ilk 10 atımdan hastanın normal atım şablonunu çıkarır, o sırada erken atım ayırt edemez
  yaz("seritNot", !S.vurular.length || S.vurular.at(-1).l === "U" ? "Kalbin elektrik sinyali (EKG). Program ilk 10 atımda bu hastanın normal atımını öğreniyor."
    : "Kalbin elektrik sinyali (EKG). Her sivri tepe bir atım, kırmızılar erken gelenler.");
}
function uyariYaz() {
  const e = S.hist.events.filter((o) => o.severity !== "bilgi" && o.type !== "Ritim değişimi").at(-1), b = $("btnUyari");
  b.hidden = !e;
  if (e) b.innerHTML = `<span>Son uyarı, ${fmtT(e.sim_time_s)}</span> ${esc(olayMetni(e).sade)}`;
}
const vakaHtml = (n, tam) => {
  const t = taniListesi(n), gor = tam ? t : t.slice(0, 1);
  return `<li class="${n.below_threshold ? "uzak" : ""}"><div class="vakaUst"><span>${kisiMetni(n.yas, n.cinsiyet)}</span><span class="oran">%${Math.round(n.similarity * 100)} benzer</span></div>
    ${gor.map((g) => `<p class="cumle">${esc(g.sade)}</p><p class="tip">Tıptaki adı: ${esc(g.tip)}${!tam && t.length > 1 ? `. ${t.length - 1} bulgu daha var` : ""}</p>`).join("")}</li>`;
};
const suzgecVar = () => ["sex", "age_min", "age_max", "superclass"].some((k) => (S.filtre[k] ?? "") !== "");
const arsivBoyu = () => { const v = S.offline?.vector; return v ? (v.archive + v.queries).toLocaleString("tr-TR") : "Arşivdeki bütün"; };
function vakalariYaz() {
  const s = S.lastSeg?.similarity, k = s?.neighbors || [];
  $("btnTumu").hidden = !k.length;
  yaz("btnTumu", `${k.length} hastanın tümü ve nasıl bulundukları`);
  if (!S.rec) { yaz("vakaOzet", "Hasta seçince arşivdeki en benzer kayıtlar burada görünür."); $("vakaListe").innerHTML = ""; return; }
  if (!s) { yaz("vakaOzet", "İlk 10 saniye toplanınca arşiv taranacak."); $("vakaListe").innerHTML = ""; return; }
  if (!k.length) { yaz("vakaOzet", "Seçtiğiniz süzgece uyan kayıt yok. Süzgeci genişletin."); $("btnTumu").hidden = false; yaz("btnTumu", "Süzgeci değiştir"); $("vakaListe").innerHTML = ""; return; }
  yaz("vakaOzet", s.low_similarity ? "Arşivde bu atışa yeterince benzeyen kayıt yok. En yakınları şunlar:"
    : suzgecVar() ? "Süzgeç açık: yalnızca seçtiğiniz gruptaki kayıtlar arandı."
    : `Son 10 saniye, ${arsivBoyu()} kayıtla ${fmt(Math.max(1, s.latency_ms))} milisaniyede karşılaştırıldı.`);
  $("vakaListe").innerHTML = k.slice(0, 3).map((n) => vakaHtml(n, false)).join("");
}

// ------------------------------------------------------------------ paneller
function panelAc(ad) {
  A.panel = ad; const p = PANEL[ad], d = $("panel");
  d.className = "panel " + (p.sinif || ""); yaz("panelBaslik", p.baslik);
  $("panelIc").innerHTML = p.html(); if (!d.open) d.showModal();
  p.ac?.(); p.tazele?.("ilk");
}
const HIZLAR = [1, 2, 5, 10];
const PANEL = {
  hasta: {
    baslik: "Hasta seç",
    html: () => `
      <h3>Sunum için uygun kayıtlar</h3>
      <div class="oneri">${SOZLUK.onerilen.map((o) => { const h = hastaBul(o.kayit); return `<button data-k="${o.kayit}" data-t="${o.t}"><b>${esc(o.baslik)}</b><span>${esc(h?.synthetic_name)}, ${h?.age} yaşında</span></button>`; }).join("")}</div>
      ${S.rec ? `<h3>Açık olan kayıt</h3>
      <div class="satir"><label class="genis">Kayıtta ilerle <output id="konumYazi"></output><input id="konum" type="range" min="0" max="${Math.floor(S.duration)}" step="1"></label>
        <label>Akış hızı<select id="hiz">${HIZLAR.map((h) => `<option value="${h}"${h === S.speed ? " selected" : ""}>${h === 1 ? "Gerçek zamanlı" : h + " kat hızlı"}</option>`).join("")}</select></label></div>` : ""}
      <h3>Bütün hastalar</h3>
      <p class="yorum">${S.patients.length} hasta, ${S.patients.reduce((a, p) => a + p.records.length, 0)} kayıt. Açıklamalar veri setinin kendi notlarından sadeleştirildi; algoritma bunları görmez.</p>
      <ul class="hastalar">${S.patients.map((p) => `<li><span>${esc(p.synthetic_name)}, ${kisiMetni(p.age, p.sex)}</span><div>${p.records.map((r) =>
        `<button data-k="${r.record_id}" data-t="0"${r.record_id === S.rec ? ' aria-current="true"' : ""}>${esc(kayitMetni(r.record_id) || r.record_id)}</button>`).join("")}</div></li>`).join("")}</ul>`,
    ac() {
      $("panelIc").querySelectorAll("button[data-k]").forEach((b) => b.onclick = async () => {
        $("panel").close(); try { await kayitBaslat(b.dataset.k, +b.dataset.t); } catch (e) { }
      });
      if (!has("konum")) return;
      $("konum").oninput = () => yaz("konumYazi", fmtT(+$("konum").value));
      $("konum").onpointerdown = () => { A.surukle = true; };
      $("konum").onchange = async () => { A.surukle = false; try { await api("/api/session/seek", { t_s: +$("konum").value }); } catch (e) { } };
      $("hiz").onchange = async () => { try { applyStream((await api("/api/session/speed", { speed: +$("hiz").value })).stream); } catch (e) { } };
    },
    tazele() { if (has("konum") && !A.surukle && S.sonStream) { $("konum").value = S.sonStream.position_s; yaz("konumYazi", `${fmtT(S.sonStream.position_s)} / ${fmtT(S.duration)}`); } },
  },

  ilac: {
    baslik: "İlaç ver",
    html: () => `
      <p>Seçtiğiniz ilaç, akmakta olan hastanın sinyaline uygulanır. İlaç hemen etki etmez: etkisi saatler
        içinde yavaşça çıkar, en güçlü hâline ulaşır, sonra azalır. Ekranda bu süre sıkıştırılarak gösterilir.</p>
      <p class="yorum">Etkiler, 22 sağlıklı gönüllüde ölçülmüş ortalamalardır (ECGRDVQ çalışması).
        Hastanın kendi atımları ve ritmi korunur, yalnızca dalgaların süresi değişir.</p>
      <h3>Etki süresi</h3>
      <div class="satir"><label>Bir ilaç saati kaç saniye sürsün
        <select id="ilacSik">${(S.drugTable?.compressions_s_per_h || [30, 60, 120]).map((c) =>
          `<option value="${c}"${c === 60 ? " selected" : ""}>${c} saniye (en güçlü etki ${fmt(2.5 * c / 60, 1)} dakikada)</option>`).join("")}</select></label></div>
      <h3>İlaç seçin</h3>
      <div class="ilaclar">${Object.entries(S.drugTable?.drugs || {}).map(([k, v]) => { const s = ilacMetni(k); return `
        <button data-k="${k}"><span class="ad">${esc(v.name)}${v.dose ? ` ${esc(dozMetni(v.dose))}` : ""}</span>
          <p>${esc(s.sade)}</p>
          <p class="tip">Tıptaki adı: ${esc(s.tip)} · beklenen en yüksek değişim ${fmt(v.peak_ddqtcf_ms)} ms, ${fmt(v.peak_h, 1)} saat sonra</p></button>`; }).join("")}</div>
      <p id="ilacNot" class="yorum dikkat" role="status"></p>`,
    ac() {
      $("panelIc").querySelectorAll("button[data-k]").forEach((b) => b.onclick = async () => {
        yaz("ilacNot", "");
        try {
          await api("/api/drug/start", { drug: b.dataset.k, compression_s_per_h: +$("ilacSik").value });
          A.raporAcildi = false;
          $("panel").close();
        } catch (e) { yaz("ilacNot", e.message || "İlaç uygulanamadı."); }
      });
    },
  },

  sonuc: {
    baslik: "İlacın etkisi",
    html: () => `<div class="rapor" id="raporIc"><p class="yorum">Sonuç hazırlanıyor…</p></div>`,
    async ac() {
      try {
        const j = await api("/api/drug/state");
        const a = j.active, g = !a && j.past?.length ? j.past[j.past.length - 1] : null;
        const s = a || g;
        $("raporIc").innerHTML = raporHtml(s?.report, !a && !!g, g?.end_reason);
      } catch (e) { $("raporIc").innerHTML = `<p>Sonuç alınamadı.</p>`; }
    },
    tazele(ne) { if (ne === "parca") this.ac(); },
  },

  vakalar: {
    baslik: "Benzer hastalar", sinif: "genis",
    html: () => `
      <h3>Nasıl bulundular?</h3>
      <p>Son 10 saniyelik sinyal ${S.offline?.feature_names?.length || 28} sayıya çevrilir: nabız, atımların ne kadar düzenli geldiği, dalgaların boyu ve genişliği.
        Bu sayılar bir vektördür. Veri tabanı, arşivdeki ${arsivBoyu()} kaydın vektörleri arasından en yakın olanları bulur.</p>
      <canvas id="vektor" class="vektor" role="img" aria-label="Son 10 saniyenin vektörü"></canvas>
      <p id="vektorNot" class="tip"></p>
      <div class="ikiSutun">
        <div><h3>Benzer hastaların bulguları</h3><div id="dagilim"></div><p id="benzerNabiz" class="yorum"></p><p id="oz" class="yorum"></p></div>
        <form id="suzgec"><h3>Aramayı daralt</h3>
          <div class="satir"><label>Cinsiyet<select name="sex"><option value="">Hepsi</option><option value="F">Kadın</option><option value="M">Erkek</option></select></label>
            <label>En küçük yaş<input name="age_min" type="number" min="0" max="120"></label><label>En büyük yaş<input name="age_max" type="number" min="0" max="120"></label></div>
          <label>Bulgu<select name="superclass"><option value="">Hepsi</option>${["NORM", "MI", "STTC", "CD", "HYP"].map((k) => `<option value="${k}">${esc(SOZLUK.ust_sinif[k]?.sade)}</option>`).join("")}</select></label>
          <label>Kaç hasta gösterilsin<input name="k" type="number" min="1" max="50" value="10"></label>
          <button class="asil">Aramayı daralt</button><p id="suzNot" class="yorum" role="status"></p></form>
      </div>
      <h3>Hastalar</h3><ol id="tumVakalar" class="tumVakalar"></ol>
      <p class="yorum">Yüzde, iki sinyalin birbirine benzerliğidir; hastalık olasılığı değildir. Tanılar PTB-XL arşivindeki kayıtlara aittir.</p>
      <p>Sonuçları indir: ${indirLinkleri("benzer_vaka")}</p>`,
    ac() {
      const f = $("suzgec"); for (const [k, v] of Object.entries(S.filtre)) if (f.elements[k]) f.elements[k].value = v;
      f.onsubmit = async (e) => {
        e.preventDefault();
        const q = {}; for (const [k, v] of new FormData(f)) if (v !== "") q[k] = k === "sex" || k === "superclass" ? v : +v;
        try { await api("/api/session/query", q); S.filtre = q; A.nabizBekle = true; yaz("benzerNabiz", ""); yaz("suzNot", S.running ? "Tamam. Yeni sonuçlar bir sonraki 10 saniyelik parçayla gelir." : "Tamam. Akış durduğu için liste, siz devam ettirince yenilenir."); } catch (err) { }
      };
      benzerNabizYukle();
    },
    tazele(ne) {
      if (ne === "akis" || ne === "olay" || !S.lastSeg) return;
      const s = S.lastSeg.similarity, n = s.neighbors.length;
      if (ne === "parca" && A.nabizBekle) { A.nabizBekle = false; benzerNabizYukle(); }      // süzgeç bu parçada uygulandı
      $("tumVakalar").innerHTML = s.neighbors.map((v) => vakaHtml(v, true)).join("");
      $("dagilim").innerHTML = !n ? `<p>Bu süzgece uyan kayıt yok. Yaş aralığını genişletin ya da bulguyu "Hepsi" yapın.</p>` : Object.entries(s.label_ratio).map(([k, v]) => { const u = SOZLUK.ust_sinif[k] || bilinmeyen(k);
        return `<div class="dag"><span>${n} hastanın <b>${Math.round(v * n)}</b> tanesi</span><i style="width:${v * 100}%"></i><p>${esc(u.sade)} <span class="tip">(${esc(u.tip)})</span></p></div>`; }).join("")
        + (s.reliability_warning ? `<p class="dikkat">Az sayıda sonuç var; bu dağılıma güvenmeyin.</p>` : "") + `<p class="tip">Bir hastada birden çok bulgu olabilir.</p>`;
      const o = S.lastSeg.self_novelty?.similarity;
      yaz("oz", o != null ? `Bu hastanın kendi önceki atışlarına benzerliği: %${Math.round(o * 100)}.` : "");
      vektorCiz();
    },
  },

  oniki: {
    baslik: "Kalbin elektriği, 12 açıdan", sinif: "tam",
    html: () => `
      <div class="satir arac"><p class="yorum genis">Aynı atım, vücudun 12 farklı yönünden ölçülür. Erken atımlar kırmızıdır.</p>
        <label class="kutu"><input id="oFiltre" type="checkbox"${A.oniKi.filtre ? " checked" : ""}> Paraziti süz</label>
        <label class="kutu"><input id="oRef" type="checkbox"${A.oniKi.referans ? " checked" : ""}> Veri setinin etiketleri</label>
        <label>Yükseklik<select id="oKazanc"><option value="0">Otomatik</option><option value="5">5 mm/mV</option><option value="10">10 mm/mV</option><option value="20">20 mm/mV</option></select></label></div>
      <canvas id="oniki"></canvas>
      <dl id="olcumler" class="olcumler"></dl>`,
    ac() {
      A.oniki = []; $("oKazanc").value = String(A.oniKi.kazanc);
      $("oFiltre").onchange = (e) => { A.oniKi.filtre = e.target.checked; A.oniki = []; };
      $("oRef").onchange = (e) => { A.oniKi.referans = e.target.checked; };
      $("oKazanc").onchange = (e) => { A.oniKi.kazanc = +e.target.value; A.oniki = []; };
    },
    tazele() {
      const c = S.sonTwin?.current || {}, o = (ad, tip, v, b) => `<div><dt>${ad}</dt><dd>${v == null ? "ölçülemedi" : `${fmt(v)} ${b}`}</dd><dd class="tip">${tip}</dd></div>`;
      $("olcumler").innerHTML = o("İki atım arası süre", "R-R aralığı", c.rr_last_ms, "ms") + o("Sinyalin karıncıklara yayılma süresi", "QRS süresi", c.qrs_ms, "ms")
        + o("Atım sonrası toparlanma süresi", "QTcF, nabza göre düzeltilmiş", c.qtcf_ms, "ms") + o("Atım aralarındaki oynama", "RMSSD", c.rmssd_ms, "ms");
    },
  },

  gecmis: {
    baslik: "Nabız geçmişi", sinif: "genis",
    html: () => `
      <div class="satir arac"><p class="yorum genis">Her nokta bir atım, kırmızılar erken atım. Bir ana tıklayınca o 10 saniyenin sinyali açılır.</p>
        <label>Süre<select id="pencere"><option value="120">Son 2 dakika</option><option value="300">Son 5 dakika</option><option value="900">Son 15 dakika</option><option value="99999">Tümü</option></select></label></div>
      <canvas id="nabizGrafik" class="grafik"></canvas>
      <canvas id="ritimBant" class="bantGrafik"></canvas>
      <div id="ritimAciklama" class="aciklama"></div>
      <h3 id="kesitBaslik">Seçilen 10 saniye</h3><canvas id="kesit" class="kesit" hidden></canvas>
      <p id="kesitNot" class="yorum">Grafikte bir ana tıklayın.</p>
      <p>Ölçümleri indir: ${indirLinkleri("olcum_gecmisi")}</p>`,
    ac() {
      $("pencere").value = String(A.pencere); $("pencere").onchange = (e) => { A.pencere = +e.target.value; gecmisCiz(); };
      for (const id of ["nabizGrafik", "ritimBant"]) $(id).onclick = (e) => { const g = A.eksen, t = g.x0 + (e.offsetX - g.sol) / g.gen * (g.x1 - g.x0); kesitAc(t); };
    },
    tazele(ne) { if (ne !== "akis" && ne !== "olay") gecmisCiz(); },
  },

  uyari: {
    baslik: "Uyarılar",
    html: () => `<p class="yorum">Bunlar algoritmanın dikkat çektiği anlardır, teşhis değildir. Veri setinin notu, karşılaştırma için kayıttaki uzman etiketidir.</p><ol id="uyarilar" class="uyarilar"></ol>`,
    tazele(ne) { if (ne !== "akis" && ne !== "parca") $("uyarilar").innerHTML = uyariListesi(S.hist.events); },
  },
};

// ------------------------------------------------------------------ panel yardımcıları
function uyariListesi(olaylar) {
  const o = olaylar.slice(-150).reverse();
  return o.length ? o.map((e) => {
    const m = olayMetni(e), r = e.reference || {};
    return `<li class="${e.severity === "kritik" ? "kritik" : ""}"><time>${fmtT(e.sim_time_s)}</time><div><p class="cumle">${esc(m.sade)}</p><p class="tip">Tıptaki adı: ${esc(m.tip)}. ${esc(e.message)}</p>
      ${r.beat_count != null ? `<p class="tip ref">Veri setinin notu: ${r.beat_count} atımın ${r.ventricular_beats} tanesi erken karıncık atımı.</p>` : ""}</div></li>`;
  }).join("") : `<li>Henüz uyarı yok.</li>`;
}
async function benzerNabizYukle() {
  if (!S.db?.available || !S.lastSeg?.similarity.neighbors.length) return;
  const f = S.filtre, suz = { k: f.k || 10, cinsiyet: f.sex, yas_min: f.age_min, yas_max: f.age_max, ust_sinif: f.superclass };
  try {
    const r = await fetch("/api/sorgu/calistir", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kod: "benzer_vaka_dagilim", ...suz }) });
    const i = r.ok ? (await r.json()).istatistik : null;
    if (i?.hr_ortalama != null) yaz("benzerNabiz", `En yakın hastaların nabzı ortalama ${fmt(i.hr_ortalama)}; ${fmt(i.hr_araligi[0])} ile ${fmt(i.hr_araligi[1])} arasında.`);
  } catch (e) { }
}
function vektorCiz() {
  const v = S.lastSeg?.vector; if (!v || !has("vektor")) return;
  const [x, w, h] = fitCanvas($("vektor")), g = w / v.length, m = 3; x.clearRect(0, 0, w, h);
  x.strokeStyle = RENK.soluk; x.beginPath(); x.moveTo(0, h / 2); x.lineTo(w, h / 2); x.stroke();
  v.forEach((d, i) => { const b = Math.max(-1, Math.min(1, d / m)) * (h / 2 - 2); x.fillStyle = RENK.toplar; x.fillRect(i * g + 2, b > 0 ? h / 2 - b : h / 2, g - 4, Math.abs(b) || 1); });
  yaz("vektorNot", `Son 10 saniyenin ${v.length} sayısı. Çizginin üstü arşiv ortalamasından yüksek, altı düşük demek.`);
}
const BANT = [["Düzenli", "#8fae9f", ["REG", "REG_ECT"]], ["Hızlı ya da yavaş", "#c9a24a", ["TACHY", "BRADY"]], ["Erken atımlar sık", "#d0726c", ["FREQV", "BIGEM", "TRIGEM"]],
  ["Erken atımlar art arda", "#8f1d22", ["VRUN"]], ["Düzensiz", "#6d7fae", ["IRREG"]], ["Ölçülemedi", "#c3ccd1", ["UNK"]]];
function gecmisCiz() {
  if (!has("nabizGrafik")) return;
  const [x, w, h] = fitCanvas($("nabizGrafik")), sol = 44, gen = w - sol - 8, alt = 24, y0 = 30, y1 = 200;
  const son = Math.max(10, S.hist.beats.at(-1)?.[0] || 0, S.lastSeg?.t_end_s || 0), ilk = S.hist.beats[0]?.[0] || 0, x0 = Math.max(0, Math.min(son - 10, Math.max(ilk, son - A.pencere)));
  A.eksen = { x0, x1: son, sol, gen };
  const X = (t) => sol + gen * (t - x0) / (son - x0), Y = (v) => (h - alt) * (1 - (Math.min(y1, Math.max(y0, v)) - y0) / (y1 - y0));
  x.clearRect(0, 0, w, h); x.font = '15px Haskoy, "Segoe UI", sans-serif'; x.fillStyle = "#dfe7e6"; x.fillRect(sol, Y(100), gen, Y(60) - Y(100));
  x.fillStyle = RENK.soluk; x.strokeStyle = RENK.cizgi; x.lineWidth = 1;
  for (const v of [60, 100, 150, 200]) { x.beginPath(); x.moveTo(sol, Y(v)); x.lineTo(w - 8, Y(v)); x.stroke(); x.fillText(v, 6, Math.max(13, Y(v) + 5)); }
  x.fillText("olağan aralık", sol + 8, Y(80) + 5);
  const adim = [10, 30, 60, 120, 300].find((a) => (son - x0) / a <= 8) || 300;
  for (let t = Math.ceil(x0 / adim) * adim; t <= son; t += adim) x.fillText(fmtT(t), Math.min(w - 36, X(t) - 12), h - 5);
  for (const b of S.hist.beats) if (b[0] >= x0 && b[2] != null) { x.fillStyle = b[3] === "V" ? RENK.atar : RENK.murekkep; x.beginPath(); x.arc(X(b[0]), Y(b[2]), 2, 0, 7); x.fill(); }
  const [z, bw, bh] = fitCanvas($("ritimBant")); z.clearRect(0, 0, bw, bh);
  for (const s of S.hist.segments) { const a = Math.max(sol, X(s.t_start_s)), b = X(s.t_start_s + 10); if (b <= sol) continue; z.fillStyle = BANT.find((k) => k[2].includes(s.rhythm_code))?.[1] || "#c3ccd1"; z.fillRect(a, 0, Math.max(1, b - a - 1), bh); }
  $("ritimAciklama").innerHTML = BANT.map(([ad, r]) => `<span><i style="background:${r}"></i>${ad}</span>`).join("");
}
async function kesitAc(t) {
  const s = S.hist.segments.find((p) => t >= p.t_start_s && t < p.t_start_s + 10), c = $("kesit");
  if (!s) { c.hidden = true; yaz("kesitNot", "Bu an için tamamlanmış bir bölüm yok."); return; }
  try {
    const r = await fetch(`/api/snapshot/${s.snapshot_key}`); if (!r.ok) throw 0;
    const d = await r.json(); c.hidden = false; kesitCiz(c, d);
    yaz("kesitBaslik", `${fmtT(s.t_start_s)} ile ${fmtT(s.t_start_s + 10)} arası`); yaz("kesitNot", ritimMetni(s.rhythm_code).sade + ".");
  } catch (e) { c.hidden = true; yaz("kesitNot", "Bu bölümün sinyali artık bellekte değil. Yalnızca son 120 bölüm tutulur; ham sinyal diske yazılmaz."); }
}
