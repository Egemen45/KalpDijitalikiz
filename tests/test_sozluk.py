"""Arayüzün sade dil sözlüğü (web/sozluk.json): sistemin üretebildiği her tıbbi adın karşılığı olmalı."""
import csv
import json
import re

import pytest

from cardiac_twin.config import settings

SOZLUK = json.loads((settings.paths.web_dir / "sozluk.json").read_text(encoding="utf-8"))
KOK = settings.paths.web_dir.parent
RITIMLER = {"REG", "REG_ECT", "TACHY", "BRADY", "IRREG", "FREQV", "BIGEM", "TRIGEM", "VRUN", "UNK"}


def _veri_dosyasi(kalip):
    bulunan = sorted(KOK.glob(kalip))
    if not bulunan:
        pytest.skip(f"veri seti yok: {kalip}")
    return bulunan[-1]


def test_ptbxl_kodlarinin_tamami_var():
    with open(_veri_dosyasi("ptb-xl*/scp_statements.csv"), encoding="utf-8") as f:
        kodlar = {r[""] for r in csv.DictReader(f)}
    assert len(kodlar) == 71
    assert kodlar - set(SOZLUK["tani"]) == set()
    assert {"NORM", "MI", "STTC", "CD", "HYP", "ETİKETSİZ"} - set(SOZLUK["ust_sinif"]) == set()


def test_ritim_ve_olay_turlerinin_tamami_var():
    assert RITIMLER - set(SOZLUK["ritim"]) == set()
    turler = set()
    for p in (KOK / "cardiac_twin").glob("*.py"):       # olay yalnızca anomaly.py'de üretilmiyor
        turler |= set(re.findall(r'(?<!def )make_event\([^"]*?"([^"]+)"', p.read_text(encoding="utf-8")))
    assert len(turler) >= 14
    assert turler - set(SOZLUK["olay"]) == set()


def test_her_kaydin_sade_aciklamasi_var():
    kayitlar = {p.stem for p in _veri_dosyasi("incartdb-*").glob("*.hea")} or \
               {p.stem for p in _veri_dosyasi("incartdb-*").rglob("*.hea")}
    assert len(kayitlar) == 75
    assert kayitlar - set(SOZLUK["kayit"]) == set()


@pytest.mark.parametrize("bolum", ["tani", "ust_sinif", "ritim", "olay"])
def test_sade_metin_kisa_ve_kisaltmasiz(bolum):
    for kod, g in SOZLUK[bolum].items():
        assert g["sade"].strip() and g["tip"].strip(), kod
        assert len(g["sade"]) <= 90, (kod, len(g["sade"]))
        kisaltma = [k for k in re.findall(r"\b[A-ZÇĞİÖŞÜ]{2,}\b", g["sade"]) if k != "EKG"]
        assert not kisaltma, (kod, kisaltma)


def test_her_ilacin_sade_aciklamasi_var():
    """İlaç etki tablosundaki her ilaç, ana ekranda sade cümleyle anlatılabilmeli."""
    yol = settings.paths.data_dir / "drug_effects.json"
    if not yol.exists():
        pytest.skip("data/drug_effects.json yok (önce scripts.ilaclari_yukle)")
    ilaclar = set(json.loads(yol.read_text(encoding="utf-8"))["drugs"])
    assert ilaclar - set(SOZLUK["ilac"]) == set()
    for k, v in SOZLUK["ilac"].items():
        assert v["sade"] and v["tip"] and len(v["sade"]) <= 90, k
