"""Ölçüm doğrulaması: algoritmik HR / QRS / QT / QTcF değerlerinin ECGCIPA uzman (core-lab) ölçümleriyle
karşılaştırılması. ECGCIPA ham EKG'leri 1000 Hz, 10 sn, 12 derivasyon (µV); adeg.csv'deki EGREFID
EKG dosya adıyla eşleşir. Rastgele örneklem (varsayılan 400 EKG), tüm denekler/ilaçlar karışık.

Kullanım: python -m scripts.validate_measurements [--n 400]
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import wfdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.dataset_manager import STANDARD_LEADS, get_dataset_manager, normalize_lead  # noqa: E402
from cardiac_twin.signal_processing import analyze_segment  # noqa: E402


def _one(args):
    usubjid, egrefid = args
    p = settings.paths.ecgcipa / "raw" / str(usubjid) / str(egrefid)
    if not p.with_suffix(".hea").exists():
        return None
    sig, f = wfdb.rdsamp(str(p))
    leads = [normalize_lead(x) for x in f["sig_name"]]
    x = sig[:, [leads.index(l) for l in STANDARD_LEADS]] / 1000.0          # µV -> mV
    a = analyze_segment(x.astype(np.float32), float(f["fs"]), settings.proc.common_fs, notch_hz=60.0)  # ABD verisi: 60 Hz
    m = a.measurements
    return egrefid, m["hr_bpm"], m["qrs_ms"], m["qt_ms"], m["qtcf_ms"]


def stats(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    ok = np.isfinite(a) & np.isfinite(b)
    d = a[ok] - b[ok]
    return {"n": int(ok.sum()), "bias": round(float(d.mean()), 2), "mae": round(float(np.abs(d).mean()), 2),
            "sd": round(float(d.std()), 2), "loa95": [round(float(d.mean() - 1.96 * d.std()), 1), round(float(d.mean() + 1.96 * d.std()), 1)],
            "pearson_r": round(float(np.corrcoef(a[ok], b[ok])[0, 1]), 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=400)
    args = ap.parse_args()
    ref = get_dataset_manager().cipa_reference()
    ref = ref.dropna(subset=["HR", "QRS", "QT", "QTCF"])
    smp = ref.sample(min(args.n, len(ref)), random_state=42)
    with ProcessPoolExecutor(12) as ex:
        res = [r for r in ex.map(_one, zip(smp.USUBJID, smp.EGREFID)) if r]
    alg = {r[0]: r[1:] for r in res}
    smp = smp[smp.EGREFID.isin(alg)]
    A = np.array([alg[e] for e in smp.EGREFID], dtype=float)
    out = {
        "reference": "ECGCIPA core-lab ölçümleri (adeg.csv), algoritma: cardiac_twin.analyze_segment",
        "ecgs": int(len(smp)), "subjects": int(smp.USUBJID.nunique()),
        "HR_bpm": stats(A[:, 0], smp.HR), "QRS_ms": stats(A[:, 1], smp.QRS),
        "QT_ms": stats(A[:, 2], smp.QT), "QTcF_ms": stats(A[:, 3], smp.QTCF),
        "qt_missing_rate": round(float(np.mean(~np.isfinite(A[:, 2]))), 3),
    }
    print(json.dumps(out, indent=1, ensure_ascii=False))
    (settings.paths.data_dir / "validation_measurements.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
