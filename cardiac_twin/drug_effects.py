"""İlaç etki tablosu (FG-42, VTG-19/20): ECGRDVQ uzman ölçümlerinden, ilaç sonrası saatlere göre
plasebo düzeltmeli QTcF ve kalp hızı değişimi.

Kaynak: ECGRDVQ – "ECG Effects of Ranolazine, Dofetilide, Verapamil, and Quinidine" (FDA, PhysioNet).
22 sağlıklı gönüllü, çapraz tasarım (her gönüllü 5 kolun hepsini alır), her kolda tek sabit doz,
bazal (−0,5 sa) + 15 zaman noktası (0,5…24 sa), her zaman noktasında 3'lü EKG. Ölçümler (RR, QT)
çalışmanın core-lab'ına aittir (SCR-002.Clinical.Data.csv) – algoritmamızın ölçümü DEĞİLDİR.

Hesap (gönüllü bazında eşleştirilmiş):
  QTcF = QT / (RR/1000)^(1/3)                        (Fridericia)
  Δ    = (zaman noktası 3'lü ortalaması) − (aynı kolun bazal 3'lü ortalaması)
  ΔΔ   = Δ_ilaç − Δ_plasebo   (aynı gönüllü, aynı zaman noktası)
  tablo değeri = gönüllüler arası ortalama ΔΔ; yayılım = gönüllüler arası standart sapma
Plasebo düzeltmesi, günlük döngüye bağlı değişimleri (plasebo kolunda bile HR ≈ +8/dk) ilaçtan ayırır.
Plasebo kolunun ΔΔ'sı tanım gereği 0'dır (negatif kontrol senaryosu).

Sonuç ortalama bir sağlıklı gönüllüdeki etkidir; kişiye özgü yanıt değildir (K-09, K-11).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import settings

log = logging.getLogger(__name__)

TABLE_VERSION = "1.0.0"
CACHE_FILE = "drug_effects.json"

# ECGRDVQ EXTRT değeri -> (anahtar, Türkçe ad)
DRUGS = {
    "Dofetilide": ("dofetilid", "Dofetilid"),
    "Quinidine Sulph": ("kinidin", "Kinidin sülfat"),
    "Ranolazine": ("ranolazin", "Ranolazin"),
    "Verapamil HCL": ("verapamil", "Verapamil HCl"),
    "Placebo": ("plasebo", "Plasebo"),
}
DRUG_NOTES = {
    "dofetilid": "Antiaritmik (sınıf III); hERG kanal blokajı – belirgin QT uzaması",
    "kinidin": "Antiaritmik (sınıf IA); QT uzaması + kalp hızı artışı",
    "ranolazin": "Antianginal; hafif QT etkisi",
    "verapamil": "Kalsiyum kanal blokeri; QT etkisi ihmal edilebilir",
    "plasebo": "Etkisiz madde – negatif kontrol (beklenen değişim 0)",
}


def build_table(csv_path=None) -> dict:
    """ECGRDVQ klinik tablosundan ilaç etki tablosunu üretir."""
    path = csv_path or settings.paths.ecgrdvq / "SCR-002.Clinical.Data.csv"
    df = pd.read_csv(path)
    df = df[df.RR.notna() & df.QT.notna() & (df.RR > 0)].copy()
    df["QTCF"] = df.QT / np.cbrt(df.RR / 1000.0)
    df["HR"] = 60000.0 / df.RR
    df["drug"] = df.EXTRT.map(lambda x: DRUGS[x][0])
    # 3'lü EKG ortalaması: gönüllü × ilaç × zaman noktası
    g = df.groupby(["RANDID", "drug", "TPT", "BASELINE"], as_index=False)[["QTCF", "HR"]].mean()
    base = g[g.BASELINE == "Y"][["RANDID", "drug", "QTCF", "HR"]]
    post = g[g.BASELINE == "N"].merge(base, on=["RANDID", "drug"], suffixes=("", "_b"))
    post["dQTCF"] = post.QTCF - post.QTCF_b
    post["dHR"] = post.HR - post.HR_b
    pl = post[post.drug == "plasebo"][["RANDID", "TPT", "dQTCF", "dHR"]]
    post = post.merge(pl, on=["RANDID", "TPT"], suffixes=("", "_pl"))
    post["ddQTCF"] = post.dQTCF - post.dQTCF_pl
    post["ddHR"] = post.dHR - post.dHR_pl

    dose = df.drop_duplicates("EXTRT").set_index("EXTRT")[["EXDOSE", "EXDOSU"]]
    out = {
        "version": TABLE_VERSION,
        "source": "ECGRDVQ (FDA; PhysioNet) – SCR-002.Clinical.Data.csv core-lab RR/QT ölçümleri",
        "method": "Gönüllü bazında eşleştirilmiş plasebo düzeltmeli değişim (ΔΔ), Fridericia QTcF; "
                  "3'lü EKG ortalaması; değerler gönüllüler arası ortalama ± SD",
        "subjects": int(df.RANDID.nunique()),
        "drugs": {},
    }
    for extrt, (key, name) in DRUGS.items():
        d = post[post.drug == key]
        pts = [{"h": 0.0, "ddqtcf_ms": 0.0, "ddqtcf_sd": 0.0, "ddhr_bpm": 0.0, "ddhr_sd": 0.0,
                "dqtcf_ms": 0.0, "n": int(d.RANDID.nunique())}]
        for tpt, x in d.groupby("TPT"):
            pts.append({"h": float(tpt), "ddqtcf_ms": round(float(x.ddQTCF.mean()), 2),
                        "ddqtcf_sd": round(float(x.ddQTCF.std(ddof=1)), 2) if len(x) > 1 else 0.0,
                        "ddhr_bpm": round(float(x.ddHR.mean()), 2),
                        "ddhr_sd": round(float(x.ddHR.std(ddof=1)), 2) if len(x) > 1 else 0.0,
                        "dqtcf_ms": round(float(x.dQTCF.mean()), 2), "n": int(len(x))})
        dv = dose.loc[extrt] if extrt in dose.index else None
        peak = max(pts, key=lambda p: p["ddqtcf_ms"])
        out["drugs"][key] = {
            "name": name, "source_name": extrt, "note": DRUG_NOTES[key],
            "dose": None if dv is None or pd.isna(dv.EXDOSE) else f"{dv.EXDOSE:g} {dv.EXDOSU}",
            "peak_ddqtcf_ms": peak["ddqtcf_ms"], "peak_h": peak["h"], "points": pts,
        }
    return out


@dataclass
class DrugEffect:
    hours: float
    ddqtcf_ms: float
    ddhr_bpm: float
    ddqtcf_sd: float
    finished: bool


class DrugEffectTable:
    def __init__(self, data: dict):
        self.data = data
        self._arr = {}
        for k, d in data["drugs"].items():
            p = d["points"]
            self._arr[k] = {c: np.array([x[c] for x in p], float) for c in ("h", "ddqtcf_ms", "ddhr_bpm", "ddqtcf_sd")}

    @classmethod
    def load(cls, rebuild: bool = False) -> "DrugEffectTable":
        cache = settings.paths.data_dir / CACHE_FILE
        if cache.exists() and not rebuild:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("version") == TABLE_VERSION:
                return cls(data)
        data = build_table()
        cache.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        log.info("İlaç etki tablosu ECGRDVQ'dan üretildi: %s", cache)
        return cls(data)

    @property
    def drugs(self) -> list[str]:
        return list(self._arr)

    @property
    def max_hours(self) -> float:
        return float(max(a["h"][-1] for a in self._arr.values()))

    def effect(self, drug: str, hours: float) -> DrugEffect:
        """İlaçtan `hours` saat sonra beklenen ortalama ΔΔQTcF / ΔΔHR (zaman noktaları arası doğrusal)."""
        a = self._arr[drug]
        if hours <= 0 or hours > a["h"][-1]:
            return DrugEffect(hours, 0.0, 0.0, 0.0, bool(hours > a["h"][-1]))
        return DrugEffect(hours, float(np.interp(hours, a["h"], a["ddqtcf_ms"])),
                          float(np.interp(hours, a["h"], a["ddhr_bpm"])),
                          float(np.interp(hours, a["h"], a["ddqtcf_sd"])), False)

    def summary(self) -> dict:
        return {"version": self.data["version"], "source": self.data["source"], "method": self.data["method"],
                "subjects": self.data["subjects"],
                "drugs": {k: {kk: v for kk, v in d.items()} for k, d in self.data["drugs"].items()}}


_table: DrugEffectTable | None = None


def get_drug_table() -> DrugEffectTable:
    global _table
    if _table is None:
        _table = DrugEffectTable.load()
    return _table


def tabloyu_vt_den_tazele() -> DrugEffectTable:
    """Bellekteki etki tablosunu veri tabanındaki `ilac`/`ilac_etki` satırlarından yeniden kurar.

    Arayüzden JSON içe aktarıldıktan sonra çağrılır: içe aktarılan tablo böylece gerçekten
    simülasyonda kullanılır. Veri tabanı yoksa veya tablo boşsa mevcut tablo korunur.
    """
    global _table
    from .repository import get_repository
    repo = get_repository()
    if not repo.available:
        return get_drug_table()
    try:
        veri = repo.ilac_etki_tablosu()
    except Exception as e:  # noqa: BLE001  – tazeleme başarısızsa dosyadaki tablo kullanılmaya devam eder
        log.warning("İlaç etki tablosu veri tabanından okunamadı: %s", e)
        return get_drug_table()
    if not veri:
        return get_drug_table()
    _table = DrugEffectTable(veri)
    log.info("İlaç etki tablosu veri tabanından tazelendi (%d ilaç)", len(_table.drugs))
    return _table


def tabloyu_sifirla() -> None:
    """Önbelleği boşaltır; sonraki çağrı tabloyu yeniden yükler (testler ve yeniden yükleme için)."""
    global _table
    _table = None
