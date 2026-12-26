/* EKG kâğıdı çizimi. Kalemin ucu tek saattir (S.bas); kağıt sola akar. */
"use strict";
const MM = 6;                                   // 1 mm = 6 px; gerçek kâğıttaki gibi 25 mm/sn

function kagitCiz(x, w, h, kay, sol = 0, ust = 0) {
  x.fillStyle = RENK.kagit; x.fillRect(sol, ust, w, h);
  for (const [adim, renk] of [[MM, RENK.ince], [MM * 5, RENK.kalin]]) {
    x.strokeStyle = renk; x.lineWidth = 1; x.beginPath();
    for (let p = -(kay % adim); p <= w; p += adim) { if (p < 0) continue; x.moveTo(sol + p, ust); x.lineTo(sol + p, ust + h); }
    for (let p = 0; p <= h; p += adim) { x.moveTo(sol, ust + p); x.lineTo(sol + w, ust + p); }
    x.stroke();
  }
}
/** Tek derivasyonu verilen dikdörtgene çizer. d: {l, sol, ust, w, h, durum, filtre, kazanc, isaret} ; durum kareler arası ölçeği taşır. */
function derivasyonCiz(x, d) {
  const { sol, ust, w, h, durum } = d, tampon = (d.filtre === false ? S.raw : S.flt)[d.l], pxS = 25 * MM;
  const kalem = w - 24, s0 = Math.max(S.ilk, Math.ceil(S.bas - (kalem / pxS) * S.fs)), X = (s) => sol + kalem - ((S.bas - s) / S.fs) * pxS;
  let mn = Infinity, mx = -Infinity;
  for (let s = s0; s <= S.bas; s++) { const v = tampon[s & (N - 1)]; if (v < mn) mn = v; if (v > mx) mx = v; }
  if (!isFinite(mn)) return null;
  // ölçek: en yüksek vuru sığacak kadar; küçülmek anında, büyümek paylı (titremesin)
  const pay = h * 0.8, sigar = (k) => (mx - mn) * k * MM <= pay;
  if (d.kazanc) durum.k = d.kazanc;
  else if (!durum.k || !sigar(durum.k)) durum.k = [10, 5, 2.5].find(sigar) || 1.25;
  else if (durum.k < 10 && (mx - mn) * durum.k * 2 * MM <= pay * 0.85) durum.k *= 2;
  const orta = (mx + mn) / 2; durum.orta = durum.orta == null || Math.abs(orta - durum.orta) > 2 ? orta : durum.orta + (orta - durum.orta) * 0.06;
  const mv = durum.k * MM, Y = (v) => ust + h * 0.54 - (v - durum.orta) * mv;
  const erken = d.isaret ? S.vurular.filter((v) => v.l === "V" && v.s > s0 - S.fs && v.s <= S.bas) : [];
  x.save(); x.beginPath(); x.rect(sol, ust, w, h); x.clip();
  x.lineJoin = "round"; x.lineWidth = 1.9; x.strokeStyle = RENK.murekkep; x.beginPath();
  let ac = false, y = null;
  for (let s = s0; s <= S.bas; s++) {
    const v = tampon[s & (N - 1)]; if (!isFinite(v)) { ac = false; continue; }
    y = Y(v); if (ac) x.lineTo(X(s), y); else { x.moveTo(X(s), y); ac = true; }
  }
  x.stroke();
  x.strokeStyle = RENK.atar; x.lineWidth = 2.6;
  for (const v of erken) {                      // erken atımın dalgası kırmızı üstten geçilir
    x.beginPath(); ac = false;
    for (let s = Math.max(s0, Math.round(v.s - 0.14 * S.fs)); s <= Math.min(S.bas, v.s + 0.26 * S.fs); s++) {
      const g = tampon[s & (N - 1)]; if (!isFinite(g)) continue;
      if (ac) x.lineTo(X(s), Y(g)); else { x.moveTo(X(s), Y(g)); ac = true; }
    }
    x.stroke();
  }
  x.restore();
  return { X, y, erken, kalem: sol + kalem };
}
/** Ana ekrandaki tek derivasyonlu şerit. */
function seritCiz(c, durum) {
  const [x, w, h] = fitCanvas(c);
  kagitCiz(x, w, h, (Math.max(0, S.bas) / S.fs) * 25 * MM);
  if (S.bas < 0) return;
  const r = derivasyonCiz(x, { l: 1, sol: 0, ust: 0, w, h, durum, isaret: true });
  if (!r) return;
  x.font = '600 15px Haskoy, "Segoe UI", sans-serif'; x.textAlign = "center"; x.fillStyle = RENK.atar;
  let sonX = -1e9;
  for (const v of r.erken) { const p = r.X(v.s); if (p - sonX < 92 || p > w - 40) continue; x.fillText("erken atım", p, h - 9); sonX = p; }
  if (r.y != null) { x.beginPath(); x.arc(r.kalem, r.y, 5, 0, 7); x.fill(); }
}
/** 12 derivasyon paneli: iki sütun, altı satır. a: {filtre, kazanc, referans} */
function onikiCiz(c, durumlar, a) {
  const [x, w, h] = fitCanvas(c), gw = w / 2, gh = h / 6;
  kagitCiz(x, w, h, 0);
  if (S.bas < 0) return;
  for (let l = 0; l < 12; l++) {
    const sol = l < 6 ? 0 : gw, ust = (l % 6) * gh;
    const r = derivasyonCiz(x, { l, sol, ust, w: gw, h: gh, durum: durumlar[l] ??= {}, filtre: a.filtre, kazanc: a.kazanc, isaret: true });
    x.fillStyle = RENK.murekkep; x.font = '600 15px Haskoy, "Segoe UI", sans-serif'; x.textAlign = "left"; x.fillText(LEADS[l], sol + 8, ust + 18);
    if (r && a.referans && l % 6 === 5) {
      x.fillStyle = RENK.referans; x.font = '15px Haskoy, "Segoe UI", sans-serif'; x.textAlign = "center";
      for (const [s, t] of S.refs) { const p = r.X(s); if (s <= S.bas && p > sol + 30) x.fillText(t, p, ust + gh - 5); }
    }
  }
  x.fillStyle = RENK.zemin; x.fillRect(gw - 3, 0, 6, h);
}
/** 10 saniyelik geçmiş kesit (3 derivasyon). */
function kesitCiz(c, d) {
  const [x, w, h] = fitCanvas(c), n = d.ii.length, sn = n / d.fs, gh = h / 3;
  kagitCiz(x, w, h, 0);
  [["II", d.ii], ["V1", d.v1], ["V5", d.v5]].forEach(([ad, v], i) => {
    const mn = Math.min(...v), mx = Math.max(...v), k = gh * 0.8 / Math.max(0.6, mx - mn), Y = (g) => gh * i + gh / 2 - (g - (mx + mn) / 2) * k;
    x.strokeStyle = RENK.murekkep; x.lineWidth = 1.6; x.beginPath(); v.forEach((g, j) => { const p = j / n * w; j ? x.lineTo(p, Y(g)) : x.moveTo(p, Y(g)); }); x.stroke();
    x.fillStyle = RENK.murekkep; x.font = '600 15px Haskoy, "Segoe UI", sans-serif'; x.fillText(ad, 8, gh * i + 18);
  });
  x.textAlign = "center"; x.font = '15px Haskoy, "Segoe UI", sans-serif';
  for (const [t, l] of d.alg_beats) if (l === "V") { x.fillStyle = RENK.atar; x.fillText("erken", t / sn * w, 34); }
  x.textAlign = "left";
}
