"""INCART üzerinde algoritma doğrulaması (referans: veri seti vuru anotasyonları).

Ölçülenler (ANSI/AAMI EC57 tarzı, eşleşme toleransı 150 ms):
* QRS tespiti duyarlılık (Se) ve pozitif öngörü değeri (+P)
* Ventriküler ektopi (V) vuru sınıflandırması Se / +P (referans 'V')
* 10 sn parça HR hatası (algoritma HR vs anotasyon R zamanlarından HR)
* Parça düzeyi "ventriküler ektopi var mı" karşılaştırması (duyarlılık / özgüllük)

Kullanım: python -m scripts.validate_incart [--records I01 I30 ...] [--out data/validation_incart.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.dataset_manager import get_dataset_manager, BEAT_SYMBOLS  # noqa: E402
from cardiac_twin.signal_processing import analyze_segment  # noqa: E402

TOL_S = 0.150


def match(ref: np.ndarray, det: np.ndarray, tol: int):
    """Açgözlü eşleştirme. dönüş: ref->det eşleşme dizisi (-1 = kaçırılan)."""
    m = -np.ones(len(ref), dtype=int)
    if len(det) == 0:
        return m
    j = 0
    used = np.zeros(len(det), bool)
    for i, r in enumerate(ref):
        k = np.searchsorted(det, r)
        best, bd = -1, tol + 1
        for c in (k - 1, k):
            if 0 <= c < len(det) and not used[c] and abs(det[c] - r) <= tol and abs(det[c] - r) < bd:
                best, bd = c, abs(det[c] - r)
        if best >= 0:
            m[i] = best
            used[best] = True
    return m


def validate_record(rid: str, max_segments: int | None = None) -> dict:
    dm = get_dataset_manager()
    rec = dm.incart_record(rid)
    ann = dm.annotations(rid)
    reader = dm.open_reader(rid)
    fs = rec.fs
    seg = int(10 * fs)
    n_seg = rec.n_samples // seg
    if max_segments:
        n_seg = min(n_seg, max_segments)
    tp = fn = fp = 0
    v_tp = v_fn = v_fp = 0
    hr_err = []
    seg_conf = {"tp": 0, "fn": 0, "fp": 0, "tn": 0}
    t0 = time.perf_counter()
    for s in range(n_seg):
        s0 = s * seg
        x = reader.read(s0, s0 + seg)
        a = analyze_segment(x, fs, settings.proc.common_fs)
        det = np.round(a.beats * fs / a.fs).astype(int) + s0
        ref_s, ref_y = ann.beats_between(s0 + int(0.2 * fs), s0 + seg - int(0.2 * fs))  # kenar hariç
        det_in = det[(det >= s0 + int(0.2 * fs) - int(TOL_S * fs)) & (det < s0 + seg - int(0.2 * fs) + int(TOL_S * fs))]
        m = match(ref_s, det_in, int(TOL_S * fs))
        tp += int((m >= 0).sum())
        fn += int((m < 0).sum())
        matched_det = set(m[m >= 0].tolist())
        inner = (det_in >= s0 + int(0.2 * fs)) & (det_in < s0 + seg - int(0.2 * fs))
        fp += int(sum(1 for k in range(len(det_in)) if inner[k] and k not in matched_det))
        # V sınıflandırma
        labs_in = [a.beat_labels[i] for i in np.where(np.isin(det, det_in))[0]]
        for i, r in enumerate(ref_s):
            is_v_ref = ref_y[i] == "V"
            if m[i] < 0:
                if is_v_ref:
                    v_fn += 1
                continue
            is_v_det = labs_in[m[i]] == "V"
            v_tp += int(is_v_ref and is_v_det)
            v_fn += int(is_v_ref and not is_v_det)
            v_fp += int(is_v_det and not is_v_ref)
        # HR
        summ = ann.segment_summary(s0, s0 + seg)
        hr_alg = a.measurements["hr_bpm"]
        if summ["hr_reference_bpm"] and hr_alg:
            hr_err.append(hr_alg - summ["hr_reference_bpm"])
        ref_has_v = summ["ventricular_beats"] > 0
        alg_has_v = a.rhythm.get("v_count", 0) > 0
        key = ("tp" if alg_has_v else "fn") if ref_has_v else ("fp" if alg_has_v else "tn")
        seg_conf[key] += 1
    dt = time.perf_counter() - t0
    hr_err = np.array(hr_err)
    return {
        "record": rid, "segments": n_seg, "tp": tp, "fn": fn, "fp": fp,
        "v_tp": v_tp, "v_fn": v_fn, "v_fp": v_fp,
        "hr_mae": float(np.mean(np.abs(hr_err))) if len(hr_err) else None,
        "hr_within_5bpm": float(np.mean(np.abs(hr_err) <= 5)) if len(hr_err) else None,
        "seg_conf": seg_conf, "ms_per_segment": dt / max(1, n_seg) * 1000,
    }


def _pct(a, b):
    return round(100.0 * a / b, 2) if b else None


def summarize(rows):
    T = {k: sum(r[k] for r in rows) for k in ("tp", "fn", "fp", "v_tp", "v_fn", "v_fp")}
    sc = {k: sum(r["seg_conf"][k] for r in rows) for k in ("tp", "fn", "fp", "tn")}
    hr_mae = np.average([r["hr_mae"] for r in rows if r["hr_mae"] is not None],
                        weights=[r["segments"] for r in rows if r["hr_mae"] is not None])
    return {
        "records": len(rows),
        "segments": sum(r["segments"] for r in rows),
        "qrs_sensitivity_pct": _pct(T["tp"], T["tp"] + T["fn"]),
        "qrs_ppv_pct": _pct(T["tp"], T["tp"] + T["fp"]),
        "v_sensitivity_pct": _pct(T["v_tp"], T["v_tp"] + T["v_fn"]),
        "v_ppv_pct": _pct(T["v_tp"], T["v_tp"] + T["v_fp"]),
        "segment_v_present_sensitivity_pct": _pct(sc["tp"], sc["tp"] + sc["fn"]),
        "segment_v_present_specificity_pct": _pct(sc["tn"], sc["tn"] + sc["fp"]),
        "segment_confusion": sc,
        "hr_mae_bpm": round(float(hr_mae), 2),
        "mean_ms_per_segment": round(float(np.mean([r["ms_per_segment"] for r in rows])), 1),
        "totals": T,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", nargs="*")
    ap.add_argument("--max-segments", type=int, default=None)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--out", default=str(settings.paths.data_dir / "validation_incart.json"))
    args = ap.parse_args()
    dm = get_dataset_manager()
    recs = args.records or sorted(r.record_id for r in dm.incart_records())
    with ProcessPoolExecutor(args.workers) as ex:
        rows = list(ex.map(validate_record, recs, [args.max_segments] * len(recs)))
    for r in rows:
        print(f"{r['record']}: Se={_pct(r['tp'], r['tp'] + r['fn'])} +P={_pct(r['tp'], r['tp'] + r['fp'])} "
              f"V-Se={_pct(r['v_tp'], r['v_tp'] + r['v_fn'])} V-+P={_pct(r['v_tp'], r['v_tp'] + r['v_fp'])} "
              f"HR-MAE={r['hr_mae'] and round(r['hr_mae'], 2)}")
    s = summarize(rows)
    print(json.dumps(s, indent=1, ensure_ascii=False))
    Path(args.out).write_text(json.dumps({"summary": s, "records": rows}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
