"""Canlı doğrulama: algoritma çıktılarını veri seti anotasyonlarıyla karşılaştırır.

Anotasyonlar algoritmaya girdi değildir; yalnızca burada ve arayüzde "Referans anotasyon" olarak kullanılır.
"""
from __future__ import annotations

import numpy as np

from .dataset_manager import Annotations, BEAT_SYMBOL_DESC


class LiveEvaluator:
    TOL_S = 0.15

    def __init__(self, ann: Annotations, fs: float):
        self.ann = ann
        self.fs = fs
        self.tol = int(self.TOL_S * fs)
        self.reset()

    def reset(self):
        self.det: list[tuple[int, str]] = []      # (örnek, algoritma etiketi)
        self.evaluated_until = None
        self.start = None
        self.tp = self.fn = self.fp = 0
        self.v_tp = self.v_fn = self.v_fp = 0
        self.hr_errors: list[float] = []
        self.seg_conf = {"tp": 0, "fn": 0, "fp": 0, "tn": 0}

    def add_beat(self, sample: int, label: str):
        if self.start is None:
            self.start = sample
        self.det.append((sample, label))

    def evaluate_until(self, until_sample: int):
        """[evaluated_until, until - tol) aralığını kesinleştirip eşleştirir."""
        if self.start is None:
            return
        a = self.evaluated_until if self.evaluated_until is not None else self.start + self.tol
        b = until_sample - 2 * self.tol
        if b <= a:
            return
        ref_s, ref_y = self.ann.beats_between(a, b)
        dets = np.array([d[0] for d in self.det if a - self.tol <= d[0] < b + self.tol], dtype=np.int64)
        labs = [d[1] for d in self.det if a - self.tol <= d[0] < b + self.tol]
        used = np.zeros(len(dets), bool)
        for r, y in zip(ref_s, ref_y):
            k = np.searchsorted(dets, r)
            best = -1
            for c in (k - 1, k):
                if 0 <= c < len(dets) and not used[c] and abs(dets[c] - r) <= self.tol:
                    if best < 0 or abs(dets[c] - r) < abs(dets[best] - r):
                        best = c
            if best >= 0:
                used[best] = True
                self.tp += 1
                is_v = labs[best] == "V"
                self.v_tp += int(y == "V" and is_v)
                self.v_fn += int(y == "V" and not is_v)
                self.v_fp += int(y != "V" and is_v)
            else:
                self.fn += 1
                self.v_fn += int(y == "V")
        for c in range(len(dets)):
            if a <= dets[c] < b and not used[c]:
                self.fp += 1
                self.v_fp += int(labs[c] == "V")
        self.evaluated_until = b
        self.det = [d for d in self.det if d[0] >= b - 2 * self.fs]   # bellek sınırı

    def on_segment(self, s0: int, s1: int, hr_alg, v_count_alg: int) -> dict:
        ref = self.ann.segment_summary(s0, s1)
        if ref["hr_reference_bpm"] and hr_alg:
            ref["hr_error_bpm"] = round(hr_alg - ref["hr_reference_bpm"], 1)
            self.hr_errors.append(ref["hr_error_bpm"])
        rv, av = ref["ventricular_beats"] > 0, v_count_alg > 0
        key = ("tp" if av else "fn") if rv else ("fp" if av else "tn")
        self.seg_conf[key] += 1
        ref["agreement_v_present"] = (rv == av)
        ref["counts_text"] = {BEAT_SYMBOL_DESC.get(k, k): v for k, v in ref["counts"].items()}
        return ref

    def window_reference(self, s0: int, s1: int) -> dict:
        return self.ann.segment_summary(max(0, s0), s1)

    @staticmethod
    def _pct(a, b):
        return round(100.0 * a / b, 2) if b else None

    def summary(self) -> dict:
        e = np.array(self.hr_errors) if self.hr_errors else None
        sc = self.seg_conf
        return {
            "reference": "INCART .atr vuru anotasyonları (tolerans 150 ms)",
            "qrs_sensitivity_pct": self._pct(self.tp, self.tp + self.fn),
            "qrs_ppv_pct": self._pct(self.tp, self.tp + self.fp),
            "v_sensitivity_pct": self._pct(self.v_tp, self.v_tp + self.v_fn),
            "v_ppv_pct": self._pct(self.v_tp, self.v_tp + self.v_fp),
            "beats_reference_matched": self.tp, "missed": self.fn, "false_detections": self.fp,
            "hr_mae_bpm": round(float(np.mean(np.abs(e))), 2) if e is not None else None,
            "segments_compared": sum(sc.values()),
            "segment_v_sensitivity_pct": self._pct(sc["tp"], sc["tp"] + sc["fn"]),
            "segment_v_specificity_pct": self._pct(sc["tn"], sc["tn"] + sc["fp"]),
        }
