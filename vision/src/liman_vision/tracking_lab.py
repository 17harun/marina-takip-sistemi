"""Takip ayarı denemeleri: tespitler bir kez kaydedilir, takip + sayım ayarları
saniyeler içinde yeniden oynatılır.

    cache_detections(...)  -> .npz (kare zamanı + ham tespitler, düşük eşikle)
    replay(...)            -> pipeline'daki BoatTracker + LineCrossingCounter ile olaylar

Pipeline ile aynı kod yolu kullanıldığı için burada bulunan ayar sahaya birebir taşınır.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

import numpy as np

from .config import AppConfig, CameraConfig
from .line_crossing import Detection, LineCrossingCounter, PassageEvent, drop_blind
from .tracking import BoatTracker, TrackerSettings


@dataclass
class DetectionCache:
    t: np.ndarray  # kare zamanı (sn, videonun başından)
    start: np.ndarray  # her karenin dets içindeki başlangıç satırı
    dets: np.ndarray  # M x 6 [x1, y1, x2, y2, güven, sınıf]
    fps: float
    names: dict

    def frame(self, i: int) -> np.ndarray:
        end = self.start[i + 1] if i + 1 < len(self.start) else len(self.dets)
        return self.dets[self.start[i]:end]

    def save(self, path: Path) -> None:
        np.savez_compressed(path, t=self.t, start=self.start, dets=self.dets, fps=self.fps,
                            names=np.array([f"{k}:{v}" for k, v in self.names.items()]))

    @classmethod
    def load(cls, path: Path) -> "DetectionCache":
        z = np.load(path)
        names = dict((int(k), v) for k, v in (s.split(":", 1) for s in z["names"]))
        return cls(z["t"], z["start"], z["dets"], float(z["fps"]), names)


def cache_detections(cfg: AppConfig, camera: CameraConfig, source: str, weights: str, start_s: float,
                     duration_s: float, conf: float = 0.05) -> DetectionCache:
    import time

    from ultralytics import YOLO

    from .pipeline import detect
    from .video import FrameReader

    model = YOLO(weights, task="detect")
    wanted = sorted(i for i, n in model.names.items() if n in cfg.class_map)
    ox, oy = (camera.roi[0], camera.roi[1]) if camera.roi else (0, 0)
    reader = FrameReader(source, target_fps=None, start_frame=0, max_frames=None)
    fps = reader.fps
    reader.close()
    reader = FrameReader(source, target_fps=None, start_frame=int(start_s * fps), max_frames=int(duration_s * fps))
    ts, starts, chunks, n = [], [], [], 0
    t0 = time.monotonic()
    with reader:
        for idx, frame in reader:
            view = frame[camera.roi[1]:camera.roi[3], camera.roi[0]:camera.roi[2]] if camera.roi else frame
            d = detect(model, view, cfg, wanted, conf, offset=(ox, oy))
            ts.append(idx / fps)
            starts.append(n)
            chunks.append(d)
            n += len(d)
            if len(ts) % 3000 == 0:
                print(f"  {len(ts)} kare, {(time.monotonic() - t0) / 60:.1f} dk", flush=True)
    dets = np.concatenate(chunks) if chunks else np.zeros((0, 6), np.float32)
    return DetectionCache(np.array(ts), np.array(starts), dets, fps, dict(model.names))


def replay(cache: DetectionCache, camera: CameraConfig, class_map: dict, tracking: TrackerSettings,
           process_fps: Optional[float] = None, crossing_overrides: Optional[dict] = None
           ) -> tuple[list[PassageEvent], LineCrossingCounter]:
    from .video import selected

    if crossing_overrides:
        camera = replace(camera, settings=replace(camera.settings, **crossing_overrides))
    ratio = min(1.0, process_fps / cache.fps) if process_fps else 1.0
    tracker = BoatTracker(tracking, fps=cache.fps * ratio)
    counter = LineCrossingCounter(camera)
    events: list[PassageEvent] = []
    for i, t in enumerate(cache.t):
        idx = round(t * cache.fps)
        if not selected(idx, ratio):
            continue
        d = cache.frame(i)
        d = drop_blind(d[d[:, 4] >= tracking.det_conf], camera.ignore_zones, camera.settings.anchor)  # pipeline ile aynı
        tracks = tracker.update(d)
        dets = [Detection(tr.track_id, tr.bbox, class_map.get(cache.names.get(tr.cls, ""), "bilinmiyor"),
                          tr.confidence) for tr in tracks]
        events.extend(counter.update(float(t), dets))
    return events, counter
