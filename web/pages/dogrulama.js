/* Sayfa: Doğrulama ve performans – canlı/çevrim dışı doğrulama, akış ve sorgu performansı,
   parametrelerin kaynağı. Gereksinimler: FOG-01, FOG-13, K-06, K-12. */
"use strict";
PAGES.dogrulama = {
  html: () => `
<section class="teknik"><h1>Doğrulama</h1><p class="muted">Algoritmanın bulduğu atımlar, kayıtlardaki uzman etiketleriyle karşılaştırılır.</p>
<div class="grid2">
  <section class="bolum">
    <h2>Uzman etiketleriyle karşılaştırma</h2>
    <div id="validation" class="kv small"></div>
    <div class="small muted">Anotasyonlar algoritmaya girdi değildir; yalnızca karşılaştırma içindir.
      Ölçümler onaylı tıbbi yazılımla doğrulanmamıştır.</div>
  </section>
  <section class="bolum">
    <h2>Performans</h2>
    <div id="perf" class="kv small"></div>
    <div class="small muted">Parça işleme süresi, 10 sn / hız bütçesinin altında kalmalıdır.</div>
  </section>
</div>
<section class="bolum">
  <details open><summary>Her değer nereden geliyor?</summary><div id="prov" class="small kv"></div></details>
</section></section>`,

  ac() { pollMetrics(); },
  tazele(ne) { if (ne === "olcum" || ne === "hepsi") { olcumleriYaz(S.metrics); kaynakYaz(); } },
};

function olcumleriYaz(m) {
  if (!m || !has("perf")) return;
  if (!m.counters) { $("perf").innerHTML = kv({ "WebSocket istemci": m.websocket.clients }); return; }
  const c = m.counters, e = m.emulator, sp = m.segment_processing_ms, last = sp.last || {};
  $("perf").innerHTML = kv({
    "Akış": "__hdr", "Paket boyutu": `${e.packet_samples} örnek (${e.packet_ms} ms)`, "Gönderilen paket": e.sent_packets,
    "İşlenen paket": c.packets, "Kayıp paket (sıra boşluğu)": c.lost_packets, "Kuyruk taşması": e.dropped_packets_queue_full,
    "Bütünlük/sağlama hatası": `${c.integrity_errors}/${c.checksum_errors}`, "Paket gecikmesi p50/p95": `${m.packet_latency_ms.p50} / ${m.packet_latency_ms.p95} ms`,
    "Zamanlayıcı gecikmesi p95": `${e.scheduler_lateness_p95_ms} ms`, "Kuyruk derinliği": m.packet_queue_depth,
    "Parça analizi": "__hdr", "Parça işleme p50/p95": `${sp.p50} / ${sp.p95} ms`, "Son: analiz/arama/DB": last.total_ms != null ? `${last.analysis_ms}/${last.vector_search_ms}/${last.db_ms} ms` : "yok",
    "Süre bütçesi (10 sn / hız)": last.budget_ms != null ? `${last.budget_ms} ms` : "yok", "Bütçe aşımı": c.segment_deadline_miss,
    "Vektör arama p50/p95": `${m.vector_search_ms.p50} / ${m.vector_search_ms.p95} ms`, "Arama arka ucu": m.vector_search_ms.backend,
    "Sistem": "__hdr", "Bellek (RSS)": `${m.process.rss_mb} MB`, "CPU": `${fmt(m.process.cpu_percent, 0)} %`, "İş parçacığı": m.process.threads,
    "İkiz bellek (tahmini)": `${m.twin_memory_kb} KB`, "DB yazım / hata / kuyruk": `${m.db.writes} / ${m.db.write_errors} / ${m.db.write_queue}`,
    "WS gönderilen / düşen": `${m.websocket.sent} / ${m.websocket.dropped}`,
  });
  if (!has("validation")) return;
  const v = m.validation, o = S.offline?.incart_offline, vc = S.offline?.vector;
  $("validation").innerHTML = kv({
    "Bu oturum (canlı)": "__hdr", "QRS duyarlılık / +P": `${fmt(v.qrs_sensitivity_pct, 2)} / ${fmt(v.qrs_ppv_pct, 2)} %`,
    "V vuru duyarlılık / +P": `${fmt(v.v_sensitivity_pct, 1)} / ${fmt(v.v_ppv_pct, 1)} %`, "Eşleşen / kaçan / yanlış": `${v.beats_reference_matched} / ${v.missed} / ${v.false_detections}`,
    "HR ort. mutlak hata": `${fmt(v.hr_mae_bpm, 2)} /dk`, "Parça V-var duyarlılık / özgüllük": `${fmt(v.segment_v_sensitivity_pct, 1)} / ${fmt(v.segment_v_specificity_pct, 1)} % (${v.segments_compared} parça)`,
    ...(o ? { "Çevrim dışı (75 kayıt)": "__hdr", "QRS Se / +P ": `${o.qrs_sensitivity_pct} / ${o.qrs_ppv_pct} %`, "V Se / +P ": `${o.v_sensitivity_pct} / ${o.v_ppv_pct} %`, "HR MAE ": `${o.hr_mae_bpm} /dk` } : {}),
    ...(vc ? { "Vektör arşivi (PTB-XL test katları)": "__hdr", "Üst sınıf precision@10": `${fmt(vc.superclass_precision_at_k * 100, 1)} % (rastgele ${fmt(vc.random_baseline_precision * 100, 1)} %)`,
      "Çoğunluk oyu isabet": `${fmt(vc.superclass_majority_vote_hit_rate * 100, 1)} %`, ...(vc.pgvector_hnsw ? { "HNSW recall@10": vc.pgvector_hnsw.recall_at_k, "Hibrit sorgu p95": `${vc.pgvector_hnsw.latency_ms_p95} ms` } : {}) } : {}),
  });
}
function kaynakYaz() {
  const p = S.sonTwin?.provenance;
  if (!has("prov")) return;
  $("prov").innerHTML = p ? Object.entries(p).map(([k, v]) => `<span class="k">${esc(k)}</span><span class="v">${esc(v)}</span>`).join("") : "Hasta seçilince görünür.";
}
