"""PTB-XL arşivinin 28 boyutlu öznitelik vektörlerini çıkarır (FG-10, FG-12: bir kez üretilir, saklanır).

* records500 (500 Hz) okunur, 250 Hz'e indirilir ve canlı akışla AYNI `analyze_segment` ile işlenir.
* Okunamayan/bozuk kayıtlar atlanır ve nedenleriyle raporlanır (FG-35).
* Çıktı: data/ptbxl_features.npz  (ham öznitelikler + temel ölçümler + ritim tahmini)
         data/ptbxl_ingest_report.json
         data/scaler.json             (PTB-XL eğitim katları 1–8 üzerinden robust ölçekleyici)
Ham dalga biçimi veritabanına yazılmaz (VTG-14); yalnızca dosya yolu saklanır.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.dataset_manager import get_dataset_manager  # noqa: E402
from cardiac_twin.signal_processing import FEATURE_NAMES, RobustScaler, analyze_segment  # noqa: E402

_dm = None


def _work(ecg_ids):
    global _dm
    if _dm is None:
        _dm = get_dataset_manager()
    out = []
    for eid in ecg_ids:
        try:
            x, fs = _dm.read_ptbxl(int(eid), hr=True)
            if x.shape[0] < fs * 9 or not np.isfinite(x).all():
                raise ValueError(f"beklenmeyen şekil/NaN: {x.shape}")
            a = analyze_segment(x, fs, settings.proc.common_fs)
            m = a.measurements
            out.append((int(eid), a.features, a.rhythm["code"], m.get("beat_count", 0), None))
        except Exception as e:  # noqa: BLE001
            out.append((int(eid), None, None, 0, f"{type(e).__name__}: {e}"))
    return out


def main(workers: int = 14):
    dm = get_dataset_manager()
    meta = dm.ptbxl_meta()
    ids = meta.index.to_numpy()
    chunks = [ids[i:i + 200] for i in range(0, len(ids), 200)]
    t0 = time.perf_counter()
    rows, skipped = [], []
    with ProcessPoolExecutor(workers) as ex:
        for k, res in enumerate(ex.map(_work, chunks)):
            for eid, f, rc, nb, err in res:
                if err:
                    skipped.append({"ecg_id": eid, "reason": err})
                else:
                    rows.append((eid, f, rc, nb))
            if k % 10 == 0:
                print(f"  {sum(len(c) for c in chunks[:k + 1])}/{len(ids)}  {time.perf_counter() - t0:.0f}s", flush=True)
    rows.sort()
    eids = np.array([r[0] for r in rows])
    X = np.stack([r[1] for r in rows])
    np.savez_compressed(settings.paths.data_dir / "ptbxl_features.npz", ecg_id=eids, X=X,
                        rhythm=np.array([r[2] for r in rows]), beats=np.array([r[3] for r in rows]),
                        feature_names=np.array(FEATURE_NAMES))
    folds = meta.loc[eids, "strat_fold"].to_numpy()
    scaler = RobustScaler.fit(X[folds <= 8])
    (settings.paths.data_dir / "scaler.json").write_text(json.dumps(scaler.to_dict(), indent=1), encoding="utf-8")
    dt = time.perf_counter() - t0
    rep = {"total": int(len(ids)), "processed": int(len(rows)), "skipped": skipped, "seconds": round(dt, 1),
           "missing_feature_rate": {n: float(np.mean(np.isnan(X[:, i]))) for i, n in enumerate(FEATURE_NAMES)}}
    (settings.paths.data_dir / "ptbxl_ingest_report.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Tamamlandı: {len(rows)} işlendi, {len(skipped)} atlandı, {dt:.0f} sn")


if __name__ == "__main__":
    main()
