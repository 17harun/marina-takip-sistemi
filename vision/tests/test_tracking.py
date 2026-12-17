"""Takip katmanı ve kayıtlı tespitlerle yeniden oynatma."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import numpy as np
import pytest

pytest.importorskip("ultralytics")

from liman_vision.config import CameraConfig, CrossingSettings  # noqa: E402
from liman_vision.tracking import BoatTracker, TrackerSettings  # noqa: E402
from liman_vision.tracking_lab import DetectionCache, replay  # noqa: E402


def cam() -> CameraConfig:
    return CameraConfig(id="k", name="K", source="", entry_order="AB",
                        line_a=((600.0, 0.0), (600.0, 500.0)), line_b=((300.0, 0.0), (300.0, 500.0)),
                        settings=CrossingSettings(), recording_start=datetime(2026, 10, 11, 10, 0, 0))


def moving_box(n, weak=range(0), x0=900.0, step=-10.0):
    """Sağdan sola giden bir kutu; `weak` karelerinde güven 0,15."""
    rows = []
    for i in range(n):
        x = x0 + i * step
        rows.append(np.array([[x, 180, x + 80, 220, 0.15 if i in weak else 0.8, 8]], np.float32))
    return rows


def make_cache(frames, fps=10.0):
    starts, n = [], 0
    for f in frames:
        starts.append(n)
        n += len(f)
    return DetectionCache(np.arange(len(frames)) / fps, np.array(starts), np.concatenate(frames), fps, {8: "boat"})


@pytest.mark.parametrize("kind", ["bytetrack", "botsort"])
def test_weak_detections_keep_the_same_track(kind):
    t = BoatTracker(TrackerSettings(tracker_type=kind, lost_s=2), fps=10)
    ids = {tr.track_id for f in moving_box(30, weak=range(10, 16)) for tr in t.update(f)}
    assert len(ids) == 1


def test_lost_seconds_scale_with_frame_rate():
    s = TrackerSettings(lost_s=3)
    assert BoatTracker(s, fps=15)._t.max_time_lost == 45
    assert BoatTracker(s, fps=10)._t.max_time_lost == 30


def test_settings_from_config_dict():
    s = TrackerSettings.from_dict({"tracker_type": "botsort", "det_conf": 0.05, "lost_s": 4, "match_thresh": 0.7})
    assert (s.tracker_type, s.det_conf, s.lost_s, s.params) == ("botsort", 0.05, 4, {"match_thresh": 0.7})


def test_replay_counts_crossing_through_weak_frames():
    # x 900 -> 200: önce A (600), sonra B (300) = giriş. A ile B arasında 6 kare zayıf.
    cache = make_cache(moving_box(75, weak=range(35, 41)))
    events, counter = replay(cache, cam(), {"boat": "bilinmiyor"}, TrackerSettings())
    assert [e.direction for e in events] == ["entry"]
    assert counter.stats.lost_with_pending == 0


def test_replay_frame_subsampling():
    cache = make_cache(moving_box(75), fps=15.0)
    events, _ = replay(cache, replace(cam()), {"boat": "bilinmiyor"}, TrackerSettings(), process_fps=5)
    assert [e.direction for e in events] == ["entry"]
