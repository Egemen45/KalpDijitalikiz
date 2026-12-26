"""Vector Database katmanı: benzer sinyal / hasta örneklerinin aranması.

Birincil arka uç: PostgreSQL + pgvector (HNSW). Veri tabanı erişilemezse, aynı PTB-XL vektörleri
üzerinde bellek içi kesin (brute-force) arama YEDEK olarak kullanılır ve sonuçlarda `backend` alanı
bunu açıkça belirtir. Bellek içi arama aynı zamanda HNSW geri çağırım (recall) ölçümünde referanstır.

Benzerlik skoru = exp(-d² / (2·28)), d: ölçeklenmiş 28 boyutlu uzayda Öklid mesafesi. Skor bir
olasılık değildir; düşük skor tek başına klinik anomali anlamına gelmez.
"""
from __future__ import annotations

import collections
import json
import logging
import time

import numpy as np

from .config import settings
from .dataset_manager import get_dataset_manager
from .repository import Repository
from .signal_processing import RobustScaler, similarity_from_distance

log = logging.getLogger(__name__)

_MEM_CACHE = None


def _age(a):
    """PTB-XL: eksik yaş -> None, anonimleştirilmiş >89 (300) -> 90."""
    return None if not np.isfinite(a) else int(min(a, 90))
CRITICAL_SUPERCLASSES = {"MI"}         # FG-45 örneği: miyokard enfarktüsü
SUPERCLASS_TR = {"NORM": "Normal EKG", "MI": "Miyokard enfarktüsü", "STTC": "ST/T değişikliği",
                 "CD": "İleti bozukluğu", "HYP": "Hipertrofi"}


class VectorSearch:
    def __init__(self, repo: Repository):
        self.repo = repo
        d = settings.paths.data_dir
        self.scaler = RobustScaler.from_dict(json.loads((d / "scaler.json").read_text(encoding="utf-8")))
        cal_path = d / "vector_calibration.json"
        self.calibration = json.loads(cal_path.read_text(encoding="utf-8")) if cal_path.exists() else {}
        self.low_sim_threshold = float(self.calibration.get("low_similarity_threshold", 0.35))
        self._mem = None
        self.latencies_ms = collections.deque(maxlen=500)

    @property
    def backend(self) -> str:
        return "pgvector-hnsw" if self.repo.available else "bellek-ici-yedek (kesin arama)"

    # ------------------------------------------------------------------ bellek içi yedek
    def _memory_index(self):
        global _MEM_CACHE
        if self._mem is None and _MEM_CACHE is not None:
            self._mem = _MEM_CACHE
        if self._mem is None:
            z = np.load(settings.paths.data_dir / "ptbxl_features.npz", allow_pickle=False)
            meta = get_dataset_manager().ptbxl_meta()
            # PTB-XL 1.0.2+ sürümlerinde mükerrer kayıtlar çıkarıldı: öznitelik tablosunda olup
            # meta verisinde artık bulunmayan kayıtlar arşive alınmaz.
            keep = np.isin(z["ecg_id"], meta.index.to_numpy())
            if not keep.all():
                log.info("PTB-XL: %d kayıt güncel meta veride yok, bellek içi arşivden çıkarıldı", int((~keep).sum()))
            eids = z["ecg_id"][keep]
            m = meta.loc[eids]
            self._mem = {
                "ids": eids, "Z": self.scaler.transform(z["X"][keep]),
                "age": m["age"].to_numpy(), "sex": np.where(m["sex"].to_numpy() == 1, "F", "M"),
                "sup": m["superclasses"].tolist(), "rhy": m["rhythms"].tolist(),
                "patient": m["patient_id"].to_numpy(), "fold": m["strat_fold"].to_numpy(),
            }
            _MEM_CACHE = self._mem
        return self._mem

    def _search_memory(self, z, k, sex=None, age_min=None, age_max=None, superclass=None, max_fold=None):
        M = self._memory_index()
        mask = np.ones(len(M["ids"]), bool)
        if sex:
            mask &= M["sex"] == sex
        if age_min is not None:
            mask &= M["age"] >= age_min
        if age_max is not None:
            mask &= M["age"] <= age_max
        if superclass:
            mask &= np.array([superclass in s for s in M["sup"]])
        if max_fold is not None:
            mask &= M["fold"] <= max_fold
        idx = np.where(mask)[0]
        d = np.linalg.norm(M["Z"][idx] - z, axis=1)
        o = np.argsort(d)[:k]
        return [{"ecg_id": str(M["ids"][idx[i]]), "dist": float(d[i]), "yas": _age(M["age"][idx[i]]),
                 "cinsiyet": M["sex"][idx[i]], "ust_siniflar": M["sup"][idx[i]], "ritimler": M["rhy"][idx[i]],
                 "kritik": bool(set(M["sup"][idx[i]]) & CRITICAL_SUPERCLASSES), "tanilar": None,
                 "sentetik_ad": None, "sentetik_soyad": None} for i in o]

    def warmup(self):
        """İlk parçada soğuk başlangıç gecikmesini önlemek için indeks/bağlantıyı önceden hazırla."""
        z = np.zeros(settings.vector.dim, np.float32)
        try:
            self.search(z, k=1)
        except Exception as e:  # noqa: BLE001
            log.warning("Vektör arama ısınması başarısız: %s", e)
        self.latencies_ms.clear()

    # ------------------------------------------------------------------ ana API
    def embed(self, raw_features: np.ndarray) -> np.ndarray:
        return self.scaler.transform(raw_features[None, :])[0]

    def search(self, z: np.ndarray, k: int = 10, **filters) -> dict:
        t0 = time.perf_counter()
        if self.repo.available:
            try:
                rows = self.repo.search_archive(z, k=k, **filters)
            except Exception as e:  # noqa: BLE001
                log.warning("pgvector araması başarısız, bellek içi yedeğe geçiliyor: %s", e)
                rows = self._search_memory(z, k, **{kk: v for kk, v in filters.items() if kk != "exclude_hasta_id"})
                backend = "bellek-ici-yedek (kesin arama)"
            else:
                backend = "pgvector-hnsw"
        else:
            rows = self._search_memory(z, k, **{kk: v for kk, v in filters.items() if kk != "exclude_hasta_id"})
            backend = "bellek-ici-yedek (kesin arama)"
        ms = (time.perf_counter() - t0) * 1000
        self.latencies_ms.append(ms)
        for r in rows:
            r["similarity"] = round(similarity_from_distance(r["dist"]), 4)
            r["dist"] = round(float(r["dist"]), 3)
            r["below_threshold"] = r["similarity"] < self.low_sim_threshold    # FG-19
            r["ust_siniflar"] = list(r.get("ust_siniflar") or [])
            r["ritimler"] = list(r.get("ritimler") or [])
        n = len(rows)
        dist = collections.Counter(s for r in rows for s in (r["ust_siniflar"] or ["ETİKETSİZ"]))
        ratio = {kk: round(v / n, 3) for kk, v in dist.most_common()} if n else {}
        crit = sum(1 for r in rows if r["kritik"]) / n if n else 0.0
        top = rows[0]["similarity"] if rows else None
        return {
            "backend": backend, "k": k, "filters": filters, "latency_ms": round(ms, 2), "neighbors": rows,
            "label_ratio": ratio,                   # FG-20/22: oran (olasılık değil)
            "critical_ratio": round(crit, 3), "top_similarity": top,
            "low_similarity": top is not None and top < self.low_sim_threshold,
            "threshold": self.low_sim_threshold,
            "reliability_warning": n < settings.alerts.min_neighbors_for_stats,   # FG-24
            "neighbor_hr_note": "Komşu oranları benzer vakalardaki dağılımdır; olasılık veya teşhis değildir.",
        }
