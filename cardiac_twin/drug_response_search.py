"""İlaç yanıtı vektör arşivi ve benzer senaryo araması (FG-11, FG-15…24; rapor 2.5).

Arşiv (ECGRDVQ, gerçek ilaç yanıtları)
--------------------------------------
Her ECGRDVQ EKG'si canlı akışla AYNI `analyze_segment` + PTB-XL ölçekleyicisi ile 28 boyutlu z vektörüne
çevrilir (`scripts/extract_ecgrdvq_features.py` → data/ecgrdvq_features.npz). Ardından:

  z(gönüllü, ilaç, saat)  = 3'lü EKG vektörlerinin ortalaması
  Δz                      = z(gönüllü, ilaç, saat) − z(gönüllü, ilaç, bazal)
  ΔΔz  (ilaç kolları)     = Δz_ilaç − Δz_plasebo (aynı gönüllü, aynı saat)       ← DEĞİŞİM VEKTÖRÜ (FG-11)
  plasebo kayıtları       = Δz_plasebo − gönüllünün tüm saatlerdeki ortalama Δz_plasebo
                            (ilaç etkisi olmayan "gürültü" örüntüsü; sıfır vektör çevresinde)

Plasebo düzeltmesi, canlı simülasyonla tutarlılık içindir: simülasyon INCART sinyaline yalnızca ilacın
ΔΔ etkisini uygular, günlük döngüyü uygulamaz.

Canlı sorgu
-----------
Senaryo sırasında her 10 sn parça için:  Δz_canlı = z(parça) − ortalama z(ilaç öncesi bazal parçalar).
Arşivde L2 kNN (bellek içi kesin arama; arşiv 22 × 4 × 15 + 22 × 15 ≈ 1.650 nokta) + filtreler
(ilaç, cinsiyet, yaş aralığı = hibrit arama, FG-17). Sonuç: komşular (ilaç, saat, gönüllü, benzerlik,
çalışmanın core-lab ΔΔQTcF/ΔΔHR değeri), ilaç dağılımı ORAN olarak (FG-20/22), komşuların ortalama
değişimi (FG-21), örneklem uyarısı (FG-24), eşik altı bayrağı (FG-19).
Ayrıca bu sunucu sürecinde biten simülasyon senaryolarının parça değişim vektörleri de "simülasyon"
kaynağıyla aranabilir (FG-15: geçmiş senaryolar). Bunlar bellekte tutulur; süreç kapanınca silinir.

Benzerlik = exp(−d² / (2·28)) (PTB-XL aramasıyla aynı dönüşüm; olasılık değildir).
"""
from __future__ import annotations

import collections
import json
import logging
import threading
import time

import numpy as np

from .config import settings
from .drug_effects import DRUGS
from .signal_processing import RobustScaler, similarity_from_distance
from .synthetic_names import synthetic_identity

log = logging.getLogger(__name__)

ARCHIVE_VERSION = "1.0.0"
CAL_FILE = "drug_response_calibration.json"
DRUG_NAME = {k: n for k, n in DRUGS.values()}


def build_archive() -> dict:
    """ecgrdvq_features.npz -> değişim vektörü arşivi (numpy dizileri + etiketler)."""
    d = settings.paths.data_dir
    f = np.load(d / "ecgrdvq_features.npz", allow_pickle=False)
    scaler = RobustScaler.from_dict(json.loads((d / "scaler.json").read_text(encoding="utf-8")))
    Z = scaler.transform(f["X"])
    rr = f["ref_rr"]
    ref_qtcf = f["ref_qt"] / np.cbrt(rr / 1000.0)
    ref_hr = 60000.0 / rr
    key = collections.defaultdict(list)
    for i in range(len(Z)):
        key[(int(f["randid"][i]), str(f["drug"][i]), float(f["tpt"][i]), bool(f["baseline"][i]))].append(i)

    def agg(ix):
        ix = np.array(ix)
        return (Z[ix].mean(axis=0), np.nanmean(ref_qtcf[ix]), np.nanmean(ref_hr[ix]), np.nanmean(f["alg_qtcf"][ix]))

    base, post = {}, {}
    for (r, drug, t, b), ix in key.items():
        (base if b else post)[(r, drug) if b else (r, drug, t)] = agg(ix)
    demo = {int(r): (int(a), str(s)) for r, a, s in zip(f["randid"], f["age"], f["sex"])}
    rows = []
    for (r, drug, t), (z, q, h, aq) in post.items():
        if (r, drug) not in base:
            continue
        bz, bq, bh, baq = base[(r, drug)]
        rows.append([r, drug, t, z - bz, q - bq, h - bh, aq - baq])
    delta = {(r, dr, t): (dz, dq, dh, daq) for r, dr, t, dz, dq, dh, daq in rows}
    V, meta = [], []
    for (r, drug, t), (dz, dq, dh, daq) in delta.items():
        if drug == "plasebo":
            continue
        pl = delta.get((r, "plasebo", t))
        if pl is None:
            continue
        V.append(dz - pl[0])
        meta.append((r, drug, t, dq - pl[1], dh - pl[2], daq - pl[3]))
    # plasebo: gönüllünün plasebo Δz ortalamasından sapma (ilaç etkisi olmayan örüntü)
    by_r = collections.defaultdict(list)
    for (r, drug, t), v in delta.items():
        if drug == "plasebo":
            by_r[r].append((t, v))
    for r, items in by_r.items():
        mz = np.mean([v[0] for _, v in items], axis=0)
        mq = np.nanmean([v[1] for _, v in items])
        mh = np.nanmean([v[2] for _, v in items])
        ma = np.nanmean([v[3] for _, v in items])
        for t, v in items:
            V.append(v[0] - mz)
            meta.append((r, "plasebo", t, v[1] - mq, v[2] - mh, v[3] - ma))
    V = np.array(V, dtype=np.float32)
    names = {}
    for r, (age, sex) in demo.items():
        fn, ln = synthetic_identity(f"ECGRDVQ:{r}", sex)
        names[r] = f"{fn} {ln}"
    return {
        "V": V, "subject": np.array([m[0] for m in meta]), "drug": np.array([m[1] for m in meta]),
        "hours": np.array([m[2] for m in meta], float), "ref_ddqtcf": np.array([m[3] for m in meta], float),
        "ref_ddhr": np.array([m[4] for m in meta], float), "alg_ddqtcf": np.array([m[5] for m in meta], float),
        "age": np.array([demo[m[0]][0] for m in meta]), "sex": np.array([demo[m[0]][1] for m in meta]),
        "names": names,
    }


class DrugResponseSearch:
    def __init__(self, archive: dict | None = None):
        self.A = archive if archive is not None else build_archive()
        cal = settings.paths.data_dir / CAL_FILE
        self.calibration = json.loads(cal.read_text(encoding="utf-8")) if cal.exists() else {}
        self.low_sim_threshold = float(self.calibration.get("low_similarity_threshold", 0.5))
        self.sim_store: list[dict] = []          # bu süreçte biten simülasyon senaryolarının parça Δz'leri
        self._lock = threading.Lock()
        self.latencies_ms = collections.deque(maxlen=500)

    @property
    def size(self) -> int:
        return len(self.A["V"])

    def add_simulation(self, scenario_id: str, drug: str, record_id: str, rows: list[dict]):
        """Biten bir senaryonun parça değişim vektörlerini 'simülasyon' kaynağıyla arşive ekler (FG-15)."""
        with self._lock:
            for r in rows:
                if r.get("dz") is not None:
                    self.sim_store.append({"scenario": scenario_id, "drug": drug, "record": record_id,
                                           "hours": r["hours"], "dz": np.asarray(r["dz"], np.float32),
                                           "measured_dqtcf_ms": r.get("measured_dqtcf_ms")})
            self.sim_store = self.sim_store[-5000:]

    def search(self, dz: np.ndarray, k: int = 10, drug: str | None = None, sex: str | None = None,
               age_min: int | None = None, age_max: int | None = None, include_simulations: bool = True,
               exclude_scenario: str | None = None, exclude_subject: int | None = None, **_ignored) -> dict:
        t0 = time.perf_counter()
        A = self.A
        m = np.ones(len(A["V"]), bool)
        if drug:
            m &= A["drug"] == drug
        if sex:
            m &= A["sex"] == sex
        if age_min is not None:
            m &= A["age"] >= age_min
        if age_max is not None:
            m &= A["age"] <= age_max
        if exclude_subject is not None:
            m &= A["subject"] != exclude_subject
        idx = np.where(m)[0]
        d = np.linalg.norm(A["V"][idx] - dz, axis=1) if len(idx) else np.zeros(0)
        cand = [("ECGRDVQ", int(idx[i]), float(d[i])) for i in range(len(idx))]
        if include_simulations:
            with self._lock:
                sims = [(j, s) for j, s in enumerate(self.sim_store)
                        if (not drug or s["drug"] == drug) and s["scenario"] != exclude_scenario]
            if sims:
                ds = np.linalg.norm(np.stack([s["dz"] for _, s in sims]) - dz, axis=1)
                cand += [("simülasyon", j, float(x)) for (j, _), x in zip(sims, ds)]
        cand.sort(key=lambda c: c[2])
        nb = []
        for src, i, dist in cand[:k]:
            if src == "ECGRDVQ":
                r = int(A["subject"][i])
                nb.append({"source": src, "drug": str(A["drug"][i]), "drug_name": DRUG_NAME[str(A["drug"][i])],
                           "hours": float(A["hours"][i]), "subject": r, "synthetic_name": A["names"][r],
                           "age": int(A["age"][i]), "sex": str(A["sex"][i]),
                           "ref_ddqtcf_ms": round(float(A["ref_ddqtcf"][i]), 1),
                           "ref_ddhr_bpm": round(float(A["ref_ddhr"][i]), 1),
                           "dist": round(dist, 3), "similarity": round(similarity_from_distance(dist), 4)})
            else:
                s = self.sim_store[i]
                nb.append({"source": src, "drug": s["drug"], "drug_name": DRUG_NAME.get(s["drug"], s["drug"]),
                           "hours": round(float(s["hours"]), 2), "record": s["record"], "scenario": s["scenario"],
                           "ref_ddqtcf_ms": s["measured_dqtcf_ms"], "dist": round(dist, 3),
                           "similarity": round(similarity_from_distance(dist), 4)})
        for x in nb:
            x["below_threshold"] = x["similarity"] < self.low_sim_threshold
        n = len(nb)
        cnt = collections.Counter(x["drug"] for x in nb)
        q = [x["ref_ddqtcf_ms"] for x in nb if x["ref_ddqtcf_ms"] is not None]
        h = [x["ref_ddhr_bpm"] for x in nb if x.get("ref_ddhr_bpm") is not None]
        ms = (time.perf_counter() - t0) * 1000
        self.latencies_ms.append(ms)
        top = nb[0]["similarity"] if nb else None
        return {
            "k": k, "filters": {kk: v for kk, v in {"drug": drug, "sex": sex, "age_min": age_min,
                                                    "age_max": age_max}.items() if v not in (None, "")},
            "neighbors": nb, "latency_ms": round(ms, 2), "archive_size": self.size, "simulations": len(self.sim_store),
            "drug_ratio": {DRUG_NAME.get(kk, kk): round(v / n, 3) for kk, v in cnt.most_common()} if n else {},
            "top_drug": DRUG_NAME.get(cnt.most_common(1)[0][0]) if n else None,
            "neighbor_mean_ddqtcf_ms": round(float(np.mean(q)), 1) if q else None,
            "neighbor_ddqtcf_range_ms": [round(float(min(q)), 1), round(float(max(q)), 1)] if q else None,
            "neighbor_mean_ddhr_bpm": round(float(np.mean(h)), 1) if h else None,
            "top_similarity": top, "threshold": self.low_sim_threshold,
            "low_similarity": top is not None and top < self.low_sim_threshold,
            "reliability_warning": n < settings.alerts.min_neighbors_for_stats,
            "note": "Oranlar benzer ilaç yanıtlarındaki dağılımdır; olasılık, teşhis veya tedavi önerisi değildir.",
        }


def calibrate(archive: dict | None = None, k: int = 10) -> dict:
    """Birini-dışarıda-bırak (gönüllü bazında) kalibrasyon: eşik ve ilaç etiketi isabeti."""
    A = archive if archive is not None else build_archive()
    s = DrugResponseSearch(A)
    s.low_sim_threshold = 0.0
    V, drug, subj, hrs = A["V"], A["drug"], A["subject"], A["hours"]
    top1, prec, prec_strong, maj_strong = [], [], [], []
    rng = np.random.default_rng(0)
    rnd = []
    for i in range(len(V)):
        r = s.search(V[i], k=k, include_simulations=False, exclude_subject=int(subj[i]))
        top1.append(r["top_similarity"])
        labs = [x["drug"] for x in r["neighbors"]]
        p = np.mean([lab == drug[i] for lab in labs])
        prec.append(p)
        strong = drug[i] in ("dofetilid", "kinidin") and 1.0 <= hrs[i] <= 5.0
        if strong:
            prec_strong.append(p)
            maj_strong.append(collections.Counter(labs).most_common(1)[0][0] == drug[i])
        other = np.where(subj != subj[i])[0]
        rnd.append(np.mean(drug[rng.choice(other, k)] == drug[i]))
    top1 = np.array(top1)
    out = {
        "version": ARCHIVE_VERSION, "archive_size": int(len(V)), "k": k,
        "method": "gönüllü bazında birini-dışarıda-bırak; değişim vektörü ΔΔz (plasebo düzeltmeli)",
        "top1_similarity_percentiles": {p: round(float(np.percentile(top1, p)), 4) for p in (1, 5, 25, 50, 75, 95)},
        "low_similarity_threshold": round(float(np.percentile(top1, 5)), 4),
        "drug_precision_at_k": round(float(np.mean(prec)), 4),
        "random_baseline_precision": round(float(np.mean(rnd)), 4),
        "strong_effect_precision_at_k": round(float(np.mean(prec_strong)), 4),
        "strong_effect_majority_hit_rate": round(float(np.mean(maj_strong)), 4),
        "strong_effect_definition": "dofetilid/kinidin, 1–5. saat",
        "per_drug_precision_at_k": {dr: round(float(np.mean([p for p, d0 in zip(prec, drug) if d0 == dr])), 4)
                                    for dr in sorted(set(drug))},
        # algoritmanın gerçek ECGRDVQ EKG'lerinde ilaç etkisini ölçebilme becerisi (core-lab'a karşı)
        "algorithm_ddqtcf_vs_corelab": {
            "pearson_r": round(float(np.corrcoef(*_finite(A["alg_ddqtcf"], A["ref_ddqtcf"]))[0, 1]), 3),
            "mae_ms": round(float(np.nanmean(np.abs(A["alg_ddqtcf"] - A["ref_ddqtcf"]))), 2),
            "bias_ms": round(float(np.nanmean(A["alg_ddqtcf"] - A["ref_ddqtcf"])), 2),
            "note": "Gönüllü × ilaç × saat düzeyinde plasebo düzeltmeli ΔΔQTcF; algoritma vs core-lab"},
    }
    (settings.paths.data_dir / CAL_FILE).write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return out


def _finite(a, b):
    ok = np.isfinite(a) & np.isfinite(b)
    return a[ok], b[ok]


_inst: DrugResponseSearch | None = None
_inst_lock = threading.Lock()


def get_drug_response_search() -> DrugResponseSearch | None:
    """Arşiv dosyası yoksa None (özellik devre dışı; scripts/extract_ecgrdvq_features.py çalıştırılmalı)."""
    global _inst
    with _inst_lock:
        if _inst is None:
            if not (settings.paths.data_dir / "ecgrdvq_features.npz").exists():
                return None
            _inst = DrugResponseSearch()
            log.info("İlaç yanıtı arşivi: %d değişim vektörü (ECGRDVQ)", _inst.size)
        return _inst
