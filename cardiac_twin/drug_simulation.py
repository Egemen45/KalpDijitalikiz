"""İlaç simülasyonu (FG-43/44): ilaç etkisinin INCART akışına vuru vuru uygulanması.

Yöntem – vuru bazında parçalı doğrusal zaman esnetme (time-warp)
----------------------------------------------------------------
Ardışık iki R tepesi [R_i, R_i+1) bir "vuru aralığı"dır (giriş uzunluğu RR). Her aralık için
giriş zamanından (R'ye göre, saniye) çıkış zamanına şu çapa noktalarıyla bir eşleme kurulur:

    giriş :  0 ── J ────── T_in ───────── P_in ── RR_in
    çıkış :  0 ── J ────── T_out ──────── P_out ─ RR_out

    J     = R + 60 ms            QRS'in sonu – [0, J] aynen korunur (QRS biçimi değişmez)
    T_in  = QT0 − 40 ms          QT, QRS başından (≈ R − 40 ms) ölçülür
    T_out = QT1 − 40 ms          [J, T] = ST-T: ilaç etkisi kadar esnetilir
    P_in  = RR_in − 250 ms       [P, RR] = P dalgası + PR: aynen korunur
    [T, P] = T-P (diyastol)      esnetmenin farkını bu izoelektrik bölüm karşılar

    QT0  = QTcF_bazal · RR_in^(1/3)                (bazal QTcF: ilaç öncesi son parçaların medyanı)
    QT1  = (QTcF_bazal + ΔΔQTcF(t)) · RR_out^(1/3)
    RR_out = RR_in · HR_in / (HR_in + ΔΔHR(t))     (kalp hızı etkisi T-P kısaltılarak/uzatılarak)

T-P en az `min_tp_ms` (varsayılan 40 ms) kalır; aksi hâlde T_out kırpılır ve `clipped_beats` sayılır. Bölgeler yerleşmiyorsa
(çok hızlı ritim, aşırı kısa/uzun RR) vuru yalnızca düzgün ölçeklenir ve `skipped_beats` sayılır.
Çıkış örnekleri, eşlemenin tersinden hesaplanan giriş zamanlarında 12 derivasyonun doğrusal
interpolasyonuyla üretilir. Böylece hastanın kendi vuruları, morfolojisi ve ritim dizisi korunur.

Akış ve gecikme
---------------
Bir aralık ancak sonraki R tespit edildiğinde üretilebilir; çıkış girişin ≈ 1 RR + dedektör gecikmesi
(≈ 0,85 sn) gerisindedir. R tespiti dönüştürücünün kendi `StreamingQRSDetector` örneğiyle GİRİŞ sinyali
üzerinde yapılır (veri seti anotasyonları kullanılmaz). Uzun süre vuru bulunamazsa (gürültü/asistoli)
sinyal değiştirilmeden aktarılır.

Zaman ekseni ve anotasyonlar
----------------------------
Kalp hızı değişince çıkış örnek sayısı girişten farklılaşır: çıkış zaman ekseni (ikiz, ekran, parçalar)
kayıt zamanından kayabilir. Her vurunun (giriş, çıkış) indeks çifti `anchors` içinde tutulur;
`WarpedAnnotations` referans anotasyonlarını bu eşlemeyle çıkış eksenine taşır, böylece canlı doğrulama
(QRS Se/+P) simülasyon sırasında da çalışır. İlaç saati GİRİŞ (kayıt) zamanından hesaplanır.

Bu bir SİMÜLASYONDUR: ortalama etki, kişiye özel değildir (K-09, K-11); paketler "simulated-drug".
"""
from __future__ import annotations

import collections
import threading

import numpy as np

from .config import settings
from .dataset_manager import Annotations
from .drug_effects import DrugEffect, DrugEffectTable
from .signal_processing import StreamingQRSDetector


class DrugScenario:
    """Bir ilaç senaryosunun parametreleri ve izlenen sonuçları (FG-01…06)."""

    def __init__(self, drug: str, table: DrugEffectTable, dose_t_s: float, compression_s_per_h: float,
                 baseline: dict, record_id: str):
        self.drug = drug
        self.table = table
        self.info = table.data["drugs"][drug]
        self.dose_t_s = float(dose_t_s)               # ilaç anı (KAYIT zamanı, sn)
        self.compression = float(compression_s_per_h)  # 1 ilaç saati = kaç sn kayıt zamanı
        self.baseline = baseline                       # ilaç öncesi kayıt (FG-03)
        self.record_id = record_id
        self.results: list[dict] = []                  # parça bazında hedef ↔ ölçülen (FG-04)
        self.finished = False
        self.gain = settings.drug.gain               # uygulanan/hedeflenen etki oranı (kalibrasyon)
        self.kabul: collections.deque = collections.deque(maxlen=5)   # kabul edilen son QTcF ölçümleri
        self.outliers = 0                              # ölçülemedi sayılan parça sayısı

    def hours_at(self, t_record_s: float) -> float:
        return (t_record_s - self.dose_t_s) / self.compression

    def effect_at(self, t_record_s: float):
        """Hedef (ECGRDVQ ortalaması) – karşılaştırmada bu kullanılır."""
        if self.finished:      # senaryo durduruldu: etki yok (dönüştürücü yalnızca eksen ofsetini taşır)
            return DrugEffect(self.hours_at(t_record_s), 0.0, 0.0, 0.0, True)
        return self.table.effect(self.drug, self.hours_at(t_record_s))

    def applied_effect_at(self, t_record_s: float) -> DrugEffect:
        """Sinyale uygulanan etki: hedef × kalibrasyon katsayısı (yalnızca QT; HR etkisi zaten tutuyor)."""
        e = self.effect_at(t_record_s)
        return DrugEffect(e.hours, e.ddqtcf_ms * self.gain, e.ddhr_bpm, e.ddqtcf_sd, e.finished)

    def params(self) -> dict:
        """Tekrar üretilebilirlik için senaryo parametreleri (FG-06)."""
        return {"drug": self.drug, "drug_name": self.info["name"], "dose": self.info["dose"],
                "record_id": self.record_id, "dose_t_record_s": round(self.dose_t_s, 2),
                "compression_s_per_h": self.compression, "effect_table_version": self.table.data["version"],
                "effect_source": self.table.data["source"], "baseline": self.baseline,
                "gain": round(self.gain, 3),
                "method": "vuru bazında ST-T zaman esnetme + T-P ile kalp hızı, kapalı döngü katsayısıyla "
                          "ölçülen sonuca göre düzeltilir (drug_simulation.py)"}


class DrugSignalTransformer:
    """Giriş paketlerini (kayıt ekseni) alır, ilaç etkili çıkış örnekleri (çıkış ekseni) üretir."""

    STALL_S = 4.0      # bu kadar süre vuru bulunamazsa sinyal değiştirilmeden aktarılır

    def __init__(self, fs: float, start_in: int, start_out: int, scenario: DrugScenario):
        self.fs = fs
        self.sc = scenario
        self.cfg = settings.drug
        self.buf = np.zeros((0, 12), np.float32)
        self.buf_start = start_in          # buf[0]'ın giriş indeksi
        self.in_end = start_in
        self.emit_in = start_in            # çıkışa dönüştürülmüş giriş sınırı
        self.out_pos = start_out           # bir sonraki çıkış örneğinin indeksi
        self.last_r = None
        self.pending: collections.deque = collections.deque()
        self.det = StreamingQRSDetector(fs, settings.proc.detector_window_s, settings.proc.detector_hop_s,
                                        settings.proc.detector_lookahead_s)
        self.det.reset(start_in)
        self.anchors_in = [start_in]
        self.anchors_out = [start_out]
        self._lock = threading.Lock()
        self.stats = {"beats": 0, "warped_beats": 0, "clipped_beats": 0, "skipped_beats": 0,
                      "passthrough_s": 0.0, "last_effect": None}

    # ------------------------------------------------------------------ eşleme
    def _anchor(self, i: int, o: int):
        with self._lock:
            self.anchors_in.append(i)
            self.anchors_out.append(o)

    def in_to_out(self, s):
        with self._lock:
            ai, ao = np.array(self.anchors_in), np.array(self.anchors_out)
        s = np.asarray(s, float)
        y = np.interp(s, ai, ao)
        # çapaların dışında sabit ofsetle doğrusal devam
        y = np.where(s > ai[-1], s - ai[-1] + ao[-1], y)
        return np.where(s < ai[0], s - ai[0] + ao[0], y)

    def out_to_in(self, s):
        with self._lock:
            ai, ao = np.array(self.anchors_in), np.array(self.anchors_out)
        s = np.asarray(s, float)
        y = np.interp(s, ao, ai)
        y = np.where(s > ao[-1], s - ao[-1] + ai[-1], y)
        return np.where(s < ao[0], s - ao[0] + ai[0], y)

    # ------------------------------------------------------------------ akış
    def push(self, x: np.ndarray) -> tuple[int, np.ndarray]:
        """Bir giriş paketi ekler; (çıkış başlangıç indeksi, üretilen çıkış örnekleri) döndürür (boş olabilir)."""
        self.buf = np.concatenate([self.buf, x.astype(np.float32, copy=False)])
        self.in_end += len(x)
        if self.det.due(self.in_end):
            n = min(len(self.buf), self.det.window)
            for b in self.det.update(self.buf[-n:], self.in_end - n):
                if b > self.emit_in:
                    self.pending.append(b)
        out_start = self.out_pos
        out = []
        while self.pending:
            r = self.pending.popleft()
            if r <= self.emit_in:              # aktarma (stall) sırasında geride kalmış tepe
                self.last_r = None
                continue
            if self.last_r is None or self.last_r < self.emit_in:
                out.append(self._identity(r))
            else:
                out.append(self._warp(self.last_r, r))
            self.last_r = r
        # uzun süre vuru yoksa: son 2 sn hariç değiştirmeden aktar (tampon sınırsız büyümesin)
        if self.in_end - self.emit_in > self.STALL_S * self.fs:
            to = self.in_end - int(2 * self.fs)
            self.stats["passthrough_s"] += (to - self.emit_in) / self.fs
            out.append(self._identity(to))
            self.last_r = None
        keep_from = min(self.emit_in, self.in_end - self.det.window) - 2
        if keep_from > self.buf_start:
            self.buf = self.buf[keep_from - self.buf_start:]
            self.buf_start = keep_from
        y = np.concatenate(out) if out else np.zeros((0, 12), np.float32)
        return out_start, y

    def _slice(self, a: int, b: int) -> np.ndarray:
        return self.buf[a - self.buf_start:b - self.buf_start]

    def _identity(self, to: int) -> np.ndarray:
        y = self._slice(self.emit_in, to).copy()
        self.out_pos += len(y)
        self.emit_in = to
        self._anchor(to, self.out_pos)
        return y

    def _warp(self, r0: int, r1: int) -> np.ndarray:
        fs, c = self.fs, self.cfg
        L = r1 - r0
        rr_in = L / fs
        eff = self.sc.applied_effect_at(r0 / fs)
        self.stats["last_effect"] = {"hours": round(eff.hours, 3), "ddqtcf_ms": round(eff.ddqtcf_ms, 1),
                                     "ddhr_bpm": round(eff.ddhr_bpm, 1),
                                     "hedef_ddqtcf_ms": round(self.sc.effect_at(r0 / fs).ddqtcf_ms, 1),
                                     "gain": round(getattr(self.sc, "gain", 1.0), 3)}
        self.stats["beats"] += 1
        hr_in = 60.0 / rr_in
        dhr = eff.ddhr_bpm if 0.3 <= rr_in <= 2.0 else 0.0
        rr_out = rr_in * hr_in / max(20.0, hr_in + dhr)
        L_out = max(1, int(round(rr_out * fs)))
        rr_out = L_out / fs
        q0 = self.sc.baseline["qtcf_ms"] / 1000.0
        qt0 = q0 * np.cbrt(rr_in)
        qt1 = (q0 + eff.ddqtcf_ms / 1000.0) * np.cbrt(rr_out)
        j, on = c.j_offset_ms / 1000, c.qrs_onset_ms / 1000
        t_in, t_out = qt0 - on, qt1 - on
        p_in, p_out = rr_in - c.p_guard_ms / 1000, rr_out - c.p_guard_ms / 1000
        tp_min = c.min_tp_ms / 1000
        if p_out - t_out < tp_min:
            t_out = p_out - tp_min
            self.stats["clipped_beats"] += 1
        ok = (j + 0.02 < t_in < p_in - 0.02) and (j + 0.02 < t_out < p_out - 0.02)
        if ok:
            xin, xout = [0.0, j, t_in, p_in, rr_in], [0.0, j, t_out, p_out, rr_out]
            self.stats["warped_beats"] += 1
        else:
            xin, xout = [0.0, rr_in], [0.0, rr_out]
            self.stats["skipped_beats"] += 1
        src = np.interp(np.arange(L_out) / fs, xout, xin) * fs          # giriş örnek konumu (R'ye göre)
        seg = self._slice(r0, r1 + 1)                                     # r1 dahil (interpolasyon için)
        i0 = np.clip(np.floor(src).astype(int), 0, len(seg) - 2)
        fr = (src - i0)[:, None].astype(np.float32)
        y = seg[i0] * (1 - fr) + seg[i0 + 1] * fr
        self.out_pos += L_out
        self.emit_in = r1
        self._anchor(r1, self.out_pos)
        return y.astype(np.float32)


class WarpedAnnotations(Annotations):
    """Referans anotasyonlarını dönüştürücünün eşlemesiyle ÇIKIŞ eksenine taşır (yalnızca doğrulama/gösterim)."""

    def __init__(self, base: Annotations, tr: DrugSignalTransformer):
        self.base, self.tr, self.fs = base, tr, base.fs

    def _window(self, s0: int, s1: int) -> Annotations:
        a0 = int(np.floor(self.tr.out_to_in(s0))) - int(3 * self.fs)
        a1 = int(np.ceil(self.tr.out_to_in(s1))) + int(1 * self.fs)
        i0, i1 = np.searchsorted(self.base.samples, [a0, a1])
        smp = np.round(self.tr.in_to_out(self.base.samples[i0:i1])).astype(np.int64)
        return Annotations(smp, self.base.symbols[i0:i1], self.base.aux[i0:i1], self.fs)

    def beats_between(self, s0: int, s1: int):
        return self._window(s0, s1).beats_between(s0, s1)

    def rhythm_at(self, sample: int):
        return self.base.rhythm_at(int(self.tr.out_to_in(sample)))

    def segment_summary(self, s0: int, s1: int) -> dict:
        d = self._window(s0, s1).segment_summary(s0, s1)
        d["rhythm_annotation"] = self.rhythm_at(s0)
        d["time_mapped"] = "ilaç simülasyonu: anotasyon zamanları simüle eksene taşındı"
        return d
