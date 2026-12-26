"""Dışa aktarma: JSON / XML / CSV / XLSX (rapor 12.2).

Dışa aktarılan her dosyada yalnızca sentetik hasta bilgisi ve türetilmiş ölçümler bulunur
(FOG-08, FOG-17); ham sinyal hiçbir biçimde yazılmaz. Her dosyaya "teşhis değildir" ibaresi eklenir.

XLSX, ek bağımlılık olmadan asgari bir OOXML yazıcısıyla üretilir (zipfile + XML, satırlar
inlineStr olarak). Excel, LibreOffice ve Google Sheets açabilir.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import zipfile
from xml.etree import ElementTree as ET

IBARE = ("Araştırma/eğitim amaçlı prototip çıktısıdır. Algoritmik bulgulardır, teşhis değildir. "
         "Hasta adları sentetiktir; ham EKG sinyali saklanmaz ve dışa aktarılmaz.")

BICIMLER = ("json", "xml", "csv", "xlsx")
MIME = {"json": "application/json; charset=utf-8",
        "xml": "application/xml; charset=utf-8",
        "csv": "text/csv; charset=utf-8",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def _duz(v):
    """JSON/CSV için değeri düzleştirir (tarih, Decimal, liste, sözlük)."""
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat(sep=" ", timespec="seconds") if isinstance(v, dt.datetime) else v.isoformat()
    if isinstance(v, (list, tuple)):
        return ", ".join(str(_duz(x)) for x in v)
    if isinstance(v, dict):
        return json.dumps({k: _duz(x) for k, x in v.items()}, ensure_ascii=False)
    return str(v)


def _sutunlar(satirlar: list[dict]) -> list[str]:
    out: list[str] = []
    for s in satirlar:
        for k in s:
            if k not in out:
                out.append(k)
    return out


def _xml_ad(ad: str) -> str:
    a = re.sub(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü_]", "_", str(ad))
    return a if a and not a[0].isdigit() else f"a_{a}"


def disa_aktar(bicim: str, baslik: str, satirlar: list[dict], ozet: dict | None = None) -> tuple[bytes, str]:
    """(içerik baytları, dosya adı) döndürür."""
    bicim = (bicim or "json").lower()
    if bicim not in BICIMLER:
        raise ValueError(f"desteklenmeyen biçim: {bicim} (seçenekler: {', '.join(BICIMLER)})")
    satirlar = [{k: _duz(v) for k, v in s.items()} for s in (satirlar or [])]
    ozet = {k: _duz(v) for k, v in (ozet or {}).items()}
    damga = dt.datetime.now().strftime("%Y%m%d-%H%M")
    ad = f"{re.sub(r'[^0-9A-Za-z_-]+', '-', baslik).strip('-').lower()}-{damga}.{bicim}"
    return _URETICI[bicim](baslik, satirlar, ozet), ad


def _json(baslik, satirlar, ozet) -> bytes:
    govde = {"baslik": baslik, "olusturma": dt.datetime.now().isoformat(timespec="seconds"),
             "kaynak": "Kalp Dijital İkizi", "ibare": IBARE, "ozet": ozet,
             "satir_sayisi": len(satirlar), "satirlar": satirlar}
    return json.dumps(govde, ensure_ascii=False, indent=1).encode("utf-8")


def _xml(baslik, satirlar, ozet) -> bytes:
    kok = ET.Element("disa_aktarma", {"baslik": baslik,
                                      "olusturma": dt.datetime.now().isoformat(timespec="seconds")})
    ET.SubElement(kok, "ibare").text = IBARE
    o = ET.SubElement(kok, "ozet")
    for k, v in ozet.items():
        ET.SubElement(o, _xml_ad(k)).text = "" if v is None else str(v)
    liste = ET.SubElement(kok, "satirlar", {"adet": str(len(satirlar))})
    for s in satirlar:
        e = ET.SubElement(liste, "satir")
        for k, v in s.items():
            ET.SubElement(e, _xml_ad(k)).text = "" if v is None else str(v)
    ET.indent(kok, space=" ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(kok, encoding="utf-8")


def _csv(baslik, satirlar, ozet) -> bytes:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    w.writerow([f"# {baslik}"])
    w.writerow([f"# {IBARE}"])
    for k, v in ozet.items():
        w.writerow([f"# {k}", v])
    sut = _sutunlar(satirlar)
    w.writerow(sut)
    for s in satirlar:
        w.writerow(["" if s.get(k) is None else s.get(k) for k in sut])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")      # BOM: Excel Türkçe karakterleri doğru okur


# --------------------------------------------------------------------------- asgari XLSX yazıcı
def _hucre(sutun: int, satir: int, deger) -> str:
    ref = f"{_harf(sutun)}{satir}"
    if isinstance(deger, bool):
        deger = "evet" if deger else "hayır"
    if isinstance(deger, (int, float)) and deger == deger and abs(deger) != float("inf"):
        return f'<c r="{ref}"><v>{deger}</v></c>'
    if deger is None:
        return f'<c r="{ref}"/>'
    metin = str(deger)
    for a, b in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):
        metin = metin.replace(a, b)
    metin = "".join(ch for ch in metin if ch >= " " or ch in "\t")
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{metin}</t></is></c>'


def _harf(n: int) -> str:
    s = ""
    while n > 0:
        n, k = divmod(n - 1, 26)
        s = chr(65 + k) + s
    return s


def _xlsx(baslik, satirlar, ozet) -> bytes:
    sut = _sutunlar(satirlar)
    satir_xml = []
    n = 1
    satir_xml.append(f'<row r="{n}">{_hucre(1, n, baslik)}</row>')
    n += 1
    satir_xml.append(f'<row r="{n}">{_hucre(1, n, IBARE)}</row>')
    for k, v in ozet.items():
        n += 1
        satir_xml.append(f'<row r="{n}">{_hucre(1, n, k)}{_hucre(2, n, v)}</row>')
    n += 2
    satir_xml.append(f'<row r="{n}">' + "".join(_hucre(i + 1, n, k) for i, k in enumerate(sut)) + "</row>")
    for s in satirlar:
        n += 1
        satir_xml.append(f'<row r="{n}">' +
                         "".join(_hucre(i + 1, n, s.get(k)) for i, k in enumerate(sut)) + "</row>")
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             f'<sheetData>{"".join(satir_xml)}</sheetData></worksheet>')
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
             'spreadsheetml.sheet.main+xml"/>'
             '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-'
             'officedocument.spreadsheetml.worksheet+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="xl/workbook.xml"/></Relationships>')
    wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
          '<sheets><sheet name="Veri" sheetId="1" r:id="rId1"/></sheets></workbook>')
    wbrels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
              '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
              'relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wbrels)
        z.writestr("xl/worksheets/sheet1.xml", sheet)
    return buf.getvalue()


_URETICI = {"json": _json, "xml": _xml, "csv": _csv, "xlsx": _xlsx}


# --------------------------------------------------------------------------- içe aktarma (FG-34/35)
def ilac_etki_ice_aktar(veri: dict) -> dict:
    """JSON ilaç etki tablosunu doğrular; (gecerli_ozet, atlananlar) üretir.

    Beklenen yapı: {"version","source","method","subjects","drugs":{kod:{"name","points":[{...}]}}}
    Okunamayan/eksik satırlar atlanır ve nedenleriyle listelenir (FG-35).
    """
    atlanan: list[dict] = []
    ilaclar: dict = {}
    if not isinstance(veri, dict) or not isinstance(veri.get("drugs"), dict):
        raise ValueError("Beklenen yapı yok: 'drugs' sözlüğü bulunamadı.")
    for kod, d in veri["drugs"].items():
        if not isinstance(d, dict) or not d.get("name"):
            atlanan.append({"kayit": kod, "neden": "ad alanı yok"})
            continue
        noktalar = []
        for i, p in enumerate(d.get("points") or []):
            try:
                noktalar.append({"h": float(p["h"]), "ddqtcf_ms": float(p["ddqtcf_ms"]),
                                 "ddhr_bpm": float(p["ddhr_bpm"]),
                                 "ddqtcf_sd": float(p.get("ddqtcf_sd") or 0),
                                 "ddhr_sd": float(p.get("ddhr_sd") or 0),
                                 "dqtcf_ms": None if p.get("dqtcf_ms") is None else float(p["dqtcf_ms"]),
                                 "n": int(p.get("n") or 0)})
            except (KeyError, TypeError, ValueError) as e:
                atlanan.append({"kayit": f"{kod}[{i}]", "neden": f"geçersiz etki noktası: {e}"})
        if not noktalar:
            atlanan.append({"kayit": kod, "neden": "geçerli etki noktası yok"})
            continue
        if not any(abs(p["h"]) < 1e-9 for p in noktalar):
            noktalar.insert(0, {"h": 0.0, "ddqtcf_ms": 0.0, "ddhr_bpm": 0.0, "ddqtcf_sd": 0.0,
                                "ddhr_sd": 0.0, "dqtcf_ms": 0.0, "n": 0})
        noktalar.sort(key=lambda p: p["h"])
        ilaclar[str(kod)] = {**d, "points": noktalar}
    if not ilaclar:
        raise ValueError("Dosyada yüklenebilir ilaç kaydı yok.")
    ozet = {"version": str(veri.get("version", "1.0.0")), "source": str(veri.get("source", "bilinmiyor")),
            "method": str(veri.get("method", "")), "subjects": veri.get("subjects"), "drugs": ilaclar}
    return {"ozet": ozet, "atlanan": atlanan, "toplam": len(veri["drugs"]), "yuklenen": len(ilaclar)}
