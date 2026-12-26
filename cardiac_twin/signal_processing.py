"""Signal Processing: EKG ön işleme, QRS tespiti, vuru sınıflandırma ve öznitelik çıkarımı.

Tasarım ilkeleri
* Makine öğrenmesi kullanılmaz (K-04). Tüm ölçümler kural/sinyal işleme tabanlıdır.
* Analiz filtresi ST/QT bilgisini korur: taban hattı iki aşamalı medyan filtre (200/600 ms) ile
  kaldırılır (doğrusal yüksek geçiren filtrenin ST çarpıtması yok), 50 Hz çentik ve 100 Hz alçak geçiren
  sıfır fazlı filtre uygulanır. 0.5–40 Hz bant yalnızca ekran (izleme modu) içindir.
* Canlı parçalar ve PTB-XL arşivi BİREBİR aynı fonksiyonla vektörleştirilir (`analyze_segment`),
  böylece benzerlik karşılaştırması tutarlıdır.
* Ölçümler klinik olarak doğrulanmamıştır (K-12); ECGCIPA core-lab değerleriyle karşılaştırma
  scripts/validate_measurements.py içindedir.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np
from scipy import ndimage, signal

from .dataset_manager import STANDARD_LEADS

LEAD = {name: i for i, name in enumerate(STANDARD_LEADS)}
INDEPENDENT_LEADS = [LEAD[x] for x in ("I", "II", "V1", "V2", "V3", "V4", "V5", "V6")]

FEATURE_NAMES = [
    "hr_mean_bpm", "rr_median_ms", "sdnn_ms", "rmssd_ms", "pnn50", "rr_cv", "rr_irregularity",
    "rr_max_ratio", "rr_min_ratio", "premature_fraction", "ectopic_morph_fraction", "template_corr_mean",
    "qrs_ms", "qt_ms", "qtcf_ms", "r_amp_II", "s_amp_II", "qrs_p2p_V1", "qrs_p2p_V5",
    "net_qrs_I", "net_qrs_AVF", "net_qrs_V2", "st_II", "st_V2", "st_V5", "t_amp_II", "t_amp_V2", "t_amp_V5",
]
assert len(FEATURE_NAMES) == 28

# Sınır belirleme (delineation) parametreleri – ECGCIPA ayar örneklemiyle seçilir (scripts/tune_delineation.py)
QRS_FRAC = 0.04
QRS_FLOOR = "p10"      # "pre": R öncesi ilk 120 ms medyanı, "p10": pencerenin 10. yüzdeliği
TEND_BASE = "pr"       # "min": T sonrası minimum RMS, "pr": PR izoelektrik RMS seviyesi


# --------------------------------------------------------------------------------------------
# Filtreler
# --------------------------------------------------------------------------------------------
_filter_cache: dict = {}


def _butter(kind: str, freqs, fs: float, order: int):
    key = ("butter", kind, tuple(np.atleast_1d(freqs)), fs, order)
    if key not in _filter_cache:
        _filter_cache[key] = signal.butter(order, freqs, btype=kind, fs=fs, output="sos")
    return _filter_cache[key]


def _notch(f0: float, fs: float, q: float = 30.0):
    key = ("notch", f0, fs, q)
    if key not in _filter_cache:
        b, a = signal.iirnotch(f0, q, fs=fs)
        _filter_cache[key] = signal.tf2sos(b, a)
    return _filter_cache[key]


def resample_to(sig: np.ndarray, fs: float, target: int) -> np.ndarray:
    """K-02: ortak örnekleme hızına polifaz yeniden örnekleme (257->250, 500->250, 1000->250)."""
    if abs(fs - target) < 1e-6:
        return sig.astype(np.float32, copy=False)
    fr = Fraction(target / fs).limit_denominator(1000)
    return signal.resample_poly(sig, fr.numerator, fr.denominator, axis=0).astype(np.float32)


def remove_baseline(sig: np.ndarray, fs: float) -> np.ndarray:
    """İki aşamalı medyan filtre (200 ms + 600 ms) ile taban hattı tahmini ve çıkarımı."""
    w1 = int(0.2 * fs) | 1
    w2 = int(0.6 * fs) | 1
    base = ndimage.median_filter(sig, size=(w1, 1), mode="nearest")
    base = ndimage.median_filter(base, size=(w2, 1), mode="nearest")
    return sig - base


def preprocess_for_analysis(sig: np.ndarray, fs: float, notch_hz: float = 50.0, lowpass_hz: float = 100.0):
    x = remove_baseline(sig.astype(np.float64), fs)
    if notch_hz and notch_hz < fs / 2 - 1:
        x = signal.sosfiltfilt(_notch(notch_hz, fs), x, axis=0)
    lp = min(lowpass_hz, 0.45 * fs)
    x = signal.sosfiltfilt(_butter("lowpass", lp, fs, 4), x, axis=0)
    return x.astype(np.float32)


class CausalMonitorFilter:
    """Ekran için nedensel (gerçek zamanlı) 0.5–40 Hz + 50 Hz çentik filtresi, durum korumalı.

    Yalnızca görüntüleme içindir; analiz için kullanılmaz (nedensel HP filtre ST'yi çarpıtabilir).
    """

    def __init__(self, fs: float, n_leads: int, band=(0.5, 40.0), notch_hz=50.0):
        sos = _butter("bandpass", band, fs, 2)
        if notch_hz and notch_hz < fs / 2 - 1:
            sos = np.vstack([sos, _notch(notch_hz, fs)])
        self.sos = sos
        self.zi = None
        self.n_leads = n_leads

    def reset(self):
        self.zi = None

    def process(self, x: np.ndarray) -> np.ndarray:
        if self.zi is None:
            zi0 = signal.sosfilt_zi(self.sos)                       # (n_sections, 2)
            self.zi = zi0[:, :, None] * x[:1, :][None, :, :]       # (n_sections, 2, n_leads)
        y, self.zi = signal.sosfilt(self.sos, x, axis=0, zi=self.zi)
        return y.astype(np.float32)


# --------------------------------------------------------------------------------------------
# QRS tespiti (çok derivasyonlu enerji zarfı, Pan-Tompkins benzeri, ML yok)
# --------------------------------------------------------------------------------------------
def qrs_envelope(sig: np.ndarray, fs: float) -> np.ndarray:
    leads = sig[:, INDEPENDENT_LEADS] if sig.shape[1] == 12 else sig
    bp = signal.sosfiltfilt(_butter("bandpass", (5.0, 25.0), fs, 2), leads, axis=0)
    d = np.gradient(bp, axis=0)
    scale = np.percentile(np.abs(d), 99, axis=0)
    scale[scale <= 1e-9] = 1.0
    e = np.sqrt(np.sum((d / scale) ** 2, axis=1))
    w = max(1, int(0.10 * fs))
    return np.convolve(e, np.ones(w) / w, mode="same")


def detect_qrs(sig: np.ndarray, fs: float) -> np.ndarray:
    """Bir pencere içindeki R tepe konumları (örnek indeksi)."""
    if len(sig) < int(0.6 * fs):
        return np.zeros(0, dtype=np.int64)
    env = qrs_envelope(sig, fs)
    cands, _ = signal.find_peaks(env, distance=max(1, int(0.25 * fs)))
    if len(cands) == 0:
        return cands.astype(np.int64)
    hs = env[cands]
    ref = np.percentile(hs, 90)
    floor = 2.5 * np.median(env)
    thr = max(0.30 * ref, floor)
    peaks = cands[hs >= thr]
    # Çok yakın (< 250 ms) kalanlardan büyük olanı tut (distance zaten sağlar; güvenlik)
    return _refine_r(sig, peaks, fs)


def _refine_r(sig: np.ndarray, peaks: np.ndarray, fs: float) -> np.ndarray:
    """Zarf tepesini ±60 ms içinde en büyük mutlak eğimli/genlikli noktaya kaydır (lead-bağımsız)."""
    if len(peaks) == 0:
        return peaks.astype(np.int64)
    leads = sig[:, INDEPENDENT_LEADS] if sig.shape[1] == 12 else sig
    x = np.sum(np.abs(leads - np.median(leads, axis=0)), axis=1)
    r = int(0.06 * fs)
    out = []
    for p in peaks:
        a, b = max(0, p - r), min(len(x), p + r + 1)
        out.append(a + int(np.argmax(x[a:b])))
    return np.unique(np.asarray(out, dtype=np.int64))


class StreamingQRSDetector:
    """Kayan pencereli gerçek zamanlı QRS dedektörü.

    Her `hop` saniyede son `window` saniyelik halka tampondan tespit yapar; `lookahead` kadar
    sondaki tepeleri henüz kesinleştirmez (gecikme ~ lookahead + hop). Mutlak örnek indeksleri döndürür.
    """

    def __init__(self, fs: float, window_s=5.0, hop_s=0.5, lookahead_s=0.35):
        self.fs = fs
        self.window = int(window_s * fs)
        self.hop = int(hop_s * fs)
        self.lookahead = int(lookahead_s * fs)
        self.refractory = int(0.25 * fs)
        self.last_beat = -10 ** 12
        self.last_run_end = None

    def reset(self, at_sample: int | None = None):
        self.last_beat = -10 ** 12
        self.last_run_end = at_sample

    def due(self, end_sample: int) -> bool:
        return self.last_run_end is None or end_sample - self.last_run_end >= self.hop

    def update(self, buf: np.ndarray, buf_start: int) -> list[int]:
        """buf: (n, 12) son ham örnekler, buf_start: buf[0]'ın mutlak indeksi."""
        end = buf_start + len(buf)
        self.last_run_end = end
        if len(buf) < int(1.0 * self.fs):
            return []
        w0 = max(0, len(buf) - self.window)
        win = buf[w0:]
        # Taban hattı: 5–25 Hz bant geçiren zarf zaten kaldırır; pahalı medyan filtre burada gereksiz.
        x = win - np.mean(win, axis=0)
        peaks = detect_qrs(x, self.fs) + buf_start + w0
        edge_guard = buf_start + w0 + int(0.15 * self.fs) if w0 > 0 else buf_start
        new = []
        for p in peaks.tolist():
            if p < edge_guard or p > end - self.lookahead:
                continue
            if p - self.last_beat < self.refractory:
                continue
            new.append(p)
            self.last_beat = p
        return new


# --------------------------------------------------------------------------------------------
# Vuru morfolojisi / sınıflandırma (kural tabanlı)
# --------------------------------------------------------------------------------------------
SNIP_PRE, SNIP_POST = 0.10, 0.15     # s


def beat_snippets(sig: np.ndarray, beats: np.ndarray, fs: float):
    """Her vuru için çok derivasyonlu (II, V1, V5) bandpass pencere: (n_beats, L*3)."""
    pre, post = int(SNIP_PRE * fs), int(SNIP_POST * fs)
    bp = signal.sosfiltfilt(_butter("bandpass", (1.0, 40.0), fs, 2), sig[:, [LEAD["II"], LEAD["V1"], LEAD["V5"]]], axis=0) \
        if len(sig) > 30 else sig[:, [1, 6, 10]]
    out, ok = [], []
    for i, b in enumerate(beats):
        if b - pre < 0 or b + post > len(sig):
            continue
        out.append(bp[b - pre:b + post].T.ravel())
        ok.append(i)
    return (np.array(out, dtype=np.float32) if out else np.zeros((0, 3 * (pre + post)), np.float32)), np.array(ok, int)


def energy_width_ms(snip: np.ndarray, fs: float) -> float:
    """QRS genişliği vekili: türev enerjisinin %10–%90 arası zaman yayılımı (3 derivasyon toplam)."""
    L = snip.shape[-1] // 3
    s = snip.reshape(3, L)
    e = np.sum(np.diff(s, axis=1) ** 2, axis=0)
    c = np.cumsum(e)
    if c[-1] <= 0:
        return float("nan")
    a = np.searchsorted(c, 0.1 * c[-1])
    b = np.searchsorted(c, 0.9 * c[-1])
    return (b - a) / fs * 1000.0


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    d = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / d) if d > 0 else 0.0


def dominant_template(snips: np.ndarray, fs: float = 250.0) -> tuple[np.ndarray | None, np.ndarray]:
    """Normal iletim morfolojisi şablonu ve her vurunun şablonla korelasyonu.

    İki morfoloji kümesi varsa (ör. %50 PVC içeren bigemine), QRS'i belirgin biçimde DAR olan küme
    normal iletim kabul edilir; aksi hâlde en kalabalık küme (medoid) seçilir.
    """
    n = len(snips)
    if n == 0:
        return None, np.zeros(0)
    if n == 1:
        return snips[0], np.ones(1)
    z = snips - snips.mean(axis=1, keepdims=True)
    z /= (np.linalg.norm(z, axis=1, keepdims=True) + 1e-9)
    C = z @ z.T
    med1 = int(np.argmax(np.median(C, axis=1)))
    m1 = C[med1] > 0.85
    tmpl = np.median(snips[m1], axis=0)
    rest = np.where(~m1)[0]
    if len(rest) >= max(2, int(0.25 * n)):
        Cr = C[np.ix_(rest, rest)]
        med2 = rest[int(np.argmax(np.median(Cr, axis=1)))]
        m2 = (C[med2] > 0.85) & ~m1
        if m2.sum() >= max(2, int(0.2 * n)):
            t2 = np.median(snips[m2], axis=0)
            w1, w2 = energy_width_ms(tmpl, fs), energy_width_ms(t2, fs)
            if np.isfinite(w1) and np.isfinite(w2) and w2 < 0.85 * w1:
                tmpl = t2
    corr = np.array([_corr(s, tmpl) for s in snips])
    return tmpl, corr


@dataclass
class BeatLabel:
    label: str          # 'N' normal morfoloji, 'V' ventriküler ektopi şüphesi, 'S' supraventriküler erken vuru şüphesi, 'U' belirsiz
    corr: float
    width_ratio: float
    premature: bool


def classify_beat(corr: float, width_ratio: float, rr_prev: float | None, rr_ref: float | None) -> BeatLabel:
    premature = bool(rr_prev is not None and rr_ref and rr_prev < 0.85 * rr_ref)
    wr = width_ratio if np.isfinite(width_ratio) else 1.0
    if (corr < 0.75 and (wr > 1.25 or premature)) or (wr > 1.5 and corr < 0.90) or corr < 0.5:
        lab = "V"
    elif premature and corr >= 0.85 and wr < 1.25:
        lab = "S"
    else:
        lab = "N"
    return BeatLabel(lab, float(corr), float(wr), premature)


class StreamingBeatClassifier:
    """Canlı akışta vuru vuru sınıflandırma; normal şablon ve referans RR kayan biçimde güncellenir."""

    def __init__(self, fs: float):
        self.fs = fs
        self.template: np.ndarray | None = None
        self.tmpl_width = None
        self.init_buf: list[np.ndarray] = []
        self.normal_rr: list[float] = []

    def reset(self):
        self.__init__(self.fs)

    @property
    def rr_ref(self):
        return float(np.median(self.normal_rr[-8:])) if self.normal_rr else None

    def classify(self, snip: np.ndarray, rr_prev: float | None) -> BeatLabel:
        if self.template is None:
            self.init_buf.append(snip)
            if rr_prev:
                self.normal_rr.append(rr_prev)
            if len(self.init_buf) >= 8:
                self.template, _ = dominant_template(np.array(self.init_buf), self.fs)
                self.tmpl_width = energy_width_ms(self.template, self.fs)
            return BeatLabel("U", float("nan"), float("nan"), False)
        corr = _corr(snip, self.template)
        w = energy_width_ms(snip, self.fs)
        wr = w / self.tmpl_width if self.tmpl_width and np.isfinite(w) else float("nan")
        lab = classify_beat(corr, wr, rr_prev, self.rr_ref)
        if lab.label == "N":
            if rr_prev:
                self.normal_rr.append(rr_prev)
                self.normal_rr = self.normal_rr[-32:]
            if corr > 0.9:   # yavaş şablon adaptasyonu (pozisyon değişimleri)
                self.template = 0.95 * self.template + 0.05 * snip
        return lab


# --------------------------------------------------------------------------------------------
# Parça (10 sn) analizi: medyan vuru, aralıklar, 28 boyutlu öznitelik vektörü
# --------------------------------------------------------------------------------------------
@dataclass
class SegmentAnalysis:
    fs: float
    beats: np.ndarray                     # R konumları (ortak fs örnek indeksi)
    beat_labels: list                     # 'N' / 'V' / 'S'
    rr_s: np.ndarray
    measurements: dict                    # okunabilir ölçümler (birimli)
    features: np.ndarray                  # 28 boyut, ham (ölçeklenmemiş), NaN olabilir
    quality: dict = field(default_factory=dict)
    rhythm: dict = field(default_factory=dict)


def _rhythm_features(rr: np.ndarray, labels: list) -> dict:
    out = dict.fromkeys(FEATURE_NAMES[:10], np.nan)
    if len(rr) < 2:
        return out
    ms = rr * 1000.0
    med = np.median(ms)
    d = np.diff(ms)
    out.update(
        hr_mean_bpm=60000.0 / np.mean(ms), rr_median_ms=med, sdnn_ms=np.std(ms),
        rmssd_ms=np.sqrt(np.mean(d ** 2)) if len(d) else np.nan,
        pnn50=float(np.mean(np.abs(d) > 50)) if len(d) else np.nan,
        rr_cv=np.std(ms) / np.mean(ms), rr_irregularity=np.median(np.abs(d)) / med if len(d) else np.nan,
        rr_max_ratio=ms.max() / med, rr_min_ratio=ms.min() / med,
        premature_fraction=float(np.mean(ms < 0.85 * med)),
    )
    return out


def _delineate(sig: np.ndarray, beats: np.ndarray, labels: list, fs: float, rr_med_s: float) -> dict:
    """Baskın (N) vurulardan medyan vuru ve global QRS/QT/ST/T ölçümleri."""
    res = {k: np.nan for k in FEATURE_NAMES[12:]}
    pre = int(0.25 * fs)
    post = int(min(0.60, max(0.35, 0.92 * rr_med_s)) * fs) if np.isfinite(rr_med_s) else int(0.5 * fs)
    idx = [b for b, l in zip(beats, labels) if l == "N" and b - pre >= 0 and b + post <= len(sig)]
    if len(idx) < 2:
        idx = [b for b in beats if b - pre >= 0 and b + post <= len(sig)]
    if len(idx) < 1:
        return res
    M = np.median(np.stack([sig[b - pre:b + post] for b in idx]), axis=0)   # (L, 12)
    sv = np.sum(np.abs(np.gradient(M, axis=0)), axis=1)                      # uzaysal hız
    r0 = pre
    win = int(0.08 * fs)
    peak = r0 - win + int(np.argmax(sv[r0 - win:r0 + win]))
    floor = np.percentile(sv, 10) if QRS_FLOOR == "p10" else np.median(sv[:int(0.12 * fs)])
    thr = floor + QRS_FRAC * (sv[peak] - floor)
    on = peak
    lim_on = max(0, peak - int(0.15 * fs))
    while on > lim_on and sv[on] > thr:
        on -= 1
    off = peak
    lim_off = min(len(sv) - 1, peak + int(0.20 * fs))
    while off < lim_off and sv[off] > thr:
        off += 1
    # QRS içinde ikinci bir yüksek bölge (geniş/çentikli QRS) varsa genişlet
    qrs_ms = (off - on) / fs * 1000
    b0 = max(0, on - int(0.03 * fs))
    base = np.mean(M[b0:max(b0 + 1, on - int(0.01 * fs))], axis=0)   # PR izoelektrik seviye
    X = M - base
    q = X[on:off + 1]
    res["qrs_ms"] = qrs_ms
    ii, v1, v2, v5, i1, avf = LEAD["II"], LEAD["V1"], LEAD["V2"], LEAD["V5"], LEAD["I"], LEAD["AVF"]
    res["r_amp_II"] = float(q[:, ii].max())
    res["s_amp_II"] = float(-q[:, ii].min())
    res["qrs_p2p_V1"] = float(np.ptp(q[:, v1]))
    res["qrs_p2p_V5"] = float(np.ptp(q[:, v5]))
    res["net_qrs_I"] = float(q[:, i1].max() + q[:, i1].min())
    res["net_qrs_AVF"] = float(q[:, avf].max() + q[:, avf].min())
    res["net_qrs_V2"] = float(q[:, v2].max() + q[:, v2].min())
    hr = 60.0 / rr_med_s if np.isfinite(rr_med_s) else 70
    j_off = int((0.04 if hr > 120 else 0.06) * fs)
    st_i = min(len(X) - 1, off + j_off)
    for name, ld in (("st_II", ii), ("st_V2", v2), ("st_V5", v5)):
        res[name] = float(X[st_i, ld])
    # T dalgası: derivasyonlar arası RMS eğrisi
    rms = np.sqrt(np.mean(X[:, INDEPENDENT_LEADS] ** 2, axis=1))
    t_a = off + int(0.08 * fs)
    t_b = len(rms) - int(0.02 * fs)
    if t_b - t_a > int(0.05 * fs):
        tp = t_a + int(np.argmax(rms[t_a:t_b]))
        for name, ld in (("t_amp_II", ii), ("t_amp_V2", v2), ("t_amp_V5", v5)):
            res[name] = float(X[tp, ld])
        # T sonu: tepe sonrası en dik iniş teğetinin izoelektrik (PR) RMS seviyesini kestiği nokta
        seg = rms[tp:t_b]
        if len(seg) > 3:
            slope = np.gradient(seg) * fs
            k = int(np.argmin(slope))
            if slope[k] < 0:
                if TEND_BASE == "pr":
                    base_lvl = float(np.median(rms[max(0, on - int(0.03 * fs)):max(1, on - int(0.01 * fs))]))
                else:
                    base_lvl = float(np.min(rms[tp:t_b]))
                t_end = tp + k + (base_lvl - seg[k]) / (slope[k] / fs)
                t_end = float(np.clip(t_end, tp, len(rms) - 1))
                qt = (t_end - on) / fs * 1000.0
                if 200 <= qt <= 700:
                    res["qt_ms"] = qt
                    res["qtcf_ms"] = qt / np.cbrt(rr_med_s) if np.isfinite(rr_med_s) else np.nan
    return res


def classify_rhythm(rr: np.ndarray, labels: list, hr: float) -> dict:
    """Parça düzeyinde ALGORİTMİK ritim tahmini (teşhis değildir). Öncelik sırası: VT dizisi > düzensiz > ikili/üçlü > sık ektopi > hız."""
    labs = [l for l in labels if l != "U"]
    n = len(labs)
    v = labs.count("V")
    s = labs.count("S")
    # en uzun V dizisi
    run = best = 0
    for l in labs:
        run = run + 1 if l == "V" else 0
        best = max(best, run)
    findings = []
    code, text = "REG", "Düzenli ritim"
    if n == 0 or not np.isfinite(hr):
        return {"code": "UNK", "text": "Değerlendirilemedi (yetersiz vuru)", "findings": [], "v_count": 0,
                "s_count": 0, "max_v_run": 0}
    # N-N aralıklarında düzensizlik (ektopiden bağımsız)
    nn = [rr[i] for i in range(len(rr)) if i + 1 < len(labels) and labels[i] == "N" and labels[i + 1] == "N"]
    nn = np.array(nn)
    irregular = len(nn) >= 5 and (np.median(np.abs(np.diff(nn))) / np.median(nn) > 0.08) and (np.std(nn) / np.mean(nn) > 0.10)
    pattern = "".join(labs)
    if best >= 3:
        code, text = "VRUN", f"Ventriküler vuru dizisi (≥3 ardışık, en uzun {best}) – VT şüphesi"
    elif irregular and v / n < 0.2:
        code, text = "IRREG", "Düzensiz ritim (RR düzensiz) – AF şüphesi"
    elif "NVNVNV" in pattern or "VNVNVN" in pattern:
        code, text = "BIGEM", "Ventriküler bigemine örüntü"
    elif "NNVNNV" in pattern:
        code, text = "TRIGEM", "Ventriküler trigemine örüntü"
    elif v / n >= 0.1:
        code, text = "FREQV", "Sık ventriküler ektopi"
    if best == 2:
        findings.append("ventriküler çift (couplet)")
    if v:
        findings.append(f"{v} ventriküler ektopi şüphesi")
    if s:
        findings.append(f"{s} supraventriküler erken vuru şüphesi")
    if code == "REG":
        if hr > 100:
            code, text = "TACHY", "Hızlı düzenli ritim (>100/dk)"
        elif hr < 50:
            code, text = "BRADY", "Yavaş düzenli ritim (<50/dk)"
        elif v or s:
            code, text = "REG_ECT", "Düzenli ritim + seyrek ektopi"
    if len(rr) and rr.max() > 2.0:
        findings.append(f"duraklama {rr.max():.1f} sn")
    return {"code": code, "text": text, "findings": findings, "v_count": v, "s_count": s, "max_v_run": best}


def analyze_segment(sig_raw: np.ndarray, fs_in: float, common_fs: int = 250, notch_hz: float = 50.0) -> SegmentAnalysis:
    """10 sn'lik 12 derivasyonlu ham parça -> ölçümler + 28 boyutlu ham öznitelik vektörü.

    Canlı INCART parçaları ve PTB-XL arşiv kayıtları için aynı fonksiyon kullanılır.
    """
    x = resample_to(sig_raw, fs_in, common_fs)
    fs = float(common_fs)
    quality = {"nan_fraction": float(np.mean(~np.isfinite(x)))}
    x = np.nan_to_num(x)
    x = preprocess_for_analysis(x, fs, notch_hz=notch_hz)
    beats = detect_qrs(x, fs)
    rr = np.diff(beats) / fs
    snips, ok = beat_snippets(x, beats, fs)
    labels = ["N"] * len(beats)
    corr_all = np.full(len(beats), np.nan)
    if len(snips) >= 2:
        tmpl, corr = dominant_template(snips, fs)
        tw = energy_width_ms(tmpl, fs)
        rr_med = float(np.median(rr)) if len(rr) else None
        for j, i in enumerate(ok):
            w = energy_width_ms(snips[j], fs)
            lab = classify_beat(corr[j], w / tw if tw and np.isfinite(w) else np.nan,
                                rr[i - 1] if i >= 1 else None, rr_med)
            labels[i] = lab.label
            corr_all[i] = corr[j]
    feats = _rhythm_features(rr, labels)
    feats["ectopic_morph_fraction"] = float(np.mean(corr_all[np.isfinite(corr_all)] < 0.8)) if np.isfinite(corr_all).any() else np.nan
    feats["template_corr_mean"] = float(np.nanmean(corr_all)) if np.isfinite(corr_all).any() else np.nan
    rr_med_s = float(np.median(rr)) if len(rr) else np.nan
    feats.update(_delineate(x, beats, labels, fs, rr_med_s))
    vec = np.array([feats.get(k, np.nan) for k in FEATURE_NAMES], dtype=np.float64)
    hr = feats["hr_mean_bpm"]
    rhythm = classify_rhythm(rr, labels, hr)
    amp = float(np.percentile(np.abs(x[:, LEAD["II"]]), 99))
    quality.update(beats=int(len(beats)), lead_II_p99_mv=amp,
                   flat=bool(amp < 0.05), missing_features=int(np.isnan(vec).sum()))
    meas = {
        "hr_bpm": _r(hr), "rr_median_ms": _r(feats["rr_median_ms"]), "sdnn_ms": _r(feats["sdnn_ms"]),
        "rmssd_ms": _r(feats["rmssd_ms"]), "qrs_ms": _r(feats["qrs_ms"]), "qt_ms": _r(feats["qt_ms"]),
        "qtcf_ms": _r(feats["qtcf_ms"]), "st_II_mv": _r(feats["st_II"], 3), "st_V2_mv": _r(feats["st_V2"], 3),
        "st_V5_mv": _r(feats["st_V5"], 3), "beat_count": int(len(beats)),
    }
    return SegmentAnalysis(fs, beats, labels, rr, meas, vec, quality, rhythm)


def _r(v, nd=1):
    return None if v is None or not np.isfinite(v) else round(float(v), nd)


# --------------------------------------------------------------------------------------------
# Ölçekleme (PTB-XL eğitim katlarından robust z-skor)
# --------------------------------------------------------------------------------------------
class RobustScaler:
    def __init__(self, center: np.ndarray, scale: np.ndarray):
        self.center = np.asarray(center, dtype=np.float64)
        self.scale = np.asarray(scale, dtype=np.float64)

    @classmethod
    def fit(cls, X: np.ndarray):
        c = np.nanmedian(X, axis=0)
        q75, q25 = np.nanpercentile(X, [75, 25], axis=0)
        s = (q75 - q25) / 1.349
        s[~np.isfinite(s) | (s < 1e-6)] = 1.0
        return cls(c, s)

    def transform(self, X: np.ndarray) -> np.ndarray:
        Z = (np.asarray(X, dtype=np.float64) - self.center) / self.scale
        Z = np.where(np.isfinite(Z), Z, 0.0)          # eksik ölçüm -> popülasyon medyanı
        return np.clip(Z, -6, 6).astype(np.float32)

    def to_dict(self):
        return {"center": self.center.tolist(), "scale": self.scale.tolist(), "features": FEATURE_NAMES}

    @classmethod
    def from_dict(cls, d):
        return cls(np.array(d["center"]), np.array(d["scale"]))


def similarity_from_distance(d: float, dim: int = 28) -> float:
    """Öklid mesafesini [0,1] benzerlik skoruna çevirir: exp(-d² / (2·dim)). Olasılık DEĞİLDİR."""
    return float(np.exp(-(d * d) / (2.0 * dim)))
