"""ER diyagramını CANLI veri tabanından üretir: docs/img/er-diyagrami.png

Tablolar, sütunlar, tipler, anahtarlar ve ilişkiler PostgreSQL kataloğundan okunur; elle verilen tek
şey tabloların sayfadaki yeridir (YERLESIM). Okunan şema PNG'nin üst verisine de yazılır, böylece
`--denetle` diyagramın veri tabanının gerisinde kalıp kalmadığını söyleyebilir.

    py -3.13 -m scripts.er_diyagrami              # üret
    py -3.13 -m scripts.er_diyagrami --denetle    # yalnızca karşılaştır (fark varsa çıkış kodu 1)
"""
from __future__ import annotations

import argparse
import json
import sys

from cardiac_twin.config import settings
from cardiac_twin.repository import get_repository

CIKTI = settings.paths.data_dir.parent / "docs" / "img" / "er-diyagrami.png"
UST_VERI = "CardiacTwinSema"

# --------------------------------------------------------------------------- sayfa düzeni
YERLESIM = [
    ["kaynak_hasta", "ekg_kayit", "kayit_tani", "tani", "izlem_oturumu", "dijital_ikiz",
     "rol", "kullanici", "sistem_ayari"],
    ["ekg_parca", "uyari", "ilac_senaryosu", "yukleme_raporu", "denetim_kaydi", "iptal_token"],
    ["sinyal_embedding", "bildirim", "hekim_karari", "senaryo_parca", "ilac", "ilac_etki"],
]
GRUPLAR = [
    ("Hasta, kayıt ve tanı", "#46647f", ["kaynak_hasta", "ekg_kayit", "kayit_tani", "tani"]),
    ("Canlı izlem ve ikiz", "#b87514", ["izlem_oturumu", "dijital_ikiz"]),
    ("Parça ve vektör", "#2a8b84", ["ekg_parca", "sinyal_embedding"]),
    ("Uyarı ve bildirim", "#c63f3f", ["uyari", "bildirim"]),
    ("İlaç senaryosu", "#6d559c", ["ilac", "ilac_etki", "ilac_senaryosu", "senaryo_parca", "hekim_karari"]),
    ("Kullanıcı ve sistem", "#1f2a44", ["rol", "kullanici", "iptal_token", "denetim_kaydi", "sistem_ayari",
                                        "yukleme_raporu"]),
]
# Her oluktaki dikey hatların soldan sağa sırası (oluk 0 en solda, 3 en sağda). Hat = üst tablo.
HATLAR = [
    ["kaynak_hasta", "izlem_oturumu", "ekg_kayit", "tani", "rol"],
    ["izlem_oturumu", "ekg_kayit", "kaynak_hasta"],
    ["ilac", "ilac_senaryosu", "ekg_parca", "izlem_oturumu", "uyari", "kaynak_hasta"],
    ["ilac"],
]
# İlk sütundan son sütuna giden ilişkiler, orta sütunda bu tablonun ALTINDAKİ boşluktan geçer.
GECIT = {("bildirim", "kaynak_hasta"): "ekg_parca", ("hekim_karari", "izlem_oturumu"): "uyari"}
HAT_RENGI = {"kaynak_hasta": "#1f5f99", "ekg_kayit": "#7a4b12", "izlem_oturumu": "#d08a1d", "tani": "#5b6b78",
             "ekg_parca": "#1d7d76", "uyari": "#c63f3f", "ilac_senaryosu": "#6d559c", "ilac": "#a03c85",
             "rol": "#1f2a44"}

GENISLIK, BASLIK, BOSLUK, HAT_ARA, PAY = 15.6, 1.5, 1.9, 0.95, 1.7
KISA_TIP = {"timestamp with time zone": "timestamptz", "timestamp without time zone": "timestamp",
            "integer": "int", "integer[]": "int[]", "boolean": "bool", "character(1)": "char(1)"}


# --------------------------------------------------------------------------- şema
def sema_oku(repo) -> dict:
    """{"tablolar": {ad: [{ad, tip, bos, anahtar}]}, "iliskiler": [{cocuk, sutun, ust, tekil, silme}]}"""
    with repo.conn() as c:
        sutunlar = c.execute("""
            SELECT t.relname, a.attnum, a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull
            FROM pg_class t JOIN pg_attribute a ON a.attrelid = t.oid
            WHERE t.relnamespace = 'public'::regnamespace AND t.relkind = 'r'
              AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY t.relname, a.attnum""").fetchall()
        kisitlar = c.execute("""
            SELECT t.relname, k.contype::text, k.conkey::int[], u.relname, k.confdeltype::text
            FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid
            LEFT JOIN pg_class u ON u.oid = k.confrelid
            WHERE k.connamespace = 'public'::regnamespace AND k.contype IN ('p', 'f', 'u')
            ORDER BY t.relname, k.contype, k.conkey""").fetchall()
    ad = {(t, no): s for t, no, s, _, _ in sutunlar}
    isaret: dict = {}
    tekil = set()                                   # tek başına benzersiz sütunlar (1–1 ilişki için)
    for t, tur, kolonlar, _, _ in kisitlar:
        for no in kolonlar:
            isaret.setdefault((t, ad[t, no]), set()).add(
                {"p": "PK", "f": "FK", "u": "UQ" if len(kolonlar) == 1 else "UQ*"}[tur])
        if tur in "pu" and len(kolonlar) == 1:
            tekil.add((t, ad[t, kolonlar[0]]))
    tablolar: dict = {}
    for t, _, s, tip, bos in sutunlar:
        tablolar.setdefault(t, []).append({"ad": s, "tip": KISA_TIP.get(tip, tip), "bos": bos,
                                           "anahtar": sorted(isaret.get((t, s), ()))})
    silme = {"c": "CASCADE", "n": "SET NULL", "a": "NO ACTION", "r": "RESTRICT", "d": "SET DEFAULT"}
    iliskiler = []
    for t, tur, kolonlar, ust, d in kisitlar:
        if tur == "f":
            if len(kolonlar) != 1:
                raise SystemExit(f"{t}: çok sütunlu yabancı anahtar çizilemiyor; betiği genişletin.")
            s = ad[t, kolonlar[0]]
            iliskiler.append({"cocuk": t, "sutun": s, "ust": ust, "tekil": (t, s) in tekil, "silme": silme[d]})
    return {"tablolar": tablolar, "iliskiler": iliskiler}


def diyagramdaki_sema() -> dict | None:
    from PIL import Image
    if not CIKTI.exists():
        return None
    with Image.open(CIKTI) as im:
        im.load()
        metin = im.info.get(UST_VERI)
    return json.loads(metin) if metin else None


def farklar(eski: dict | None, yeni: dict) -> list[str]:
    if eski is None:
        return [f"diyagram yok ya da şema bilgisi içermiyor: {CIKTI}"]
    out = []
    for t in sorted(set(eski["tablolar"]) | set(yeni["tablolar"])):
        a, b = eski["tablolar"].get(t), yeni["tablolar"].get(t)
        if a is None:
            out.append(f"{t}: diyagramda yok")
        elif b is None:
            out.append(f"{t}: veri tabanında yok")
        elif a != b:
            out.append(f"{t}: sütunlar veya anahtarlar farklı")
    if eski["iliskiler"] != yeni["iliskiler"]:
        out.append("ilişkiler (yabancı anahtarlar) farklı")
    return out


# --------------------------------------------------------------------------- çizim
def ciz(sema: dict) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    tablolar, iliskiler = sema["tablolar"], sema["iliskiler"]
    yerli = [t for s in YERLESIM for t in s]
    if sorted(yerli) != sorted(tablolar):
        raise SystemExit("YERLESIM veri tabanıyla uyuşmuyor. Yeri tanımsız: "
                         f"{sorted(set(tablolar) - set(yerli))}; veri tabanında yok: {sorted(set(yerli) - set(tablolar))}")
    renk = {t: r for _, r, ts in GRUPLAR for t in ts}

    # Sütunların ve olukların x konumu
    oluk_x, sutun_x, x = [], [], 0.0
    for i, hatlar in enumerate(HATLAR):
        sol = PAY if i > 0 else 0.4
        oluk_x.append({h: x + sol + HAT_ARA * (j + 0.5) for j, h in enumerate(hatlar)})
        x += sol + HAT_ARA * len(hatlar) + (PAY if i < 3 else 0.4)
        if i < 3:
            sutun_x.append(x)
            x += GENISLIK
    toplam_x = x

    # Tabloların y konumu; orta sütun yarım satır kaydırılır ki karşılıklı uçlar üst üste binmesin
    ust_y, yuk, sutun_no = {}, {}, {}
    for i, sutun in enumerate(YERLESIM):
        y = 5.2 + (0.5 if i == 1 else 0.0)
        for t in sutun:
            ust_y[t], sutun_no[t] = y, i
            yuk[t] = BASLIK + len(tablolar[t]) + 0.25
            y += round(yuk[t] + BOSLUK - 0.15)
    toplam_y = max(ust_y[t] + yuk[t] for t in yerli) + 0.8

    def satir_y(t, s):
        return ust_y[t] + BASLIK + [k["ad"] for k in tablolar[t]].index(s) + 0.6

    fig = plt.figure(figsize=(toplam_x * 0.2, toplam_y * 0.2))
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, toplam_x)
    ax.set_ylim(toplam_y, 0)
    ax.axis("off")

    # --- ilişkiler
    hat_ucu: dict = {}                              # (oluk, üst tablo) -> hattın uğradığı y değerleri

    def cizgi(xs, ys, r):
        ax.plot(xs, ys, color=r, lw=1.3, solid_capstyle="round", solid_joinstyle="round", zorder=2)

    def uc(oluk, ust, tablo, sutun, cok):
        """Tablo kenarından hattına yatay bağlantı ve ucundaki 1 / N işareti."""
        sagda = sutun_no[tablo] == oluk             # tablo oluğun sağında mı
        kenar = sutun_x[sutun_no[tablo]] + (0 if sagda else GENISLIK)
        yon = -1 if sagda else 1
        y, r, hx = satir_y(tablo, sutun), HAT_RENGI[ust], oluk_x[oluk][ust]
        cizgi([kenar, hx], [y, y], r)
        if cok:
            for d in (-0.32, 0.32):
                cizgi([kenar, kenar + yon * 0.75], [y + d, y], r)
        else:
            cizgi([kenar + yon * 0.45] * 2, [y - 0.3, y + 0.3], r)
        ax.text(kenar + yon * 1.12, y - 0.12, "N" if cok else "1", fontsize=6.2, color=r, ha="center",
                va="bottom", zorder=4)
        hat_ucu.setdefault((oluk, ust), []).append(y)

    ust_cizildi = set()

    def ust_uc(oluk, ust):
        if (oluk, ust) not in ust_cizildi:
            ust_cizildi.add((oluk, ust))
            pk = next(k["ad"] for k in tablolar[ust] if "PK" in k["anahtar"])
            uc(oluk, ust, ust, pk, False)

    for f in iliskiler:
        c, u = sutun_no[f["cocuk"]], sutun_no[f["ust"]]
        if abs(c - u) == 2:                         # orta sütundaki boşluktan geçir
            ustteki = GECIT[f["cocuk"], f["ust"]]
            y = ust_y[ustteki] + yuk[ustteki] + BOSLUK / 2 - 0.1
            ust_uc(1, f["ust"])
            uc(2, f["ust"], f["cocuk"], f["sutun"], not f["tekil"])
            cizgi([oluk_x[1][f["ust"]], oluk_x[2][f["ust"]]], [y, y], HAT_RENGI[f["ust"]])
            hat_ucu[1, f["ust"]].append(y)
            hat_ucu[2, f["ust"]].append(y)
        else:
            oluk = {0: 0, 1: 2, 2: 3}[c] if c == u else max(c, u)
            ust_uc(oluk, f["ust"])
            uc(oluk, f["ust"], f["cocuk"], f["sutun"], not f["tekil"])
    for (oluk, ust), ys in hat_ucu.items():
        hx, r = oluk_x[oluk][ust], HAT_RENGI[ust]
        cizgi([hx, hx], [min(ys), max(ys)], r)
        for y in ys:
            if min(ys) < y < max(ys):               # yalnızca gerçek birleşme noktaları noktalı
                ax.plot([hx], [y], "o", ms=3.6, color=r, zorder=3)

    # --- tablolar
    for t in yerli:
        x0, y0 = sutun_x[sutun_no[t]], ust_y[t]
        ax.add_patch(Rectangle((x0, y0), GENISLIK, yuk[t], fc="white", ec=renk[t], lw=1.2, zorder=5))
        ax.add_patch(Rectangle((x0, y0), GENISLIK, BASLIK - 0.2, fc=renk[t], ec=renk[t], lw=1.2, zorder=6))
        ax.text(x0 + 0.45, y0 + (BASLIK - 0.2) / 2, t, fontsize=10, weight="bold", color="white",
                va="center", zorder=7)
        for k in tablolar[t]:
            y = satir_y(t, k["ad"])
            ax.text(x0 + 0.45, y, k["ad"], fontsize=8.6, va="center", color="#141b24", zorder=7,
                    weight="bold" if "PK" in k["anahtar"] else "normal")
            ax.text(x0 + 8.6, y, k["tip"] + (" (ops.)" if k["bos"] else ""), fontsize=7.2, va="center",
                    color="#5d6875", zorder=7)
            ax.text(x0 + GENISLIK - 0.4, y, ", ".join(sorted(k["anahtar"], key=["PK", "FK", "UQ", "UQ*"].index)),
                    fontsize=7.4, weight="bold", va="center", ha="right", color="#b3261e", zorder=7)

    # --- başlık ve gösterim
    ax.text(0.6, 1.1, "Kalp Dijital İkizi: Varlık İlişki Diyagramı", fontsize=16, weight="bold", va="center",
            color="#141b24")
    ax.text(toplam_x - 0.6, 1.1, f"{len(tablolar)} tablo, {len(iliskiler)} ilişki (PostgreSQL + pgvector)",
            fontsize=9.5, va="center", ha="right", color="#3d4854")
    x = 0.6
    for g, r, _ in GRUPLAR:
        ax.add_patch(Rectangle((x, 2.4), 0.7, 0.7, fc=r, ec=r))
        ax.text(x + 1.0, 2.75, g, fontsize=8.6, va="center", color="#141b24")
        x += 2.4 + len(g) * 0.46
    ax.text(0.6, 4.0, "PK birincil anahtar    FK yabancı anahtar    UQ benzersiz    UQ* birlikte benzersiz    "
            "(ops.) boş olabilir    1 / N ilişkinin iki ucu; çizgi rengi üst tabloyu gösterir",
            fontsize=8.2, va="center", color="#3d4854")

    CIKTI.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(CIKTI, dpi=200, facecolor="white",
                metadata={UST_VERI: json.dumps(sema, ensure_ascii=True, sort_keys=True)})
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--denetle", action="store_true", help="üretme; mevcut diyagramı veri tabanıyla karşılaştır")
    a = ap.parse_args()
    repo = get_repository()
    if not repo.available:
        raise SystemExit(f"PostgreSQL yok: {repo.last_error}")
    sema = sema_oku(repo)
    if not a.denetle:
        ciz(sema)
        print(f"Yazıldı: {CIKTI}")
    f = farklar(diyagramdaki_sema(), sema)
    print("\n".join(f) if f else f"Diyagram veri tabanıyla aynı: {len(sema['tablolar'])} tablo, "
                                 f"{sum(map(len, sema['tablolar'].values()))} sütun, {len(sema['iliskiler'])} ilişki.")
    return 1 if f else 0


if __name__ == "__main__":
    sys.exit(main())
