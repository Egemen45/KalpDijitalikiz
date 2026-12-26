"""PostgreSQL + pgvector erişim katmanı (ilişkisel + vektör veri tabanı tek sistemde).

* İlişkisel tablolar raporun ER varlıklarını izler (KaynakHasta, EKG_Kayit, Tani, EKG_Parca,
  DijitalIkiz, Uyari, DenetimKaydi).
* Vektörler `sinyal_embedding` tablosunda `vector(28)` olarak, `ekg_parca` ile AYNI kimlikle
  (parca_id, VTG-06) tutulur. HNSW indeksi (vector_l2_ops) ile benzerlik araması yapılır (VTG-04);
  tanı ve veri seti ayrı filtre alanlarıdır (VTG-05); hibrit arama = vektör + SQL filtreleri (FG-17).
* Ham dalga biçimi HİÇBİR tabloya yazılmaz (FOG-17, VTG-14); yalnızca dosya yolu ve türetilmiş ölçümler.
* Canlı akıştan gelen yazımlar arka plan iş parçacığında kuyruklanır; veri tabanı erişilemezse
  sistem çalışmaya devam eder (yalnızca kalıcılık devre dışı kalır, loglanır).
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .config import settings

log = logging.getLogger(__name__)

try:
    import psycopg
    from psycopg.types.json import Jsonb
except ImportError:  # pragma: no cover
    psycopg = None

DIM = settings.vector.dim

SQL_DIR = Path(__file__).resolve().parent / "sql"

# Şema, saklı yordam ve tetikleyiciler ayrı .sql dosyalarındadır (ders teslimi için kod gösterimi
# doğrudan bu dosyalardan alınır). Sıra önemlidir: fonksiyonlar tablolardan, tetikleyiciler
# fonksiyonlardan sonra gelir.
SQL_FILES = ("01_cekirdek.sql", "02_ilac.sql", "03_kullanici.sql", "04_fonksiyon.sql",
             "05_tetikleyici.sql", "06_sorgu.sql")


def load_sql(name: str) -> str:
    """sql/<name> dosyasını okur ve __DIM__ yer tutucusunu vektör boyutuyla değiştirir."""
    return (SQL_DIR / name).read_text(encoding="utf-8").replace("__DIM__", str(DIM))


HNSW_SQL = f"""
CREATE INDEX IF NOT EXISTS ix_emb_hnsw ON sinyal_embedding
USING hnsw (embedding vector_l2_ops) WITH (m = {settings.vector.hnsw_m}, ef_construction = {settings.vector.hnsw_ef_construction});
"""


def vec_literal(v) -> str:
    return "[" + ",".join(f"{float(x):.5f}" for x in v) + "]"


class Repository:
    def __init__(self):
        self.cfg = settings.db
        self.available = False
        self.last_error = None
        self._local = threading.local()
        self._q: queue.Queue = queue.Queue(maxsize=5000)
        self._writer = None
        self.write_count = 0
        self.write_errors = 0
        self.write_latency_ms = []

    # ------------------------------------------------------------------ bağlantı
    def connect(self) -> bool:
        if not self.cfg.enabled or psycopg is None:
            self.last_error = "devre dışı"
            return False
        try:
            with self.conn() as c:
                c.execute("SELECT 1 FROM pg_extension WHERE extname='vector'").fetchone()
            self.available = True
            self._semayi_dogrula()
            if self._writer is None:
                self._writer = threading.Thread(target=self._writer_loop, name="db-writer", daemon=True)
                self._writer.start()
            log.info("PostgreSQL bağlantısı hazır (%s@%s/%s)", self.cfg.user, self.cfg.host, self.cfg.database)
        except Exception as e:  # noqa: BLE001
            self.available = False
            self.last_error = f"{type(e).__name__}: {str(e).splitlines()[0]}"
            log.warning("PostgreSQL kullanılamıyor, kalıcılık devre dışı: %s", self.last_error)
        return self.available

    def _new_conn(self):
        c = psycopg.connect(self.cfg.dsn(), autocommit=True)
        c.execute(f"SET hnsw.ef_search = {settings.vector.hnsw_ef_search}")
        c.execute("SET hnsw.iterative_scan = relaxed_order")   # filtreli HNSW aramasında yeterli sonuç
        return c

    @contextmanager
    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None or c.closed:
            c = self._new_conn()
            self._local.c = c
        try:
            yield c
        except psycopg.OperationalError:
            try:
                c.close()
            finally:
                self._local.c = None
            raise

    def init_schema(self, with_index: bool = True, files: tuple = SQL_FILES):
        """Tabloları, saklı yordamları, tetikleyicileri ve sorgu nesnelerini kurar (idempotent)."""
        with self.conn() as c:
            for name in files:
                try:
                    c.execute(load_sql(name))
                except Exception as e:  # noqa: BLE001
                    log.error("Şema dosyası yüklenemedi: %s (%s)", name, e)
                    raise
            if with_index:
                c.execute(HNSW_SQL)
        log.info("Şema hazır: %s", ", ".join(files))

    def db_nesneleri(self) -> dict:
        """Kurulu saklı yordam / tetikleyici / görünüm envanteri (doğrulama ve arayüz için)."""
        with self.conn() as c:
            yordam = [r[0] for r in c.execute(
                """SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                   WHERE n.nspname='public' AND (p.proname LIKE 'sp\\_%' OR p.proname LIKE 'fn\\_%'
                         OR p.proname LIKE 'trgf\\_%') ORDER BY 1""").fetchall()]
            trig = [{"ad": r[0], "tablo": r[1]} for r in c.execute(
                """SELECT t.tgname, c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                   WHERE NOT t.tgisinternal ORDER BY 1""").fetchall()]
            gorunum = [r[0] for r in c.execute(
                "SELECT viewname FROM pg_views WHERE schemaname='public' ORDER BY 1").fetchall()]
        return {"saklı_yordamlar": yordam, "tetikleyiciler": trig, "görünümler": gorunum}

    def nesne_tanimi(self, ad: str, tur: str) -> str | None:
        """Bir görünümün/fonksiyonun SQL tanımını veri tabanından okur (sorgu demosunda gösterilir)."""
        with self.conn() as c:
            if tur == "gorunum":
                r = c.execute("SELECT pg_get_viewdef(to_regclass(%s), true)", (ad,)).fetchone()
            else:
                r = c.execute("SELECT pg_get_functiondef(to_regproc(%s)::oid)", (ad,)).fetchone()
        return r[0] if r and r[0] else None

    # ------------------------------------------------------------------ arka plan yazıcı
    def submit(self, fn_name: str, *args):
        if not self.available:
            return
        try:
            self._q.put_nowait((fn_name, args))
        except queue.Full:
            self.write_errors += 1
            log.error("DB yazma kuyruğu dolu; kayıt düşürüldü (%s)", fn_name)

    def _writer_loop(self):
        while True:
            fn_name, args = self._q.get()
            t0 = time.perf_counter()
            try:
                getattr(self, fn_name)(*args)
                self.write_count += 1
            except Exception as e:  # noqa: BLE001
                self.write_errors += 1
                log.exception("DB yazma hatası (%s): %s", fn_name, e)
            self.write_latency_ms.append((time.perf_counter() - t0) * 1000)
            self.write_latency_ms = self.write_latency_ms[-500:]

    def queue_depth(self) -> int:
        return self._q.qsize()

    def flush(self, timeout=10.0):
        t0 = time.time()
        while self._q.qsize() and time.time() - t0 < timeout:
            time.sleep(0.05)

    # ------------------------------------------------------------------ INCART / oturum
    def ensure_incart_record(self, rec, synthetic_first, synthetic_last) -> tuple[int, int]:
        with self.conn() as c:
            hid = c.execute(
                """INSERT INTO kaynak_hasta(veri_seti,kaynak_kod,sentetik_ad,sentetik_soyad,yas,cinsiyet)
                   VALUES ('INCART',%s,%s,%s,%s,%s)
                   ON CONFLICT (veri_seti,kaynak_kod) DO UPDATE SET sentetik_ad=EXCLUDED.sentetik_ad
                   RETURNING hasta_id""",
                (rec.patient_code, synthetic_first, synthetic_last, rec.age, rec.sex)).fetchone()[0]
            kid = c.execute(
                """INSERT INTO ekg_kayit(hasta_id,veri_seti,kaynak_kayit_kodu,dosya_yolu,sure_sn,ornekleme_hz,kanal_sayisi,notlar)
                   VALUES (%s,'INCART',%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (veri_seti,kaynak_kayit_kodu) DO UPDATE SET notlar=EXCLUDED.notlar
                   RETURNING kayit_id""",
                (hid, rec.record_id, rec.path, rec.duration_s, rec.fs, len(rec.leads), rec.notes)).fetchone()[0]
        return hid, kid

    def create_session(self, hasta_id: int, kayit_id: int, start_s: float) -> int:
        with self.conn() as c:
            oid = c.execute("INSERT INTO izlem_oturumu(hasta_id,kayit_id,baslangic_sn) VALUES (%s,%s,%s) RETURNING oturum_id",
                            (hasta_id, kayit_id, start_s)).fetchone()[0]
            c.execute("INSERT INTO denetim_kaydi(islem,detay) VALUES ('oturum_baslat', %s)",
                      (Jsonb({"oturum_id": oid, "kayit_id": kayit_id, "baslangic_sn": start_s}),))
        return oid

    def close_session(self, oturum_id: int):
        with self.conn() as c:
            c.execute("UPDATE izlem_oturumu SET bitis=now() WHERE oturum_id=%s", (oturum_id,))

    def audit(self, islem: str, detay: dict | None = None, kullanici: str = "sistem"):
        with self.conn() as c:
            c.execute("INSERT INTO denetim_kaydi(kullanici,islem,detay) VALUES (%s,%s,%s)",
                      (kullanici, islem, Jsonb(detay or {})))

    def insert_live_segment(self, kayit_id, oturum_id, hasta_id, start_s, dur_s, meas: dict, rhythm: dict,
                            vec: np.ndarray, age, sex) -> int:
        """Canlı parça: türetilmiş ölçümler + vektör (ham sinyal yok). parca_id döner (senkron).

        Yazma işi `sp_canli_parca_kaydet` saklı yordamıyla yapılır: parça ve vektörü tek işlemde
        yazılır (K-05, VTG-06), hata hâlinde ikisi de geri alınır ve yordam Türkçe mesaj üretir.
        QTcF güvenli sınırı aşıyorsa `trg_parca_qt_uyari` tetikleyicisi uyarıyı kendisi ekler (VTG-24).
        """
        olcum = {k: (None if v is None or not np.isfinite(v) else float(v))
                 for k, v in meas.items() if isinstance(v, (int, float, np.floating, np.integer))}
        ritim = {"code": rhythm.get("code"), "v_count": rhythm.get("v_count")}
        with self.conn() as c:
            pid = c.execute(
                """SELECT sp_canli_parca_kaydet(%s::int,%s::int,%s::int,%s::real,%s::real,%s::jsonb,%s::jsonb,
                          %s::vector,%s::int,%s::char(1),%s::text,%s::text)""",
                (kayit_id, oturum_id, hasta_id, start_s, dur_s, Jsonb(olcum), Jsonb(ritim),
                 vec_literal(vec), age, sex, settings.vector.method_name,
                 settings.vector.method_version)).fetchone()[0]
        return pid

    def upsert_twin(self, oturum_id, hasta_id, surum, durum: dict):
        with self.conn() as c:
            c.execute("""INSERT INTO dijital_ikiz(oturum_id,hasta_id,surum,durum) VALUES (%s,%s,%s,%s)
                         ON CONFLICT (oturum_id) DO UPDATE SET surum=EXCLUDED.surum, durum=EXCLUDED.durum, son_guncelleme=now()""",
                      (oturum_id, hasta_id, surum, Jsonb(durum)))

    def insert_alert(self, oturum_id, hasta_id, parca_id, sim_t, tur, kaynak, onem, neden, skor, benzerlik):
        with self.conn() as c:
            c.execute("""INSERT INTO uyari(oturum_id,hasta_id,parca_id,sim_zamani_sn,tur,kaynak,onem,neden,skor,benzerlik)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (oturum_id, hasta_id, parca_id, sim_t, tur, kaynak, onem, neden, skor, benzerlik))

    # ------------------------------------------------------------------ vektör arama
    def search_archive(self, vec: np.ndarray, k: int = 10, sex: str | None = None, age_min: int | None = None,
                       age_max: int | None = None, superclass: str | None = None,
                       exclude_hasta_id: int | None = None, max_fold: int | None = None) -> list[dict]:
        """Hibrit arama (FG-15/16/17): PTB-XL arşivinde L2 kNN + SQL filtreleri, ilişkisel bilgi JOIN ile (VTG-03)."""
        where = ["e.veri_seti = 'PTB-XL'"]
        params: list = [vec_literal(vec)]
        if sex:
            where.append("e.cinsiyet = %s"); params.append(sex)
        if age_min is not None:
            where.append("e.yas >= %s"); params.append(age_min)
        if age_max is not None:
            where.append("e.yas <= %s"); params.append(age_max)
        if superclass:
            where.append("%s = ANY(e.ust_siniflar)"); params.append(superclass)
        if exclude_hasta_id is not None:   # VTG-26
            where.append("e.hasta_id <> %s"); params.append(exclude_hasta_id)
        if max_fold is not None:
            where.append("e.strat_fold <= %s"); params.append(max_fold)
        params.append(k)
        sql = f"""
            WITH nn AS (
              SELECT e.parca_id, e.hasta_id, e.yas, e.cinsiyet, e.ust_siniflar, e.ritimler, e.kritik, e.strat_fold,
                     e.embedding <-> %s::vector AS dist
              FROM sinyal_embedding e WHERE {' AND '.join(where)}
              ORDER BY dist LIMIT %s)
            SELECT nn.*, k.kaynak_kayit_kodu, h.sentetik_ad, h.sentetik_soyad,
                   (SELECT string_agg(kt.tani_kodu || ':' || COALESCE(kt.olasilik::int::text,''), ',' ORDER BY kt.olasilik DESC)
                      FROM kayit_tani kt WHERE kt.kayit_id = p.kayit_id) AS tanilar
            FROM nn JOIN ekg_parca p ON p.parca_id = nn.parca_id
                    JOIN ekg_kayit k ON k.kayit_id = p.kayit_id
                    JOIN kaynak_hasta h ON h.hasta_id = nn.hasta_id
            ORDER BY nn.dist"""
        with self.conn() as c:
            rows = c.execute(sql, params).fetchall()   # parametre sırası: vektör, filtreler, k
        keys = ["parca_id", "hasta_id", "yas", "cinsiyet", "ust_siniflar", "ritimler", "kritik", "strat_fold", "dist",
                "ecg_id", "sentetik_ad", "sentetik_soyad", "tanilar"]
        return [dict(zip(keys, r)) for r in rows]

    def search_session_history(self, vec: np.ndarray, oturum_id: int, exclude_parca_id: int | None, k: int = 3):
        """Aynı ikizin önceki parçalarına en yakın komşular (öz-yenilik / örüntü değişimi)."""
        with self.conn() as c:
            rows = c.execute(
                """SELECT e.parca_id, p.baslangic_sn, e.embedding <-> %s::vector AS dist, p.ritim_kodu
                   FROM sinyal_embedding e JOIN ekg_parca p ON p.parca_id=e.parca_id
                   WHERE e.oturum_id = %s AND e.parca_id <> %s ORDER BY dist LIMIT %s""",
                (vec_literal(vec), oturum_id, exclude_parca_id or -1, k)).fetchall()
        return [{"parca_id": r[0], "baslangic_sn": r[1], "dist": r[2], "ritim_kodu": r[3]} for r in rows]

    def archive_count(self) -> int:
        with self.conn() as c:
            return c.execute("SELECT count(*) FROM sinyal_embedding WHERE veri_seti='PTB-XL'").fetchone()[0]

    def session_history(self, oturum_id: int) -> list[dict]:
        """VTG-18: türetilmiş ölçümler üzerinden geriye dönük görüntüleme."""
        with self.conn() as c:
            rows = c.execute("""SELECT parca_id, baslangic_sn, hr_bpm, qrs_ms, qtcf_ms, ritim_kodu, v_sayisi
                                FROM ekg_parca WHERE oturum_id=%s ORDER BY baslangic_sn""", (oturum_id,)).fetchall()
        return [dict(zip(["parca_id", "baslangic_sn", "hr_bpm", "qrs_ms", "qtcf_ms", "ritim_kodu", "v_sayisi"], r)) for r in rows]

    def alerts(self, oturum_id: int) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""SELECT uyari_id, sim_zamani_sn, olusma_zamani, tur, kaynak, onem, neden, skor, benzerlik
                                FROM uyari WHERE oturum_id=%s ORDER BY uyari_id""", (oturum_id,)).fetchall()
        k = ["uyari_id", "sim_zamani_sn", "olusma_zamani", "tur", "kaynak", "onem", "neden", "skor", "benzerlik"]
        return [dict(zip(k, r)) for r in rows]


    # ------------------------------------------------------------------ şema bakımı
    def _semayi_dogrula(self):
        """Saklı yordam / tetikleyici eksikse şemayı sessizce tamamlar (eski veri tabanları için)."""
        try:
            with self.conn() as c:
                eksik = c.execute(
                    """SELECT to_regproc('sp_canli_parca_kaydet') IS NULL
                           OR to_regclass('ilac_senaryosu') IS NULL
                           OR to_regclass('kullanici') IS NULL
                           OR to_regproc('sp_google_giris') IS NULL
                           OR to_regproc('sp_google_hesap_ac') IS NULL
                           OR NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='trg_parca_qt_uyari')
                           OR NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='trg_ayar_dogrula')"""
                ).fetchone()[0]
            if eksik:
                log.info("Veri tabanında yeni nesneler eksik; şema tamamlanıyor...")
                self.init_schema(with_index=False)
        except Exception as e:  # noqa: BLE001  – şema tamamlanamazsa sistem çalışmaya devam eder
            log.warning("Şema doğrulaması yapılamadı: %s", e)

    # ------------------------------------------------------------------ ilaç ve senaryo (VTG-19…23)
    def ilaclari_yukle(self, ozet: dict) -> dict:
        """drug_effects tablosunu (ECGRDVQ'dan üretilmiş) `ilac` + `ilac_etki` tablolarına yazar."""
        n_ilac = n_etki = 0
        with self.conn() as c, c.transaction():
            for kod, d in ozet["drugs"].items():
                c.execute(
                    """INSERT INTO ilac(ilac_kodu,ad,kaynak_ad,doz,not_metni,kaynak_calisma,yontem,
                                        tablo_surumu,gonullu_sayisi,guncelleme)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
                       ON CONFLICT (ilac_kodu) DO UPDATE SET ad=EXCLUDED.ad, doz=EXCLUDED.doz,
                           not_metni=EXCLUDED.not_metni, kaynak_calisma=EXCLUDED.kaynak_calisma,
                           yontem=EXCLUDED.yontem, tablo_surumu=EXCLUDED.tablo_surumu,
                           gonullu_sayisi=EXCLUDED.gonullu_sayisi, guncelleme=now()""",
                    (kod, d["name"], d.get("source_name"), d.get("dose"), d.get("note"),
                     ozet.get("source", "ECGRDVQ"), ozet.get("method", ""), ozet.get("version", "1.0.0"),
                     ozet.get("subjects")))
                n_ilac += 1
                c.execute("DELETE FROM ilac_etki WHERE ilac_kodu=%s", (kod,))
                for p in d["points"]:
                    c.execute(
                        """INSERT INTO ilac_etki(ilac_kodu,saat,ddqtcf_ms,ddqtcf_sd_ms,ddhr_bpm,ddhr_sd_bpm,
                                                 dqtcf_ms,gonullu_sayisi) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (kod, p["h"], p["ddqtcf_ms"], p.get("ddqtcf_sd"), p["ddhr_bpm"], p.get("ddhr_sd"),
                         p.get("dqtcf_ms"), p.get("n")))
                    n_etki += 1
            c.execute("INSERT INTO denetim_kaydi(islem,detay) VALUES ('ilac_tablosu_yukle',%s)",
                      (Jsonb({"ilac": n_ilac, "etki_noktasi": n_etki, "kaynak": ozet.get("source")}),))
        return {"ilac": n_ilac, "etki_noktasi": n_etki}

    def ilac_etki_tablosu(self) -> dict | None:
        """`ilac` + `ilac_etki` tablolarını drug_effects biçiminde okur (içe aktarmadan sonra kullanılır).

        Böylece arayüzden içe aktarılan tablo gerçekten simülasyonu besler: dosya değil veri tabanı
        kaynak olur (FG-07/31/34). İlaç tablosu boşsa None döner ve çağıran dosya önbelleğinde kalır.
        """
        with self.conn() as c:
            ilaclar = c.execute(
                """SELECT ilac_kodu, ad, kaynak_ad, doz, not_metni, kaynak_calisma, yontem,
                          tablo_surumu, gonullu_sayisi FROM ilac ORDER BY ilac_kodu""").fetchall()
            if not ilaclar:
                return None
            etkiler = c.execute(
                """SELECT ilac_kodu, saat, ddqtcf_ms, ddqtcf_sd_ms, ddhr_bpm, ddhr_sd_bpm,
                          dqtcf_ms, gonullu_sayisi FROM ilac_etki ORDER BY ilac_kodu, saat""").fetchall()
        noktalar: dict[str, list[dict]] = {}
        for kod, saat, dd, dsd, dhr, hsd, dq, n in etkiler:
            noktalar.setdefault(kod, []).append(
                {"h": float(saat), "ddqtcf_ms": float(dd), "ddqtcf_sd": float(dsd or 0),
                 "ddhr_bpm": float(dhr or 0), "ddhr_sd": float(hsd or 0),
                 "dqtcf_ms": None if dq is None else float(dq), "n": int(n or 0)})
        out = {"version": "db", "source": "veri tabanı (ilac / ilac_etki tabloları)", "method": "",
               "subjects": None, "drugs": {}}
        for kod, ad, kaynak_ad, doz, notu, calisma, yontem, surum, gonullu in ilaclar:
            p = noktalar.get(kod)
            if not p:
                continue
            tepe = max(p, key=lambda x: x["ddqtcf_ms"])
            out["drugs"][kod] = {"name": ad, "source_name": kaynak_ad, "note": notu, "dose": doz,
                                 "peak_ddqtcf_ms": tepe["ddqtcf_ms"], "peak_h": tepe["h"], "points": p}
            out["version"], out["method"], out["subjects"] = surum or "db", yontem or "", gonullu
            if calisma:
                out["source"] = f"{calisma} (veri tabanındaki ilac/ilac_etki tablolarından)"
        return out if out["drugs"] else None

    def ilaclar(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                """SELECT i.ilac_kodu, i.ad, i.doz, i.kaynak_calisma, i.gonullu_sayisi,
                          max(e.ddqtcf_ms) AS tepe_ddqtcf, count(e.*) AS nokta
                   FROM ilac i LEFT JOIN ilac_etki e USING (ilac_kodu)
                   GROUP BY 1,2,3,4,5 ORDER BY tepe_ddqtcf DESC NULLS LAST""").fetchall()
        k = ["ilac_kodu", "ad", "doz", "kaynak_calisma", "gonullu_sayisi", "tepe_ddqtcf_ms", "nokta"]
        return [dict(zip(k, r)) for r in rows]

    def senaryo_baslat(self, kod, oturum_id, hasta_id, kayit_id, ilac, t_rec, sikistirma,
                       bazal: dict, parametreler: dict) -> int | None:
        with self.conn() as c:
            return c.execute(
                """SELECT sp_senaryo_baslat(%s::text,%s::int,%s::int,%s::int,%s::text,%s::real,%s::real,
                                            %s::real,%s::real,%s::int[],%s::jsonb)""",
                (kod, oturum_id, hasta_id, kayit_id, ilac, t_rec, sikistirma,
                 bazal.get("qtcf_ms"), bazal.get("hr_bpm"), [int(i) for i in bazal.get("segments", [])],
                 Jsonb(parametreler))).fetchone()[0]

    def senaryo_bitir(self, kod: str, neden: str, ozet: dict):
        with self.conn() as c:
            c.execute("SELECT sp_senaryo_bitir(%s::text,%s::text,%s::jsonb)", (kod, neden, Jsonb(ozet)))

    def senaryo_parca_ekle(self, kod: str, sira: int, parca_id, r: dict, dz=None):
        """Senaryonun bir parçasının hedef/ölçülen değerleri ve değişim vektörü (FG-04/11)."""
        with self.conn() as c:
            c.execute(
                """INSERT INTO senaryo_parca(senaryo_id,parca_sirasi,parca_id,ilac_saati,hedef_ddqtcf_ms,
                       hedef_ddhr_bpm,olculen_dqtcf_ms,olculen_dhr_bpm,hata_ms,degisim_vektoru,
                       benzer_ust_ilac,benzer_skor)
                   SELECT s.senaryo_id,%s::int,%s::bigint,%s::real,%s::real,%s::real,%s::real,%s::real,
                          %s::real,%s::vector,%s::text,%s::real FROM ilac_senaryosu s
                   WHERE s.senaryo_kodu=%s
                   ON CONFLICT (senaryo_id,parca_sirasi) DO NOTHING""",
                (sira, parca_id, r.get("hours"), r.get("target_ddqtcf_ms"), r.get("target_ddhr_bpm"),
                 r.get("measured_dqtcf_ms"), r.get("measured_dhr_bpm"), r.get("error_ms"),
                 vec_literal(dz) if dz is not None else None,
                 r.get("similar_top_drug"), r.get("similar_top"), kod))

    def senaryolar(self, limit: int = 50, hasta_id: int | None = None, en_az_parca: int = 0) -> list[dict]:
        """Kayıtlı senaryolar, en yenisi başta. `en_az_parca` ile parçasız (boş) senaryolar elenir."""
        with self.conn() as c:
            rows = c.execute(
                """SELECT s.senaryo_kodu, s.ilac_kodu, i.ad, h.sentetik_ad||' '||h.sentetik_soyad AS hasta,
                          s.uygulama_zamani, s.bitis_zamani, s.bitis_nedeni, s.etiket_durumu,
                          s.bazal_qtcf_ms, s.sikistirma_sn_saat, s.sonuc_ozeti,
                          (SELECT count(*) FROM senaryo_parca p WHERE p.senaryo_id=s.senaryo_id) AS parca,
                          (SELECT k.teshis FROM hekim_karari k WHERE k.senaryo_id=s.senaryo_id
                            ORDER BY k.karar_id DESC LIMIT 1) AS teshis
                   FROM ilac_senaryosu s JOIN ilac i USING (ilac_kodu)
                   JOIN kaynak_hasta h ON h.hasta_id=s.hasta_id
                   WHERE (%s::INT IS NULL OR s.hasta_id=%s)
                     AND (SELECT count(*) FROM senaryo_parca p WHERE p.senaryo_id=s.senaryo_id) >= %s
                   ORDER BY s.senaryo_id DESC LIMIT %s""",
                (hasta_id, hasta_id, en_az_parca, limit)).fetchall()
        k = ["senaryo_kodu", "ilac_kodu", "ilac", "hasta", "uygulama_zamani", "bitis_zamani", "bitis_nedeni",
             "etiket_durumu", "bazal_qtcf_ms", "sikistirma_sn_saat", "sonuc_ozeti", "parca", "teshis"]
        return [dict(zip(k, r)) for r in rows]

    def hekim_karari_kaydet(self, senaryo_kodu, oturum_id, kullanici, teshis, not_metni, geri_bildirim) -> int:
        with self.conn() as c:
            return c.execute("""SELECT sp_hekim_karari_kaydet(%s::text,%s::int,%s::text,%s::text,%s::text,%s::text)""",
                             (senaryo_kodu, oturum_id, kullanici, teshis, not_metni, geri_bildirim)).fetchone()[0]

    def kararlar(self, senaryo_kodu: str | None = None, limit: int = 50) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                """SELECT k.karar_id, s.senaryo_kodu, k.kullanici, k.teshis, k.bulgu_notu,
                          k.geri_bildirim, k.zaman
                   FROM hekim_karari k LEFT JOIN ilac_senaryosu s ON s.senaryo_id=k.senaryo_id
                   WHERE (%s::TEXT IS NULL OR s.senaryo_kodu=%s) ORDER BY k.karar_id DESC LIMIT %s""",
                (senaryo_kodu, senaryo_kodu, limit)).fetchall()
        k = ["karar_id", "senaryo_kodu", "kullanici", "teshis", "bulgu_notu", "geri_bildirim", "zaman"]
        return [dict(zip(k, r)) for r in rows]

    # ------------------------------------------------------------------ kullanıcı (VTG-28, FG-38/39)
    def kullanici_getir(self, eposta: str) -> dict | None:
        with self.conn() as c:
            r = c.execute("""SELECT kullanici_id,eposta,ad_soyad,parola_ozeti,rol_kodu,aktif,basarisiz_giris
                             FROM kullanici WHERE eposta=lower(%s)""", (eposta.strip(),)).fetchone()
        k = ["kullanici_id", "eposta", "ad_soyad", "parola_ozeti", "rol_kodu", "aktif", "basarisiz_giris"]
        return dict(zip(k, r)) if r else None

    def kullanici_olustur(self, eposta: str, ad_soyad: str, ozet: str, rol: str, ekleyen="sistem") -> int:
        with self.conn() as c:
            return c.execute("SELECT sp_kullanici_olustur(%s::text,%s::text,%s::text,%s::text,%s::text)",
                             (eposta, ad_soyad, ozet, rol, ekleyen)).fetchone()[0]

    def kullanicilar(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""SELECT kullanici_id,eposta,ad_soyad,rol_kodu,aktif,olusturma,son_giris
                                FROM kullanici ORDER BY kullanici_id""").fetchall()
        k = ["kullanici_id", "eposta", "ad_soyad", "rol_kodu", "aktif", "olusturma", "son_giris"]
        return [dict(zip(k, r)) for r in rows]

    def giris_sonucu(self, eposta: str, basarili: bool):
        with self.conn() as c:
            if basarili:
                c.execute("UPDATE kullanici SET son_giris=now(), basarisiz_giris=0 WHERE eposta=lower(%s)",
                          (eposta,))
            else:
                c.execute("UPDATE kullanici SET basarisiz_giris=basarisiz_giris+1 WHERE eposta=lower(%s)",
                          (eposta,))

    def google_giris(self, sub: str, eposta: str, eposta_guvenilir: bool) -> dict:
        """Doğrulanmış Google kimliğiyle hesabı bulur/bağlar. `durum` 'tamam' değilse giriş reddedilmiştir."""
        with self.conn() as c:
            r = c.execute("SELECT durum,eposta,ad_soyad,rol_kodu,yeni_baglanti "
                          "FROM sp_google_giris(%s::text,%s::text,%s::boolean)",
                          (sub, eposta, eposta_guvenilir)).fetchone()
        return dict(zip(["durum", "eposta", "ad_soyad", "rol_kodu", "yeni_baglanti"], r))

    def google_hesap_ac(self, sub: str, eposta: str, ad: str, ozet: str) -> int:
        """Google kimliğine bağlı yeni hekim hesabı (yalnızca gizli anahtarsız yerel kurulumda çağrılır)."""
        with self.conn() as c:
            return c.execute("SELECT sp_google_hesap_ac(%s::text,%s::text,%s::text,%s::text)",
                             (sub, eposta, ad, ozet)).fetchone()[0]

    def token_iptal(self, jti: str, kullanici: str, gecerlilik):
        with self.conn() as c:
            c.execute("""INSERT INTO iptal_token(jti,kullanici,gecerlilik) VALUES (%s,%s,to_timestamp(%s))
                         ON CONFLICT (jti) DO NOTHING""", (jti, kullanici, gecerlilik))
            c.execute("DELETE FROM iptal_token WHERE gecerlilik < now() - interval '1 day'")

    def token_iptal_mi(self, jti: str) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM iptal_token WHERE jti=%s", (jti,)).fetchone() is not None

    # ------------------------------------------------------------------ bildirim (e-posta / SMS)
    def bildirim_ekle(self, kanal: str, alici: str, konu: str | None, govde: str,
                      uyari_id=None, hasta_id=None, durum="kuyrukta") -> int:
        with self.conn() as c:
            return c.execute(
                """INSERT INTO bildirim(kanal,alici,konu,govde,uyari_id,hasta_id,durum)
                   VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING bildirim_id""",
                (kanal, alici, konu, govde, uyari_id, hasta_id, durum)).fetchone()[0]

    def bekleyen_bildirimler(self, limit: int = 20) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""SELECT bildirim_id,kanal,alici,konu,govde,deneme FROM bildirim
                                WHERE durum='kuyrukta' ORDER BY bildirim_id LIMIT %s""", (limit,)).fetchall()
        return [dict(zip(["bildirim_id", "kanal", "alici", "konu", "govde", "deneme"], r)) for r in rows]

    def bildirim_durum(self, bildirim_id: int, durum: str, hata: str | None = None):
        with self.conn() as c:
            c.execute("""UPDATE bildirim SET durum=%s, hata_metni=%s, deneme=deneme+1,
                         gonderim=CASE WHEN %s='gonderildi' THEN now() ELSE gonderim END
                         WHERE bildirim_id=%s""", (durum, hata, durum, bildirim_id))

    def bildirimler(self, limit: int = 50) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""SELECT bildirim_id,olusma,kanal,alici,konu,durum,gonderim,hata_metni
                                FROM bildirim ORDER BY bildirim_id DESC LIMIT %s""", (limit,)).fetchall()
        k = ["bildirim_id", "olusma", "kanal", "alici", "konu", "durum", "gonderim", "hata_metni"]
        return [dict(zip(k, r)) for r in rows]

    # ------------------------------------------------------------------ ayarlar (FG-32)
    def ayarlar(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT anahtar,deger,aciklama,guncelleme,kullanici FROM sistem_ayari ORDER BY 1").fetchall()
        return [dict(zip(["anahtar", "deger", "aciklama", "guncelleme", "kullanici"], r)) for r in rows]

    def ayar_yaz(self, anahtar: str, deger: str, kullanici: str = "sistem"):
        with self.conn() as c:
            n = c.execute("UPDATE sistem_ayari SET deger=%s, kullanici=%s WHERE anahtar=%s",
                          (str(deger), kullanici, anahtar)).rowcount
        if not n:
            raise KeyError(f"bilinmeyen ayar: {anahtar}")

    def ayar_oku(self, anahtar: str, varsayilan: float) -> float:
        with self.conn() as c:
            return float(c.execute("SELECT fn_ayar_sayi(%s::text,%s::real)", (anahtar, varsayilan)).fetchone()[0])

    # ------------------------------------------------------------------ karmaşık sorgular (rapor 13.3)
    def benzer_vaka_dagilim(self, vec, k=10, sex=None, age_min=None, age_max=None, superclass=None,
                            exclude_hasta_id=None) -> dict:
        with self.conn() as c:
            return c.execute("""SELECT fn_benzer_vaka_dagilim(%s::vector,%s::int,%s::char(1),%s::int,%s::int,
                                                              %s::text,%s::int)""",
                             (vec_literal(vec), k, sex, age_min, age_max, superclass,
                              exclude_hasta_id)).fetchone()[0]

    def senaryo_zaman_serisi(self, senaryo_kodu: str) -> list[dict]:
        with self.conn() as c:
            cur = c.execute("SELECT * FROM fn_senaryo_zaman_serisi(%s::text)", (senaryo_kodu,))
            rows, k = cur.fetchall(), [d.name for d in cur.description]
        return [dict(zip(k, r)) for r in rows]

    def gunluk_kullanim(self, limit: int = 30) -> list[dict]:
        with self.conn() as c:
            cur = c.execute("SELECT * FROM vw_gunluk_kullanim LIMIT %s", (limit,))
            rows, k = cur.fetchall(), [d.name for d in cur.description]
        return [dict(zip(k, r)) for r in rows]

    def risk_panosu(self, limit: int = 20) -> list[dict]:
        with self.conn() as c:
            cur = c.execute("SELECT * FROM vw_risk_panosu LIMIT %s", (limit,))
            rows, k = cur.fetchall(), [d.name for d in cur.description]
        return [dict(zip(k, r)) for r in rows]

    def denetim(self, limit: int = 100, islem: str | None = None) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""SELECT log_id,zaman,kullanici,islem,detay FROM denetim_kaydi
                                WHERE (%s::TEXT IS NULL OR islem=%s) ORDER BY log_id DESC LIMIT %s""",
                             (islem, islem, limit)).fetchall()
        return [dict(zip(["log_id", "zaman", "kullanici", "islem", "detay"], r)) for r in rows]

    # ------------------------------------------------------------------ yükleme raporu (FG-34/35)
    def yukleme_baslat(self, kaynak: str, toplam: int, kullanici="sistem") -> int:
        with self.conn() as c:
            return c.execute("""INSERT INTO yukleme_raporu(kaynak,toplam,kullanici) VALUES (%s,%s,%s)
                                RETURNING rapor_id""", (kaynak, toplam, kullanici)).fetchone()[0]

    def yukleme_ilerleme(self, rapor_id: int, yuklenen: int, atlanan: int, yuzde: float):
        with self.conn() as c:
            c.execute("""UPDATE yukleme_raporu SET yuklenen=%s, atlanan=%s, ilerleme_yuzde=%s
                         WHERE rapor_id=%s""", (yuklenen, atlanan, min(100.0, max(0.0, yuzde)), rapor_id))

    def yukleme_bitir(self, rapor_id: int, durum: str, atlanan_detay: list, ozet: dict,
                      yuklenen: int | None = None, atlanan: int | None = None):
        """Raporu kapatır. yuklenen/atlanan verilmezse sütunlar olduğu gibi kalır (FG-34/35)."""
        with self.conn() as c:
            c.execute("""UPDATE yukleme_raporu SET bitis=now(), durum=%s, atlanan_detay=%s, ozet=%s,
                                ilerleme_yuzde=100,
                                yuklenen=COALESCE(%s::int, yuklenen),
                                atlanan=COALESCE(%s::int, atlanan)
                         WHERE rapor_id=%s""",
                      (durum, Jsonb(atlanan_detay[:500]), Jsonb(ozet), yuklenen, atlanan, rapor_id))

    def yukleme_raporlari(self, limit: int = 20) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""SELECT rapor_id,baslangic,bitis,kaynak,kullanici,toplam,yuklenen,atlanan,
                                       ilerleme_yuzde,durum,ozet FROM yukleme_raporu
                                ORDER BY rapor_id DESC LIMIT %s""", (limit,)).fetchall()
        k = ["rapor_id", "baslangic", "bitis", "kaynak", "kullanici", "toplam", "yuklenen", "atlanan",
             "ilerleme_yuzde", "durum", "ozet"]
        return [dict(zip(k, r)) for r in rows]


_repo: Repository | None = None


def get_repository() -> Repository:
    global _repo
    if _repo is None:
        _repo = Repository()
        _repo.connect()
    return _repo
