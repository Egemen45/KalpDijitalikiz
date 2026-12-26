"""İlaç simülasyonu testleri (FG-42…44). Gerçek ECGRDVQ ve INCART verisi gerekir.
Çalıştırma: py -3.13 -m pytest -v tests/test_drug_simulation.py"""
import time

import numpy as np
import pytest

from cardiac_twin.config import settings
from cardiac_twin.dataset_manager import get_dataset_manager
from cardiac_twin.drug_effects import DrugEffectTable, build_table
from cardiac_twin.drug_simulation import DrugScenario, DrugSignalTransformer
from cardiac_twin.pipeline import SessionManager

REC = "I61"


@pytest.fixture(scope="module")
def table():
    return DrugEffectTable(build_table())


def test_effect_table_matches_known_pharmacology(table):
    """Dofetilid ve kinidin belirgin QT uzatır, verapamil uzatmaz, plasebo tanım gereği 0."""
    d = table.data["drugs"]
    assert table.data["subjects"] == 22
    assert 65 <= d["dofetilid"]["peak_ddqtcf_ms"] <= 95 and 1.5 <= d["dofetilid"]["peak_h"] <= 3.5
    assert 65 <= d["kinidin"]["peak_ddqtcf_ms"] <= 95
    assert d["verapamil"]["peak_ddqtcf_ms"] < 10
    assert all(p["ddqtcf_ms"] == 0 for p in d["plasebo"]["points"])
    assert table.effect("dofetilid", 0).ddqtcf_ms == 0                      # ilaç anında etki yok
    assert table.effect("dofetilid", 30).finished                           # 24 sa sonrası: senaryo biter
    e = table.effect("dofetilid", 2.25)                                     # zaman noktaları arası doğrusal
    a, b = table.effect("dofetilid", 2.0).ddqtcf_ms, table.effect("dofetilid", 2.5).ddqtcf_ms
    assert abs(e.ddqtcf_ms - (a + b) / 2) < 1e-6


def test_applied_effect_is_calibrated(table):
    """Sinyale uygulanan etki = hedef × kalibrasyon katsayısı; hedefin kendisi değişmez (FG-04)."""
    from cardiac_twin.config import settings as st
    sc = DrugScenario("dofetilid", table, 0.0, 60.0, {"qtcf_ms": 400.0, "hr_bpm": 70.0}, REC)
    assert sc.gain == st.drug.gain == pytest.approx(1.07, abs=0.15)      # ölçülen eksikliği telafi eder
    hedef = sc.effect_at(2.5 * 60)
    uyg = sc.applied_effect_at(2.5 * 60)
    assert uyg.ddqtcf_ms == pytest.approx(sc.gain * hedef.ddqtcf_ms) and uyg.ddqtcf_ms > hedef.ddqtcf_ms
    assert uyg.ddhr_bpm == hedef.ddhr_bpm                                # kalp hızı etkisi olduğu gibi
    sc.finished = True
    assert sc.applied_effect_at(2.5 * 60).ddqtcf_ms == 0.0               # durdurulan senaryoda etki yok


@pytest.mark.parametrize("kayit,t,beklenen", [("I42", 300, "kararsız"), ("I36", 300, "hızlı")])
def test_uygun_olmayan_kayitta_senaryo_reddedilir(kayit, t, beklenen):
    """QT ölçümü sıçrayan ya da ritmi esnetmeye yer bırakmayan kayıtta senaryo reddedilir (K-12).

    I36'da dakikada ~167 atımda T dalgası ile sonraki atım arasında pay kalmıyor: eski kodda vuruların
    %98'i atlanıyor ama ekranda yine de ΔQTcF değeri çıkıyordu.
    """
    sm = SessionManager()
    sm.publish = lambda m: None
    s = sm.load(kayit, start_s=t, speed=10.0)
    try:
        s.start()
        time.sleep(14)                                # ≈ 140 sn akış -> 14 parça
        with pytest.raises(RuntimeError) as e:
            s.start_drug("dofetilid", 60)
        assert beklenen in str(e.value)
    finally:
        s.stop()


def _run_transformer(drug, table, seconds=90, packet=32):
    r = get_dataset_manager().open_reader(REC)
    x = r.read(0, int(seconds * r.fs))
    sc = DrugScenario(drug, table, 0.0, 10.0, {"qtcf_ms": 400.0, "hr_bpm": 70.0}, REC)
    tr = DrugSignalTransformer(r.fs, 0, 0, sc)
    outs, pos = [], 0
    for i in range(0, len(x), packet):
        s, y = tr.push(x[i:i + packet])
        assert s == pos, "çıkış örnek indeksleri kesintisiz olmalı"
        pos += len(y)
        outs.append(y)
    return x, np.concatenate(outs), tr


def test_placebo_transformer_is_exact_identity(table):
    """Etki 0 iken (plasebo) dönüştürücü sinyali bit bit aynen aktarmalı (yalnızca gecikmeli)."""
    x, y, tr = _run_transformer("plasebo", table)
    assert len(y) > 0.9 * len(x)
    assert np.array_equal(y, x[:len(y)])
    assert tr.stats["warped_beats"] > 50 and tr.stats["skipped_beats"] == 0


def test_mapping_is_monotonic_and_invertible(table):
    """Giriş ↔ çıkış zaman eşlemesi monoton ve tersinir olmalı (anotasyonların taşınması buna dayanır)."""
    x, y, tr = _run_transformer("kinidin", table)
    ai, ao = np.array(tr.anchors_in), np.array(tr.anchors_out)
    assert np.all(np.diff(ai) > 0) and np.all(np.diff(ao) > 0)
    s = np.linspace(ai[0], ai[-1], 500)
    assert np.allclose(tr.out_to_in(tr.in_to_out(s)), s, atol=1e-6)
    assert len(y) < len(x) - 0.03 * len(x)           # kinidin kalp hızını artırır -> daha kısa çıkış


def test_dofetilide_session_end_to_end():
    """Uçtan uca: algoritmanın simüle sinyalde ölçtüğü ΔQTcF hedefi izlemeli, ritim korunmalı, uyarı üretilmeli."""
    sm = SessionManager()
    msgs = []
    sm.publish = msgs.append
    s = sm.load(REC, start_s=0, speed=10.0)
    s.start()
    time.sleep(7)                                   # ≈ 70 sn bazal (en az 5 ölçülmüş parça)
    info = s.start_drug("dofetilid", 60)
    assert info["baseline"]["qtcf_ms"] > 300
    time.sleep(22)                                  # ≈ 3,5 ilaç saati
    s.pause()
    time.sleep(1.5)
    try:
        st = s._drug_state()
        res = [r for r in st["results"] if r["measured_dqtcf_ms"] is not None]
        assert len(res) >= 15
        err = np.array([r["error_ms"] for r in res])
        assert np.mean(np.abs(err)) <= 7, err                   # kapalı döngüyle başarı ölçütü (DEGISIKLIKLER §15)
        peak = max(res, key=lambda r: r["measured_dqtcf_ms"])
        assert peak["measured_dqtcf_ms"] > 65 and 1.5 <= peak["hours"] <= 3.5
        assert st["summary"]["gain"] == settings.drug.gain
        rap = st["report"]
        assert rap["peak"]["dqtcf_ms"] > 65 and rap["baseline_qtcf_ms"] > 300 and rap["subjects"] == 22
        val = s.evaluator.summary()
        assert val["qrs_sensitivity_pct"] >= 99 and val["qrs_ppv_pct"] >= 99   # anotasyonlar eşlemeyle taşındı
        assert any(e["type"] == "İlaç sonrası QTc artışı" for e in s.twin.events)
        assert s.m["segment_errors"] == 0 and s.m["integrity_errors"] == 0
        assert any(m.get("source") == "simulated-drug" for m in msgs if m["type"] == "samples")
    finally:
        s.stop()


def test_drug_response_archive_and_hybrid_search():
    """Değişim vektörü arşivi (FG-11) ve filtreli arama (FG-15…24)."""
    from cardiac_twin.drug_response_search import get_drug_response_search
    rs = get_drug_response_search()
    assert rs is not None, "önce scripts.extract_ecgrdvq_features çalıştırılmalı"
    A = rs.A
    assert A["V"].shape[1] == 28 and len(A["V"]) > 1500
    assert set(A["drug"]) == {"dofetilid", "kinidin", "ranolazin", "verapamil", "plasebo"}
    i = int(np.where((A["drug"] == "dofetilid") & (A["hours"] == 2.5))[0][0])
    r = rs.search(A["V"][i], k=10, include_simulations=False, exclude_subject=int(A["subject"][i]))
    assert len(r["neighbors"]) == 10 and all(n["subject"] != A["subject"][i] for n in r["neighbors"])
    assert abs(sum(r["drug_ratio"].values()) - 1) < 1e-6 and r["neighbor_mean_ddqtcf_ms"] is not None
    f = rs.search(A["V"][i], k=5, drug="verapamil", sex="F", include_simulations=False)
    assert all(n["drug"] == "verapamil" and n["sex"] == "F" for n in f["neighbors"])
    assert rs.search(A["V"][i], k=10, age_min=200, include_simulations=False)["reliability_warning"]


def test_session_similar_responses_and_past_scenarios():
    """Canlı senaryoda her parça için benzer ilaç yanıtları bulunmalı; biten senaryo aranabilir olmalı (FG-15)."""
    from cardiac_twin.drug_response_search import get_drug_response_search
    rs = get_drug_response_search()
    n0 = len(rs.sim_store)
    sm = SessionManager()
    msgs = []
    sm.publish = msgs.append
    s = sm.load(REC, start_s=0, speed=10.0)
    s.start()
    time.sleep(7)
    s.start_drug("dofetilid", 60)
    time.sleep(18)
    s.stop_drug()
    time.sleep(1.5)
    try:
        segs = [m["segment"]["drug"] for m in msgs if m["type"] == "segment" and m["segment"].get("drug")]
        assert segs and all(d["similar"]["neighbors"] for d in segs)
        strong = [d for d in segs if 1.5 <= d["hours"] <= 3.5]
        assert strong
        # etkinin yoğun olduğu saatlerde komşuların çoğunluğu QT uzatan ilaçlardan olmalı
        qt = np.mean([sum(n["drug"] in ("dofetilid", "kinidin") for n in d["similar"]["neighbors"]) / len(d["similar"]["neighbors"])
                      for d in strong])
        assert qt >= 0.5, qt
        assert len(rs.sim_store) > n0                              # biten senaryo arşive eklendi
        assert "dz" not in segs[0]                                 # ham değişim vektörü yayınlanmaz
    finally:
        s.stop()


def test_drug_requires_baseline_and_seek_ends_scenario():
    sm = SessionManager()
    sm.publish = lambda m: None
    s = sm.load(REC, start_s=0, speed=10.0)
    try:
        with pytest.raises(RuntimeError):
            s.start_drug("dofetilid", 60)               # akış yok -> bazal yok
        with pytest.raises(ValueError):
            s.start_drug("aspirin", 60)
        s.start()
        time.sleep(7)
        s.start_drug("kinidin", 60)
        time.sleep(2)
        assert s.scenario is not None and s.drug_tr is not None
        s.seek(600)
        time.sleep(1.5)
        assert s.scenario is None and s.drug_tr is None
        assert s.past_scenarios and s.past_scenarios[-1]["end_reason"].startswith("zamana atlama")
        assert s.evaluator.ann is s.base_ann
    finally:
        s.stop()
