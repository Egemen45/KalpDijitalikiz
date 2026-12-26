"""ECGRDVQ EKG'lerinin 28 boyutlu öznitelik vektörlerini çıkarır (ilaç yanıtı arşivi, FG-11/15/17) ve
algoritmanın QT/QRS/HR ölçümlerini çalışmanın core-lab ölçümleriyle karşılaştırır (QT doğrulaması).

* Ham EKG'ler (1000 Hz, 10 sn, 12 derivasyon, mV) canlı akış ve PTB-XL ile AYNI `analyze_segment` ile
  işlenir (ABD verisi: 60 Hz çentik). Vektörler bir kez üretilip saklanır (FG-12).
* Çıktılar: data/ecgrdvq_features.npz          (EKG başına ham öznitelik + etiketler + ölçümler)
            data/ecgrdvq_ingest_report.json     (işlenen/atlanan + QT/QRS/HR doğrulaması)
Kullanım: py -3.13 -m scripts.extract_ecgrdvq_features [--workers 12]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.drug_effects import DRUGS  # noqa: E402
from cardiac_twin.signal_processing import FEATURE_NAMES  # noqa: E402


def _work(rows):
    import wfdb
    from cardiac_twin.dataset_manager import STANDARD_LEADS, normalize_lead
    from cardiac_twin.signal_processing import analyze_segment
    out = []
    for randid, eg in rows:
        try:
            sig, f = wfdb.rdsamp(str(settings.paths.ecgrdvq / "raw" / str(randid) / eg))
            leads = [normalize_lead(x) for x in f["sig_name"]]
            x = sig[:, [leads.index(l) for l in STANDARD_LEADS]].astype(np.float32)
            if not np.isfinite(x).all():
                raise ValueError("NaN içeren sinyal")
            a = analyze_segment(x, float(f["fs"]), settings.proc.common_fs, notch_hz=60.0)
            m = a.measurements
            out.append((eg, a.features, m["hr_bpm"], m["qrs_ms"], m["qt_ms"], m["qtcf_ms"], None))
        except Exception as e:  # noqa: BLE001
            out.append((eg, None, None, None, None, None, f"{type(e).__name__}: {e}"))
    return out


def _stats(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    ok = np.isfinite(a) & np.isfinite(b)
    d = a[ok] - b[ok]
    return {"n": int(ok.sum()), "bias": round(float(d.mean()), 2), "mae": round(float(np.abs(d).mean()), 2),
            "sd": round(float(d.std()), 2), "pearson_r": round(float(np.corrcoef(a[ok], b[ok])[0, 1]), 3),
            "abs_err_gt_50ms_pct": round(float(np.mean(np.abs(d) > 50) * 100), 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()
    df = pd.read_csv(settings.paths.ecgrdvq / "SCR-002.Clinical.Data.csv")
    pairs = list(zip(df.RANDID.astype(int), df.EGREFID.astype(str)))
    chunks = [pairs[i:i + 100] for i in range(0, len(pairs), 100)]
    t0 = time.perf_counter()
    res = {}
    with ProcessPoolExecutor(args.workers) as ex:
        for k, part in enumerate(ex.map(_work, chunks)):
            for r in part:
                res[r[0]] = r
            if k % 10 == 0:
                print(f"  {min(len(pairs), (k + 1) * 100)}/{len(pairs)}  {time.perf_counter() - t0:.0f}s", flush=True)
    skipped = [{"egrefid": e, "reason": r[6]} for e, r in res.items() if r[6]]
    df = df[df.EGREFID.map(lambda e: res[e][6] is None)].reset_index(drop=True)
    X = np.stack([res[e][1] for e in df.EGREFID])
    alg = np.array([res[e][2:6] for e in df.EGREFID], dtype=float)          # hr, qrs, qt, qtcf
    np.savez_compressed(
        settings.paths.data_dir / "ecgrdvq_features.npz",
        egrefid=df.EGREFID.to_numpy(str), randid=df.RANDID.to_numpy(int),
        drug=df.EXTRT.map(lambda x: DRUGS[x][0]).to_numpy(str), tpt=df.TPT.to_numpy(float),
        baseline=(df.BASELINE == "Y").to_numpy(bool), age=df.AGE.to_numpy(int), sex=df.SEX.to_numpy(str),
        X=X, alg_hr=alg[:, 0], alg_qrs=alg[:, 1], alg_qt=alg[:, 2], alg_qtcf=alg[:, 3],
        ref_rr=df.RR.to_numpy(float), ref_qt=df.QT.to_numpy(float), ref_qrs=df.QRS.to_numpy(float),
        feature_names=np.array(FEATURE_NAMES))
    ref_qtcf = df.QT / np.cbrt(df.RR / 1000.0)
    rep = {
        "total": len(pairs), "processed": int(len(df)), "skipped": skipped,
        "seconds": round(time.perf_counter() - t0, 1),
        "reference": "ECGRDVQ core-lab (SCR-002.Clinical.Data.csv); algoritma: cardiac_twin.analyze_segment, 60 Hz çentik",
        "validation": {"HR_bpm": _stats(alg[:, 0], 60000.0 / df.RR), "QRS_ms": _stats(alg[:, 1], df.QRS),
                       "QT_ms": _stats(alg[:, 2], df.QT), "QTcF_ms": _stats(alg[:, 3], ref_qtcf),
                       "qt_missing_rate": round(float(np.mean(~np.isfinite(alg[:, 2]))), 4)},
    }
    (settings.paths.data_dir / "ecgrdvq_ingest_report.json").write_text(
        json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "skipped"} | {"skipped": len(skipped)}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
