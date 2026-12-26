"""İlaç simülasyonunun başarı ölçütleriyle doğrulanması (docs/DEGISIKLIKLER.md §Başarı ölçütleri).

Her (kayıt × ilaç) için tam işleme hattı zamanlamasız çalıştırılır (paketler doğrudan beslenir):
60 sn bazal, ardından ilaç; 1 ilaç saati = 60 sn; ilk 8 ilaç saati (en büyük etkinin olduğu bölüm).
Ölçülenler:
  1. Plasebo (negatif kontrol): ölçülen ΔQTcF ortalaması |·| ≤ 5 ms
  2. Hedef ΔΔQTcF ile algoritmanın simüle sinyalde ölçtüğü ΔQTcF arasındaki ortalama mutlak hata ≤ 10 ms;
     ölçülen tepe, hedef tepe ile aynı zaman noktası aralığında (±1 sa)
  3. Ritim korunur: QRS Se/+P ≥ %99 (anotasyonlar zaman eşlemesiyle taşınmış),
     V vuru oranı ilaçsız akışa göre ±%5 puan
Kullanım: py -3.13 -m scripts.validate_drug_sim [--records I61 I15 I24] [--hours 8]
"""
import argparse
import json
import logging
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402

DRUGS = ["plasebo", "dofetilid", "kinidin", "ranolazin", "verapamil"]
BASE_S = 60


def run(args):
    rid, drug, hours = args
    logging.disable(logging.WARNING)
    from cardiac_twin import config
    config.settings.db.enabled = False
    from cardiac_twin.emulator import Packet, packet_checksum
    from cardiac_twin.pipeline import MonitoringSession
    s = MonitoringSession(rid, 0, 1.0)
    s.emulator.stop()
    # Paketler bu iş parçacığından beslenir; boşta bekleyen işlemci iş parçacığı da _maybe_publish
    # çağırdığından ekran tamponunda yarış olur. Doğrulamada yayın gerekmez: devre dışı.
    s._maybe_publish = lambda force=False: None
    r, n = s.reader, 32
    total = int((BASE_S + hours * 60 + 20) * r.fs)
    pos, seq, started = 0, 0, False
    v_before = None
    while pos + n <= min(total, r.n_samples):
        x = r.read(pos, pos + n)
        s._handle_packet(Packet(seq, rid, pos, r.fs, x, r.leads, time.perf_counter(), packet_checksum(x),
                                session_token=s.token))
        # işlemci iş parçacığının yaptığı bekleyen devreye almayı burada eşzamanlı uygula
        if s._reset_pending_drug is not None and s._reset_pending_drug != "stop":
            p, s._reset_pending_drug = s._reset_pending_drug, None
            s._activate_drug(*p)
        pos += n
        seq += 1
        if not started and pos >= BASE_S * r.fs:
            while s.sq.qsize():
                time.sleep(0.02)
            time.sleep(0.4)
            c = s.twin.current
            v_before = c["v_beats_total"] / max(1, c["beats_total"])
            n_before = (c["beats_total"], c["v_beats_total"])
            try:
                s.start_drug(drug, 60)
            except RuntimeError as e:          # ör. bazal QTcF kararsız -> senaryo reddedildi
                s.stop()
                return {"record": rid, "drug": drug, "refused": str(e)}
            started = True
        if s.sq.qsize() > 40:
            time.sleep(0.05)
    while s.sq.qsize():
        time.sleep(0.05)
    time.sleep(0.5)
    st = s._drug_state() or (s.past_scenarios[-1] if s.past_scenarios else None)
    res = [x for x in (st["results"] if st else []) if x["measured_dqtcf_ms"] is not None]
    meas = np.array([x["measured_dqtcf_ms"] for x in res])
    targ = np.array([x["target_ddqtcf_ms"] for x in res])
    hrs = np.array([x["hours"] for x in res])
    c = s.twin.current
    nb, nv = c["beats_total"] - n_before[0], c["v_beats_total"] - n_before[1]
    val = s.evaluator.summary()
    out = {"record": rid, "drug": drug, "segments": len(res),
           "baseline_qtcf_ms": st["params"]["baseline"]["qtcf_ms"] if st else None,
           "mean_measured_dqtcf_ms": round(float(meas.mean()), 1) if len(meas) else None,
           "mae_ms": round(float(np.mean(np.abs(meas - targ))), 1) if len(meas) else None,
           "bias_ms": round(float(np.mean(meas - targ)), 1) if len(meas) else None,
           "target_peak_h": float(hrs[np.argmax(targ)]) if len(res) else None,
           "measured_peak_h": float(hrs[np.argmax(meas)]) if len(res) else None,
           "max_measured_dqtcf_ms": round(float(meas.max()), 1) if len(meas) else None,
           "qrs_se": val["qrs_sensitivity_pct"], "qrs_ppv": val["qrs_ppv_pct"],
           "v_fraction_before": round(v_before, 4), "v_fraction_after": round(nv / max(1, nb), 4),
           "series": [[float(h), float(m), float(t)] for h, m, t in zip(hrs, meas, targ)],
           "transformer": st["transformer"] if st else None,
           "segment_errors": s.m["segment_errors"]}
    s.stop()
    return out


def main():
    ap = argparse.ArgumentParser()
    # normale yakın kayıtlar (RAPOR.md) + QT ölçümü kararsız olan I24 (reddedilmesi beklenir)
    ap.add_argument("--records", nargs="*", default=["I61", "I15", "I12", "I59", "I60", "I24"])
    ap.add_argument("--hours", type=float, default=8.0)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    jobs = [(r, d, a.hours) for r in a.records for d in DRUGS]
    with ProcessPoolExecutor(a.workers) as ex:
        rows = list(ex.map(run, jobs))
    refused = [r for r in rows if "refused" in r]
    rows = [r for r in rows if "refused" not in r]
    # Plasebo eşleştirmeli hata: aynı kayıtta plasebo koşusunun ölçtüğü Δ (doğal QT değişimi + ölçüm
    # davranışı) ilaç koşusundan çıkarılır -> yalnızca dönüştürücünün uyguladığı etki kalır (ECGRDVQ'daki
    # ΔΔ mantığının aynısı). Ham MAE ise kullanıcının arayüzde gördüğü "bazala göre" farktır.
    pl_by_rec = {r["record"]: np.array(r["series"]) for r in rows if r["drug"] == "plasebo"}
    for r in rows:
        p = pl_by_rec.get(r["record"])
        sr = np.array(r["series"])
        if p is None or not len(sr):
            r["paired_mae_ms"] = None
            continue
        ddm = sr[:, 1] - np.interp(sr[:, 0], p[:, 0], p[:, 1])
        r["paired_mae_ms"] = round(float(np.mean(np.abs(ddm - sr[:, 2]))), 1)
        r["paired_bias_ms"] = round(float(np.mean(ddm - sr[:, 2])), 1)
    for r in rows:
        print(f"{r['record']} {r['drug']:10s} bazal {r['baseline_qtcf_ms']:.0f}  ort.ΔQTcF {r['mean_measured_dqtcf_ms']:6}  "
              f"MAE ham {r['mae_ms']:5} / plasebo-eşl. {r['paired_mae_ms']}  tepe {r['target_peak_h']:.2f}/{r['measured_peak_h']:.2f} sa  "
              f"QRS {r['qrs_se']}/{r['qrs_ppv']}  V {r['v_fraction_before']}->{r['v_fraction_after']}  "
              f"kırpılan {r['transformer']['clipped_beats']}/{r['transformer']['beats']}")
    for r in refused:
        print(f"{r['record']} {r['drug']:10s} REDDEDİLDİ: {r['refused'][:110]}")
    pl = [r for r in rows if r["drug"] == "plasebo"]
    act = [r for r in rows if r["drug"] in ("dofetilid", "kinidin")]
    crit = {
        "1_placebo_mean_abs_dqtcf_le_5ms": {r["record"]: abs(r["mean_measured_dqtcf_ms"]) <= 5 for r in pl},
        "2a_raw_mae_le_10ms": {f"{r['record']}/{r['drug']}": r["mae_ms"] <= 10 for r in rows},
        "2b_placebo_paired_mae_le_10ms": {f"{r['record']}/{r['drug']}": r["paired_mae_ms"] <= 10
                                          for r in rows if r["drug"] != "plasebo" and r["paired_mae_ms"] is not None},
        "2c_peak_within_1h_qt_drugs": {f"{r['record']}/{r['drug']}": abs(r["target_peak_h"] - r["measured_peak_h"]) <= 1.0
                                       for r in act},
        "3a_qrs_se_ppv_ge_99": {f"{r['record']}/{r['drug']}": r["qrs_se"] >= 99 and r["qrs_ppv"] >= 99 for r in rows},
        "3b_v_fraction_within_5pp": {f"{r['record']}/{r['drug']}": abs(r["v_fraction_after"] - r["v_fraction_before"]) <= 0.05
                                     for r in rows},
    }
    summary = {"records": a.records, "hours": a.hours, "compression_s_per_h": 60, "baseline_s": BASE_S,
               "overall_raw_mae_ms": round(float(np.mean([r["mae_ms"] for r in rows])), 2) if rows else None,
               "overall_paired_mae_ms": round(float(np.mean([r["paired_mae_ms"] for r in rows
                                                             if r["drug"] != "plasebo" and r["paired_mae_ms"] is not None])), 2)
               if rows else None,
               "criteria_pass": {k: f"{sum(v.values())}/{len(v)}" for k, v in crit.items()},
               "refused": [{"record": r["record"], "drug": r["drug"]} for r in refused]}
    for r in rows:
        r.pop("series", None)
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    (settings.paths.data_dir / "validation_drug_sim.json").write_text(
        json.dumps({"summary": summary, "criteria": crit, "runs": rows, "refused": refused}, indent=1,
                   ensure_ascii=False, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()
