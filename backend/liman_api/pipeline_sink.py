"""Pipeline ile veritabanı arasındaki köprü (`liman run --db`)."""

from __future__ import annotations

from dataclasses import replace

from .db import get_databases
from .models import Camera
from .store import PassageStore


def ensure_ready():
    """Tablolar yoksa oluşturur, kameralar yoksa yapılandırmadan ekler (yeni kurulumda ilk çalıştırma)."""
    db = get_databases()
    db.create_all()
    db.seed_cameras_from_config()
    return db


def camera_from_db(camera_cfg):
    """Yapılandırmadaki kamerayı veritabanındaki çizgi ve yön ayarlarıyla günceller.
    Çizgiler arayüzden değiştirildiği için tek doğru kaynak veritabanıdır."""
    with ensure_ready().ops() as s:
        c = s.get(Camera, camera_cfg.id)
    if c is None:
        return camera_cfg
    seg = lambda v: tuple(tuple(float(x) for x in p) for p in v)  # noqa: E731
    zones = [[(float(x), float(y)) for x, y in z] for z in (c.ignore_zones or [])]
    return replace(camera_cfg, line_a=seg(c.line_a), line_b=seg(c.line_b), entry_order=c.entry_order,
                   ignore_zones=zones)


def camera_config(cfg, camera_id: str):
    """Sayımda kullanılacak kamera ayarı. Yapılandırma dosyasındaki kameralar (kamera1, kamera2) oradaki
    ayarlarla, panelden eklenenler veritabanındaki kayıttan ve dosyanın defaults ayarlarıyla kurulur."""
    from liman_vision.config import CameraConfig

    try:
        return camera_from_db(cfg.camera(camera_id))
    except KeyError:
        pass
    with ensure_ready().ops() as s:
        c = s.get(Camera, camera_id)
    if c is None:
        raise KeyError(f"Kamera bulunamadı: {camera_id}")
    seg = lambda v: tuple(tuple(float(x) for x in p) for p in v)  # noqa: E731
    return CameraConfig(id=c.id, name=c.name, source=c.source, entry_order=c.entry_order,
                        line_a=seg(c.line_a), line_b=seg(c.line_b), settings=cfg.defaults,
                        ignore_zones=[[(float(x), float(y)) for x, y in z] for z in (c.ignore_zones or [])],
                        recording_start=c.recording_start, roi=tuple(int(v) for v in c.roi) if c.roi else None)


class DatabaseSink:
    def __init__(self, camera_id: str, source: str, model: str, settings: dict, notify: bool = False) -> None:
        self.store = PassageStore(ensure_ready())
        self.camera_id, self.model = camera_id, model
        self.notify = notify   # canlı sayım: Telegram bildirimi kuyruğa alınır (arşiv işlemede kapalı)
        self.run_id = self.store.start_run(camera_id, source, model, settings)

    def event(self, ev, ts, frame, suggested=None) -> int:
        return self.store.add(self.camera_id, self.run_id, ts.replace(tzinfo=None), ev.direction, ev.vessel_class,
                       ev.confidence, ev.track_id, ev.bbox, ev.stitched, frame, model=self.model,
                       suggested=suggested, notify=self.notify)

    def tracks(self, ts, rows) -> None:
        # Az sayıda satırı sık yazmamak için biriktirilir.
        self._tracks = getattr(self, "_tracks", [])
        self._tracks.extend(rows)
        if len(self._tracks) >= 500:
            self.store.add_tracks(self.camera_id, self.run_id, self._tracks)
            self._tracks = []

    def end(self, summary: dict) -> None:
        if getattr(self, "_tracks", None):
            self.store.add_tracks(self.camera_id, self.run_id, self._tracks)
            self._tracks = []
        self.store.end_run(self.run_id, summary)
