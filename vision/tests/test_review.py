"""Referans liste aracının aday bulma mantığı."""

from __future__ import annotations

import csv
from datetime import datetime

from dataclasses import replace

from liman_vision.config import CameraConfig, CrossingSettings
from liman_vision.review import build_items, find_candidates, line_crossings


def cam() -> CameraConfig:
    # Dikey çizgiler: A x=600, B x=300, y 0..500 arası.
    return CameraConfig(id="k", name="K", source="", entry_order="AB",
                        line_a=((600.0, 0.0), (600.0, 500.0)), line_b=((300.0, 0.0), (300.0, 500.0)),
                        settings=CrossingSettings(),
                        recording_start=datetime(2026, 10, 11, 10, 0, 0))


def right_to_left(t0, y=200.0):
    return [(t0 + i, 800.0 - i * 100, y) for i in range(8)]  # x 800 -> 100


def test_crossings_found_in_order():
    got = line_crossings({1: right_to_left(0)}, cam())
    assert [name for _, _, name in got] == ["A", "B"]


def test_crossing_outside_segment_is_ignored():
    assert line_crossings({1: right_to_left(0, y=900)}, cam()) == []


def test_ignore_zone_hides_crossings():
    c = cam()
    c = replace(c, ignore_zones=[[(0.0, 0.0), (1000.0, 0.0), (1000.0, 400.0), (0.0, 400.0)]])
    assert line_crossings({1: right_to_left(0)}, c) == []


def test_candidates_skip_crossings_near_events_and_merge_fragments():
    crossings = [(100.0, 1, "A"), (110.0, 2, "B"),   # sistem kaydı 120'de: aday değil
                 (500.0, 3, "A"), (512.0, 4, "B"),   # kayıt yok, iki parça: tek aday
                 (900.0, 5, "A")]                    # kayıt yok: ayrı aday
    assert find_candidates(crossings, [120.0]) == [(500.0, 512.0), (900.0, 900.0)]


def test_build_items_mixes_events_and_candidates(tmp_path):
    ev = tmp_path / "events.csv"
    with open(ev, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["camera_id", "timestamp", "direction", "vessel_class", "confidence", "track_id", "snapshot"])
        w.writerow(["k", "2026-10-11T10:00:07", "entry", "bilinmiyor", "0.7", "1", "x.jpg"])
    tr = tmp_path / "tracks.csv"
    with open(tr, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t", "track_id", "cls", "conf", "x1", "y1", "x2", "y2"])
        for track, t0 in ((1, 0), (9, 300)):  # iz 1 kayıtlı geçiş, iz 9 kaçırılmış
            for t, x, y in right_to_left(t0):
                w.writerow([t, track, "boat", 0.5, x - 20, y - 30, x + 20, y])
    items = build_items(cam(), ev, tr)
    assert [it.kind for it in items] == ["olay", "aday"]
    assert items[0].direction == "entry" and items[0].t_ref == 7.0
    assert 300 < items[1].t_ref < 310
