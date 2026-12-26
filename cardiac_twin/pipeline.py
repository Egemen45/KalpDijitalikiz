"""Veri işleme hattı ve oturum yönetimi.

Akış:  DataStreamEmulator ──(paket kuyruğu)──► Processor iş parçacığı
          1 paket alma  2 bütünlük/format kontrolü  3 halka tampona ekleme (yalnız bellek)
          4 ekran filtresi (nedensel)  5 akışlı QRS tespiti + vuru sınıflandırma  6 ikiz güncelleme
          7 10 sn parça sınırında ──(parça kuyruğu)──► Segment Worker iş parçacığı
              ön işleme + 28 boyutlu öznitelik + pgvector kNN + öz-geçmiş benzerliği
              + anomali motoru + dijital ikiz güncellemesi + PostgreSQL kalıcılığı (türetilmiş veriler)
Referans anotasyonlar yalnızca LiveEvaluator'a gider.
"""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from collections import deque

import numpy as np
import psutil
from scipy import signal as sps

from .anomaly import AnomalyEngine
from .config import settings
from .dataset_manager import get_dataset_manager, STANDARD_LEADS
from .drug_effects import get_drug_table
from .drug_response_search import get_drug_response_search
from .drug_simulation import DrugScenario, DrugSignalTransformer, WarpedAnnotations
from .emulator import DataStreamEmulator, StreamState, packet_checksum
from .evaluation import LiveEvaluator
from .repository import get_repository
from .signal_processing import (CausalMonitorFilter, StreamingBeatClassifier, StreamingQRSDetector,
                                analyze_segment, beat_snippets, remove_baseline)
from .twin import DigitalTwin, TwinIdentity
from .vector_search import VectorSearch

log = logging.getLogger(__name__)


def _drug_event(t_s: float, message: str) -> dict:
    from .anomaly import make_event
    return make_event(t_s, "İlaç simülasyonu", "simülasyon", "bilgi", message)


class RingBuffer:
    """Mutlak örnek indeksli dairesel tampon (n_leads kanal)."""

    def __init__(self, capacity: int, n_leads: int):
        self.cap = capacity
        self.buf = np.zeros((capacity, n_leads), np.float32)
        self.end = None          # bir sonraki örneğin mutlak indeksi
        self.count = 0

    def reset(self, start: int):
        self.end = start
        self.count = 0

    def append(self, x: np.ndarray):
        n = len(x)
        if n >= self.cap:
            x = x[-self.cap:]
            n = self.cap
        i = self.end % self.cap
        first = min(n, self.cap - i)
        self.buf[i:i + first] = x[:first]
        if n > first:
            self.buf[:n - first] = x[first:]
        self.end += n
        self.count = min(self.cap, self.count + n)

    @property
    def start(self):
        return self.end - self.count

    def get(self, a: int, b: int) -> np.ndarray:
        if a < self.start or b > self.end or b <= a:
            raise IndexError(f"tampon dışı aralık [{a},{b}) – mevcut [{self.start},{self.end})")
        idx = np.arange(a, b) % self.cap
        return self.buf[idx].copy()


class MonitoringSession:
    def __init__(self, record_id: str, start_s: float = 0.0, speed: float = 1.0, k: int = 10,
                 filters: dict | None = None, publish=None, drop_probability: float = 0.0):
        self.dm = get_dataset_manager()
        self.repo = get_repository()
        self.vs = VectorSearch(self.repo)
        self.vs.warmup()
        self.rec = self.dm.incart_record(record_id)
        self.reader = self.dm.open_reader(record_id)
        self.fs = self.reader.fs
        self.k = k
        self.filters = filters or {}
        self.publish = publish or (lambda msg: None)
        self.start_sample = int(start_s * self.fs)
        self.seg_len = int(settings.stream.segment_seconds * self.fs)
        self.token = 1
        self.pq: queue.Queue = queue.Queue(maxsize=settings.stream.queue_max_packets)
        self.sq: queue.Queue = queue.Queue(maxsize=64)
        self.emulator = DataStreamEmulator(self.reader, record_id, self.pq, settings.stream.packet_samples,
                                           speed, self.start_sample, drop_probability, self.token)
        p = self.dm.incart_patient(self.rec.patient_code)
        ident = TwinIdentity(self.rec.patient_code, f"{p.synthetic_first} {p.synthetic_last}", self.rec.age,
                             self.rec.sex, "INCART (St. Petersburg 12-lead Arrhythmia DB)", record_id,
                             self.rec.diagnoses, self.rec.notes)
        if self.repo.available:
            try:
                ident.db_hasta_id, ident.db_kayit_id = self.repo.ensure_incart_record(self.rec, p.synthetic_first, p.synthetic_last)
                ident.db_oturum_id = self.repo.create_session(ident.db_hasta_id, ident.db_kayit_id, start_s)
            except Exception as e:  # noqa: BLE001
                log.exception("Oturum DB kaydı oluşturulamadı: %s", e)
        self.twin = DigitalTwin(ident, self.fs)
        self.evaluator = LiveEvaluator(self.dm.annotations(record_id), self.fs)
        self.anomaly = AnomalyEngine()
        self._self_mem: list[np.ndarray] = []
        self.base_ann = self.evaluator.ann
        self.drug_tr: DrugSignalTransformer | None = None     # ilaç simülasyonu (drug_simulation.py)
        self.scenario: DrugScenario | None = None
        self.past_scenarios: list[dict] = []
        self._seg_z: collections.OrderedDict = collections.OrderedDict()   # parça indeksi -> ölçeklenmiş vektör
        self._baseline_z = None
        self.drug_query = {"drug": None, "include_simulations": True}       # benzer ilaç yanıtı filtreleri
        self._drug_lock = threading.Lock()
        self._gap_fill = 0
        self._reset_processing(self.start_sample)
        # metrikler
        self.m = {"packets": 0, "seq_gaps": 0, "lost_packets": 0, "integrity_errors": 0, "checksum_errors": 0,
                  "segments": 0, "segment_errors": 0, "amplitude_warnings": 0, "segment_deadline_miss": 0, "ws_batches": 0, "stale_packets": 0}
        self.lat_ms = deque(maxlen=2000)
        self.seg_timings = deque(maxlen=500)
        self.proc = psutil.Process()
        self.proc.cpu_percent(None)
        self._stop = threading.Event()
        self._finished = False
        self.t_proc = threading.Thread(target=self._process_loop, name="processor", daemon=True)
        self.t_seg = threading.Thread(target=self._segment_loop, name="segment-worker", daemon=True)
        self.t_proc.start()
        self.t_seg.start()

    # ------------------------------------------------------------------ kontrol API
    def _reset_processing(self, start: int):
        self.ring = RingBuffer(int(settings.stream.ring_seconds * self.fs), 12)
        self.ring.reset(start)
        self.expected_seq = None
        self.expected_sample = start
        self.detector = StreamingQRSDetector(self.fs, settings.proc.detector_window_s, settings.proc.detector_hop_s,
                                             settings.proc.detector_lookahead_s)
        self.detector.reset(start)
        self.classifier = StreamingBeatClassifier(self.fs)
        self.monitor_filter = CausalMonitorFilter(self.fs, 12, settings.proc.monitor_band, settings.proc.notch_hz)
        self.next_seg_start = start
        self.seg_index = 0 if not hasattr(self, "seg_index") else self.seg_index
        self.last_beat = None
        self.pending_disp = []
        self.pending_beats = []
        self.last_pub = 0.0
        self.last_twin_pub = 0.0
        # zamana atlama / yeniden başlatma ilaç senaryosunu sonlandırır (zaman eşlemesi geçersizleşir)
        if getattr(self, "scenario", None) is not None:
            self._end_scenario("zamana atlama / sıfırlama")
        self.drug_tr = None
        self._gap_fill = 0
        self.evaluator.ann = self.base_ann
        self.evaluator.reset()

    @property
    def state(self) -> str:
        return self.emulator.state.value

    def start(self):
        self.emulator.start()
        self._audit("akis_baslat")

    def pause(self):
        self.emulator.pause()
        self._audit("akis_duraklat")

    def resume(self):
        self.emulator.resume()
        self._audit("akis_devam")

    def set_speed(self, speed: float):
        self.emulator.set_speed(speed)
        self._audit("hiz_degistir", {"hiz": speed})

    def seek(self, t_s: float):
        was_running = self.emulator.state == StreamState.RUNNING
        self.emulator.pause()
        self.token += 1
        new = int(np.clip(t_s * self.fs, 0, self.reader.n_samples - self.seg_len))
        with self.emulator._cv:
            self.emulator.session_token = self.token
        self.emulator.seek(new)
        self._drain(self.pq)
        self._reset_pending = new     # işlemci iş parçacığı sıfırlamayı yapar
        if was_running:
            self.emulator.resume()
        self._audit("zamana_atla", {"t_s": t_s})

    # ------------------------------------------------------------------ ilaç simülasyonu (FG-01…06, 42…44)
    def start_drug(self, drug: str, compression_s_per_h: float | None = None) -> dict:
        """Akışın şu anki kayıt zamanında ilacı 'uygular'. İlaç öncesi kayıt = son parçaların ölçümleri."""
        cfg = settings.drug
        table = get_drug_table()
        get_drug_response_search()          # arşivi (ilk kullanımda ~6 sn) parça işçisinden önce hazırla
        if drug not in table.drugs:
            raise ValueError(f"bilinmeyen ilaç: {drug} (seçenekler: {', '.join(table.drugs)})")
        comp = float(compression_s_per_h or cfg.default_compression_s_per_h)
        if comp not in cfg.allowed_compressions:
            raise ValueError(f"zaman sıkıştırma {cfg.allowed_compressions} sn/saat değerlerinden biri olmalı")
        with self._drug_lock:
            if self.scenario is not None:
                raise RuntimeError("Zaten çalışan bir ilaç senaryosu var; önce durdurun")
            segs = [s for s in list(self.twin.segments)[-cfg.baseline_segments:] if s.get("qtcf_ms") and s.get("hr_bpm")]
            if len(segs) < cfg.min_baseline_segments:
                raise RuntimeError(f"İlaç öncesi kayıt için en az {cfg.min_baseline_segments} ölçülmüş parça "
                                   f"({cfg.min_baseline_segments * 10:.0f} sn akış) gerekli; şu an {len(segs)}")
            # Medyandan çok sapan parça = QT ölçümünün o kayıtta iki değer arasında gidip gelmesi (K-12).
            med = float(np.median([s["qtcf_ms"] for s in segs]))
            sapan = [s for s in segs if abs(s["qtcf_ms"] - med) > cfg.outlier_jump_ms]
            if len(sapan) > cfg.max_baseline_outliers:
                raise RuntimeError(f"Bazal QTcF ölçümü kararsız: son {len(segs) * 10} saniyenin {len(sapan)} parçasında "
                                   f"QTcF medyandan ({med:.0f} ms) {cfg.outlier_jump_ms:.0f} ms'den fazla sapıyor "
                                   f"({', '.join(format(s['qtcf_ms'], '.0f') for s in sapan[:3])} ms). "
                                   "Otomatik QT ölçümü bu kayıtta/zamanda güvenilir değil. Başka bir zaman noktası "
                                   "veya kayıt seçin.")
            segs = [s for s in segs if s not in sapan]      # sıçrayanlar bazala katılmaz
            if len(segs) < cfg.min_baseline_segments:
                raise RuntimeError(f"İlaç öncesi kayıt için en az {cfg.min_baseline_segments} güvenilir parça gerekli; "
                                   f"şu an {len(segs)}")
            q = [s["qtcf_ms"] for s in segs]
            spread = float(max(q) - min(q))
            if spread > cfg.max_baseline_spread_ms:
                raise RuntimeError(f"Bazal QTcF ölçümü kararsız (son parçalar {min(q):.0f}–{max(q):.0f} ms, aralık "
                                   f"{spread:.0f} > {cfg.max_baseline_spread_ms:.0f} ms): otomatik QT ölçümü bu kayıtta/zamanda "
                                   "güvenilir değil (K-12). Başka bir zaman noktası veya kayıt seçin.")
            zb = [self._seg_z[s["index"]] for s in segs if s["index"] in self._seg_z]
            self._baseline_z = np.mean(zb, axis=0) if zb else None      # değişim vektörünün referansı (FG-11)
            # Esnetme yeri var mı? T dalgasının sonu ile sonraki P dalgası arasında pay kalmazsa
            # (çok hızlı ritim) dönüştürücü vuruları atlar: etki uygulanmadan ekranda değer çıkar.
            hr_med = float(np.median([s["hr_bpm"] for s in segs]))
            rr = 60.0 / max(hr_med, 1.0)
            qt0 = float(np.median(q)) / 1000.0 * float(np.cbrt(rr))
            if qt0 >= rr - cfg.p_guard_ms / 1000 - 0.02 + cfg.qrs_onset_ms / 1000:
                raise RuntimeError(f"Bu hastanın nabzı şu an çok hızlı (dakikada {hr_med:.0f}): T dalgasının sonu ile "
                                   "bir sonraki atım arasında ilacın etkisini uygulayacak yer kalmıyor. Nabzın daha "
                                   "yavaş olduğu bir zaman noktası ya da başka bir kayıt seçin.")
            baseline = {"qtcf_ms": float(np.median(q)), "qtcf_spread_ms": round(spread, 1),
                        "skipped_segments": len(sapan),
                        "hr_bpm": float(np.median([s["hr_bpm"] for s in segs])),
                        "qrs_ms": float(np.median([s["qrs_ms"] for s in segs if s.get("qrs_ms")] or [np.nan])),
                        "segments": [s["index"] for s in segs],
                        "t_range_s": [segs[0]["t_start_s"], segs[-1]["t_start_s"] + 10]}
            self._reset_pending_drug = (drug, comp, baseline)   # işlemci iş parçacığı devreye alır
        self._audit("ilac_baslat", {"ilac": drug, "sikistirma_sn_saat": comp, "bazal_qtcf": round(baseline["qtcf_ms"], 1)})
        return {"drug": drug, "compression_s_per_h": comp, "baseline": baseline}

    _reset_pending_drug = None
    _scenario_counter = 0

    def set_drug_query(self, drug: str | None, include_simulations: bool = True) -> dict:
        if drug and drug not in get_drug_table().drugs:
            raise ValueError(f"bilinmeyen ilaç filtresi: {drug}")
        self.drug_query = {"drug": drug or None, "include_simulations": bool(include_simulations)}
        return self.drug_query

    def _activate_drug(self, drug, comp, baseline):
        t_rec = self.expected_sample / self.fs              # ilaç anı = kayıt zamanı (giriş ekseni)
        sc = DrugScenario(drug, get_drug_table(), t_rec, comp, baseline, self.rec.record_id)
        sc.started_out_s = self.ring.end / self.fs
        sc.baseline_z = self._baseline_z
        MonitoringSession._scenario_counter += 1
        sc.scenario_id = f"S{MonitoringSession._scenario_counter}-{self.rec.record_id}-{drug}"
        self.drug_tr = DrugSignalTransformer(self.fs, self.expected_sample, self.ring.end, sc)
        self.scenario = sc
        # VTG-21 / FG-05 / FG-06: senaryo parametreleri veri tabanına yazılır (tekrar üretilebilirlik).
        sc.db_kayitli = False
        ident = self.twin.identity
        if self.repo.available and ident.db_hasta_id and ident.db_kayit_id:
            try:
                self.repo.senaryo_baslat(sc.scenario_id, ident.db_oturum_id, ident.db_hasta_id,
                                         ident.db_kayit_id, drug, t_rec, comp, baseline,
                                         {**sc.params(), "senaryo_kodu": sc.scenario_id})
                sc.db_kayitli = True
            except Exception as e:  # noqa: BLE001  – kalıcılık yoksa simülasyon yine de çalışır
                from .db_errors import isle
                log.warning("Senaryo veri tabanına yazılamadı: %s", isle(e, "senaryo_baslat").mesaj)
        self.evaluator.ann = WarpedAnnotations(self.base_ann, self.drug_tr)
        self.twin.set_drug(sc.params())
        self.twin.add_event(_drug_event(self.ring.end / self.fs, f"İlaç simülasyonu başladı: {sc.info['name']} "
                                        f"{sc.info['dose'] or ''} (1 ilaç saati = {comp:.0f} sn akış)"))
        self.publish({"type": "drug", "drug": self._drug_state()})
        log.info("İlaç senaryosu başladı: %s, kayıt t=%.1f sn, sıkıştırma %.0f sn/sa, bazal QTcF %.0f",
                 drug, t_rec, comp, baseline["qtcf_ms"])

    def stop_drug(self) -> dict:
        with self._drug_lock:
            if self.scenario is None:
                raise RuntimeError("Çalışan ilaç senaryosu yok")
            self._reset_pending_drug = "stop"
        return {"ok": True}

    def _end_scenario(self, reason: str):
        """Senaryoyu kapatır. Dönüştürücü kalp hızı etkisini sıfırlayarak devam eder (çıkış ekseni ofseti korunur)."""
        sc = self.scenario
        if sc is None:
            return
        sc.finished = True
        sc.end_reason = reason
        rs = get_drug_response_search()
        if rs is not None:     # FG-15: biten senaryo "geçmiş simülasyon" olarak aranabilir olur
            rs.add_simulation(sc.scenario_id, sc.drug, sc.record_id, sc.results)
        self.past_scenarios.append(self._drug_state())
        self.past_scenarios = self.past_scenarios[-10:]
        if self.repo.available and getattr(sc, "db_kayitli", False):
            self.repo.submit("senaryo_bitir", sc.scenario_id, reason,
                             {**self.past_scenarios[-1]["summary"], "bitis_nedeni": reason,
                              "parca_sayisi": len(sc.results)})
        self.scenario = None
        self.twin.set_drug(None)
        if self.drug_tr is not None:
            self.twin.add_event(_drug_event(self.ring.end / self.fs, f"İlaç simülasyonu bitti: {sc.info['name']} ({reason})"))
        self.publish({"type": "drug", "drug": None, "ended": self.past_scenarios[-1]})
        log.info("İlaç senaryosu bitti: %s (%s)", sc.drug, reason)

    def _drug_state(self) -> dict | None:
        sc = self.scenario
        if sc is None:
            return None
        res = sc.results
        err = [r["error_ms"] for r in res if r.get("error_ms") is not None]
        light = [{k: v for k, v in r.items() if k not in ("dz", "similar")} for r in res[-400:]]
        last_sim = next((r["similar"] for r in reversed(res) if r.get("similar")), None)
        return {"params": {**sc.params(), "scenario_id": getattr(sc, "scenario_id", None)},
                "active": not sc.finished, "end_reason": getattr(sc, "end_reason", None),
                "hours": round(sc.hours_at(self.expected_sample / self.fs), 3),
                "transformer": dict(self.drug_tr.stats) if self.drug_tr else None,
                "results": light, "last_similar": last_sim, "report": self._drug_report(sc, res),
                "summary": {"segments": len(res), "mae_ms": round(float(np.mean(np.abs(err))), 1) if err else None,
                            "gain": round(sc.gain, 3), "outliers": sc.outliers,
                            "max_measured_dqtcf_ms": max((r["measured_dqtcf_ms"] for r in res
                                                          if r.get("measured_dqtcf_ms") is not None), default=None)},
                "disclaimer": "Simülasyon: sağlıklı gönüllülerdeki ortalama ilaç etkisi; bu hastanın gerçek yanıtı değildir."}

    def stop(self):
        self._stop.set()
        self.emulator.stop()
        self.pq.put(None)
        self.sq.put(None)
        if self.repo.available and self.twin.identity.db_oturum_id:
            self.repo.submit("close_session", self.twin.identity.db_oturum_id)

    @staticmethod
    def _drain(q):
        try:
            while True:
                q.get_nowait()
        except queue.Empty:
            pass

    def _audit(self, islem, detay=None):
        if self.repo.available:
            d = {"kayit": self.rec.record_id, "oturum_id": self.twin.identity.db_oturum_id, "t_s": round(self.emulator.t_record, 2)}
            d.update(detay or {})
            self.repo.submit("audit", islem, d)

    # ------------------------------------------------------------------ işlemci
    _reset_pending = None

    def _process_loop(self):
        while not self._stop.is_set():
            try:
                pkt = self.pq.get(timeout=0.25)
            except queue.Empty:
                self._maybe_publish(force=False)
                continue
            if self._reset_pending is not None:
                start = self._reset_pending
                self._reset_pending = None
                self._reset_processing(start)
                self.publish({"type": "reset", "t_s": start / self.fs})
            pend = self._reset_pending_drug
            if pend is not None:
                self._reset_pending_drug = None
                try:
                    if pend == "stop":
                        self._end_scenario("kullanıcı durdurdu")
                    else:
                        self._activate_drug(*pend)
                except Exception:  # noqa: BLE001
                    log.exception("İlaç senaryosu başlatılamadı/durdurulamadı")
            if pkt is None:
                if self.emulator.state == StreamState.FINISHED and not self._finished:
                    self._finished = True
                    self.twin.on_time(self.emulator.t_record, self.state)
                    self._maybe_publish(force=True)
                    self.publish({"type": "status", "state": self.state})
                continue
            try:
                self._handle_packet(pkt)
            except Exception:  # noqa: BLE001
                log.exception("Paket işleme hatası (seq=%s)", getattr(pkt, "seq", "?"))
                self.m["integrity_errors"] += 1

    def _check_integrity(self, pkt) -> bool:
        if pkt.session_token != self.token:
            self.m["stale_packets"] += 1
            return False
        x = pkt.samples
        # Yapısal bütünlük (format, sonlu değer, fs, derivasyon sırası). Genlik aralığı burada
        # REDDEDİLMEZ: Holter kayıtlarında DC ofset / doygun elektrot (ör. I03 31.5 mV, I02 107 mV)
        # bir sinyal KALİTESİ sorunudur; örnek hizasını bozmamak için paket işlenir ve sayılır.
        ok = (x.ndim == 2 and x.shape[1] == 12 and len(x) > 0 and np.isfinite(x).all()
              and abs(pkt.fs - self.fs) < 1e-6 and list(pkt.leads) == STANDARD_LEADS)
        if not ok:
            self.m["integrity_errors"] += 1
            log.warning("Bütünlük hatası: seq=%s shape=%s", pkt.seq, getattr(x, "shape", None))
            return False
        if packet_checksum(x) != pkt.checksum:
            self.m["checksum_errors"] += 1
            return False
        if self.expected_seq is not None and pkt.seq != self.expected_seq:
            self.m["seq_gaps"] += 1
            self.m["lost_packets"] += max(0, pkt.seq - self.expected_seq)
        self.expected_seq = pkt.seq + 1
        if pkt.start_sample != self.expected_sample:
            # kayıp paket: boşluğu sıfırla doldur, örnek hizasını koru (zaman ekseni bozulmasın)
            gap = pkt.start_sample - self.expected_sample
            if 0 < gap < self.ring.cap:
                self._gap_fill = gap          # _handle_packet sıfırları paketin önüne ekler
                self.expected_sample = pkt.start_sample
            else:
                self.m["integrity_errors"] += 1
                return False
        return True

    def _handle_packet(self, pkt):
        if not self._check_integrity(pkt):
            return
        x = pkt.samples
        if float(np.max(np.abs(x))) >= 30.0:
            self.m["amplitude_warnings"] += 1      # kalite uyarısı (doygunluk / büyük DC ofset)
        if self._gap_fill:
            # kayıp paket: boşluk sıfırla doldurulur, örnek hizası korunur (zaman ekseni bozulmasın)
            x = np.concatenate([np.zeros((self._gap_fill, 12), np.float32), x])
            self._gap_fill = 0
        self.expected_sample = pkt.start_sample + len(pkt.samples)
        self.m["packets"] += 1
        if self.drug_tr is not None:
            # ilaç simülasyonu: giriş (kayıt ekseni) -> ilaç etkili çıkış (çıkış ekseni); gecikmeli üretim
            out_start, x = self.drug_tr.push(x)
            if len(x) == 0:
                self.twin.on_time(self.ring.end / self.fs, self.state)
                self._maybe_publish()
                return
            if self.scenario is not None:
                eff = self.scenario.effect_at(self.expected_sample / self.fs)
                if eff.finished:
                    self._end_scenario(f"{get_drug_table().max_hours:.0f} saatlik etki süresi tamamlandı")
        else:
            out_start = self.ring.end
        self._ingest(out_start, x, pkt.emitted_at)

    def _ingest(self, start: int, x: np.ndarray, emitted_at: float):
        """Ekran filtresi, akışlı QRS, parça sınırı. `start` işleme (çıkış) ekseninde örnek indeksidir."""
        self.ring.append(x)
        end = self.ring.end
        y = self.monitor_filter.process(x)
        self.pending_disp.append((start, x, y))
        # akışlı QRS tespiti
        if self.detector.due(end):
            n = min(self.ring.count, self.detector.window)
            buf = self.ring.get(end - n, end)
            for b in self.detector.update(buf, end - n):
                self._on_new_beat(b)
            self.evaluator.evaluate_until(end - int(0.5 * self.fs))
        # 10 sn parça sınırı
        while end >= self.next_seg_start + self.seg_len:
            a = self.next_seg_start
            if a >= self.ring.start:
                seg = self.ring.get(a, a + self.seg_len)
                try:
                    self.sq.put_nowait((self.token, self.seg_index, a, seg, time.perf_counter()))
                except queue.Full:
                    log.error("Parça kuyruğu dolu – parça %d atlandı", self.seg_index)
            self.seg_index += 1
            self.next_seg_start += self.seg_len
        t = end / self.fs
        self.twin.on_time(t, self.state)
        self.lat_ms.append((time.perf_counter() - emitted_at) * 1000)
        self._maybe_publish()

    def _on_new_beat(self, b: int):
        rr = (b - self.last_beat) / self.fs if self.last_beat is not None else None
        self.last_beat = b
        lab = "U"
        a0 = b - int(1.0 * self.fs)
        a1 = b + int(0.3 * self.fs)
        if a0 >= self.ring.start and a1 <= self.ring.end:
            w = self.ring.get(a0, a1)          # 1–40 Hz bant geçiren (beat_snippets) taban hattını kaldırır
            snips, ok = beat_snippets(w, np.array([b - a0]), self.fs)
            if len(snips):
                lab = self.classifier.classify(snips[0], rr).label
        t = b / self.fs
        self.twin.on_beat(t, rr, lab)
        self.evaluator.add_beat(b, lab)
        self.pending_beats.append({"s": int(b), "t": round(t, 3), "rr": round(rr * 1000, 1) if rr else None,
                                   "hr": round(60 / rr, 1) if rr else None, "l": lab})
        for ev in self.anomaly.on_beat(t, rr, lab):
            self._emit_event(ev, b - int(5 * self.fs), b + int(1 * self.fs))

    # ------------------------------------------------------------------ yayın
    def _maybe_publish(self, force=False):
        now = time.perf_counter()
        if self.pending_disp and (force or now - self.last_pub >= 0.06):
            s0 = self.pending_disp[0][0]
            raw = np.concatenate([p[1] for p in self.pending_disp])
            flt = np.concatenate([p[2] for p in self.pending_disp])
            self.pending_disp = []
            ref_s, ref_y = self.evaluator.ann.beats_between(s0, s0 + len(raw))
            self.publish({
                "type": "samples", "s0": int(s0), "fs": self.fs, "n": int(len(raw)),
                # ilaç senaryosu varken örnekler ilaç etkisiyle DEĞİŞTİRİLMİŞTİR (K-09)
                "source": "simulated-drug" if self.drug_tr is not None else "file-replay",
                "raw": np.round(raw.T * 1000).astype(int).tolist(),      # µV, ham (dosyadaki/simüle örnekler)
                "flt": np.round(flt.T * 1000).astype(int).tolist(),      # µV, ekran filtresi
                "beats": self.pending_beats,
                "ref": [[int(s), str(y)] for s, y in zip(ref_s, ref_y)],  # veri seti anotasyonu (ayrı katman)
            })
            self.pending_beats = []
            self.last_pub = now
            self.m["ws_batches"] += 1
        if force or now - self.last_twin_pub >= 0.5:
            self.last_twin_pub = now
            sc = self.scenario
            # Ana ekrandaki ilerleme şeridi bunu saniyede bir alır; tam rapor /api/drug/state'te.
            drug = None if sc is None else {
                "drug": sc.drug, "name": sc.info["name"], "dose": sc.info["dose"],
                "hours": round(sc.hours_at(self.expected_sample / self.fs), 2),
                "peak_h": sc.info["peak_h"], "peak_ddqtcf_ms": sc.info["peak_ddqtcf_ms"],
                "max_hours": get_drug_table().max_hours, "compression_s_per_h": sc.compression,
                "baseline_qtcf_ms": round(sc.baseline["qtcf_ms"], 1),
                "last": (sc.results[-1] if sc.results else None),
                "effect": self.drug_tr.stats.get("last_effect") if self.drug_tr else None}
            self.publish({"type": "twin", "twin": self.twin.snapshot(), "stream": self.emulator.stats(), "drug": drug})

    def _emit_event(self, ev: dict, s0: int, s1: int, parca_id=None):
        ev["reference"] = self.evaluator.window_reference(s0, s1)
        ev["reference"]["window_s"] = [round(s0 / self.fs, 1), round(s1 / self.fs, 1)]
        self.twin.add_event(ev)
        self.publish({"type": "event", "event": ev})
        ident = self.twin.identity
        if self.repo.available and ident.db_hasta_id:
            self.repo.submit("insert_alert", ident.db_oturum_id, ident.db_hasta_id, parca_id, ev["sim_time_s"],
                             ev["type"], ev["category"], ev["severity"], ev["message"], ev["score"], ev["similarity"])
        # Kritik uyarıyı hekime e-posta/SMS ile bildir (rapor 12; alıcı .env'de tanımlıysa)
        if ev.get("severity") in ("kritik", "uyarı"):
            try:
                from .bildirim import get_bildirim
                get_bildirim().uyari_bildir(ev, ident.synthetic_name, ident.db_hasta_id, self.rec.record_id)
            except Exception:  # noqa: BLE001  – bildirim hatası akışı durdurmaz
                log.debug("Bildirim üretilemedi", exc_info=True)

    # ------------------------------------------------------------------ parça işçisi
    def _segment_loop(self):
        while not self._stop.is_set():
            item = self.sq.get()
            if item is None:
                return
            token, idx, a, seg, t_enq = item
            if token != self.token:
                continue
            try:
                self._process_segment(idx, a, seg, t_enq)
            except Exception:  # noqa: BLE001
                self.m["segment_errors"] += 1
                log.exception("Parça analizi hatası (parça %d)", idx)

    def _process_segment(self, idx: int, a: int, seg: np.ndarray, t_enq: float):
        t0 = time.perf_counter()
        an = analyze_segment(seg, self.fs, settings.proc.common_fs, settings.proc.notch_hz)
        t1 = time.perf_counter()
        z = self.vs.embed(an.features)
        ident = self.twin.identity
        sim = self.vs.search(z, k=self.k, **self.filters)
        t2 = time.perf_counter()
        parca_id = None
        self_nov = {}
        if self.repo.available and ident.db_oturum_id:
            try:
                parca_id = self.repo.insert_live_segment(ident.db_kayit_id, ident.db_oturum_id, ident.db_hasta_id,
                                                         a / self.fs, self.seg_len / self.fs, an.measurements,
                                                         an.rhythm, z, ident.age, ident.sex)
                nn = self.repo.search_session_history(z, ident.db_oturum_id, parca_id, k=1)
                if nn:
                    self_nov = {"similarity": round(float(np.exp(-nn[0]["dist"] ** 2 / 56)), 4),
                                "nearest_t_s": nn[0]["baslangic_sn"], "backend": "pgvector"}
            except Exception as e:  # noqa: BLE001
                log.warning("Canlı parça DB yazımı/öz-arama hatası: %s", e)
        if not self_nov and self._self_mem:
            d = np.linalg.norm(np.array(self._self_mem) - z, axis=1)
            j = int(np.argmin(d))
            self_nov = {"similarity": round(float(np.exp(-d[j] ** 2 / 56)), 4), "nearest_index": j, "backend": "bellek"}
        self._self_mem.append(z)
        self._seg_z[idx] = z
        while len(self._seg_z) > 200:
            self._seg_z.popitem(last=False)
        t3 = time.perf_counter()
        reference = self.evaluator.on_segment(a, a + self.seg_len, an.measurements.get("hr_bpm"),
                                              an.rhythm.get("v_count", 0))
        # bellek içi sinyal kesiti (ekranda "ilgili sinyal bölümü"; diske yazılmaz – FOG-17)
        disp = remove_baseline(seg[:, [1, 6, 10]], self.fs)
        disp = sps.sosfiltfilt(sps.butter(2, 40, fs=self.fs, output="sos"), disp, axis=0)[::2]
        key = f"seg{idx}"
        ref_s, ref_y = self.evaluator.ann.beats_between(a, a + self.seg_len)
        self.twin.add_snapshot(key, {
            "t_start_s": round(a / self.fs, 2), "fs": self.fs / 2, "leads": ["II", "V1", "V5"],
            "ii": np.round(disp[:, 0], 3).tolist(), "v1": np.round(disp[:, 1], 3).tolist(),
            "v5": np.round(disp[:, 2], 3).tolist(),
            "alg_beats": [[round(b / an.fs, 3), l] for b, l in zip(an.beats.tolist(), an.beat_labels)],
            "ref_beats": [[round((s - a) / self.fs, 3), str(y)] for s, y in zip(ref_s, ref_y)],
        })
        budget = settings.stream.segment_seconds / self.emulator.speed * 1000
        total = (time.perf_counter() - t0) * 1000
        timing = {"analysis_ms": round((t1 - t0) * 1000, 1), "vector_search_ms": round((t2 - t1) * 1000, 1),
                  "db_ms": round((t3 - t2) * 1000, 1), "total_ms": round(total, 1),
                  "queue_wait_ms": round((t0 - t_enq) * 1000, 1), "budget_ms": round(budget, 0),
                  "deadline_met": total + (t0 - t_enq) * 1000 < budget}
        self.seg_timings.append(timing)
        self.m["segments"] += 1
        if not timing["deadline_met"]:
            self.m["segment_deadline_miss"] += 1
        segd = {
            "index": idx, "t_start_s": round(a / self.fs, 2), "t_end_s": round((a + self.seg_len) / self.fs, 2),
            "measurements": an.measurements, "rhythm": an.rhythm, "quality": an.quality,
            "similarity": sim, "self_novelty": self_nov, "reference": reference, "parca_id": parca_id,
            "snapshot_key": key, "timing": timing, "vector": [round(float(v), 3) for v in z],
            "label_note": "Ritim ve ölçümler algoritmik tahmindir; 'reference' veri seti anotasyonudur.",
            "drug": self._segment_drug_info(idx, a, an.measurements, z, parca_id),
        }
        for ev in self.anomaly.on_segment(segd):
            self._emit_event(ev, a, a + self.seg_len, parca_id)
        self.twin.on_segment(segd)
        if self.repo.available and ident.db_oturum_id:
            snap = self.twin.snapshot()
            self.repo.submit("upsert_twin", ident.db_oturum_id, ident.db_hasta_id, snap["version"],
                             {"current": snap["current"], "sim_time_s": snap["sim_time_s"]})
        self.publish({"type": "segment", "segment": segd})

    @staticmethod
    def _drug_report(sc, res: list[dict]) -> dict:
        """Yazılı sonuç için sayılar (cümleleri arayüz kurar): bazal, şu an, tepe ve güvenlik sınırı."""
        iyi = [r for r in res if r.get("measured_dqtcf_ms") is not None]
        son = iyi[-1] if iyi else None
        tepe = max(iyi, key=lambda r: r["measured_dqtcf_ms"]) if iyi else None
        hedef_tepe = max(res, key=lambda r: r["target_ddqtcf_ms"]) if res else None
        qtcf = [r["measured_qtcf_ms"] for r in iyi if r.get("measured_qtcf_ms")]
        hr = [r["measured_dhr_bpm"] for r in iyi if r.get("measured_dhr_bpm") is not None]
        return {
            "drug": sc.drug, "drug_name": sc.info["name"], "dose": sc.info["dose"], "note": sc.info["note"],
            "baseline_qtcf_ms": round(sc.baseline["qtcf_ms"], 1), "baseline_hr_bpm": round(sc.baseline["hr_bpm"], 1),
            "baseline_spread_ms": sc.baseline.get("qtcf_spread_ms"), "gain": round(sc.gain, 3),
            "table_peak_ddqtcf_ms": sc.info["peak_ddqtcf_ms"], "table_peak_h": sc.info["peak_h"],
            "subjects": sc.table.data["subjects"],
            "now": None if son is None else {"hours": son["hours"], "dqtcf_ms": son["measured_dqtcf_ms"],
                                             "target_ddqtcf_ms": son["target_ddqtcf_ms"],
                                             "qtcf_ms": son.get("measured_qtcf_ms"), "dhr_bpm": son.get("measured_dhr_bpm")},
            "peak": None if tepe is None else {"hours": tepe["hours"], "dqtcf_ms": tepe["measured_dqtcf_ms"],
                                               "target_ddqtcf_ms": tepe["target_ddqtcf_ms"],
                                               "qtcf_ms": tepe.get("measured_qtcf_ms"),
                                               "dhr_bpm": tepe.get("measured_dhr_bpm")},
            "target_peak": None if hedef_tepe is None else {"hours": hedef_tepe["hours"],
                                                            "ddqtcf_ms": hedef_tepe["target_ddqtcf_ms"]},
            "max_qtcf_ms": round(max(qtcf), 1) if qtcf else None,
            "qtc_limit_ms": settings.alerts.qtc_limit_ms,
            "dhr_bpm": (tepe or son or {}).get("measured_dhr_bpm"),     # tepe anındaki nabız değişimi
            "max_dhr_bpm": round(max(hr, key=abs), 1) if hr else None,
            "target_dhr_bpm": None if hedef_tepe is None else hedef_tepe["target_ddhr_bpm"],
            "segments": len(res), "measured_segments": len(iyi), "outliers": sc.outliers,
            "reached_peak": bool(res and res[-1]["hours"] >= sc.info["peak_h"]),
        }

    def _segment_drug_info(self, idx: int, a: int, meas: dict, z: np.ndarray | None = None,
                           parca_id: int | None = None) -> dict | None:
        """Parça için ilaç hedefi (ECGRDVQ ortalaması) ↔ algoritmanın simüle sinyalde ölçtüğü değişim (FG-04)."""
        sc, tr = self.scenario, self.drug_tr
        if sc is None or tr is None:
            return None
        mid_out = a + self.seg_len / 2
        t_rec = float(tr.out_to_in(mid_out)) / self.fs
        if t_rec < sc.dose_t_s:          # parça ilaç anından önceki sinyali içeriyor
            return None
        eff = sc.effect_at(t_rec)
        q = meas.get("qtcf_ms")
        hr = meas.get("hr_bpm")
        # 10 saniyede 100 ms'den fazla QTcF sıçraması fizyolojik değildir: ölçüm sayılmaz (DEGISIKLIKLER §15)
        ref = float(np.median(list(sc.kabul))) if sc.kabul else sc.baseline["qtcf_ms"]
        sapma = settings.drug.outlier_jump_ms
        atlandi = q is not None and abs(q - ref) > sapma
        if q is not None and not atlandi:
            sc.kabul.append(q)
        if atlandi:
            sc.outliers += 1
        measured = None if (q is None or atlandi) else round(q - sc.baseline["qtcf_ms"], 1)
        r = {"segment_index": idx, "t_out_s": round(mid_out / self.fs, 1), "t_record_s": round(t_rec, 1),
             "hours": round(eff.hours, 3), "target_ddqtcf_ms": round(eff.ddqtcf_ms, 1),
             "target_sd_ms": round(eff.ddqtcf_sd, 1), "target_ddhr_bpm": round(eff.ddhr_bpm, 1),
             "measured_qtcf_ms": q, "measured_dqtcf_ms": measured,
             "measured_dhr_bpm": None if hr is None else round(hr - sc.baseline["hr_bpm"], 1),
             "error_ms": None if measured is None else round(measured - eff.ddqtcf_ms, 1),
             "measurement_outlier": bool(atlandi), "gain": round(sc.gain, 3),
             "applied_ddqtcf_ms": round(eff.ddqtcf_ms * sc.gain, 1),
             "drug": sc.drug, "baseline_qtcf_ms": round(sc.baseline["qtcf_ms"], 1)}
        # FG-11: değişim vektörü (parça − ilaç öncesi bazal) ve benzer ilaç yanıtları (FG-15…24)
        rs = get_drug_response_search()
        bz = getattr(sc, "baseline_z", None)
        if rs is not None and z is not None and bz is not None:
            dz = np.asarray(z, np.float32) - bz
            r["dz"] = [round(float(v), 4) for v in dz]
            flt = {k: v for k, v in self.filters.items() if k in ("sex", "age_min", "age_max")}
            r["similar"] = rs.search(dz, k=self.k, drug=self.drug_query.get("drug"),
                                     include_simulations=self.drug_query.get("include_simulations", True),
                                     exclude_scenario=getattr(sc, "scenario_id", None), **flt)
            r["similar_top_drug"] = r["similar"]["top_drug"]
            r["similar_top"] = r["similar"]["top_similarity"]
        sc.results.append(r)
        # VTG-21: senaryo parçası (hedef ↔ ölçülen + değişim vektörü) veri tabanına yazılır
        if self.repo.available and getattr(sc, "db_kayitli", False):
            self.repo.submit("senaryo_parca_ekle", sc.scenario_id, len(sc.results), parca_id,
                             {k: v for k, v in r.items() if k not in ("dz", "similar")},
                             None if z is None or bz is None else (np.asarray(z, np.float32) - bz))
        return {k: v for k, v in r.items() if k != "dz"}

    # ------------------------------------------------------------------ metrikler
    def metrics(self) -> dict:
        lat = np.array(self.lat_ms) if self.lat_ms else np.zeros(1)
        st = list(self.seg_timings)
        tot = np.array([s["total_ms"] for s in st]) if st else np.zeros(1)
        vs = np.array(self.vs.latencies_ms) if self.vs.latencies_ms else np.zeros(1)
        mi = self.proc.memory_info()
        return {
            "packet_latency_ms": {"p50": round(float(np.percentile(lat, 50)), 2), "p95": round(float(np.percentile(lat, 95)), 2),
                                  "max": round(float(lat.max()), 2)},
            "packet_queue_depth": self.pq.qsize(), "segment_queue_depth": self.sq.qsize(),
            "counters": dict(self.m), "emulator": self.emulator.stats(),
            "segment_processing_ms": {"p50": round(float(np.percentile(tot, 50)), 1), "p95": round(float(np.percentile(tot, 95)), 1),
                                      "last": st[-1] if st else None},
            "vector_search_ms": {"p50": round(float(np.percentile(vs, 50)), 2), "p95": round(float(np.percentile(vs, 95)), 2),
                                 "backend": self.vs.backend},
            "db": {"available": self.repo.available, "error": self.repo.last_error, "writes": self.repo.write_count,
                   "write_errors": self.repo.write_errors, "write_queue": self.repo.queue_depth()},
            "process": {"rss_mb": round(mi.rss / 2 ** 20, 1), "cpu_percent": self.proc.cpu_percent(None),
                        "threads": self.proc.num_threads()},
            "twin_memory_kb": self.twin.memory_estimate_kb(),
            "drug_transformer": dict(self.drug_tr.stats) if self.drug_tr else None,
            "validation": self.evaluator.summary(),
        }


class SessionManager:
    """Tek aktif izlem oturumu (K-06: tek dizüstü, tek kullanıcı prototipi)."""

    def __init__(self):
        self.session: MonitoringSession | None = None
        self.publish = lambda msg: None
        self.lock = threading.RLock()

    def load(self, record_id: str, start_s: float = 0.0, speed: float = 1.0, k: int = 10, filters=None,
             drop_probability: float = 0.0) -> MonitoringSession:
        with self.lock:
            if self.session:
                self.session.stop()
            self.session = MonitoringSession(record_id, start_s, speed, k, filters, self._pub, drop_probability)
            self._pub({"type": "loaded", "record_id": record_id, "twin": self.session.twin.snapshot(),
                       "stream": self.session.emulator.stats()})
            return self.session

    def _pub(self, msg):
        try:
            self.publish(msg)
        except Exception:  # noqa: BLE001
            log.exception("yayın hatası")

    def require(self) -> MonitoringSession:
        if not self.session:
            raise RuntimeError("Önce bir kayıt yükleyin")
        return self.session

    def reset(self):
        with self.lock:
            s = self.require()
            return self.load(s.rec.record_id, s.start_sample / s.fs, s.emulator.speed, s.k, s.filters)
