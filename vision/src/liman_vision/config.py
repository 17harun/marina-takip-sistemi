"""configs/cameras.yaml dosyasını okur."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import yaml

Point = tuple[float, float]
Segment = tuple[Point, Point]


@dataclass(frozen=True)
class CrossingSettings:
    anchor: str = "bottom_center"
    hysteresis_px: float = 8.0
    pending_timeout_s: float = 180.0
    event_cooldown_s: float = 10.0
    handover_window_s: float = 5.0
    handover_max_dist_px: float = 150.0
    min_track_frames: int = 5
    min_confidence: float = 0.30
    # Aynı tekneye düşen iki kutu (iki iz) çift olay üretmesin:
    duplicate_window_s: float = 3.0
    duplicate_overlap: float = 0.3
    # İz birleştirme: ilk çizgiyi geçip çizgilerin arasında kaybolan iz bu süre
    # boyunca saklanır; çizgilerin arasında doğan yeni iz ikinci çizgiyi geçerse
    # ikisi tek geçiş sayılır. 0 = kapalı.
    stitch_window_s: float = 40.0
    # Görülmeyen çizgi geçişi (bkz. line_crossing.py). 0 = kapalı.
    infer_born_px: float = 0.0   # doğan iz: diğer çizgiye en fazla bu kadar yakın doğan iz
    infer_lost_px: float = 0.0   # kayıp iz: ikinci çizgiye en fazla bu kadar yakında kaybolan iz
    infer_min_speed: float = 15.0  # kayıp iz: çizgiye yaklaşma hızı (piksel/sn) en az
    # Çıkarımlı olay, başka bir izin aynı yöndeki olayına bu kadar saniye yakınsa
    # (kutular örtüşmese de) çift sayılır. 0 = kapalı.
    infer_duplicate_window_s: float = 0.0


@dataclass(frozen=True)
class CameraConfig:
    id: str
    name: str
    source: str
    entry_order: str
    line_a: Segment
    line_b: Segment
    settings: CrossingSettings
    ignore_zones: list[list[Point]] = field(default_factory=list)
    # Kayıtlı video için ilk karenin gerçek saati (görüntüdeki saat damgasından).
    recording_start: Optional[datetime] = None
    # Modele verilecek görüntü bölgesi (x1, y1, x2, y2). Yalnızca su işlenir:
    # hem daha hızlı hem de aynı çözünürlükte tekneler daha iri görünür.
    roi: Optional[tuple[int, int, int, int]] = None

    def __post_init__(self) -> None:
        if self.entry_order not in ("AB", "BA"):
            raise ValueError(f"{self.id}: entry_order 'AB' veya 'BA' olmalı, '{self.entry_order}' verildi")
        if self.settings.anchor not in ("bottom_center", "center"):
            raise ValueError(f"{self.id}: anchor 'bottom_center' veya 'center' olmalı")
        if self.roi is not None:
            x1, y1, x2, y2 = self.roi
            if x2 <= x1 or y2 <= y1:
                raise ValueError(f"{self.id}: roi [x1, y1, x2, y2] biçiminde ve x2>x1, y2>y1 olmalı")


@dataclass(frozen=True)
class ModelConfig:
    weights: str = "yolo11s.pt"
    tracker: str = "bytetrack.yaml"
    process_fps: float = 10.0
    device: str = "0"
    # Tek sayı ya da [yükseklik, genişlik]. TensorRT motoru sabit boyutludur;
    # motor kullanılırken dışa aktarımdaki boyutla aynı olmalı.
    imgsz: int | tuple[int, int] = 1280
    # FP16: TensorRT motorunda büyük hız kazancı; PyTorch'ta bu kartta etkisiz.
    half: bool = False


@dataclass(frozen=True)
class AppConfig:
    cameras: list[CameraConfig]
    class_map: dict[str, str]
    model: ModelConfig
    tracking: dict = field(default_factory=dict)  # tracking.TrackerSettings.from_dict ile okunur
    # defaults bölümü: panelden eklenen (yapılandırma dosyasında olmayan) kameralar bu ayarlarla sayılır.
    defaults: CrossingSettings = field(default_factory=CrossingSettings)

    def camera(self, camera_id: str) -> CameraConfig:
        for cam in self.cameras:
            if cam.id == camera_id:
                return cam
        known = ", ".join(c.id for c in self.cameras)
        raise KeyError(f"Kamera bulunamadı: {camera_id} (tanımlı olanlar: {known})")


def _segment(raw: Any, what: str) -> Segment:
    try:
        (x1, y1), (x2, y2) = raw
        return (float(x1), float(y1)), (float(x2), float(y2))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} [[x1, y1], [x2, y2]] biçiminde olmalı: {raw!r}") from exc


def _parse_dt(raw: Any) -> Optional[datetime]:
    if raw is None or isinstance(raw, datetime):
        return raw
    return datetime.fromisoformat(str(raw))


def load_config(path: str | Path) -> AppConfig:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    defaults = data.get("defaults", {}) or {}

    cameras = []
    for raw in data["cameras"]:
        settings = CrossingSettings(**{**defaults, **(raw.get("overrides") or {})})
        cameras.append(
            CameraConfig(
                id=raw["id"],
                name=raw.get("name", raw["id"]),
                source=raw["source"],
                entry_order=raw.get("entry_order", "AB"),
                line_a=_segment(raw["line_a"], f"{raw['id']}.line_a"),
                line_b=_segment(raw["line_b"], f"{raw['id']}.line_b"),
                settings=settings,
                ignore_zones=[[(float(x), float(y)) for x, y in zone] for zone in raw.get("ignore_zones") or []],
                recording_start=_parse_dt(raw.get("recording_start")),
                roi=tuple(int(v) for v in raw["roi"]) if raw.get("roi") else None,
            )
        )

    return AppConfig(
        cameras=cameras,
        class_map=dict(data.get("class_map") or {}),
        model=_model_config(data.get("model") or {}),
        tracking=dict(data.get("tracking") or {}),
        defaults=CrossingSettings(**defaults),
    )


def _model_config(raw: dict) -> ModelConfig:
    raw = dict(raw)
    if isinstance(raw.get("imgsz"), list):
        raw["imgsz"] = tuple(int(v) for v in raw["imgsz"])
    return ModelConfig(**raw)
