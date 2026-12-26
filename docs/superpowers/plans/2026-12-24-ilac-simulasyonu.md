# İlaç simülasyonu düzeltmeleri ve ana ekran arayüzü – uygulama planı

**Spec:** `docs/superpowers/specs/2026-12-24-ilac-simulasyonu-design.md`
**Hedef:** uygulanan ilaç etkisi ölçülen sonuca eşit çıksın; bekleme ve sonuç ana ekranda görünsün.

## Global kısıtlar

- `signal_processing.py`, `scaler.json`, öznitelik dosyaları ve PTB-XL/ECGRDVQ arşivleri değişmez.
- Türkçe kod yorumu, mesaj ve arayüz metni; parola/gizli bilgi hiçbir yere yazılmaz.
- Her web dosyası değişiminde `?v=` artırılır.

## Review Focus (testi olan sınır durumlar)

1. Plasebo (hedef 0): kapalı döngü katsayısı dondurulmalı, sinyal bit bit aynı kalmalı.
2. Ölçülemeyen parça (QTcF `None`): katsayı ve özet bozulmamalı.
3. Sıçrama (>100 ms): hataya ve katsayıya girmemeli, sayılmalı.
4. Senaryo durdurulup yeniden başlatılınca katsayı sıfırlanmalı.
5. Kayıt değiştirme / zamana atlama sırasında ilaç şeridi ekrandan kalkmalı.

## Görev 1 – Kapalı döngü katsayısı

- Değişen: `cardiac_twin/config.py` (DrugSimConfig: `gain_seed=1.07`, `gain_k=0.35`,
  `gain_min=0.8`, `gain_max=1.3`, `gain_min_target_ms=15.0`, `outlier_jump_ms=100.0`,
  `baseline_window_segments=12`), `cardiac_twin/drug_simulation.py` (`DrugScenario.gain`,
  `effect_at` katsayıyı uygular, `params()` katsayıyı bildirir), `cardiac_twin/pipeline.py`
  (`_segment_drug_info`: ölçüm kabulü + katsayı güncellemesi).
- Test: `tests/test_drug_simulation.py::test_closed_loop_tracks_target`
  (I61, dofetilid, 10x, 3,5 ilaç saati → MAE ≤ 6 ms ve tepe ölçülen ≥ 70 ms).

## Görev 2 – Ölçüm sıçraması ve kayıt uygunluğu

- Değişen: `cardiac_twin/pipeline.py` (`_kabul_edilen_qtcf` yardımcısı, `start_drug` bazal kapısı,
  `_drug_state` özeti: `gain`, `outliers`, `peak`).
- Test: `test_measurement_outlier_is_ignored` (yapay 712 ms'lik ölçüm hataya girmez).

## Görev 3 – Ana ekran arayüzü

- Değişen: `web/pages/ana.js` (ilaç paneli, ilerleme şeridi, yazılı sonuç), `web/style.css`,
  `web/sozluk.json` (+`ilac` bölümü: her ilacın sade açıklaması), `web/app.js` (ilaç durumunu
  canlı tutan yoklama), `web/index.html` (`?v=`).
- Test: tarayıcıda uçtan uca (ilaç ver → ilerleme → sonuç), 1440×900 ve 1280×720.

## Görev 4 – Doğrulama ve belgeler

- `py -3.13 -m scripts.validate_drug_sim` ve açık döngü denetimi yeniden; kabul ölçütleri.
- `docs/DEGISIKLIKLER.md` §15, `docs/ARAYUZ.md` §1, `CLAUDE.md` (ilaç bölümü), bellek dosyası.
