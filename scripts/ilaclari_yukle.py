"""İlaç listesini ve saatlik ilaç etkisini veri tabanına yükler (VTG-19, VTG-20).

Kaynak: `data/drug_effects.json` (ECGRDVQ'dan `cardiac_twin.drug_effects.build_table()` ile üretilir).
Ham ECGRDVQ veri seti bu makinede olmasa bile önbellekteki tablo yüklenebilir.

Kullanım: py -3.13 -m scripts.ilaclari_yukle [--yeniden-uret]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.drug_effects import DrugEffectTable  # noqa: E402
from cardiac_twin.repository import get_repository  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yeniden-uret", action="store_true",
                    help="etki tablosunu ECGRDVQ'dan yeniden üret (ham veri seti gerekir)")
    a = ap.parse_args()

    repo = get_repository()
    if not repo.available:
        print(f"Veri tabanı yok ({repo.last_error}); ilaç tabloları yüklenemez.")
        return 1
    repo.init_schema(with_index=False)

    tablo = DrugEffectTable.load(rebuild=a.yeniden_uret)
    ozet = tablo.summary()
    sonuc = repo.ilaclari_yukle(ozet)
    print(f"Yüklendi: {sonuc['ilac']} ilaç, {sonuc['etki_noktasi']} saatlik etki noktası "
          f"(kaynak: {ozet.get('source')}, sürüm {ozet.get('version')}).")
    for r in repo.ilaclar():
        tepe = "-" if r["tepe_ddqtcf_ms"] is None else f"{r['tepe_ddqtcf_ms']:+.1f} ms"
        print(f"  {r['ilac_kodu']:10s} {r['ad'][:28]:28s} doz={r['doz'] or '-':12s} tepe ΔΔQTcF={tepe:>10s}"
              f"  nokta={r['nokta']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
