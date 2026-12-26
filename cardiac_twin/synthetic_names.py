"""Sentetik hasta kimlikleri (FOG-08, VTG-07/09/10).

Gerçek kişileri temsil etmez. Aynı kaynak hasta kodu için deterministik (tekrarlanabilir) üretilir.
"""
import hashlib

_FEMALE = ["Ayşe", "Elif", "Zeynep", "Merve", "Selin", "Derya", "Gül", "Nur", "Esra", "Seda",
           "Deniz", "İpek", "Ceren", "Hande", "Pınar", "Sibel", "Yasemin", "Melis", "Ebru", "Tuba"]
_MALE = ["Mehmet", "Ahmet", "Mustafa", "Emre", "Can", "Burak", "Murat", "Kerem", "Onur", "Serkan",
         "Volkan", "Tolga", "Barış", "Cem", "Hakan", "Kaan", "Oğuz", "Umut", "Taner", "Levent"]
_SURNAMES = ["Yılmaz", "Kaya", "Demir", "Şahin", "Çelik", "Yıldız", "Aydın", "Öztürk", "Arslan", "Doğan",
             "Kılıç", "Aslan", "Çetin", "Kara", "Koç", "Kurt", "Özdemir", "Polat", "Erdem", "Güneş",
             "Aksoy", "Bulut", "Tekin", "Ünal", "Korkmaz", "Sezer", "Uçar", "Karaca", "Tuncer", "Bozkurt"]


def synthetic_identity(source_key: str, sex: str | None) -> tuple[str, str]:
    h = int(hashlib.sha256(source_key.encode("utf-8")).hexdigest(), 16)
    first_pool = _FEMALE if (sex or "").upper().startswith("F") else _MALE
    return first_pool[h % len(first_pool)], _SURNAMES[(h // 97) % len(_SURNAMES)]
