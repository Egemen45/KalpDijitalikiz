"""pgvector ölçek testi (rapor 2.7 / K-06 / FOG-01/13): 21.8k gerçek + gürültülü sentetik vektörlerle
100 bin ve 1 milyon nokta. Ayrı bir `bench_embedding` tablosu kullanılır (arşivi kirletmez, sonunda silinir).

Ölçülenler: yükleme ve HNSW indeks süresi, tablo+indeks boyutu, kNN (k=10) ve hibrit (cinsiyet + yaş
aralığı filtreli) sorgu gecikmesi p50/p95/p99, kesin (numpy) aramaya göre recall@10.
Sentetik noktalar: gerçek PTB-XL vektörü + N(0, 0.35²) gürültü (rapor 2.7'deki yöntem).

Kullanım: python -m scripts.benchmark_vector [--scales 100000 1000000] [--queries 300]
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
from cardiac_twin.signal_processing import RobustScaler  # noqa: E402


def pct(a, p):
    return round(float(np.percentile(a, p)), 2)


def run_scale(repo, Zall, sex_all, age_all, n, queries, rng, k=10):
    base = len(Zall)
    idx = np.concatenate([np.arange(base), rng.integers(0, base, max(0, n - base))])[:n]
    Z = Zall[idx].copy()
    Z[base:] += rng.normal(0, 0.35, size=(n - base, Z.shape[1])).astype(np.float32)
    sex, age = sex_all[idx], age_all[idx]
    with repo.conn() as c:
        c.execute("DROP TABLE IF EXISTS bench_embedding")
        c.execute(f"CREATE TABLE bench_embedding (id BIGINT PRIMARY KEY, embedding vector({Z.shape[1]}), cinsiyet CHAR(1), yas INT)")
        t0 = time.perf_counter()
        with c.cursor().copy("COPY bench_embedding(id,embedding,cinsiyet,yas) FROM STDIN") as cp:
            for i in range(n):
                cp.write_row((i, vec_literal(Z[i]), sex[i], int(age[i])))
        t1 = time.perf_counter()
        c.execute("SET maintenance_work_mem = '1GB'")
        c.execute("SET max_parallel_maintenance_workers = 7")
        c.execute(f"CREATE INDEX ON bench_embedding USING hnsw (embedding vector_l2_ops) WITH (m={settings.vector.hnsw_m}, ef_construction={settings.vector.hnsw_ef_construction})")
        c.execute("CREATE INDEX ON bench_embedding (cinsiyet, yas)")
        c.execute("ANALYZE bench_embedding")
        t2 = time.perf_counter()
        size_mb = c.execute("SELECT pg_total_relation_size('bench_embedding')/1048576.0").fetchone()[0]
    qi = rng.choice(base, queries, replace=False)
    Q = Zall[qi] + rng.normal(0, 0.1, size=(queries, Z.shape[1])).astype(np.float32)
    res = {"n": n, "load_s": round(t1 - t0, 1), "index_s": round(t2 - t1, 1), "size_mb": round(float(size_mb), 1)}
    for mode in ("knn", "hybrid"):
        lat, rec, exact_ms = [], [], []
        for j, q in enumerate(Q):
            if mode == "knn":
                sql = "SELECT id FROM bench_embedding ORDER BY embedding <-> %s::vector LIMIT %s"
                params = (vec_literal(q), k)
                mask = np.ones(n, bool)
            else:
                s, a0 = ("F" if j % 2 else "M"), 40 + (j % 3) * 10
                sql = ("SELECT id FROM bench_embedding WHERE cinsiyet=%s AND yas BETWEEN %s AND %s "
                       "ORDER BY embedding <-> %s::vector LIMIT %s")
                params = (s, a0, a0 + 20, vec_literal(q), k)
                mask = (sex == s) & (age >= a0) & (age <= a0 + 20)
            with repo.conn() as c:
                t0 = time.perf_counter()
                got = [r[0] for r in c.execute(sql, params).fetchall()]
                lat.append((time.perf_counter() - t0) * 1000)
            t0 = time.perf_counter()
            cand = np.where(mask)[0]
            d = np.linalg.norm(Z[cand] - q, axis=1)
            truth = set(cand[np.argpartition(d, k)[:k]].tolist())
            exact_ms.append((time.perf_counter() - t0) * 1000)
            rec.append(len(truth & set(got)) / k)
        res[mode] = {"p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95), "p99_ms": pct(lat, 99),
                     "recall_at_10": round(float(np.mean(rec)), 4), "exact_numpy_p50_ms": pct(exact_ms, 50)}
    print(json.dumps(res, ensure_ascii=False), flush=True)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scales", nargs="*", type=int, default=[21837, 100000, 1000000])
    ap.add_argument("--queries", type=int, default=300)
    args = ap.parse_args()
    repo = Repository()
    if not repo.connect():
        sys.exit(f"PostgreSQL yok: {repo.last_error}")
    z = np.load(settings.paths.data_dir / "ptbxl_features.npz", allow_pickle=False)
    sc = RobustScaler.from_dict(json.loads((settings.paths.data_dir / "scaler.json").read_text(encoding="utf-8")))
    Zall = sc.transform(z["X"])
    meta = get_dataset_manager().ptbxl_meta().loc[z["ecg_id"]]
    sex = np.where(meta["sex"].to_numpy() == 1, "F", "M")
    age = np.clip(np.nan_to_num(meta["age"].to_numpy(), nan=60), 0, 90).astype(int)
    rng = np.random.default_rng(0)
    out = {"hnsw": {"m": settings.vector.hnsw_m, "ef_construction": settings.vector.hnsw_ef_construction,
                    "ef_search": settings.vector.hnsw_ef_search, "iterative_scan": "relaxed_order"},
           "dim": int(Zall.shape[1]), "results": []}
    for n in args.scales:
        out["results"].append(run_scale(repo, Zall, sex, age, n, args.queries, rng))
    with repo.conn() as c:
        c.execute("DROP TABLE IF EXISTS bench_embedding")
    (settings.paths.data_dir / "benchmark_vector.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
