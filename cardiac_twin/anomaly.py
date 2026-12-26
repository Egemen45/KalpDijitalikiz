"""Anomaly Detection: akış analizine dayalı olay/uyarı üretimi.

Üç bağımsız ALGORİTMİK kaynak birbirinden ayrı tutulur (her olayda `category` alanı):
  * "kural"        – fizyolojik eşikler ve ritim kuralları (HR, duraklama, QTc > sınır [FG-46], VT dizisi ...)
  * "istatistik"   – ikizin kendi geçmişine göre değişim (HR sıçraması, RR değişkenliği artışı)
  * "vektör"       – pgvector benzerliği: arşivde yeterince benzer örnek yok [FG-19/45],
                     komşuların çoğu kritik tanılı [FG-45], ikizin kendi geçmiş örüntülerinden sapma
Veri seti anotasyonları bu modüle GİRMEZ; yalnızca evaluation modülünde karşılaştırma için kullanılır.
Hiçbir olay teşhis değildir; `severity` yalnızca dikkat önceliğidir.
"""
from __future__ import annotations

import itertools
import time

import numpy as np

from .config import settings

_ids = itertools.count(1)

RHYTHM_FAMILY = {"REG": "REG", "REG_ECT": "REG", "TACHY": "TACHY", "BRADY": "BRADY", "IRREG": "IRREG",
                 "FREQV": "VENT_ECTOPY", "BIGEM": "VENT_ECTOPY", "TRIGEM": "VENT_ECTOPY", "VRUN": "VRUN",
                 "UNK": "UNK"}
FAMILY_TR = {"REG": "Düzenli ritim", "TACHY": "Hızlı düzenli ritim", "BRADY": "Yavaş düzenli ritim",
             "IRREG": "Düzensiz ritim (AF şüphesi)", "VENT_ECTOPY": "Sık ventriküler ektopi / bigemine / trigemine",
             "VRUN": "Ventriküler dizi (VT şüphesi)", "UNK": "Değerlendirilemedi"}

CATEGORY_TR = {"kural": "Algoritmik kural", "istatistik": "İstatistiksel değişim", "vektör": "Vektör benzerliği",
               "simülasyon": "İlaç simülasyonu"}


def make_event(t_s, etype, category, severity, message, score=None, similarity=None, segment_index=None,
               snapshot_key=None, details=None) -> dict:
    return {
        "id": next(_ids), "sim_time_s": round(float(t_s), 2), "wall_time": time.time(), "type": etype,
        "category": category, "category_text": CATEGORY_TR.get(category, category), "severity": severity,
        "message": message, "score": None if score is None else round(float(score), 3),
        "similarity": None if similarity is None else round(float(similarity), 3),
        "segment_index": segment_index, "snapshot_key": snapshot_key, "details": details or {},
        "reference": None,          # evaluation modülü tarafından (ayrı alan olarak) doldurulur
        "disclaimer": "Algoritmik bulgu – teşhis değildir",
    }


class AnomalyEngine:
    def __init__(self):
        self.cfg = settings.alerts
        self.last_fire: dict[str, float] = {}
        self.prev_rhythm = None
        self.pending_family = None
        self.pending_count = 0
        self.hr_hist: list[float] = []
        self.rmssd_hist: list[float] = []
        self.self_sim_hist: list[float] = []
        self.v_run = 0
        self.cooldown_s = 30.0

    def reset(self):
        self.__init__()

    def _ok(self, key: str, t: float, cooldown: float | None = None) -> bool:
        cd = self.cooldown_s if cooldown is None else cooldown
        if t - self.last_fire.get(key, -1e9) >= cd:
            self.last_fire[key] = t
            return True
        return False

    # ------------------------------------------------------------------ vuru düzeyi (anlık)
    def on_beat(self, t_s: float, rr_s: float | None, label: str) -> list[dict]:
        ev = []
        self.v_run = self.v_run + 1 if label == "V" else 0
        if self.v_run == 3 and self._ok("vrun_stream", t_s, 10):
            ev.append(make_event(t_s, "Ventriküler vuru dizisi (anlık)", "kural", "kritik",
                                 "Akışta ardışık 3 ventriküler ektopi şüpheli vuru (VT dizisi şüphesi)", score=3))
        if rr_s and rr_s > self.cfg.pause_s and self._ok("pause", t_s, 5):
            ev.append(make_event(t_s, "Duraklama", "kural", "uyarı", f"R-R aralığı {rr_s:.2f} sn (> {self.cfg.pause_s} sn)",
                                 score=rr_s))
        return ev

    # ------------------------------------------------------------------ parça düzeyi
    def on_segment(self, seg: dict) -> list[dict]:
        t = seg["t_start_s"]
        idx = seg["index"]
        snap = seg.get("snapshot_key")
        m = seg["measurements"]
        r = seg["rhythm"]
        ev = []
        hr = m.get("hr_bpm")
        q = seg.get("quality", {})
        if q.get("flat") or (q.get("beats", 0) < 3):
            if self._ok("quality", t, 20):
                ev.append(make_event(t, "Sinyal kalitesi", "kural", "bilgi",
                                     f"Parçada yetersiz vuru/sinyal (vuru={q.get('beats')}) – ölçümler güvenilir değil",
                                     segment_index=idx, snapshot_key=snap))
            return ev

        # --- kural: ritim değişimi (aile düzeyinde, 2 parça onaylı histerezis; VT dizisi anında)
        fam = RHYTHM_FAMILY.get(r["code"], r["code"])
        if r["code"] == "VRUN":
            if self._ok("rh_VRUN", t, 60):
                ev.append(make_event(t, "Ventriküler dizi (parça)", "kural", "kritik", r["text"],
                                     segment_index=idx, snapshot_key=snap, details={"findings": r["findings"]}))
        if fam == self.pending_family:
            self.pending_count += 1
        else:
            self.pending_family, self.pending_count = fam, 1
        if self.pending_count >= 2 and fam != self.prev_rhythm:
            if self.prev_rhythm is not None:
                sev = "uyarı" if fam in ("IRREG", "VENT_ECTOPY", "VRUN") else "bilgi"
                ev.append(make_event(t, "Ritim değişimi", "kural", sev,
                                     f"{FAMILY_TR.get(fam, fam)} ← {FAMILY_TR.get(self.prev_rhythm, self.prev_rhythm)} "
                                     f"(≥2 ardışık parça; son: {r['text']})",
                                     segment_index=idx, snapshot_key=snap, details={"findings": r["findings"]}))
            self.prev_rhythm = fam
        # --- kural: HR eşikleri
        if hr and hr > self.cfg.tachy_bpm and self._ok("tachy", t, 60):
            ev.append(make_event(t, "Taşikardi eşiği", "kural", "uyarı", f"Parça HR {hr:.0f}/dk > {self.cfg.tachy_bpm:.0f}",
                                 score=hr, segment_index=idx, snapshot_key=snap))
        if hr and hr < self.cfg.brady_bpm and self._ok("brady", t, 60):
            ev.append(make_event(t, "Bradikardi eşiği", "kural", "uyarı", f"Parça HR {hr:.0f}/dk < {self.cfg.brady_bpm:.0f}",
                                 score=hr, segment_index=idx, snapshot_key=snap))
        # --- kural: QTc (FG-46)
        qtc = m.get("qtcf_ms")
        if qtc and qtc > self.cfg.qtc_limit_ms and self._ok("qtc", t, 60):
            ev.append(make_event(t, "QTc sınırı aşıldı", "kural", "kritik",
                                 f"QTcF {qtc:.0f} ms > {self.cfg.qtc_limit_ms:.0f} ms (otomatik ölçüm, doğrulanmamış)",
                                 score=qtc, segment_index=idx, snapshot_key=snap))
        # --- kural: ilaç senaryosunda bazala göre QTcF artışı (> 60 ms; yaygın klinik eşik)
        dr = seg.get("drug") or {}
        dq = dr.get("measured_dqtcf_ms")
        lim = settings.drug.delta_qtc_alert_ms
        if dq is not None and dq > lim and self._ok("dqtc", t, 60):
            ev.append(make_event(t, "İlaç sonrası QTc artışı", "kural", "uyarı",
                                 f"QTcF bazala göre {dq:+.0f} ms (> {lim:.0f} ms) – ilaç simülasyonu, "
                                 f"{dr.get('hours', 0):.1f}. saat (otomatik ölçüm, doğrulanmamış)",
                                 score=dq, segment_index=idx, snapshot_key=snap,
                                 details={"baseline_qtcf_ms": dr.get("baseline_qtcf_ms"),
                                          "target_ddqtcf_ms": dr.get("target_ddqtcf_ms")}))
        # --- istatistik: HR sıçraması (ikizin kendi taban çizgisine göre)
        if hr:
            if len(self.hr_hist) >= 3:
                base = float(np.median(self.hr_hist[-6:]))
                d = hr - base
                if abs(d) > max(self.cfg.hr_jump_bpm, self.cfg.hr_jump_rel * base) and self._ok("hrjump", t, 30):
                    ev.append(make_event(t, "Ani nabız değişimi", "istatistik", "uyarı",
                                         f"HR {base:.0f} → {hr:.0f}/dk (son 1 dk medyanına göre {d:+.0f})",
                                         score=d, segment_index=idx, snapshot_key=snap))
            self.hr_hist.append(hr)
        rm = m.get("rmssd_ms")
        if rm is not None:
            if len(self.rmssd_hist) >= 6:
                med = float(np.median(self.rmssd_hist[-30:]))
                mad = float(np.median(np.abs(np.array(self.rmssd_hist[-30:]) - med))) * 1.4826 + 5.0
                zsc = (rm - med) / mad
                if zsc > 4 and self._ok("rmssd", t, 60):
                    ev.append(make_event(t, "R-R düzensizliği artışı", "istatistik", "uyarı",
                                         f"RMSSD {rm:.0f} ms (ikiz geçmişi medyanı {med:.0f} ms, z={zsc:.1f})",
                                         score=zsc, segment_index=idx, snapshot_key=snap))
            self.rmssd_hist.append(rm)
        # --- vektör: arşiv benzerliği
        sim = seg.get("similarity") or {}
        if sim.get("top_similarity") is not None:
            if sim["low_similarity"] and self._ok("lowsim", t, 60):
                ev.append(make_event(t, "Arşivde benzer örnek yok", "vektör", "bilgi",
                                     f"En yüksek benzerlik {sim['top_similarity']:.2f} < eşik {sim['threshold']:.2f} "
                                     "(potansiyel anomali; tek başına klinik anlam taşımaz)",
                                     similarity=sim["top_similarity"], segment_index=idx, snapshot_key=snap))
            n = len(sim.get("neighbors", []))
            if n >= settings.alerts.min_neighbors_for_stats and sim["critical_ratio"] >= self.cfg.critical_label_ratio \
                    and self._ok("critical", t, 60):
                ev.append(make_event(t, "Kritik tanılı vakalara benzerlik", "vektör", "uyarı",
                                     f"En yakın {n} PTB-XL vakasının %{sim['critical_ratio'] * 100:.0f}'i MI etiketli (oran, olasılık değil)",
                                     score=sim["critical_ratio"], similarity=sim["top_similarity"],
                                     segment_index=idx, snapshot_key=snap))
        # --- vektör: ikizin kendi geçmiş örüntüleri
        sn = seg.get("self_novelty") or {}
        s = sn.get("similarity")
        if s is not None:
            if len(self.self_sim_hist) >= 6:
                h = np.array(self.self_sim_hist[-60:])
                mu, sd = float(np.mean(h)), float(np.std(h)) + 0.02
                if s < mu - 3 * sd and self._ok("selfnov", t, 30):
                    ev.append(make_event(t, "Yeni sinyal örüntüsü", "vektör", "uyarı",
                                         f"Bu parça ikizin önceki parçalarından farklı (benzerlik {s:.2f}, olağan {mu:.2f}±{sd:.2f})",
                                         similarity=s, score=(mu - s) / sd, segment_index=idx, snapshot_key=snap))
            self.self_sim_hist.append(s)
        return ev
