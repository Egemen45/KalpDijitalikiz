"""İlaç yanıtı (değişim vektörü) arşivinin kalibrasyonu: benzerlik eşiği ve ilaç etiketi isabeti.
Önce: py -3.13 -m scripts.extract_ecgrdvq_features   (data/ecgrdvq_features.npz)
Kullanım: py -3.13 -m scripts.calibrate_drug_response  -> data/drug_response_calibration.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.drug_response_search import calibrate  # noqa: E402

if __name__ == "__main__":
    print(json.dumps(calibrate(), indent=1, ensure_ascii=False))
