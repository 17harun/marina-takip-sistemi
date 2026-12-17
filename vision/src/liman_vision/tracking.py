"""Tespitlerden iz üretimi (ByteTrack / BoT-SORT), model çağrısından ayrı.

`model.track()` yerine bu sınıfın kullanılmasının nedenleri:

- Takipçiye düşük güvenli tespitler de verilebilir. ByteTrack'in ikinci aşaması
  (0,1-0,25 güven) dalga, yansıma veya uzaklık yüzünden zayıflayan tespitleri
  mevcut izlere bağlayarak izi korur; `model.track(conf=0.30)` bunu engelliyordu.
  Geçiş sayımı için güven eşiği ayrıca sayaçta uygulanır.
- İz bekleme süresi saniye cinsinden verilir; Ultralytics kare hızını 30 kabul
  ettiği için `track_buffer: 30` Kamera 1'de (15 kare/sn) yalnızca 2 sn ediyordu.
- Aynı kod hem pipeline'da hem de kayıtlı tespitler üzerinde ayar denemelerinde
  (tracking_lab) çalışır; denemede bulunan ayar sahaya birebir taşınır.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

# Ultralytics varsayılanları (bytetrack.yaml / botsort.yaml) + bizim eklediklerimiz.
DEFAULTS = {
    "tracker_type": "bytetrack",
    "track_high_thresh": 0.25,
    "track_low_thresh": 0.1,
    "new_track_thresh": 0.25,
    "match_thresh": 0.8,
    "fuse_score": True,
    # BoT-SORT
    "gmc_method": "none",  # sabit kamera: kamera hareket telafisi gereksiz
    "proximity_thresh": 0.5,
    "appearance_thresh": 0.8,
    "with_reid": False,
    "model": "auto",
}


@dataclass
class TrackerSettings:
    tracker_type: str = "bytetrack"
    det_conf: float = 0.1  # modele verilen tespit eşiği (takipçiye giden en düşük güven)
    lost_s: float = 2.0  # kaybolan iz kaç saniye bekletilir
    params: dict = field(default_factory=dict)  # DEFAULTS üzerine yazılan değerler

    @classmethod
    def from_dict(cls, raw: Optional[dict]) -> "TrackerSettings":
        raw = dict(raw or {})
        known = {k: raw.pop(k) for k in ("tracker_type", "det_conf", "lost_s") if k in raw}
        return cls(**known, params=raw)


@dataclass(frozen=True)
class Track:
    track_id: int
    bbox: tuple[float, float, float, float]
    confidence: float
    cls: int


class BoatTracker:
    def __init__(self, settings: TrackerSettings, fps: float, image_shape: tuple[int, int] = (1080, 1920)) -> None:
        from ultralytics.trackers.bot_sort import BOTSORT
        from ultralytics.trackers.byte_tracker import BYTETracker
        from ultralytics.utils import IterableSimpleNamespace

        args = {**DEFAULTS, **settings.params, "tracker_type": settings.tracker_type}
        # Ultralytics iz bekleme süresini frame_rate / 30 * track_buffer olarak hesaplar.
        # frame_rate'i gerçek işlem hızı verip track_buffer'ı saniyeden türetiyoruz.
        args["track_buffer"] = max(1, round(settings.lost_s * 30))
        self.args = IterableSimpleNamespace(**args)
        rate = max(1, round(fps))
        if settings.tracker_type == "botsort":
            self._t = BOTSORT(args=self.args, frame_rate=rate)
        elif settings.tracker_type == "bytetrack":
            self._t = BYTETracker(args=self.args, frame_rate=rate)
        else:
            raise ValueError(f"Bilinmeyen takipçi: {settings.tracker_type} (bytetrack | botsort)")
        self._shape = image_shape
        self._blank = np.zeros((8, 8, 3), np.uint8)  # GMC kapalıyken görüntü kullanılmaz

    def update(self, dets: np.ndarray) -> list[Track]:
        """dets: N x 6 dizi [x1, y1, x2, y2, güven, sınıf] (tam kare koordinatları)."""
        from ultralytics.engine.results import Boxes

        d = np.asarray(dets, dtype=np.float32).reshape(-1, 6)
        out = self._t.update(Boxes(d, self._shape), self._blank)
        # Takipçinin verdiği kutu Kalman tahminidir; düşük kare hızında tekneden geride kalır.
        # İzin bu karede eşleştiği tespiti (aynı güven ve sınıf) bulup o kutuyu kullanırız.
        return [Track(int(r[4]), _measured_box(d, r), float(r[5]), int(r[6])) for r in out]


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _measured_box(dets: np.ndarray, r) -> tuple[float, float, float, float]:
    est = (float(r[0]), float(r[1]), float(r[2]), float(r[3]))
    best, best_iou = None, 0.0
    for x1, y1, x2, y2, conf, cls in dets:
        if int(cls) != int(r[6]) or abs(float(conf) - float(r[5])) > 1e-5:
            continue
        v = _iou(est, (x1, y1, x2, y2))
        if v > best_iou:
            best, best_iou = (float(x1), float(y1), float(x2), float(y2)), v
    return best if best is not None and best_iou >= 0.1 else est
