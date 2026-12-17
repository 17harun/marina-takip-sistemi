"""Çift çizgi durum makinesinin senaryo testleri.

Test sahnesi: A çizgisi y=400, B çizgisi y=480 (yatay). Aşağı doğru hareket
eden araç önce A'yı, sonra B'yi geçer.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from liman_vision.config import CameraConfig, CrossingSettings
from liman_vision.line_crossing import Detection, LineCrossingCounter

DT = 0.5  # kareler arası süre (sn)


def make_camera(entry_order: str = "AB", **settings) -> CameraConfig:
    return CameraConfig(
        id="test",
        name="Test",
        source="",
        entry_order=entry_order,
        line_a=((0.0, 400.0), (1000.0, 400.0)),
        line_b=((0.0, 480.0), (1000.0, 480.0)),
        settings=replace(CrossingSettings(), **settings),
    )


def det(track_id: int, y: float, x: float = 500.0, cls: str = "yat", conf: float = 0.9) -> Detection:
    # bottom_center = (x, y)
    return Detection(track_id=track_id, bbox=(x - 30, y - 40, x + 30, y), vessel_class=cls, confidence=conf)


def run(counter: LineCrossingCounter, frames: list[list[Detection]], t0: float = 0.0):
    events = []
    t = t0
    for dets in frames:
        events.extend(counter.update(t, dets))
        t += DT
    return events, t


def path(track_id: int, ys, **kw) -> list[list[Detection]]:
    return [[det(track_id, y, **kw)] for y in ys]


# --------------------------------------------------------------- temel yön


def test_a_then_b_is_entry():
    c = LineCrossingCounter(make_camera("AB"))
    events, _ = run(c, path(1, range(300, 620, 20)))
    assert [e.direction for e in events] == ["entry"]
    assert events[0].vessel_class == "yat"


def test_b_then_a_is_exit():
    c = LineCrossingCounter(make_camera("AB"))
    events, _ = run(c, path(1, range(600, 280, -20)))
    assert [e.direction for e in events] == ["exit"]


def test_entry_order_ba_flips_direction():
    c = LineCrossingCounter(make_camera("BA"))
    events, _ = run(c, path(1, range(300, 620, 20)))
    assert [e.direction for e in events] == ["exit"]


def test_crossing_outside_segment_extent_is_ignored():
    # Çizgiler x=0..1000 arasında; x=1500'den geçen tekne sayılmamalı.
    c = LineCrossingCounter(make_camera())
    events, _ = run(c, path(1, range(300, 620, 20), x=1500))
    assert events == []


# ------------------------------------------------------- kenar durumları


def test_reversal_after_first_line_produces_no_event():
    c = LineCrossingCounter(make_camera())
    ys = list(range(300, 450, 10)) + list(range(450, 290, -10))
    events, _ = run(c, path(1, ys))
    assert events == []
    assert c.stats.reversals == 1


def test_waiting_between_lines_then_continuing_is_entry():
    c = LineCrossingCounter(make_camera(pending_timeout_s=180))
    frames = path(1, range(300, 450, 10)) + path(1, [440] * 120) + path(1, range(440, 620, 10))  # 60 sn bekleme
    events, _ = run(c, frames)
    assert [e.direction for e in events] == ["entry"]


def test_waiting_longer_than_timeout_cancels():
    c = LineCrossingCounter(make_camera(pending_timeout_s=30))
    frames = path(1, range(300, 450, 10)) + path(1, [440] * 100) + path(1, range(440, 620, 10))  # 50 sn
    events, _ = run(c, frames)
    assert events == []
    assert c.stats.timeouts == 1


def test_jitter_inside_hysteresis_band_is_ignored():
    c = LineCrossingCounter(make_camera(hysteresis_px=8))
    ys = list(range(300, 396, 8)) + [397, 403, 396, 404, 398, 402] * 10
    events, _ = run(c, path(1, ys))
    assert events == []
    assert c.stats.reversals == 0


def test_both_lines_in_one_frame_uses_motion_order():
    c = LineCrossingCounter(make_camera(min_track_frames=3))
    events, _ = run(c, path(1, [300, 300, 300, 600]))
    assert [e.direction for e in events] == ["entry"]

    c = LineCrossingCounter(make_camera(min_track_frames=3))
    events, _ = run(c, path(1, [600, 600, 600, 300]))
    assert [e.direction for e in events] == ["exit"]


def test_short_track_is_suppressed():
    c = LineCrossingCounter(make_camera(min_track_frames=5))
    events, _ = run(c, path(1, [390, 460, 500]))
    assert events == []
    assert c.stats.suppressed_short_track == 1


def test_cooldown_blocks_immediate_second_event():
    c = LineCrossingCounter(make_camera(event_cooldown_s=30))
    ys = list(range(300, 620, 20)) + list(range(600, 280, -20))  # ~16 sn içinde dönüş
    events, _ = run(c, path(1, ys))
    assert [e.direction for e in events] == ["entry"]
    assert c.stats.suppressed_cooldown == 1


def test_low_confidence_detections_are_dropped():
    c = LineCrossingCounter(make_camera(min_confidence=0.5))
    events, _ = run(c, path(1, range(300, 620, 20), conf=0.3))
    assert events == []
    assert c.active_tracks == 0


def test_ignore_zone():
    cam = make_camera()
    cam = replace(cam, ignore_zones=[[(400.0, 0.0), (600.0, 0.0), (600.0, 1000.0), (400.0, 1000.0)]])
    c = LineCrossingCounter(cam)
    events, _ = run(c, path(1, range(300, 620, 20), x=500))
    assert events == []


# ------------------------------------------------------ takip ID değişimi


def test_track_id_switch_hands_over_pending_crossing():
    c = LineCrossingCounter(make_camera(handover_window_s=5, handover_max_dist_px=150))
    frames = path(1, range(300, 450, 10)) + [[]] * 2 + path(2, range(450, 620, 10))
    events, _ = run(c, frames)
    assert [e.direction for e in events] == ["entry"]
    assert events[0].track_id == 2
    assert c.stats.handovers == 1


def test_track_id_switch_too_far_is_not_handed_over():
    c = LineCrossingCounter(make_camera(handover_window_s=5, handover_max_dist_px=50))
    frames = path(1, range(300, 450, 10)) + path(2, range(450, 620, 10), x=900) + [[]] * 20
    events, _ = run(c, frames)
    assert events == []
    # İz 1 (A'yı geçti) ve iz 2 (yalnızca B'yi geçti) ikisi de yarım kaldı.
    assert c.stats.lost_with_pending == 2
    assert c.stats.handovers == 0


def test_track_id_switch_after_window_is_not_handed_over():
    c = LineCrossingCounter(make_camera(handover_window_s=2, stitch_window_s=0))
    frames = path(1, range(300, 450, 10)) + [[]] * 10 + path(2, range(450, 620, 10))  # 5 sn boşluk
    events, _ = run(c, frames)
    assert events == []


# ------------------------------------------------------------ iz birleştirme


def test_lost_track_between_lines_is_stitched_to_new_track():
    # İz 1 A'yı geçip arada kayboluyor; 15 sn sonra iz 2 arada doğup B'yi geçiyor.
    c = LineCrossingCounter(make_camera(handover_window_s=2, stitch_window_s=40))
    frames = path(1, range(300, 450, 10)) + [[]] * 30 + path(2, range(440, 620, 10))
    events, _ = run(c, frames)
    assert [e.direction for e in events] == ["entry"]
    assert c.stats.stitched == 1 and c.stats.handovers == 0


def test_stitch_respects_window():
    c = LineCrossingCounter(make_camera(handover_window_s=2, stitch_window_s=10))
    frames = path(1, range(300, 450, 10)) + [[]] * 40 + path(2, range(440, 620, 10))  # 20 sn boşluk
    events, _ = run(c, frames)
    assert events == []


def test_stitch_needs_new_track_born_between_lines():
    # İz 2 A'nın dışında (y=300) doğuyor: kendi A geçişini yapar, yetimi almamalı.
    c = LineCrossingCounter(make_camera(handover_window_s=2, stitch_window_s=40))
    frames = path(1, range(300, 450, 10)) + [[]] * 10 + path(2, range(300, 620, 20), x=200)
    events, _ = run(c, frames)
    assert [e.direction for e in events] == ["entry"]
    assert c.stats.stitched == 0


def test_stitch_needs_opposite_line():
    # İz 1 B'yi geçip arada kayboluyor (çıkış yönü); iz 2 arada doğup yine B'yi geçiyor: eşleşmez.
    c = LineCrossingCounter(make_camera(handover_window_s=2, stitch_window_s=40))
    frames = path(1, range(600, 440, -10)) + [[]] * 10 + path(2, range(450, 620, 10))
    events, _ = run(c, frames)
    assert events == []
    assert c.stats.stitched == 0


def test_stitch_ignores_track_born_outside_segment_extent():
    # Çizgiler x 0..1000; yeni iz x=1500'de (örn. iskele önü) doğuyor: eşleşmemeli.
    c = LineCrossingCounter(make_camera(handover_window_s=2, stitch_window_s=40))
    frames = path(1, range(300, 450, 10)) + [[]] * 10 + path(2, range(440, 620, 10), x=1500)
    events, _ = run(c, frames)
    assert events == [] and c.stats.stitched == 0


# ---------------------------------------------------------- eşzamanlı araç


def test_two_vessels_opposite_directions_at_same_time():
    c = LineCrossingCounter(make_camera())
    down = list(range(300, 620, 20))
    up = list(range(600, 280, -20))
    frames = [[det(1, a, x=200), det(2, b, x=800, cls="bot")] for a, b in zip(down, up)]
    events, _ = run(c, frames)
    got = sorted((e.track_id, e.direction, e.vessel_class) for e in events)
    assert got == [(1, "entry", "yat"), (2, "exit", "bot")]


def test_duplicate_boxes_on_same_vessel_count_once():
    # Aynı tekneye iki kutu: biri büyük, biri küçük; iki ayrı iz.
    c = LineCrossingCounter(make_camera())
    frames = [[det(1, y), Detection(2, (450, y - 80, 560, y + 5), "yat", 0.6)] for y in range(300, 620, 20)]
    events, _ = run(c, frames)
    assert len(events) == 1
    assert c.stats.suppressed_duplicate == 1


# ------------------------------------------------------------ tür oylaması


def test_class_is_decided_by_weighted_vote():
    c = LineCrossingCounter(make_camera())
    ys = list(range(300, 620, 20))
    frames = [[det(1, y, cls="tekne" if i % 4 == 0 else "yat", conf=0.8)] for i, y in enumerate(ys)]
    events, _ = run(c, frames)
    assert len(events) == 1
    assert events[0].vessel_class == "yat"
    assert 0 < events[0].confidence <= 0.8


def test_invalid_entry_order_rejected():
    with pytest.raises(ValueError):
        make_camera("XY")


# ------------------------------------------------- görülmeyen çizgi geçişi
# Sahne: A y=400, B y=480. Aşağı hareket A->B = giriş. Çizgiler arası 80 px.

INFER = dict(infer_born_px=50, infer_lost_px=40)


def gone(n: int) -> list[list[Detection]]:
    return [[] for _ in range(n)]


def test_inference_is_off_by_default():
    # Doğan iz ve kayıp iz kuralları ayar verilmeden çalışmaz (eski davranış).
    c = LineCrossingCounter(make_camera())
    events, _ = run(c, path(1, range(410, 620, 15)))
    assert events == []
    c = LineCrossingCounter(make_camera())
    events, _ = run(c, path(1, range(300, 460, 15)) + gone(20))
    assert events == []


def test_born_near_first_line_then_crosses_second_is_inferred():
    # Tekne A'yı görülmeden geçmiş (gece), ilk kez A'nın 10 px berisinde görülüyor ve B'yi geçiyor.
    c = LineCrossingCounter(make_camera(**INFER))
    events, _ = run(c, path(1, range(410, 620, 15)))
    assert [e.direction for e in events] == ["entry"]
    assert events[0].inferred == "dogan_iz" and events[0].stitched
    assert c.stats.inferred_born == 1


def test_born_far_from_other_line_is_not_inferred():
    # A'ya 70 px uzakta (B'nin hemen önünde) doğan iz: A geçilmiş sayılamaz.
    c = LineCrossingCounter(make_camera(**INFER))
    events, _ = run(c, path(1, range(470, 620, 15)))
    assert events == []


def test_born_outside_segment_extent_is_not_inferred():
    c = LineCrossingCounter(make_camera(**INFER))
    events, _ = run(c, path(1, range(410, 620, 15), x=1500))
    assert events == []


def test_born_rule_applies_only_to_first_crossing():
    # A'yı görerek geçen (BEKLİYOR A) ve geri dönen iz sonra B'yi geçerse çıkarım yapılmaz.
    c = LineCrossingCounter(make_camera(**INFER))
    ys = list(range(410, 380, -10)) + list(range(380, 470, 10))   # A'yı yukarı geçer, sonra aşağı ama B'ye varmaz
    events, _ = run(c, path(1, ys))
    assert events == []


def test_lost_near_second_line_moving_toward_it_is_inferred():
    # A'yı geçip B'ye 25 px kala kaybolan, B'ye doğru ilerleyen iz: giriş sayılır,
    # saati ve kutusu son görüldüğü an.
    c = LineCrossingCounter(make_camera(**INFER))
    frames = path(1, range(300, 460, 15))   # son nokta y=450
    events, _ = run(c, frames + gone(20))
    assert [e.direction for e in events] == ["entry"]
    ev = events[0]
    assert ev.inferred == "kayip_iz" and ev.stitched
    assert ev.t == pytest.approx((len(frames) - 1) * DT)
    assert ev.bbox == frames[-1][0].bbox
    assert c.stats.inferred_lost == 1 and c.stats.lost_with_pending == 0


def test_lost_far_from_second_line_is_not_inferred():
    c = LineCrossingCounter(make_camera(**INFER))
    events, _ = run(c, path(1, range(300, 431, 15)) + gone(20))   # son nokta y=420: B'ye 60 px
    assert events == []
    assert c.stats.lost_with_pending == 1


def test_lost_while_moving_away_is_not_inferred():
    # B'ye yaklaşıp geri dönen (uzaklaşırken kaybolan) iz.
    c = LineCrossingCounter(make_camera(**INFER))
    ys = list(range(300, 466, 15)) + [460, 452, 445, 440, 436, 432]
    events, _ = run(c, path(1, ys) + gone(20))
    assert events == []


def test_lost_while_standing_still_is_not_inferred():
    c = LineCrossingCounter(make_camera(**INFER))
    ys = list(range(300, 466, 15)) + [450] * 8
    events, _ = run(c, path(1, ys) + gone(20))
    assert events == []


def test_lost_then_handed_over_counts_once_without_inference():
    # Kaybolan iz devir süresi içinde yeni numarayla bulunup B'yi geçerse olağan geçiş sayılır.
    c = LineCrossingCounter(make_camera(**INFER))
    frames = path(1, range(300, 460, 15)) + gone(3) + path(2, range(470, 620, 15))
    events, _ = run(c, frames + gone(20))
    assert [e.direction for e in events] == ["entry"]
    assert events[0].inferred == ""
    assert c.stats.inferred_lost == 0


def test_lost_track_needs_minimum_frames():
    c = LineCrossingCounter(make_camera(**INFER))
    events, _ = run(c, path(1, [395, 420, 440, 455]) + gone(20))   # 4 kare < min_track_frames
    assert events == []


def test_lost_inference_exit_direction():
    # Yukarı hareket: B'yi geçip A'ya 25 px kala kaybolan iz -> çıkış.
    c = LineCrossingCounter(make_camera(**INFER))
    events, _ = run(c, path(1, range(600, 424, -15)) + gone(20))   # son nokta y=425
    assert [e.direction for e in events] == ["exit"]
    assert events[0].inferred == "kayip_iz"


# -------------------------------------- çıkarımlı olayın çift sayılması

INFER_DUP = dict(INFER, infer_duplicate_window_s=15)


def merge(*tracks: list[list[Detection]]) -> list[list[Detection]]:
    """Birden çok izin karelerini aynı zaman çizgisinde birleştirir."""
    n = max(len(t) for t in tracks)
    return [sum((t[i] for t in tracks if i < len(t)), []) for i in range(n)]


def test_inferred_twin_of_real_crossing_counts_once():
    # Aynı tekne: iz 1 A ve B'yi görerek geçer; ayrı yerde doğan iz 2 (kutular örtüşmüyor)
    # birkaç saniye sonra çıkarımla aynı yönde bir geçiş daha üretir. Tek geçiş sayılmalı.
    real = path(1, range(300, 620, 20), x=200)
    born = gone(8) + path(2, range(410, 620, 15), x=800)
    c = LineCrossingCounter(make_camera(**INFER))
    events, _ = run(c, merge(real, born))
    assert len(events) == 2   # ayar kapalıyken eski davranış: iki olay
    c = LineCrossingCounter(make_camera(**INFER_DUP))
    events, _ = run(c, merge(real, born))
    assert [e.direction for e in events] == ["entry"]
    assert c.stats.suppressed_duplicate == 1


def test_late_lost_inference_after_real_crossing_counts_once():
    # Kayıp iz olayı geç üretilir ve saati geçmişte kalır; arada gerçek geçiş sayılmışsa çifttir.
    lost = path(1, range(300, 460, 15), x=200) + gone(20)
    real = gone(6) + path(2, range(300, 620, 20), x=800)
    c = LineCrossingCounter(make_camera(**INFER_DUP))
    events, _ = run(c, merge(lost, real))
    assert len(events) == 1
    assert c.stats.suppressed_duplicate == 1


def test_inferred_opposite_direction_is_not_a_twin():
    # Çıkarımlı giriş ile aynı anda gerçek bir çıkış: iki ayrı tekne, iki olay.
    born_in = path(1, range(410, 620, 15), x=200)
    real_out = path(2, range(600, 280, -20), x=800)
    c = LineCrossingCounter(make_camera(**INFER_DUP))
    events, _ = run(c, merge(born_in, real_out))
    assert sorted(e.direction for e in events) == ["entry", "exit"]


def test_inferred_twin_outside_window_counts_twice():
    # 15 sn'den uzak iki geçiş ayrı teknelerdir.
    real = path(1, range(300, 620, 20), x=200)
    born = gone(60) + path(2, range(410, 620, 15), x=800)
    c = LineCrossingCounter(make_camera(**INFER_DUP))
    events, _ = run(c, merge(real, born))
    assert len(events) == 2
