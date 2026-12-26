"""Digital Twin Engine: seçilen hastanın kalbinin elektriksel durumunu temsil eden dinamik model.

Rapor 1.1.1: organ düzeyi, yetenek açısından Seviye 2 (bilgilendirici: canlı veri -> model) +
Seviye 3 öğeleri (geçmişle karşılaştırma, anomali tespiti). İlaç simülasyonu bu görevin kapsamı dışında.

Her parametre için kaynak/yöntem `PROVENANCE` içinde belirtilir. Ölçülemeyen değerler üretilmez (None).
Ham sinyal yalnızca bellekte tutulur (FOG-17).
"""
from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass, field

import numpy as np

PROVENANCE = {
    "ecg_signal": "Veri seti örnekleri (INCART .dat, 257 Hz, mV) – dosya tabanlı yeniden oynatma",
    "hr_instant_bpm": "Algoritmik: son iki R tepesi arası (60/RR); akışlı QRS dedektörü",
    "hr_segment_bpm": "Algoritmik: 10 sn parçadaki ortalama RR'den",
    "rr_last_ms": "Algoritmik: akışlı QRS dedektörü R-R aralığı",
    "qrs_ms": "Algoritmik: medyan vuru uzaysal hız eğrisinden QRS başlangıç/bitiş (doğrulanmamış ölçüm, K-12)",
    "qt_ms": "Algoritmik: RMS eğrisinde teğet yöntemi ile T sonu (doğrulanmamış ölçüm, K-12)",
    "qtcf_ms": "Algoritmik: Fridericia düzeltmesi QT/RR^(1/3)",
    "st_mv": "Algoritmik: J+60 ms (HR>120 için J+40) – PR izoelektrik seviye",
    "rhythm": "Algoritmik kural tabanlı ritim tahmini (TEŞHİS DEĞİLDİR)",
    "beat_label": "Algoritmik: şablon korelasyonu + QRS genişliği + erkenlik kuralları",
    "reference": "Veri seti anotasyonları (INCART .atr) – yalnızca doğrulama/gösterim, algoritmaya girdi değildir",
    "similar_cases": "pgvector HNSW kNN – PTB-XL arşivi (benzerlik ≠ teşhis)",
    "demographics": "Veri seti başlık dosyası (yaş/cinsiyet/tanı); ad-soyad sentetiktir",
    "drug_simulation": "SİMÜLASYON: ECGRDVQ (FDA, 22 sağlıklı gönüllü) plasebo düzeltmeli ortalama ΔQTcF/ΔHR, "
                       "sinyale vuru bazında ST-T zaman esnetme ile uygulanır; kişiye özel yanıt değildir (K-09/K-11)",
}

BEAT_LABEL_TEXT = {"N": "normal morfoloji", "V": "ventriküler ektopi şüphesi", "S": "supraventriküler erken vuru şüphesi",
                   "U": "şablon oluşturuluyor"}


@dataclass
class TwinIdentity:
    patient_code: str
    synthetic_name: str
    age: int | None
    sex: str | None
    dataset: str
    record_id: str
    dataset_diagnoses: str          # veri seti meta verisi (serbest metin)
    record_notes: str
    db_hasta_id: int | None = None
    db_kayit_id: int | None = None
    db_oturum_id: int | None = None


@dataclass
class DigitalTwin:
    identity: TwinIdentity
    fs: float
    version: int = 0
    sim_time_s: float = 0.0
    stream_state: str = "hazır"
    created_wall: float = field(default_factory=time.time)
    current: dict = field(default_factory=lambda: {
        "hr_instant_bpm": None, "hr_segment_bpm": None, "rr_last_ms": None, "rr_median_ms": None,
        "sdnn_ms": None, "rmssd_ms": None, "qrs_ms": None, "qt_ms": None, "qtcf_ms": None,
        "st_II_mv": None, "st_V2_mv": None, "st_V5_mv": None,
        "rhythm_code": None, "rhythm_text": None, "rhythm_findings": [],
        "last_beat_label": None, "beats_total": 0, "v_beats_total": 0, "s_beats_total": 0,
        "signal_quality": None,
    })
    beats: collections.deque = field(default_factory=lambda: collections.deque(maxlen=20000))
    segments: collections.deque = field(default_factory=lambda: collections.deque(maxlen=1000))
    rhythm_changes: list = field(default_factory=list)
    events: collections.deque = field(default_factory=lambda: collections.deque(maxlen=2000))
    snapshots: collections.OrderedDict = field(default_factory=collections.OrderedDict)  # bellek içi sinyal kesitleri
    drug: dict | None = None        # etkin ilaç senaryosunun parametreleri (yoksa None)
    _lock: threading.RLock = field(default_factory=threading.RLock)

    MAX_SNAPSHOTS = 120

    # ------------------------------------------------------------------ güncellemeler
    def on_beat(self, t_s: float, rr_s: float | None, label: str):
        with self._lock:
            hr = 60.0 / rr_s if rr_s and rr_s > 0.2 else None
            self.beats.append((round(t_s, 3), round(rr_s * 1000, 1) if rr_s else None,
                               round(hr, 1) if hr else None, label))
            c = self.current
            c["beats_total"] += 1
            c["v_beats_total"] += label == "V"
            c["s_beats_total"] += label == "S"
            c["last_beat_label"] = label
            if hr and label == "N":   # anlık HR normal-normal vurulardan (ektopi kompanzasyonu hariç)
                c["hr_instant_bpm"] = round(hr, 1)
            if rr_s:
                c["rr_last_ms"] = round(rr_s * 1000, 1)
            self.sim_time_s = max(self.sim_time_s, t_s)
            self.version += 1

    def on_time(self, t_s: float, state: str):
        with self._lock:
            self.sim_time_s = t_s
            self.stream_state = state

    def on_segment(self, seg: dict):
        """seg: pipeline tarafından üretilen parça özeti (ölçümler, ritim, benzerlik, kalite)."""
        with self._lock:
            m = seg["measurements"]
            c = self.current
            c.update({
                "hr_segment_bpm": m.get("hr_bpm"), "rr_median_ms": m.get("rr_median_ms"),
                "sdnn_ms": m.get("sdnn_ms"), "rmssd_ms": m.get("rmssd_ms"), "qrs_ms": m.get("qrs_ms"),
                "qt_ms": m.get("qt_ms"), "qtcf_ms": m.get("qtcf_ms"), "st_II_mv": m.get("st_II_mv"),
                "st_V2_mv": m.get("st_V2_mv"), "st_V5_mv": m.get("st_V5_mv"),
                "signal_quality": seg.get("quality"),
            })
            r = seg["rhythm"]
            prev = c["rhythm_code"]
            c["rhythm_code"], c["rhythm_text"], c["rhythm_findings"] = r["code"], r["text"], r["findings"]
            if prev != r["code"]:
                self.rhythm_changes.append({"t_s": seg["t_start_s"], "from": prev, "to": r["code"], "text": r["text"]})
            self.segments.append({
                "index": seg["index"], "t_start_s": seg["t_start_s"], "hr_bpm": m.get("hr_bpm"),
                "qrs_ms": m.get("qrs_ms"), "qtcf_ms": m.get("qtcf_ms"), "rhythm_code": r["code"],
                "v_count": r.get("v_count"), "top_similarity": seg.get("similarity", {}).get("top_similarity"),
                "self_similarity": seg.get("self_novelty", {}).get("similarity"),
                "reference": seg.get("reference"), "parca_id": seg.get("parca_id"),
                "drug": {k: v for k, v in seg["drug"].items() if k != "similar"} if seg.get("drug") else None,
            })
            self.version += 1

    def add_event(self, ev: dict):
        with self._lock:
            self.events.append(ev)
            self.version += 1

    def set_drug(self, params: dict | None):
        with self._lock:
            self.drug = params
            self.version += 1

    def add_snapshot(self, key: str, data: dict):
        with self._lock:
            self.snapshots[key] = data
            while len(self.snapshots) > self.MAX_SNAPSHOTS:
                self.snapshots.popitem(last=False)

    # ------------------------------------------------------------------ okuma
    def snapshot(self) -> dict:
        with self._lock:
            i = self.identity
            return {
                "identity": {
                    "patient_code": i.patient_code, "synthetic_name": i.synthetic_name, "age": i.age, "sex": i.sex,
                    "dataset": i.dataset, "record_id": i.record_id, "dataset_diagnoses": i.dataset_diagnoses,
                    "record_notes": i.record_notes, "db_oturum_id": i.db_oturum_id, "db_hasta_id": i.db_hasta_id,
                    "name_note": "Sentetik ad – gerçek kişiyi temsil etmez",
                },
                "version": self.version, "sim_time_s": round(self.sim_time_s, 2), "stream_state": self.stream_state,
                "current": dict(self.current),
                "counts": {"beats": len(self.beats), "segments": len(self.segments), "events": len(self.events),
                           "rhythm_changes": len(self.rhythm_changes)},
                "provenance": PROVENANCE,
                "drug": self.drug,
            }

    def history(self, max_beats: int = 3000) -> dict:
        with self._lock:
            return {
                "beats": list(self.beats)[-max_beats:],
                "segments": list(self.segments),
                "rhythm_changes": list(self.rhythm_changes),
                "events": list(self.events),
            }

    def memory_estimate_kb(self) -> float:
        n = sum(len(v.get("ii", [])) for v in self.snapshots.values())
        return round((len(self.beats) * 64 + len(self.segments) * 400 + len(self.events) * 600 + n * 8) / 1024, 1)
