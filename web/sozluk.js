/* Sade dil sözlüğü: tıbbi adların yanında gösterilen açıklamalar (web/sozluk.json). */
"use strict";
let SOZLUK = { tani: {}, ust_sinif: {}, ritim: {}, olay: {}, kayit: {}, onerilen: [] };
async function sozlukYukle() {
  try { SOZLUK = await (await fetch("/static/sozluk.json?v=24")).json(); } catch (e) { console.error("sözlük yüklenemedi", e); }
}
const bilinmeyen = (ad) => ({ sade: ad, tip: ad });
const ritimMetni = (kod) => SOZLUK.ritim[kod] || bilinmeyen(kod);
const olayMetni = (o) => SOZLUK.olay[o.type] || bilinmeyen(o.type);
const kayitMetni = (id) => SOZLUK.kayit[id] || "";
const ilacMetni = (kod) => SOZLUK.ilac?.[kod] || bilinmeyen(kod);

// Vektör ağırlıkla ritmi anlattığı için ritim bulguları önce, "olağan" bulgular en sonda gösterilir.
const TANI_ONCE = ["AFIB", "AFLT", "SVTAC", "PSVT", "SVARR", "BIGU", "TRIGU", "PACE", "PVC", "PAC", "PRC(S)", "3AVB", "2AVB", "WPW", "STACH", "SBRAD"];
const TANI_SON = ["SARRH", "SR", "NORM"];
/** Komşu kaydın bulguları, önem sırasıyla. Arşivde %50'nin altında olasılıkla yazılmış tanılar alınmaz (0 = belirtilmemiş). */
function taniListesi(n) {
  let kodlar = (n.tanilar || "").split(",").filter(Boolean).map((x) => { const i = x.lastIndexOf(":"); return [x.slice(0, i), +x.slice(i + 1) || 0]; })
    .filter(([, o]) => o === 0 || o >= 50).map(([k]) => k);
  if (!n.tanilar) kodlar = [...(n.ritimler || [])];                       // bellek içi aramada ayrıntılı tanı gelmez
  const sira = (k) => TANI_ONCE.includes(k) ? TANI_ONCE.indexOf(k) - 100 : TANI_SON.includes(k) ? 100 + TANI_SON.indexOf(k) : 0;
  const liste = kodlar.map((k, i) => [sira(k), i, SOZLUK.tani[k] || bilinmeyen(k)]);
  if (!n.tanilar) (n.ust_siniflar || []).forEach((k, i) => liste.push([k === "NORM" ? 102 : 0, i, SOZLUK.ust_sinif[k] || bilinmeyen(k)]));
  liste.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  return liste.length ? liste.map((x) => x[2]) : [SOZLUK.ust_sinif["ETİKETSİZ"]];
}
function nabizYorumu(hr) {
  if (hr == null) return "";
  return hr > 100 ? "Olağandan hızlı. Dinlenirken 60 ile 100 arası beklenir."
    : hr < 60 ? "Olağandan yavaş. Dinlenirken 60 ile 100 arası beklenir." : "Olağan aralıkta. Dinlenirken 60 ile 100 arası beklenir.";
}
const kisiMetni = (yas, cins) => `${yas != null ? `${yas} yaşında ` : ""}${cins === "F" ? "kadın" : cins === "M" ? "erkek" : "hasta"}`;
