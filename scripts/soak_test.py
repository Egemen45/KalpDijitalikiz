"""Uzun süreli çalışma testi: bir INCART kaydının TAMAMI (30 dk) yüksek hızda oynatılır;
bellek (RSS), CPU, paket gecikmesi, parça süre bütçesi ve doğrulama metrikleri zaman içinde izlenir.

Kullanım: python -m scripts.soak_test [--record I30] [--speed 20]
(20x, arayüzdeki hızlardan yüksektir; uzun süreli yükü hızlandırılmış test etmek içindir.)
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.logging_setup import setup_logging  # noqa: E402
from cardiac_twin.pipeline import SessionManager  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", default="I30")
    ap.add_argument("--speed", type=float, default=20.0)
    args = ap.parse_args()
    setup_logging()
    sm = SessionManager()
    n_msgs = {"n": 0, "bytes": 0}

    def pub(m):
        n_msgs["n"] += 1
    sm.publish = pub
    s = sm.load(args.record, 0, 1.0)
    s.emulator.set_speed(args.speed)
    t0 = time.time()
    s.start()
    samples = []
    while s.emulator.state.value not in ("kayıt sonu", "durduruldu"):
        time.sleep(5)
        m = s.metrics()
        samples.append({"wall_s": round(time.time() - t0, 1), "sim_s": round(s.emulator.t_record, 1),
                        "rss_mb": m["process"]["rss_mb"], "cpu": m["process"]["cpu_percent"],
                        "pkt_p95_ms": m["packet_latency_ms"]["p95"], "seg_p95_ms": m["segment_processing_ms"]["p95"],
                        "pq": m["packet_queue_depth"], "sq": m["segment_queue_depth"], "twin_kb": m["twin_memory_kb"]})
        print(samples[-1], flush=True)
    time.sleep(3)
    m = s.metrics()
    s.stop()
    rss = [x["rss_mb"] for x in samples]
    half = len(rss) // 2
    out = {"record": args.record, "speed": args.speed, "wall_s": round(time.time() - t0, 1),
           "sim_s": s.emulator.t_record, "rss_mb_start": rss[0], "rss_mb_end": rss[-1], "rss_mb_max": max(rss),
           "rss_growth_second_half_mb": round(rss[-1] - rss[half], 1) if half else None,
           "counters": m["counters"], "packet_latency_ms": m["packet_latency_ms"],
           "segment_processing_ms": {k: v for k, v in m["segment_processing_ms"].items() if k != "last"},
           "validation": m["validation"], "events": len(s.twin.events), "messages_published": n_msgs["n"],
           "timeline": samples}
    (settings.paths.data_dir / f"soak_{args.record}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "timeline"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
