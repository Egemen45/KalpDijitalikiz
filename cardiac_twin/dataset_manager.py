"""Dataset Manager: hasta kayıtları ve veri setlerinin yönetimi.

* INCART  -> canlı akış kaynağı (rapor 2.5 / FG-41). 257 Hz, 12 derivasyon, 30 dk, mV.
* PTB-XL  -> benzer vaka arşivi (vektör veri tabanı). 500 Hz (records500) / 100 Hz, 10 sn, mV.
* ECGCIPA -> klasörde bulunan ilaç çalışması (CiPA). Raporda ECGRDVQ adı geçer; klasörde ECGRDVQ yoktur.
            Bu görevde ECGCIPA'nın uzman (core-lab) HR/QRS/QT ölçümleri, öznitelik çıkarımını
            doğrulamak için referans olarak kullanılır.

Büyük sinyal dosyaları hiçbir zaman tamamen belleğe alınmaz: `RecordReader` sabit boyutlu
bloklar okur (wfdb sampfrom/sampto).
"""
from __future__ import annotations

import ast
import collections
import json
import logging
import re
import threading
from dataclasses import dataclass, field, asdict
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import wfdb

from .config import settings
from .synthetic_names import synthetic_identity

log = logging.getLogger(__name__)

STANDARD_LEADS = ["I", "II", "III", "AVR", "AVL", "AVF", "V1", "V2", "V3", "V4", "V5", "V6"]

# MIT-BIH / WFDB vuru anotasyon sembolleri (INCART'ta kullanılanlar)
BEAT_SYMBOL_DESC = {
    "N": "Normal vuru", "V": "Ventriküler erken vuru (PVC)", "A": "Atriyal erken vuru (APC)",
    "F": "Füzyon vurusu", "R": "Sağ dal bloğu vurusu", "L": "Sol dal bloğu vurusu",
    "j": "Nodal kaçış vurusu", "n": "Supraventriküler kaçış vurusu", "S": "Supraventriküler erken vuru",
    "Q": "Sınıflandırılamayan vuru", "B": "Dal bloğu vurusu (belirtilmemiş)",
}
BEAT_SYMBOLS = set(BEAT_SYMBOL_DESC)
VENTRICULAR_SYMBOLS = {"V", "F"}           # ventriküler kökenli/füzyon
SUPRAVENTRICULAR_ECTOPIC = {"A", "S"}


def normalize_lead(name: str) -> str:
    return name.strip().upper()


# --------------------------------------------------------------------------------------------
# INCART
# --------------------------------------------------------------------------------------------
@dataclass
class IncartRecord:
    record_id: str
    patient_code: str
    fs: float
    n_samples: int
    duration_s: float
    leads: list
    age: int | None
    sex: str | None
    diagnoses: str
    notes: str                     # başlık dosyasındaki ritim/olay notları (kayıt düzeyi, serbest metin)
    path: str
    beat_counts: dict = field(default_factory=dict)
    rhythm_notes: dict = field(default_factory=dict)
    category: str = ""             # "normale yakın" / "aritmi ağırlıklı" (anotasyon sayımlarından)


@dataclass
class IncartPatient:
    patient_code: str
    age: int | None
    sex: str | None
    diagnoses: str
    records: list
    synthetic_first: str = ""
    synthetic_last: str = ""


class Annotations:
    """Bir kaydın referans vuru anotasyonları (küçük dosya – tamamı okunur, ~3k vuru)."""

    def __init__(self, samples: np.ndarray, symbols: np.ndarray, aux: list[str], fs: float):
        self.samples = samples
        self.symbols = symbols
        self.aux = aux
        self.fs = fs
        beat_mask = np.isin(symbols, list(BEAT_SYMBOLS))
        self.beat_samples = samples[beat_mask]
        self.beat_symbols = symbols[beat_mask]
        # ritim değişim anotasyonları ('+' ve aux not)
        self.rhythm_changes = [(int(s), a) for s, sym, a in zip(samples, symbols, aux) if sym == "+" and a]

    def beats_between(self, s0: int, s1: int):
        i0, i1 = np.searchsorted(self.beat_samples, [s0, s1])
        return self.beat_samples[i0:i1], self.beat_symbols[i0:i1]

    def rhythm_at(self, sample: int) -> str | None:
        cur = None
        for s, a in self.rhythm_changes:
            if s <= sample:
                cur = a
            else:
                break
        return cur

    def segment_summary(self, s0: int, s1: int) -> dict:
        """Bir pencere için referans (veri seti) özeti. Algoritma çıktısı DEĞİLDİR."""
        bs, sy = self.beats_between(s0, s1)
        counts = collections.Counter(sy.tolist())
        # en uzun ardışık ventriküler dizi
        run = best = 0
        for x in sy:
            run = run + 1 if x == "V" else 0
            best = max(best, run)
        # bağlam için pencere öncesi 1 vuruyu dahil ederek RR
        i0 = max(0, int(np.searchsorted(self.beat_samples, s0)) - 1)
        i1 = int(np.searchsorted(self.beat_samples, s1))
        rr = np.diff(self.beat_samples[i0:i1]) / self.fs
        hr = float(60.0 / np.mean(rr)) if len(rr) >= 1 else None
        return {
            "source": "dataset_annotation",
            "beat_count": int(len(bs)),
            "counts": dict(counts),
            "ventricular_beats": int(counts.get("V", 0)),
            "fusion_beats": int(counts.get("F", 0)),
            "supraventricular_ectopic": int(counts.get("A", 0) + counts.get("S", 0)),
            "max_v_run": int(best),
            "hr_reference_bpm": round(hr, 1) if hr else None,
            "rhythm_annotation": self.rhythm_at(s0),
        }


class RecordReader:
    """Bloklar hâlinde okuyan, tek blok önbellekli WFDB okuyucu (bellek ~ blok boyutu)."""

    def __init__(self, path: str, block_samples: int = 2570 * 3):
        self.path = path
        hdr = wfdb.rdheader(path)
        self.fs = float(hdr.fs)
        self.n_samples = int(hdr.sig_len)
        self.leads = [normalize_lead(x) for x in hdr.sig_name]
        self.units = hdr.units
        self.block_samples = block_samples
        self._block_start = -1
        self._block = None
        self._lock = threading.Lock()
        self.blocks_read = 0
        # 12 derivasyonu standart sıraya eşle (K-02)
        self.lead_order = [self.leads.index(l) for l in STANDARD_LEADS if l in self.leads]

    def read(self, start: int, stop: int) -> np.ndarray:
        """[start, stop) örneklerini (n, 12) float32 mV olarak döndürür."""
        start = max(0, start)
        stop = min(self.n_samples, stop)
        if stop <= start:
            return np.zeros((0, len(self.lead_order)), dtype=np.float32)
        out = []
        pos = start
        with self._lock:
            while pos < stop:
                bstart = (pos // self.block_samples) * self.block_samples
                if bstart != self._block_start:
                    bstop = min(self.n_samples, bstart + self.block_samples)
                    sig, _ = wfdb.rdsamp(self.path, sampfrom=bstart, sampto=bstop)
                    self._block = sig[:, self.lead_order].astype(np.float32)
                    self._block_start = bstart
                    self.blocks_read += 1
                take = min(stop, self._block_start + len(self._block)) - pos
                off = pos - self._block_start
                out.append(self._block[off:off + take])
                pos += take
        return np.concatenate(out, axis=0)


class DatasetManager:
    def __init__(self):
        self.paths = settings.paths
        self._incart_records: dict[str, IncartRecord] = {}
        self._incart_patients: dict[str, IncartPatient] = {}
        self._ann_cache: dict[str, Annotations] = {}
        self._ptbxl_meta: pd.DataFrame | None = None
        self._scp: pd.DataFrame | None = None
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- INCART
    def load_incart_catalog(self) -> None:
        cache = self.paths.data_dir / "incart_catalog.json"
        if cache.exists():
            data = json.loads(cache.read_text(encoding="utf-8"))
            for r in data["records"]:
                # Önbellekteki mutlak yol başka bir makineye ait olabilir; yol her zaman yapılandırmadan kurulur.
                r["path"] = str(self.paths.incart / r["record_id"])
                self._incart_records[r["record_id"]] = IncartRecord(**r)
        else:
            self._build_incart_catalog()
            cache.write_text(json.dumps({"records": [asdict(r) for r in self._incart_records.values()]},
                                        ensure_ascii=False, indent=1), encoding="utf-8")
        for r in self._incart_records.values():
            p = self._incart_patients.get(r.patient_code)
            if p is None:
                first, last = synthetic_identity(f"INCART:{r.patient_code}", r.sex)
                p = IncartPatient(r.patient_code, r.age, r.sex, r.diagnoses, [], first, last)
                self._incart_patients[r.patient_code] = p
            p.records.append(r.record_id)
        log.info("INCART katalogu: %d hasta, %d kayıt", len(self._incart_patients), len(self._incart_records))

    def _build_incart_catalog(self) -> None:
        d = self.paths.incart
        for hea in sorted(d.glob("I*.hea")):
            rid = hea.stem
            hdr = wfdb.rdheader(str(d / rid))
            comments = [c.strip() for c in (hdr.comments or [])]
            age = sex = None
            diag = ""
            m = re.search(r"<age>:\s*(\d+)\s*<sex>:\s*([MF])(?:\s*<diagnoses>\s*(.*))?", comments[0] if comments else "")
            if m:
                age, sex, diag = int(m.group(1)), m.group(2), (m.group(3) or "").strip()
            patient = next((c for c in comments if c.lower().startswith("patient")), "patient ?")
            notes = ", ".join(c for c in comments[1:] if not c.lower().startswith("patient"))
            ann = wfdb.rdann(str(d / rid), "atr")
            sym = np.array(ann.symbol)
            counts = collections.Counter(s for s in sym.tolist() if s in BEAT_SYMBOLS)
            aux = collections.Counter(a.strip("\x00") for a in ann.aux_note if a and a.strip("\x00"))
            total = sum(counts.values()) or 1
            ectopic = total - counts.get("N", 0) - counts.get("R", 0)
            cat = "normale yakın (ektopi < %1)" if ectopic / total < 0.01 else (
                "aritmi ağırlıklı (ektopi > %10)" if ectopic / total > 0.10 else "ara (ektopi %1–10)")
            self._incart_records[rid] = IncartRecord(
                record_id=rid, patient_code=patient.replace("patient", "P").replace(" ", ""),
                fs=float(hdr.fs), n_samples=int(hdr.sig_len), duration_s=hdr.sig_len / hdr.fs,
                leads=[normalize_lead(x) for x in hdr.sig_name], age=age, sex=sex, diagnoses=diag,
                notes=notes, path=str(d / rid), beat_counts=dict(counts), rhythm_notes=dict(aux), category=cat)

    def incart_patients(self) -> list[IncartPatient]:
        return sorted(self._incart_patients.values(), key=lambda p: int(p.patient_code[1:]))

    def incart_record(self, record_id: str) -> IncartRecord:
        if record_id not in self._incart_records:
            raise KeyError(f"INCART kaydı bulunamadı: {record_id}")
        return self._incart_records[record_id]

    def incart_records(self) -> list[IncartRecord]:
        return list(self._incart_records.values())

    def incart_patient(self, code: str) -> IncartPatient:
        return self._incart_patients[code]

    def open_reader(self, record_id: str) -> RecordReader:
        return RecordReader(self.incart_record(record_id).path)

    def annotations(self, record_id: str) -> Annotations:
        with self._lock:
            if record_id not in self._ann_cache:
                rec = self.incart_record(record_id)
                a = wfdb.rdann(rec.path, "atr")
                self._ann_cache[record_id] = Annotations(
                    np.asarray(a.sample, dtype=np.int64), np.array(a.symbol),
                    [x.strip("\x00") if x else "" for x in a.aux_note], rec.fs)
            return self._ann_cache[record_id]

    # ---------------------------------------------------------------- PTB-XL
    def ptbxl_meta(self) -> pd.DataFrame:
        if self._ptbxl_meta is None:
            df = pd.read_csv(self.paths.ptbxl / "ptbxl_database.csv", index_col="ecg_id")
            df["scp_codes"] = df["scp_codes"].apply(ast.literal_eval)
            scp = self.scp_statements()
            diag = scp[scp.diagnostic == 1]
            rhythm = set(scp[scp.rhythm == 1].index)

            def superclasses(codes):
                return sorted({diag.loc[c, "diagnostic_class"] for c, v in codes.items()
                               if c in diag.index and v >= 50 and isinstance(diag.loc[c, "diagnostic_class"], str)})

            df["superclasses"] = df["scp_codes"].apply(superclasses)
            df["rhythms"] = df["scp_codes"].apply(lambda c: sorted(k for k in c if k in rhythm))
            self._ptbxl_meta = df
        return self._ptbxl_meta

    def scp_statements(self) -> pd.DataFrame:
        if self._scp is None:
            self._scp = pd.read_csv(self.paths.ptbxl / "scp_statements.csv", index_col=0)
        return self._scp

    def read_ptbxl(self, ecg_id: int, hr: bool = True) -> tuple[np.ndarray, float]:
        meta = self.ptbxl_meta().loc[ecg_id]
        rel = meta["filename_hr"] if hr else meta["filename_lr"]
        sig, f = wfdb.rdsamp(str(self.paths.ptbxl / rel))
        leads = [normalize_lead(x) for x in f["sig_name"]]
        order = [leads.index(l) for l in STANDARD_LEADS]
        return sig[:, order].astype(np.float32), float(f["fs"])

    # ---------------------------------------------------------------- ECGCIPA
    @lru_cache(maxsize=1)
    def cipa_reference(self) -> pd.DataFrame:
        """ECGCIPA core-lab ölçümleri: EGREFID (EKG dosya adı) başına HR/QRS/QT/QTcF/RR (pivot)."""
        e = pd.read_csv(self.paths.ecgcipa / "adeg.csv",
                        usecols=["USUBJID", "TRTA", "PARAMCD", "AVAL", "EGREFID", "ATPT", "EGLEAD"],
                        low_memory=False)
        e = e[e.EGREFID.notna() & e.PARAMCD.isin(["HR", "QRS", "QT", "QTCF", "RR", "PR"])]
        p = e.pivot_table(index=["EGREFID", "USUBJID", "TRTA", "ATPT"], columns="PARAMCD", values="AVAL",
                          aggfunc="first").reset_index()
        return p

    def cipa_raw_path(self, usubjid, egrefid) -> Path:
        return self.paths.ecgcipa / "raw" / str(usubjid) / str(egrefid)


_dm: DatasetManager | None = None


def get_dataset_manager() -> DatasetManager:
    global _dm
    if _dm is None:
        _dm = DatasetManager()
        _dm.load_incart_catalog()
    return _dm
