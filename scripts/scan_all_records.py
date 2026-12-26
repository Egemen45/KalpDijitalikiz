"""Tüm INCART kayıtlarını tam işleme hattından geçirir (zamanlamasız, paketler doğrudan beslenir).
Her kayıt için ilk N saniye: bütünlük hatası, parça hatası, QRS Se/+P. Kullanım: python -m scripts.scan_all_records"""
import json, logging, sys, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402

SECONDS = 60


def scan(rid):
    logging.disable(logging.WARNING)
    from cardiac_twin import config
    config.settings.db.enabled = False          # yalnızca işleme hattı; DB yazımı yok
    from cardiac_twin.emulator import Packet, packet_checksum
    from cardiac_twin.pipeline import MonitoringSession
    s = MonitoringSession(rid, 0, 1.0)
    s.emulator.stop()
    r, n, pos = s.reader, 32, 0
    for i in range(int(SECONDS * r.fs / n)):
        x = r.read(pos, pos + n)
        s._handle_packet(Packet(i, rid, pos, r.fs, x, r.leads, time.perf_counter(), packet_checksum(x), session_token=s.token))
        pos += n
    while s.sq.qsize():
        time.sleep(0.05)
    time.sleep(0.3)
    v = s.evaluator.summary()
    out = {"record": rid, **{k: s.m[k] for k in ("packets", "integrity_errors", "segments", "segment_errors", "amplitude_warnings")},
           "qrs_se": v["qrs_sensitivity_pct"], "qrs_ppv": v["qrs_ppv_pct"], "beats": len(s.twin.beats)}
    s.stop()
    return out


if __name__ == "__main__":
    from cardiac_twin.dataset_manager import get_dataset_manager
    recs = sorted(r.record_id for r in get_dataset_manager().incart_records())
    with ProcessPoolExecutor(12) as ex:
        rows = list(ex.map(scan, recs))
    bad = [r for r in rows if r["integrity_errors"] or r["segment_errors"] or r["segments"] < SECONDS // 10 - 1 or (r["qrs_se"] or 0) < 95]
    print("kayıt:", len(rows), "sorunlu:", len(bad))
    for r in bad:
        print(r)
    print("toplam amplitude_warnings:", sum(r["amplitude_warnings"] for r in rows), "kayıt sayısı:", sum(1 for r in rows if r["amplitude_warnings"]))
    (settings.paths.data_dir / "scan_all_records.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
