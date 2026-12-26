"""Benzer vaka arşivinin kurulumu ve kalibrasyonu (Senaryo 2: veri yükleme, vektör üretimi, indeksleme).

1. Şema (PostgreSQL + pgvector) oluşturulur.
2. Tanı listesi (scp_statements), PTB-XL hastaları (sentetik ad), kayıtlar (yalnızca dosya yolu), kayıt-tanı
   ilişkileri, referans parçalar (türetilmiş ölçümler) ve 28 boyutlu ölçeklenmiş vektörler COPY ile yüklenir.
3. HNSW indeksi oluşturulur.
4. Kalibrasyon (rapor 2.5: başarı oranı yalnızca PTB-XL test katları üzerinden):
   sorgu = kat 9–10, arşiv = kat 1–8, aynı hasta hariç. Kesin (numpy) kNN ile
   - en yakın komşu benzerlik dağılımı -> "yeterince benzer örnek yok" eşiği (5. yüzdelik)
   - üst sınıf etiket uyumu (precision@k, top-1 isabet) ve rastgele taban çizgisi
   pgvector varsa: aynı sorgular HNSW ile -> recall@k ve gecikme.

Kullanım: python -m scripts.build_archive [--skip-db] [--calibration-only]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cardiac_twin.config import settings  # noqa: E402
from cardiac_twin.dataset_manager import get_dataset_manager  # noqa: E402
from cardiac_twin.repository import Repository, vec_literal  # noqa: E402
from cardiac_twin.signal_processing import RobustScaler, similarity_from_distance  # noqa: E402
from cardiac_twin.synthetic_names import synthetic_identity  # noqa: E402
from cardiac_twin.vector_search import CRITICAL_SUPERCLASSES  # noqa: E402

D = settings.paths.data_dir


def load():
    z = dict(np.load(D / "ptbxl_features.npz", allow_pickle=False))
    scaler = RobustScaler.from_dict(json.loads((D / "scaler.json").read_text(encoding="utf-8")))
    meta = get_dataset_manager().ptbxl_meta()
    # PTB-XL 1.0.2+ sürümlerinde mükerrer kayıtlar çıkarıldı; öznitelik tablosunda kalanlar arşive
    # alınmaz (vector_search.py'deki bellek içi yedekle aynı kural, iki arka uç aynı kayıtları arar).
    keep = np.isin(z["ecg_id"], meta.index.to_numpy())
    if not keep.all():
        print(f"PTB-XL: {int((~keep).sum())} kayıt güncel meta veride yok, arşive alınmadı")
        for k in ("ecg_id", "X", "rhythm", "beats"):
            z[k] = z[k][keep]
    meta = meta.loc[z["ecg_id"]]
    return z, scaler.transform(z["X"]), meta


def ingest(repo: Repository, z, Z, meta):
    dm = get_dataset_manager()
    scp = dm.scp_statements()
    t0 = time.perf_counter()
    repo.init_schema(with_index=False)
    with repo.conn() as c:
        c.execute("DELETE FROM kaynak_hasta WHERE veri_seti='PTB-XL'")   # ON DELETE CASCADE (VTG-16)
        c.execute("DELETE FROM tani WHERE kaynak='PTB-XL scp_statements'")
        # tanılar (VTG-15)
        with c.cursor().copy("COPY tani(tani_kodu,aciklama,sinif,kritik,kaynak) FROM STDIN") as cp:
            for code, r in scp.iterrows():
                cls = r["diagnostic_class"] if isinstance(r["diagnostic_class"], str) else ("RHYTHM" if r["rhythm"] == 1 else "FORM")
                cp.write_row((code, r["description"], cls, cls in CRITICAL_SUPERCLASSES, "PTB-XL scp_statements"))
        # hastalar
        pats = meta.drop_duplicates("patient_id")
        with c.cursor().copy("COPY kaynak_hasta(veri_seti,kaynak_kod,sentetik_ad,sentetik_soyad,yas,yas_ust_sinir,cinsiyet,boy_cm,kilo_kg) FROM STDIN") as cp:
            for _, r in pats.iterrows():
                sex = "F" if r["sex"] == 1 else "M"
                fn, ln = synthetic_identity(f"PTB-XL:{int(r['patient_id'])}", sex)
                age = r["age"]
                capped = bool(age > 89)            # PTB-XL: >89 yaş anonimleştirme (300)
                age = 90 if capped else (int(age) if np.isfinite(age) else 0)
                h = r["height"] if np.isfinite(r["height"]) and 30 <= r["height"] <= 250 else None
                w = r["weight"] if np.isfinite(r["weight"]) and 2 <= r["weight"] <= 350 else None
                cp.write_row(("PTB-XL", str(int(r["patient_id"])), fn, ln, age, capped, sex, h, w))
        pid = dict(c.execute("SELECT kaynak_kod, hasta_id FROM kaynak_hasta WHERE veri_seti='PTB-XL'").fetchall())
        # kayıtlar (VTG-13/14: dosya yolu)
        with c.cursor().copy("COPY ekg_kayit(hasta_id,veri_seti,kaynak_kayit_kodu,dosya_yolu,kayit_zamani,sure_sn,ornekleme_hz,kanal_sayisi,strat_fold) FROM STDIN") as cp:
            for eid, r in meta.iterrows():
                cp.write_row((pid[str(int(r["patient_id"]))], "PTB-XL", str(eid), str(settings.paths.ptbxl / r["filename_hr"]),
                              r["recording_date"], 10.0, 500.0, 12, int(r["strat_fold"])))
        kid = {int(k): v for k, v in c.execute("SELECT kaynak_kayit_kodu, kayit_id FROM ekg_kayit WHERE veri_seti='PTB-XL'").fetchall()}
        valid = set(scp.index)
        with c.cursor().copy("COPY kayit_tani(kayit_id,tani_kodu,olasilik) FROM STDIN") as cp:
            for eid, r in meta.iterrows():
                for code, p in r["scp_codes"].items():
                    if code in valid:
                        cp.write_row((kid[eid], code, float(p)))
        # referans parçalar (türetilmiş ölçümler; ham sinyal yok – VTG-17)
        X = z["X"]
        names = list(z["feature_names"])
        fi = {n: names.index(n) for n in names}

        def f(i, n):
            v = X[i, fi[n]]
            return float(v) if np.isfinite(v) else None
        with c.cursor().copy("COPY ekg_parca(kayit_id,kaynak_tur,baslangic_sn,sure_sn,hr_bpm,rr_median_ms,sdnn_ms,rmssd_ms,qrs_ms,qt_ms,qtcf_ms,st_ii_mv,st_v2_mv,st_v5_mv,vuru_sayisi,ritim_kodu) FROM STDIN") as cp:
            for i, eid in enumerate(z["ecg_id"]):
                cp.write_row((kid[int(eid)], "referans", 0.0, 10.0, f(i, "hr_mean_bpm"), f(i, "rr_median_ms"), f(i, "sdnn_ms"),
                              f(i, "rmssd_ms"), f(i, "qrs_ms"), f(i, "qt_ms"), f(i, "qtcf_ms"), f(i, "st_II"), f(i, "st_V2"),
                              f(i, "st_V5"), int(z["beats"][i]), str(z["rhythm"][i])))
        parca = {k: v for k, v in c.execute(
            "SELECT p.kayit_id, p.parca_id FROM ekg_parca p JOIN ekg_kayit k USING(kayit_id) WHERE k.veri_seti='PTB-XL'").fetchall()}
        with c.cursor().copy("COPY sinyal_embedding(parca_id,embedding,veri_seti,hasta_id,yas,cinsiyet,ust_siniflar,ritimler,kritik,strat_fold,yontem,yontem_surumu) FROM STDIN") as cp:
            for i, eid in enumerate(z["ecg_id"]):
                r = meta.loc[int(eid)]
                sup = list(r["superclasses"])
                age = r["age"]
                cp.write_row((parca[kid[int(eid)]], vec_literal(Z[i]), "PTB-XL", pid[str(int(r["patient_id"]))],
                              90 if age > 89 else (int(age) if np.isfinite(age) else None), "F" if r["sex"] == 1 else "M",
                              sup, list(r["rhythms"]), bool(set(sup) & CRITICAL_SUPERCLASSES), int(r["strat_fold"]),
                              settings.vector.method_name, settings.vector.method_version))
        t1 = time.perf_counter()
        print(f"  yükleme {t1 - t0:.1f} sn; HNSW indeksi oluşturuluyor...")
        c.execute("DROP INDEX IF EXISTS ix_emb_hnsw")
        c.execute("SET maintenance_work_mem = '512MB'")
        from cardiac_twin.repository import HNSW_SQL
        c.execute(HNSW_SQL)
        c.execute("ANALYZE")
        t2 = time.perf_counter()
        n = c.execute("SELECT count(*) FROM sinyal_embedding WHERE veri_seti='PTB-XL'").fetchone()[0]
        c.execute("INSERT INTO denetim_kaydi(islem,detay) VALUES ('arsiv_yukleme', %s::jsonb)",
                  (json.dumps({"kayit": int(n), "yukleme_sn": round(t1 - t0, 1), "indeks_sn": round(t2 - t1, 1),
                               "yontem": settings.vector.method_name, "surum": settings.vector.method_version}),))
    print(f"  {n} vektör, indeks {t2 - t1:.1f} sn")
    return {"vectors": int(n), "load_s": round(t1 - t0, 1), "index_s": round(t2 - t1, 1)}


def calibrate(Z, meta, repo: Repository | None, k=10):
    fold = meta["strat_fold"].to_numpy()
    pat = meta["patient_id"].to_numpy()
    sup = meta["superclasses"].tolist()
    idx_db = np.where(fold <= 8)[0]
    qs = np.where(fold >= 9)[0]
    top1, prec, hit1, maj = [], [], [], []
    exact_ids = {}
    for q in qs:
        d = np.linalg.norm(Z[idx_db] - Z[q], axis=1)
        d[pat[idx_db] == pat[q]] = np.inf          # VTG-26: aynı hasta hariç
        o = np.argsort(d)[:k]
        exact_ids[q] = set(idx_db[o].tolist())
        top1.append(similarity_from_distance(d[o[0]]))
        if sup[q]:
            qs_ = set(sup[q])
            nb = [set(sup[idx_db[i]]) for i in o]
            prec.append(np.mean([bool(qs_ & s) for s in nb]))
            hit1.append(bool(qs_ & nb[0]))
            cnt = {}
            for s in nb:
                for c in s:
                    cnt[c] = cnt.get(c, 0) + 1
            maj.append(bool(cnt) and max(cnt, key=cnt.get) in qs_)
    top1 = np.array(top1)
    # rastgele taban çizgisi: rastgele bir arşiv kaydının etiket paylaşma olasılığı
    rng = np.random.default_rng(0)
    rnd = []
    for q in qs[:2000]:
        if sup[q]:
            j = rng.choice(idx_db, 10)
            rnd.append(np.mean([bool(set(sup[q]) & set(sup[i])) for i in j]))
    thr = float(np.percentile(top1, 5))
    out = {
        "queries": int(len(qs)), "archive": int(len(idx_db)), "k": k,
        "top1_similarity_percentiles": {p: round(float(np.percentile(top1, p)), 4) for p in (1, 5, 25, 50, 75, 95)},
        "low_similarity_threshold": round(thr, 4),
        "threshold_rule": "PTB-XL test katlarında en yakın komşu benzerliğinin 5. yüzdeliği",
        "superclass_precision_at_k": round(float(np.mean(prec)), 4),
        "superclass_top1_hit_rate": round(float(np.mean(hit1)), 4),
        "superclass_majority_vote_hit_rate": round(float(np.mean(maj)), 4),
        "random_baseline_precision": round(float(np.mean(rnd)), 4),
    }
    if repo is not None and repo.available:
        lat, rec = [], []
        hasta = {}
        with repo.conn() as c:
            hasta = dict(c.execute("SELECT kaynak_kod, hasta_id FROM kaynak_hasta WHERE veri_seti='PTB-XL'").fetchall())
        eid_index = {int(e): i for i, e in enumerate(meta.index)}
        for q in qs[:1000]:
            t0 = time.perf_counter()
            rows = repo.search_archive(Z[q], k=k, exclude_hasta_id=hasta[str(int(pat[q]))], max_fold=8)
            lat.append((time.perf_counter() - t0) * 1000)
            got = {eid_index[int(r["ecg_id"])] for r in rows}
            rec.append(len(got & exact_ids[q]) / k)
        out["pgvector_hnsw"] = {"queries": len(lat), "recall_at_k": round(float(np.mean(rec)), 4),
                                "latency_ms_p50": round(float(np.percentile(lat, 50)), 2),
                                "latency_ms_p95": round(float(np.percentile(lat, 95)), 2),
                                "note": "Filtreli hibrit sorgu (aynı hasta hariç + kat<=8) + ilişkisel JOIN dahil"}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-db", action="store_true")
    ap.add_argument("--calibration-only", action="store_true")
    args = ap.parse_args()
    z, Z, meta = load()
    repo = None
    result = {}
    if not args.skip_db:
        repo = Repository()
        if not repo.connect():
            print("PostgreSQL kullanılamıyor:", repo.last_error)
            repo = None
        elif not args.calibration_only:
            result["ingest"] = ingest(repo, z, Z, meta)
    print("Kalibrasyon...")
    result["calibration"] = calibrate(Z, meta, repo)
    cal = dict(result["calibration"])
    (D / "vector_calibration.json").write_text(json.dumps(cal, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
