"""QRS/QT sınır belirleme parametrelerinin ECGCIPA AYAR örneklemi üzerinde seçimi.

Ayar örneklemi (random_state=7) doğrulama örnekleminden (validate_measurements, random_state=42) ayrıdır;
çakışan EKG'ler ayar kümesinden çıkarılır. Sonuç seçilen parametrelerdir; nihai başarı doğrulama
örnekleminde ölçülür.
"""
import itertools
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import wfdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin import signal_processing as sp  # noqa: E402
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.dataset_manager import STANDARD_LEADS, get_dataset_manager, normalize_lead  # noqa: E402

GRID = list(itertools.product([0.03, 0.04, 0.05, 0.06], ["p10"], ["pr"]))


def _load(args):
    u, e = args
    p = settings.paths.ecgcipa / "raw" / str(u) / str(e)
    sig, f = wfdb.rdsamp(str(p))
    leads = [normalize_lead(x) for x in f["sig_name"]]
    return e, (sig[:, [leads.index(l) for l in STANDARD_LEADS]] / 1000.0).astype(np.float32), float(f["fs"])


def _eval(args):
    data, (frac, floor, tb) = args
    sp.QRS_FRAC, sp.QRS_FLOOR, sp.TEND_BASE = frac, floor, tb
    out = {}
    for e, x, fs in data:
        m = sp.analyze_segment(x, fs, 250, notch_hz=60.0).measurements
        out[e] = (m["qrs_ms"], m["qt_ms"])
    return (frac, floor, tb), out


def main():
    ref = get_dataset_manager().cipa_reference().dropna(subset=["QRS", "QT"])
    val = set(ref.sample(400, random_state=42).EGREFID)
    tune = ref[~ref.EGREFID.isin(val)].sample(200, random_state=7)
    with ProcessPoolExecutor(12) as ex:
        data = list(ex.map(_load, zip(tune.USUBJID, tune.EGREFID)))
        res = list(ex.map(_eval, [(data, g) for g in GRID]))
    r = tune.set_index("EGREFID")
    rows = []
    for g, out in res:
        q = np.array([[out[e][0], r.loc[e, "QRS"], out[e][1], r.loc[e, "QT"]] for e in out], float)
        ok1 = np.isfinite(q[:, 0]); ok2 = np.isfinite(q[:, 2])
        d1, d2 = q[ok1, 0] - q[ok1, 1], q[ok2, 2] - q[ok2, 3]
        rows.append({"params": g, "qrs_bias": round(d1.mean(), 1), "qrs_mae": round(np.abs(d1).mean(), 1),
                     "qt_bias": round(d2.mean(), 1), "qt_mae": round(np.abs(d2).mean(), 1), "qt_sd": round(d2.std(), 1),
                     "qt_r": round(np.corrcoef(q[ok2, 2], q[ok2, 3])[0, 1], 3)})
    rows.sort(key=lambda x: x["qt_mae"] + x["qrs_mae"])
    for x in rows:
        print(x)
    (settings.paths.data_dir / "tuning_delineation.json").write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
