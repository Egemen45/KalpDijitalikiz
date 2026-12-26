"""Kalp modelini tarayıcı için küçültür: web/vendor/kalp.glb -> web/vendor/kalp-web.glb

Kaynak dosya Three.js r169'un desteklemediği eski "specular-glossiness" malzemesini ve kullanılmayan iki
dokuyu (parlaklık, ışıma) taşır. Betik bunları atar, renk dokusundaki parlak mavi ve turuncuyu arayüzün
damar tonlarına çeker, dokuları JPEG'e çevirir ve standart malzeme yazar. Geometri, iskelet ve animasyon değişmez.

Çalıştırma: py -3.13 -m scripts.kalp_modeli_hazirla   (Pillow gerekir; yalnızca model değişince)
"""
from __future__ import annotations

import io
import json
import struct

import numpy as np
from PIL import Image

from cardiac_twin.config import settings

VENDOR = settings.paths.web_dir / "vendor"
SG = "KHR_materials_pbrSpecularGlossiness"


def oku(yol):
    b = yol.read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    return json.loads(b[20:20 + n]), b[20 + n + 8:]


def renkleri_yumusat(im: Image.Image) -> Image.Image:
    p = np.asarray(im.convert("RGB"), np.float32).copy()
    r, g, b = p[..., 0].copy(), p[..., 1].copy(), p[..., 2].copy()
    mavi = np.maximum(0, b - np.maximum(r, g)) / 255
    kirmizi = np.maximum(0, r - np.maximum(g, b)) / 255
    m = mavi > 0.05
    k = ~m & (kirmizi > 0.05)
    p[m] = np.stack([r + 58 * mavi, g + 88 * mavi, b - 105 * mavi], -1)[m]
    p[k] = np.stack([r - 14 * kirmizi, g * (1 - 0.25 * kirmizi) + 8 * kirmizi, b + 34 * kirmizi], -1)[k]
    return Image.fromarray(np.clip(p, 0, 255).astype(np.uint8))


def main():
    j, bin_ = oku(VENDOR / "kalp.glb")
    mal = j["materials"][0]
    kaynak = lambda t: j["textures"][t["index"]]["source"]                       # noqa: E731
    secilen = [(kaynak(mal["extensions"][SG]["diffuseTexture"]), 2048, 88), (kaynak(mal["normalTexture"]), 1024, 90),
               (kaynak(mal["occlusionTexture"]), 1024, 85)]

    def gorunum(i):
        v = j["bufferViews"][i]
        return bin_[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]

    resim_gorunumleri = {im["bufferView"] for im in j["images"]}
    govde, yeni, esle = bytearray(), [], {}

    def ekle(veri, v):
        while len(govde) % 4:
            govde.append(0)
        yeni.append({**{k: x for k, x in v.items() if k not in ("byteOffset", "byteLength", "buffer")},
                     "buffer": 0, "byteOffset": len(govde), "byteLength": len(veri)})
        govde.extend(veri)
        return len(yeni) - 1

    for i, v in enumerate(j["bufferViews"]):
        if i not in resim_gorunumleri:
            esle[i] = ekle(gorunum(i), v)
    for a in j["accessors"]:
        if "bufferView" in a:
            a["bufferView"] = esle[a["bufferView"]]
    resimler = []
    for n, (src, boy, kalite) in enumerate(secilen):
        im = Image.open(io.BytesIO(gorunum(j["images"][src]["bufferView"]))).convert("RGB")
        im = renkleri_yumusat(im) if n == 0 else im
        im = im.resize((boy, boy), Image.LANCZOS) if im.width > boy else im
        tampon = io.BytesIO()
        im.save(tampon, "JPEG", quality=kalite, subsampling=0, optimize=True)
        resimler.append({"mimeType": "image/jpeg", "bufferView": ekle(tampon.getvalue(), {})})
    j["images"] = resimler
    j["textures"] = [{"source": i, "sampler": 0} for i in range(3)]
    j["samplers"] = j["samplers"][:1]
    j["materials"] = [{"name": "kalp", "doubleSided": True,
                       "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0, "roughnessFactor": 0.52},
                       "normalTexture": {"index": 1}, "occlusionTexture": {"index": 2, "strength": 0.7}}]
    j["bufferViews"], j["buffers"] = yeni, [{"byteLength": len(govde)}]
    for a in ("extensionsUsed", "extensionsRequired"):
        j.pop(a, None)
    metin = json.dumps(j, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    metin += b" " * (-len(metin) % 4)
    govde += b"\0" * (-len(govde) % 4)
    cikti = (struct.pack("<4sII", b"glTF", 2, 28 + len(metin) + len(govde)) + struct.pack("<I4s", len(metin), b"JSON") + metin
             + struct.pack("<I4s", len(govde), b"BIN\0") + bytes(govde))
    (VENDOR / "kalp-web.glb").write_bytes(cikti)
    print(f"kalp-web.glb: {len(cikti) / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
