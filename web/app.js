/* Kalp Dijital İkizi – arayüz çekirdeği: durum, API, WebSocket, sayfa yönlendirici ve TEK oynatma saati.
 *
 * Tek saat (`S.bas`): ekranda o an çizilen örnek indeksi. Kalp de EKG de yalnızca bunu okur; mesajın geliş
 * anı hiçbir çizimi tetiklemez. Dedektör bir vuruyu en çok ~0,85 sn geç bildirdiği için ekran bilerek biraz
 * geriden gelir; böylece vuru, çizgi o noktaya varmadan bilinir.
 *
 * Sayfalar web/pages/*.js içindedir ve PAGES'e yazılır: { html, ac(), kare(dt), birak(), tazele(ne) }.
 * EKG yalnızca WebSocket ile gelen GERÇEK veri seti örneklerini çizer; anotasyonlar ayrı alanda taşınır.
 */
"use strict";
const LEADS = ["I", "II", "III", "AVR", "AVL", "AVF", "V1", "V2", "V3", "V4", "V5", "V6"];
const RENK = { murekkep: "#1d2b36", soluk: "#5d6f7a", atar: "#a3262a", toplar: "#2c5f94", zemin: "#eef2f3", kagit: "#fdf3f1",
  ince: "#f7ddd9", kalin: "#e9b1aa", cizgi: "#c9d3d8", referans: "#7a5200" };
const $ = (id) => document.getElementById(id);
const has = (id) => !!document.getElementById(id);
const fmtT = (s) => { if (s == null || !isFinite(s)) return "--:--"; s = Math.max(0, s); return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`; };
const fmt = (v, d = 0) => (v == null || !isFinite(v)) ? "--" : Number(v).toFixed(d).replace(".", ",");
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
/** Metni yalnızca değiştiyse yazar (saniyede birçok kez çağrılır). */
const yaz = (id, metin) => { const e = $(id); if (e && e.textContent !== metin) e.textContent = metin; };

const N = 16384;                  // derivasyon başına halka tampon (2'nin kuvveti; 257 Hz'de ~64 sn)
const GECIKME_S = 1.15;           // sinyal zamanı: dedektör (0,85) + kulakçık öncülüğü (0,16) + pay

const S = {
  patients: [], rec: null, fs: 257, speed: 1, duration: 1800, state: "hazır", running: false,
  flt: LEADS.map(() => new Float32Array(N).fill(NaN)), raw: LEADS.map(() => new Float32Array(N).fill(NaN)),
  ilk: -1, son: -1, bas: -1, burst: 0, vurular: [], refs: [], sonKasilma: null,
  hist: { beats: [], segments: [], events: [], rhythm: [] }, lastSeg: null, sonTwin: null, sonStream: null,
  offline: null, metrics: null, db: null, wsAcik: false,
  drugTable: null, drug: null, drugLive: null, drugResults: [], drugEnded: null, drugSimilar: null,
  user: null, auth: true, google: false, sayfa: "ana", evFilter: "", filtre: {},
};

const PAGES = {};
const TEKNIK = [["sorgular", "Sorgular"], ["dogrulama", "Doğrulama"], ["olaylar", "Uyarı kayıtları"],
  ["ilac", "İlaç simülasyonu"], ["yonetim", "Yönetim"], ["kaynaklar", "Kaynaklar"]];

// ------------------------------------------------------------------ API
async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let r;
  try { r = await fetch(path, opt); } catch (e) { toast("Sunucuya ulaşılamadı. Programın açık olduğunu kontrol edin."); throw e; }
  if (r.status === 401 && S.auth) { S.user = null; goto("giris"); throw new Error("oturum yok"); }
  let j = {};
  try { j = await r.json(); }
  catch (e) { if (!r.ok) { toast(`Sunucu okunamayan bir yanıt verdi (hata ${r.status}).`); throw new Error(`hata ${r.status}`); } }
  if (!r.ok) {
    // Sunucu her hatayı Türkçe JSON olarak döner; izleme numarası varsa kullanıcıya da gösterilir.
    const m = (j.error || `İstek tamamlanamadı (hata ${r.status}).`) + (j.izleme_no ? ` (izleme no: ${j.izleme_no})` : "");
    toast(m);
    const h = new Error(m); h.sqlstate = j.sqlstate; h.kaynak = j.kaynak; h.durum = r.status;
    throw h;
  }
  return j;
}
let toastSaat = 0;
function toast(msg) {
  const b = $("mesaj"); b.textContent = msg; b.hidden = false;
  clearTimeout(toastSaat); toastSaat = setTimeout(() => { b.hidden = true; }, 6000);
}
/** Arayüz katmanının hata ağı: yakalanmayan JS hatası sessizce kaybolmaz, ekranda görünür. */
function arayuzHatasi(kaynak, hata) {
  console.error(kaynak, hata);
  toast(`Arayüzde beklenmeyen bir hata oluştu (${kaynak}). Sayfayı yenilemeyi deneyin.`);
}
window.addEventListener("error", (e) => arayuzHatasi("betik", e.error || e.message));
window.addEventListener("unhandledrejection", (e) => arayuzHatasi("işlem", e.reason));

// ------------------------------------------------------------------ başlangıç
async function init() {
  window.addEventListener("hashchange", router);
  try {
    const me = await (await fetch("/api/auth/me")).json();
    S.auth = me.auth !== false; S.google = me.google || null; S.user = me.oturum ? me.kullanici : null;
  } catch (e) { S.user = null; }
  await sozlukYukle();
  if (!S.user && S.auth) { goto("giris"); return; }
  await baslat();
}
/** Oturum açıldıktan sonra (veya kimlik doğrulama kapalıysa doğrudan) veriyi yükler. */
async function baslat() {
  try {
    S.db = (await api("/api/status")).db;
    S.patients = (await api("/api/patients")).patients;
  } catch (e) { return; }
  try { S.offline = await api("/api/calibration"); } catch (e) { }
  try { S.drugTable = await api("/api/drugs"); } catch (e) { }
  router();
  if (!S.wsBasladi) { S.wsBasladi = true; connectWS(); setInterval(pollMetrics, 2000); requestAnimationFrame(kare); }
}

// ------------------------------------------------------------------ yönlendirici
function goto(p) { if (location.hash === "#/" + p) router(); else location.hash = "#/" + p; }
function router() {
  let p = location.hash.replace(/^#\/?/, "") || "ana";
  if (p === "teknik") p = "sorgular";
  if (!PAGES[p]) p = "ana";
  if (!S.user && S.auth && p !== "giris") return goto("giris");
  try { PAGES[S.sayfa]?.birak?.(); } catch (e) { console.error(e); }
  S.sayfa = p;
  document.body.dataset.sayfa = p;
  try {
    $("view").innerHTML = PAGES[p].html();
  } catch (e) {
    arayuzHatasi("sayfa çizimi", e);
    $("view").innerHTML = `<section class="teknik"><h1>Sayfa açılamadı</h1>
      <p>Bu sayfa çizilirken bir hata oluştu. <a href="#/ana">Kalp ekranına dön</a>.</p></section>`;
    renderNav();
    return;
  }
  renderNav();
  try { PAGES[p].ac?.(); } catch (e) { arayuzHatasi("sayfa açılışı", e); }
  tazele("hepsi");
}
function renderNav() {
  const p = S.sayfa, teknik = TEKNIK.some(([k]) => k === p), yonetici = !S.auth || S.user?.rol === "yonetici";
  $("nav").innerHTML = p === "giris" ? "" : !teknik ? `<a href="#/teknik">Teknik</a>`
    : `<a href="#/ana">Kalp ekranı</a>` + TEKNIK.filter(([k]) => k !== "yonetim" || yonetici)
      .map(([k, ad]) => `<a href="#/${k}"${k === p ? ' aria-current="page"' : ""}>${ad}</a>`).join("")
      + (S.auth && S.user ? `<button id="btnCikis" class="bag">Çıkış yap (${esc(S.user.ad || S.user.eposta)})</button>` : "");
  $("hastaAlani").hidden = p !== "ana";
  if (has("btnCikis")) $("btnCikis").onclick = async () => { try { await api("/api/auth/logout", {}); } catch (e) { } S.user = null; goto("giris"); };
}
/** Veri değişince görünen sayfaya haber verir. ne: hepsi | ikiz | akis | parca | olay | ilac | baglanti */
function tazele(ne) { try { PAGES[S.sayfa]?.tazele?.(ne); } catch (e) { arayuzHatasi("veri yenileme", e); } durumYaz(); }
function durumYaz() {
  yaz("durum", !S.wsBasladi || S.wsAcik ? (S.db && !S.db.available ? "Veri tabanı kapalı: arama bellekte yapılıyor, kayıt tutulmuyor." : "")
    : "Sunucuyla bağlantı koptu, yeniden bağlanılıyor.");
  const p = S.drug?.params, b = $("simBant"); b.hidden = !p;
  if (p) yaz("simBant", `Simülasyon: ${p.drug_name} ilacının ortalama etkisi uygulanıyor. Bu hastanın gerçek yanıtı değildir.`);
}

// ------------------------------------------------------------------ WebSocket
let ws, wsBekle = 500;
function connectWS() {
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => { S.wsAcik = true; wsBekle = 500; durumYaz(); };
  ws.onclose = () => { S.wsAcik = false; durumYaz(); setTimeout(connectWS, wsBekle = Math.min(5000, wsBekle * 2)); };
  ws.onmessage = (e) => {
    // Tek bir bozuk/eksik mesaj akışın tamamını durdurmamalı; hata yakalanır ve loglanır.
    try { const m = JSON.parse(e.data); HANDLERS[m.type]?.(m); }
    catch (err) { console.error("WebSocket mesajı işlenemedi", err); S.wsHata = (S.wsHata || 0) + 1; }
  };
}
setInterval(() => { if (ws?.readyState === 1) ws.send("ping"); }, 15000);
const HANDLERS = {
  loaded: onLoaded,
  samples: onSamples,
  twin: (m) => { S.sonTwin = m.twin; S.drugLive = m.drug || null; applyStream(m.stream); tazele("ikiz"); },
  segment: (m) => onSegment(m.segment),
  event: (m) => { S.hist.events.push(m.event); tazele("olay"); },
  reset: () => clearBuffers(),
  status: (m) => { S.state = m.state; S.running = m.state === "çalışıyor"; tazele("akis"); },
  drug: (m) => {
    if (m.drug) { S.drug = m.drug; S.drugResults = (m.drug.results || []).slice(); S.drugEnded = null; S.drugSimilar = null; }
    else { S.drugEnded = m.ended || null; S.drug = null; }
    tazele("ilac");
  },
};

// ------------------------------------------------------------------ oturum
function hastaBul(kayit) { const p = S.patients.find((h) => h.records.some((r) => r.record_id === kayit)); return p || null; }
async function kayitBaslat(kayit, t = 0) {
  await api("/api/session/load", { record_id: kayit, start_s: t, speed: S.speed, k: 10, ...S.filtre });
  await api("/api/session/start", {});
}
async function oynatDurdur() {
  if (!S.rec) return;
  if (S.state === "kayıt sonu") return kayitBaslat(S.rec);
  const j = await api(S.running ? "/api/session/pause" : S.state === "duraklatıldı" ? "/api/session/resume" : "/api/session/start", {});
  applyStream(j.stream);
}
function onLoaded(m) {
  S.rec = m.record_id; S.sonTwin = m.twin; S.duration = m.stream.duration_s;
  clearBuffers();
  S.hist = { beats: m.history?.beats?.slice() || [], segments: m.history?.segments?.slice() || [], events: m.history?.events?.slice() || [],
    rhythm: m.history?.rhythm_changes?.slice() || [] };
  S.lastSeg = null; S.drug = null; S.drugEnded = null; S.drugResults = []; S.drugLive = null; S.drugSimilar = null;
  applyStream(m.stream); tazele("hepsi");
  loadDrugState();
}
function applyStream(st) {
  if (!st) return;
  S.sonStream = st; S.state = st.state; S.running = st.state === "çalışıyor"; S.speed = st.speed;
  tazele("akis");
}
function clearBuffers() {
  for (const b of [...S.flt, ...S.raw]) b.fill(NaN);
  S.ilk = S.son = S.bas = -1; S.burst = 0; S.vurular = []; S.refs = []; S.sonKasilma = null;
}
function onSamples(m) {
  if (S.son >= 0 && (m.s0 < S.son - 2 || m.s0 > S.son + N / 2)) clearBuffers();      // başka zamana atlama
  S.fs = m.fs;
  if (S.ilk < 0) S.ilk = m.s0;
  for (let l = 0; l < 12; l++) {
    const r = m.raw[l], f = m.flt[l], R = S.raw[l], F = S.flt[l];
    for (let i = 0; i < m.n; i++) { const k = (m.s0 + i) & (N - 1); R[k] = r[i] / 1000; F[k] = f[i] / 1000; }
  }
  S.son = m.s0 + m.n;
  S.burst = Math.max(m.n, S.burst * 0.98);        // son paket büyüklüğü (ilaç akışında veri vuru vuru gelir)
  for (const b of m.beats) {
    S.hist.beats.push([b.t, b.rr, b.hr, b.l]);
    // hareketin süresi vuru anında geçmiş aralıklardan sabitlenir; sonradan değişip sıçrama yapmaz
    const rr = [...S.vurular.slice(-4).map((v) => v.rr), b.rr].filter(Boolean).sort((x, y) => x - y);
    S.vurular.push({ s: b.s, l: b.l, rr: b.rr, sure: Math.min(1, Math.max(0.34, (rr.length ? rr[rr.length >> 1] / 1000 : 0.8) * 0.95)) });
  }
  for (const r of m.ref) S.refs.push(r);
  if (S.vurular.length > 400) S.vurular.splice(0, 200);
  if (S.refs.length > 400) S.refs.splice(0, 200);
  if (S.hist.beats.length > 20000) S.hist.beats.splice(0, 5000);
}
function onSegment(seg) {
  S.lastSeg = seg;
  if (seg.drug) {
    const { similar, ...light } = seg.drug;
    S.drugResults.push(light); if (S.drugResults.length > 2000) S.drugResults.shift();
    if (similar) S.drugSimilar = similar;
  }
  S.hist.segments.push({ index: seg.index, t_start_s: seg.t_start_s, hr_bpm: seg.measurements.hr_bpm, rhythm_code: seg.rhythm.code,
    reference: seg.reference, snapshot_key: seg.snapshot_key });
  tazele("parca");
}

// ------------------------------------------------------------------ tek saat
function saatIlerlet(dt) {
  if (S.son < 0) return;
  const hedef = S.fs * GECIKME_S + Math.max(S.fs * 0.15 * S.speed, 1.25 * S.burst);
  if (S.bas < 0) { if (S.son - S.ilk < hedef) return; S.bas = S.son - hedef; }
  if (S.state === "kayıt sonu") { S.bas = Math.min(S.son, S.bas + dt * S.fs * S.speed); return; }
  if (!S.running) return;
  const fark = (S.son - S.bas - hedef) / (S.fs * S.speed);                   // sn (duvar saati)
  if (Math.abs(fark) > 1.5) { S.bas = S.son - hedef; return; }               // sekme arkada kaldı
  S.bas = Math.min(S.son, S.bas + dt * S.fs * S.speed * (1 + Math.max(-0.08, Math.min(0.08, fark * 0.4))));
}
let sonKare = performance.now();
function kare(simdi) {
  const dt = Math.min(0.1, (simdi - sonKare) / 1000); sonKare = simdi;
  saatIlerlet(dt);
  try { PAGES[S.sayfa]?.kare?.(dt); } catch (e) { console.error(e); }
  requestAnimationFrame(kare);
}

// ------------------------------------------------------------------ ortak yardımcılar
function fitCanvas(c) {
  const dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
  const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); return [ctx, w, h];
}
const kv = (o) => Object.entries(o).map(([k, v]) => v === "__hdr" ? `<h3>${esc(k)}</h3>` : `<span class="k">${esc(k)}</span><span class="v">${esc(v ?? "yok")}</span>`).join("");
function tablo(satirlar, sutunlar) {
  if (!satirlar || !satirlar.length) return `<p class="soluk">Kayıt yok.</p>`;
  const cols = sutunlar || Object.keys(satirlar[0]);
  return `<div class="tabloSar"><table><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
    <tbody>${satirlar.map((r) => `<tr>${cols.map((c) => {
      let v = r[c];
      if (v && typeof v === "object") v = JSON.stringify(v);
      if (typeof v === "number" && !Number.isInteger(v)) v = Number(v.toFixed(3));
      return `<td>${esc(v ?? "")}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table></div>`;
}
const indirLinkleri = (icerik) => ["json", "xml", "csv", "xlsx"].map((b) =>
  `<a href="/api/export/${icerik}.${b}" download>${b.toUpperCase()}</a>`).join(" ");
async function pollMetrics() {
  if (!S.user && S.auth) return;
  try { const r = await fetch("/api/metrics"); if (!r.ok) return; S.metrics = await r.json(); } catch (e) { return; }
  if (S.metrics.db) S.db = { available: S.metrics.db.available, error: S.metrics.db.error };
  tazele("olcum");
}
window.addEventListener("resize", () => tazele("boyut"));
