"""Data Stream Emulator: kayıtlı INCART dosyasını gerçek bir EKG cihazından geliyormuş gibi oynatır.

ÖNEMLİ: Veri kaynağı DOSYA TABANLIDIR (yeniden oynatma). Üretilen paketler canlı hasta verisi değildir;
her pakette `source="file-replay"` alanı bulunur.

* Gerçek örnekler kronolojik sırayla, küçük paketler hâlinde (varsayılan 32 örnek ≈ 125 ms @257 Hz) aktarılır.
* Hız, kaydın gerçek örnekleme frekansına bağlıdır: hedef zaman = t0 + (gönderilen_örnek / (fs · hız)).
  Mutlak zamanlama kullanıldığından kayma (drift) birikmez; geride kalınırsa paketler art arda gönderilir.
* Başlat / duraklat / devam / sıfırla / zamana atla / hız değiştir desteklenir.
* Paket kuyruğu doluysa paket düşürülür ve `dropped_packets` sayacı artar (paket kaybı ölçümü).
* Test amaçlı yapay paket kaybı enjeksiyonu (`drop_probability`) bütünlük kontrolünü doğrulamak içindir.
"""
from __future__ import annotations

import logging
import queue
import random
import threading
import time
import zlib
from dataclasses import dataclass
from enum import Enum

import numpy as np

from .dataset_manager import RecordReader

log = logging.getLogger(__name__)


class StreamState(str, Enum):
    IDLE = "hazır"
    RUNNING = "çalışıyor"
    PAUSED = "duraklatıldı"
    FINISHED = "kayıt sonu"
    STOPPED = "durduruldu"


@dataclass
class Packet:
    seq: int
    record_id: str
    start_sample: int
    fs: float
    samples: np.ndarray          # (n, 12) float32, mV
    leads: list
    emitted_at: float            # time.perf_counter() (duvar saati, gecikme ölçümü için)
    checksum: int
    source: str = "file-replay"  # açıkça: dosya tabanlı simülasyon
    session_token: int = 0

    @property
    def t_record(self) -> float:
        return self.start_sample / self.fs


def packet_checksum(samples: np.ndarray) -> int:
    return zlib.crc32(np.ascontiguousarray(samples, dtype=np.float32).tobytes())


class DataStreamEmulator:
    def __init__(self, reader: RecordReader, record_id: str, out_queue: queue.Queue,
                 packet_samples: int = 32, speed: float = 1.0, start_sample: int = 0,
                 drop_probability: float = 0.0, session_token: int = 0):
        self.reader = reader
        self.record_id = record_id
        self.fs = reader.fs
        self.out = out_queue
        self.packet_samples = packet_samples
        self.speed = float(speed)
        self.position = int(start_sample)
        self.state = StreamState.IDLE
        self.seq = 0
        self.drop_probability = drop_probability
        self.session_token = session_token
        # metrikler
        self.sent_packets = 0
        self.dropped_packets = 0          # kuyruk taşması
        self.injected_drops = 0           # test enjeksiyonu
        self.sent_samples = 0
        self.max_lateness_ms = 0.0
        self.lateness_ms: list[float] = []
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stop = False
        self._anchor_wall = 0.0
        self._anchor_pos = 0
        self.wall_started = None

    # ------------------------------------------------------------------ kontrol
    def start(self):
        with self._cv:
            if self._thread is None:
                self._stop = False
                self._thread = threading.Thread(target=self._run, name=f"emulator-{self.record_id}", daemon=True)
                self.state = StreamState.RUNNING
                self._reanchor()
                self.wall_started = time.time()
                self._thread.start()
            elif self.state == StreamState.PAUSED:
                self.resume()

    def pause(self):
        with self._cv:
            if self.state == StreamState.RUNNING:
                self.state = StreamState.PAUSED
                self._cv.notify_all()

    def resume(self):
        with self._cv:
            if self.state == StreamState.PAUSED:
                self.state = StreamState.RUNNING
                self._reanchor()
                self._cv.notify_all()

    def stop(self):
        with self._cv:
            self._stop = True
            self.state = StreamState.STOPPED
            self._cv.notify_all()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)

    def set_speed(self, speed: float):
        if speed <= 0 or speed > 50:
            raise ValueError("hız 0 ile 50 arasında olmalı")
        with self._cv:
            self.speed = float(speed)
            self._reanchor()
            self._cv.notify_all()

    def seek(self, sample: int):
        with self._cv:
            self.position = int(np.clip(sample, 0, self.reader.n_samples - 1))
            self._reanchor()
            if self.state == StreamState.FINISHED:
                self.state = StreamState.PAUSED
            self._cv.notify_all()

    def _reanchor(self):
        self._anchor_wall = time.perf_counter()
        self._anchor_pos = self.position

    @property
    def t_record(self) -> float:
        return self.position / self.fs

    # ------------------------------------------------------------------ döngü
    def _run(self):
        log.info("Emülatör başladı: %s fs=%.0f hız=%.1fx konum=%.1fs", self.record_id, self.fs, self.speed, self.t_record)
        try:
            while True:
                with self._cv:
                    while self.state == StreamState.PAUSED and not self._stop:
                        self._cv.wait(timeout=0.5)
                    if self._stop:
                        return
                    if self.position >= self.reader.n_samples:
                        self.state = StreamState.FINISHED
                        log.info("Kayıt sonu: %s", self.record_id)
                        self.out.put(None)   # akış sonu işareti
                        return
                    due = self._anchor_wall + (self.position + self.packet_samples - self._anchor_pos) / (self.fs * self.speed)
                now = time.perf_counter()
                if due > now:
                    # duraklat/hız komutlarına hızlı yanıt için koşul değişkeninde bekle
                    with self._cv:
                        self._cv.wait(timeout=due - now)
                        if self.state != StreamState.RUNNING or self._stop:
                            continue
                        # bekleme sırasında hız/konum değiştiyse yeniden hesapla
                        due2 = self._anchor_wall + (self.position + self.packet_samples - self._anchor_pos) / (self.fs * self.speed)
                        if due2 - time.perf_counter() > 0.0005:
                            continue
                else:
                    late = (now - due) * 1000
                    self.lateness_ms.append(late)
                    self.max_lateness_ms = max(self.max_lateness_ms, late)
                    if len(self.lateness_ms) > 2000:
                        self.lateness_ms = self.lateness_ms[-1000:]
                self._emit_one()
        except Exception:  # noqa: BLE001
            log.exception("Emülatör hatası")
            self.state = StreamState.STOPPED

    def _emit_one(self):
        with self._cv:
            start = self.position
            stop = min(self.reader.n_samples, start + self.packet_samples)
            self.position = stop
        x = self.reader.read(start, stop)
        pkt = Packet(seq=self.seq, record_id=self.record_id, start_sample=start, fs=self.fs, samples=x,
                     leads=self.reader.leads, emitted_at=time.perf_counter(), checksum=packet_checksum(x),
                     session_token=self.session_token)
        self.seq += 1
        if self.drop_probability and random.random() < self.drop_probability:
            self.injected_drops += 1
            return
        try:
            self.out.put_nowait(pkt)
            self.sent_packets += 1
            self.sent_samples += len(x)
        except queue.Full:
            self.dropped_packets += 1

    def stats(self) -> dict:
        lat = np.array(self.lateness_ms[-500:]) if self.lateness_ms else np.zeros(1)
        return {
            "state": self.state.value, "record_id": self.record_id, "fs": self.fs, "speed": self.speed,
            "position_s": round(self.t_record, 3), "duration_s": round(self.reader.n_samples / self.fs, 1),
            "sent_packets": self.sent_packets, "dropped_packets_queue_full": self.dropped_packets,
            "injected_drops": self.injected_drops, "sent_samples": self.sent_samples,
            "scheduler_lateness_p95_ms": round(float(np.percentile(lat, 95)), 2),
            "packet_samples": self.packet_samples, "packet_ms": round(self.packet_samples / self.fs * 1000, 1),
            "source": "file-replay",
        }
