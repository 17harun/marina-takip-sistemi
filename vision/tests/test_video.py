"""Kare seçimi, arka plan okuyucu ve kırpma koordinatları."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from liman_vision.video import selected


@pytest.mark.parametrize("fps,target,expected", [(15, 10, 10), (14.99, 10, 10), (10, 10, 10), (15, 5, 5), (25, 10, 10)])
def test_time_based_selection_hits_target_rate(fps, target, expected):
    ratio = min(1.0, target / fps)
    n = round(fps * 6)  # 6 saniye
    got = sum(selected(i, ratio) for i in range(1, n + 1))
    assert abs(got - expected * 6) <= 1


def test_selection_is_evenly_spaced():
    picks = [i for i in range(1, 31) if selected(i, 10 / 15)]
    gaps = {b - a for a, b in zip(picks, picks[1:])}
    assert gaps <= {1, 2}


def test_frame_reader_reads_selected_frames(tmp_path):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    from liman_vision.video import FrameReader

    path = str(tmp_path / "t.avi")
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for i in range(30):
        w.write(np.full((48, 64, 3), i * 8, np.uint8))
    w.release()
    with FrameReader(path, target_fps=5) as r:
        got = [idx for idx, _ in r]
    assert len(got) == 15 and got[0] == 2
    with FrameReader(path, target_fps=None, start_frame=10, max_frames=5) as r:
        assert [idx for idx, _ in r] == [11, 12, 13, 14, 15]


def test_detections_are_shifted_back_from_roi():
    torch = pytest.importorskip("torch")
    from liman_vision.pipeline import _to_detections

    boxes = SimpleNamespace(xyxy=torch.tensor([[10.0, 20.0, 110.0, 70.0]]), id=torch.tensor([7]),
                            cls=torch.tensor([8]), conf=torch.tensor([0.9]))
    result = SimpleNamespace(boxes=boxes, names={8: "boat"})
    (d,) = _to_detections(result, {"boat": "bilinmiyor"}, offset=(0, 90))
    assert d.bbox == (10.0, 110.0, 110.0, 160.0) and d.track_id == 7
