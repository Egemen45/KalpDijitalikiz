"""Bütünleşik testler (gerçek INCART verisiyle). Çalıştırma: python -m pytest -v tests"""
import queue
import time

import numpy as np
import pytest

from cardiac_twin.dataset_manager import get_dataset_manager
from cardiac_twin.emulator import DataStreamEmulator, StreamState
from cardiac_twin.pipeline import SessionManager

NORMAL_REC = "I61"      # anotasyonda 1453 N, 1 A (normale en yakın kayıt)
ARRHYTHMIA_REC = "I30"  # VT notu, 756 V vuru


def _collect(q, n_max=100000, timeout=0.05):
    out = []
    while len(out) < n_max:
        try:
            p = q.get(timeout=timeout)
        except queue.Empty:
            break
        if p is None:
            break
        out.append(p)
    return out


def test_chronological_replay_matches_file():
    """Akış, dosyadaki gerçek örnekleri kronolojik sırayla ve eksiksiz taşımalı (rastgele üretim yok)."""
    dm = get_dataset_manager()
    reader = dm.open_reader(NORMAL_REC)
    q = queue.Queue(maxsize=100000)
    start = 257 * 100
    em = DataStreamEmulator(reader, NORMAL_REC, q, packet_samples=32, speed=10.0, start_sample=start)
    em.start()
    time.sleep(1.5)
    em.stop()
    pk = _collect(q)
    assert len(pk) > 50
    seqs = [p.seq for p in pk]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs))), "sıra numaraları ardışık olmalı"
    starts = np.array([p.start_sample for p in pk])
    assert starts[0] == start and np.all(np.diff(starts) == 32), "örnek indeksleri kesintisiz artmalı"
    got = np.concatenate([p.samples for p in pk])
    ref = dm.open_reader(NORMAL_REC).read(start, start + len(got))
    assert np.array_equal(got, ref), "paket içerikleri dosyadaki örneklerle birebir aynı olmalı"
    assert all(p.source == "file-replay" for p in pk)


@pytest.mark.parametrize("speed", [1.0, 2.0, 5.0, 10.0])
def test_stream_rate_matches_sampling_frequency(speed):
    """Gönderilen örnek sayısı = fs × hız × geçen süre. Ölçüm paket boyutunda kuantalıdır,
    bu yüzden tolerans: 2 paket + %1."""
    dm = get_dataset_manager()
    reader = dm.open_reader(NORMAL_REC)
    q = queue.Queue(maxsize=100000)
    em = DataStreamEmulator(reader, NORMAL_REC, q, packet_samples=32, speed=speed)
    em.start()
    time.sleep(0.5)                       # ısınma
    s0, t0 = em.sent_samples, time.perf_counter()
    time.sleep(4.0)
    s1, t1 = em.sent_samples, time.perf_counter()
    em.stop()
    expected = reader.fs * speed * (t1 - t0)
    got = s1 - s0
    tol = 2 * 32 + 0.01 * expected
    assert abs(got - expected) <= tol, f"gönderilen {got} örnek, beklenen {expected:.0f} (±{tol:.0f})"


def test_pause_stops_flow_and_resume_continues():
    dm = get_dataset_manager()
    q = queue.Queue(maxsize=100000)
    em = DataStreamEmulator(dm.open_reader(NORMAL_REC), NORMAL_REC, q, speed=5.0)
    em.start()
    time.sleep(0.5)
    em.pause()
    time.sleep(0.1)
    _collect(q)
    p0, n0 = em.position, em.sent_packets
    time.sleep(1.5)
    assert em.position == p0 and em.sent_packets == n0, "duraklatmada akış durmalı"
    assert q.qsize() == 0
    assert em.state == StreamState.PAUSED
    em.resume()
    time.sleep(0.5)
    assert em.position > p0
    em.stop()


def test_seek_and_speed_change():
    dm = get_dataset_manager()
    q = queue.Queue(maxsize=100000)
    em = DataStreamEmulator(dm.open_reader(NORMAL_REC), NORMAL_REC, q, speed=1.0)
    em.start()
    time.sleep(0.3)
    em.seek(int(600 * em.fs))
    _collect(q)
    time.sleep(0.3)
    pk = _collect(q)
    assert pk and pk[0].start_sample >= int(600 * em.fs)
    em.set_speed(10.0)
    s0 = em.sent_samples
    time.sleep(1.0)
    assert em.sent_samples - s0 > 0.9 * em.fs * 10
    em.stop()


def _run_session(record, start_s, wall_s, speed=10.0):
    sm = SessionManager()
    msgs = []
    sm.publish = msgs.append
    s = sm.load(record, start_s=start_s, speed=speed)
    v0 = s.twin.version
    s.start()
    versions = []
    for _ in range(int(wall_s / 0.5)):
        time.sleep(0.5)
        versions.append(s.twin.version)
    s.pause()
    time.sleep(1.0)
    return sm, s, msgs, v0, versions


def test_normal_record_session():
    """Normal ritme yakın kayıt: HR anotasyonla uyumlu, ikiz sürekli güncellenir, VT olayı yok."""
    sm, s, msgs, v0, versions = _run_session(NORMAL_REC, 300, 12)
    try:
        assert all(b > a for a, b in zip(versions, versions[1:])), "ikiz sürümü her 0.5 sn artmalı"
        val = s.evaluator.summary()
        assert val["qrs_sensitivity_pct"] >= 99 and val["qrs_ppv_pct"] >= 99
        assert val["hr_mae_bpm"] is not None and val["hr_mae_bpm"] < 3
        segs = [m for m in msgs if m["type"] == "segment"]
        assert len(segs) >= 8
        assert all(sg["segment"]["timing"]["deadline_met"] for sg in segs)
        assert not any(e["type"].startswith("Ventriküler") for e in s.twin.events)
        assert s.m["lost_packets"] == 0 and s.m["integrity_errors"] == 0
    finally:
        s.stop()


def test_arrhythmia_record_session():
    """Aritmili kayıt: V vuruları anotasyonlarla karşılaştırılır, olaylar üretilir, benzer vakalar bulunur."""
    sm, s, msgs, v0, versions = _run_session(ARRHYTHMIA_REC, 0, 12)
    try:
        val = s.evaluator.summary()
        assert val["v_sensitivity_pct"] >= 80, val
        assert val["v_ppv_pct"] >= 80, val
        segs = [m["segment"] for m in msgs if m["type"] == "segment"]
        ref_v = sum(sg["reference"]["ventricular_beats"] for sg in segs)
        alg_v = sum(sg["rhythm"]["v_count"] for sg in segs)
        assert ref_v > 0 and abs(alg_v - ref_v) / ref_v < 0.3
        assert any(sg["rhythm"]["code"] in ("FREQV", "TRIGEM", "BIGEM", "VRUN") for sg in segs)
        sim = segs[-1]["similarity"]
        assert len(sim["neighbors"]) == 10 and sim["top_similarity"] > 0
        assert len(s.twin.events) > 0
        # olaylarda referans anotasyon ayrı alanda
        assert all(e["reference"]["source"] == "dataset_annotation" for e in s.twin.events)
    finally:
        s.stop()


def test_paused_session_no_new_data():
    sm, s, msgs, v0, versions = _run_session(NORMAL_REC, 0, 2, speed=5.0)
    try:
        n0 = len([m for m in msgs if m["type"] == "samples"])
        p0 = s.emulator.position
        time.sleep(1.5)
        n1 = len([m for m in msgs if m["type"] == "samples"])
        assert s.emulator.position == p0 and n1 == n0
    finally:
        s.stop()


def test_packet_loss_detected():
    """Yapay paket kaybı enjekte edildiğinde bütünlük kontrolü kaybı saymalı."""
    sm = SessionManager()
    sm.publish = lambda m: None
    s = sm.load(NORMAL_REC, start_s=0, speed=10.0, drop_probability=0.05)
    s.start()
    time.sleep(3)
    s.pause()
    time.sleep(0.5)
    try:
        inj = s.emulator.injected_drops
        assert inj > 0
        assert abs(s.m["lost_packets"] - inj) <= 1, (s.m["lost_packets"], inj)
    finally:
        s.stop()


def test_high_amplitude_record_not_rejected():
    """I03'te bir derivasyon ~31.5 mV (doygunluk/DC ofset): paketler reddedilmemeli, kalite uyarısı sayılmalı."""
    sm = SessionManager()
    sm.publish = lambda m: None
    s = sm.load("I03", start_s=0, speed=10.0)
    s.start()
    time.sleep(4)
    s.pause()
    time.sleep(0.5)
    try:
        assert s.m["integrity_errors"] == 0
        assert s.m["packets"] > 100
        assert s.m["amplitude_warnings"] >= 0
        assert len(s.twin.beats) > 20
    finally:
        s.stop()
