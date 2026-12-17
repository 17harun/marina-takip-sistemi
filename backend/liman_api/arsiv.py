"""Kayıt cihazı (Luxriot) arşivinden tür sınıflandırıcı için örnek toplama.

Akış (ham video hiçbir zaman diske yazılmaz):
  1. Arşiv ~23 sn'lik MP4 parçaları halinde bellekte alınır ve çözülür.
  2. Saniyede `sample_fps` kare örneklenir. Su bölgesinde (ROI) hareket varsa ya da izlenen bir
     tekne varsa model çalıştırılır; durgun anlarda model hiç çalışmaz (işlemcide büyük kazanç).
  3. Tespitler sayımdaki kurallarla süzülür (ROI, kör bölgeler) ve BoatTracker ile izlenir.
  4. Biten iz, yeterince uzun ve gerçekten hareket etmişse (iskeledeki bağlı tekneler elenir)
     birbirinden farklı birkaç karesiyle kaydedilir: TrainImage + Annotation(source="arsiv").
  5. İz etiket kuyruğuna düşer (ArchiveTrack, durum "bekliyor"); panelde bir kez etiketlenir.
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterator

import numpy as np
from sqlalchemy import select

from .db import Databases
from .models import Annotation, ArchiveScan, ArchiveTrack, TrainImage, now_utc


@dataclass
class ScanParams:
    sample_fps: float = 1.0       # saniyede örneklenen kare
    motion: float = 0.004         # ROI'de değişen piksel oranı eşiği; 0 = her örnekte model çalışır
    min_obs: int = 3              # izin kaydedilmesi için en az görülme
    min_conf: float = 0.30        # izin en yüksek güveni en az bu olmalı
    min_move_px: float = 60.0     # iz boyunca merkezin en az bu kadar yer değiştirmesi (bağlı tekneyi eler)
    keep_per_track: int = 4       # iz başına saklanan kare
    gap_s: float = 8.0            # bu süre görülmeyen iz biter
    jpeg_quality: int = 92


@dataclass
class Obs:
    ts: datetime
    bbox: tuple[float, float, float, float]
    conf: float
    jpeg: bytes | None = None

    @property
    def area(self) -> float:
        x1, y1, x2, y2 = self.bbox
        return max(0.0, x2 - x1) * max(0.0, y2 - y1)

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.bbox
        return (x1 + x2) / 2, (y1 + y2) / 2


@dataclass
class TrackBuf:
    tid: int
    obs: list[Obs] = field(default_factory=list)
    last_ts: datetime | None = None
    n_jpeg: int = 0


# ------------------------------------------------------------------ seçim (saf işlevler, test edilir)

def moved_enough(obs: list[Obs], min_px: float) -> bool:
    """İzin merkezi en az min_px (ya da medyan kutu genişliğinin %30'u, hangisi büyükse) yer değiştirdi mi."""
    if len(obs) < 2:
        return False
    cs = [o.center for o in obs]
    widths = sorted(o.bbox[2] - o.bbox[0] for o in obs)
    need = max(min_px, 0.3 * widths[len(widths) // 2])
    span = max(math.dist(a, b) for a in (cs[0], cs[-1]) for b in cs)
    return span >= need


def pick_frames(obs: list[Obs], k: int) -> list[Obs]:
    """Görüntüsü saklanmış gözlemlerden k tane, birbirinden farklı olanları seçer:
    en büyük kutu ve en yüksek güven; kalanlar seçilmişlerden zamanca en uzak olanlar
    (izin başı, ortası ve sonu temsil edilir: farklı açı, uzaklık ve ışık)."""
    cand = [o for o in obs if o.jpeg]
    if len(cand) <= k:
        return cand
    chosen: list[Obs] = []
    for o in (max(cand, key=lambda o: o.area), max(cand, key=lambda o: o.conf)):
        if all(o is not c for c in chosen):
            chosen.append(o)
    while len(chosen) < k:
        rest = [o for o in cand if all(o is not c for c in chosen)]
        chosen.append(max(rest, key=lambda o: min(abs((o.ts - c.ts).total_seconds()) for c in chosen)))
    return sorted(chosen[:k], key=lambda o: o.ts)


def thin_jpegs(buf: TrackBuf, limit: int) -> None:
    """Bellek sınırı: izde saklanan kare sayısı limiti aşınca her ikinciyi bırakır (kutu bilgisi kalır)."""
    if buf.n_jpeg <= limit:
        return
    with_img = [o for o in buf.obs if o.jpeg]
    for o in with_img[1::2]:
        o.jpeg = None
    buf.n_jpeg = sum(1 for o in buf.obs if o.jpeg)


def motion_ratio(prev: np.ndarray | None, cur: np.ndarray) -> float:
    if prev is None or prev.shape != cur.shape:
        return 1.0
    import cv2

    d = cv2.absdiff(prev, cur)
    return float((d > 25).mean())


def small_gray(frame: np.ndarray, roi) -> np.ndarray:
    import cv2

    v = frame[roi[1]:roi[3], roi[0]:roi[2]] if roi else frame
    h, w = v.shape[:2]
    g = cv2.cvtColor(cv2.resize(v, (320, max(1, round(h * 320 / w)))), cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(g, (5, 5), 0)


# ------------------------------------------------------------------ arşivden kare akışı

def local_to_ms(dt: datetime) -> int:
    """Kameranın yerel saati (saat dilimsiz) -> UTC ms. Bu bilgisayarın saat dilimi kullanılır."""
    return int(dt.astimezone(timezone.utc).timestamp() * 1000) if dt.tzinfo else int(dt.timestamp() * 1000)


def ms_to_local(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000)


def iter_archive_frames(client, channel_id: int, start: datetime, end: datetime, sample_fps: float,
                        stats: dict) -> Iterator[tuple[datetime, np.ndarray]]:
    """[start, end) aralığından saniyede sample_fps kare (yerel saat, BGR kare)."""
    from .luxriot import iter_chunk_frames

    end_ms, step = local_to_ms(end), 1000.0 / sample_fps
    t, next_ms, last_ms = local_to_ms(start), float(local_to_ms(start)), -1
    while t < end_ms:
        part = client.archive_chunk(channel_id, t)
        if part is None:
            nf = client.next_frame_time(channel_id, t)
            if nf is None or nf >= end_ms:
                break
            stats["bosluk_sn"] = stats.get("bosluk_sn", 0) + (nf - t) / 1000
            t, next_ms = nf, max(next_ms, nf)
            continue
        data, s0, e0 = part
        stats["indirilen_mb"] = round(stats.get("indirilen_mb", 0) + len(data) / 1e6, 1)
        stats["parca"] = stats.get("parca", 0) + 1
        # Zamanlar parçanın kendi zaman damgalarından (bkz. luxriot.iter_chunk_frames).
        def want(ms):
            return next_ms <= ms < end_ms and ms > last_ms

        for ms, frame in iter_chunk_frames(data, s0, e0, want=want, between=(next_ms, end_ms)):
            last_ms, next_ms = ms, next_ms + step * max(1, math.floor((ms - next_ms) / step) + 1)
            yield ms_to_local(int(ms)), frame
        del data
        t = max(e0 + 1, t + 1000)


# ------------------------------------------------------------------ tarama

class OverlapError(Exception):
    pass


def scan(db: Databases, cfg, camera_id: str, client, channel_id: int, start: datetime, end: datetime,
         params: ScanParams | None = None, username: str = "komut", force: bool = False,
         log: Callable[[str], None] = print) -> dict:
    import cv2
    from liman_vision.line_crossing import drop_blind
    from liman_vision.pipeline import detect
    from liman_vision.tracking import BoatTracker, TrackerSettings
    from ultralytics import YOLO

    from .pipeline_sink import camera_config
    from .settings import ROOT

    p = params or ScanParams()
    camera = camera_config(cfg, camera_id)
    with db.train() as s:
        clash = s.scalar(select(ArchiveScan).where(ArchiveScan.camera_id == camera_id,
                                                   ArchiveScan.start < end, ArchiveScan.end > start))
        if clash is not None and not force:
            raise OverlapError(f"{camera_id} için {clash.start:%d.%m %H:%M}–{clash.end:%d.%m %H:%M} zaten tarandı "
                               f"(tarama {clash.id})")
        rec = ArchiveScan(camera_id=camera_id, start=start, end=end, created_by=username,
                          params={**p.__dict__, "kanal": channel_id, "model": cfg.model.weights})
        s.add(rec)
        s.commit()
        scan_id = rec.id

    weights = Path(cfg.model.weights)
    model = YOLO(str(weights if weights.is_absolute() else ROOT / weights), task="detect")
    wanted = sorted(i for i, n in model.names.items() if n in cfg.class_map)
    ts_set = TrackerSettings.from_dict(cfg.tracking)
    tracker = BoatTracker(ts_set, fps=p.sample_fps)
    roi = camera.roi
    ox, oy = (roi[0], roi[1]) if roi else (0, 0)
    media = db.settings.media_dir
    stats: dict = {"ornek": 0, "model": 0, "iz_kayit": 0, "iz_kisa": 0, "iz_duragan": 0, "iz_zayif": 0, "kare": 0}
    bufs: dict[int, TrackBuf] = {}
    dims = {"h": 1080, "w": 1920}
    prev_small = None
    wall = time.monotonic()
    last_log = wall

    def finish(buf: TrackBuf) -> None:
        obs = buf.obs
        if len(obs) < p.min_obs:
            stats["iz_kisa"] += 1
            return
        if max(o.conf for o in obs) < p.min_conf:
            stats["iz_zayif"] += 1
            return
        if not moved_enough(obs, p.min_move_px):
            stats["iz_duragan"] += 1
            return
        chosen = pick_frames(obs, p.keep_per_track)
        if not chosen:
            return
        with db.train() as s:
            tr = ArchiveTrack(scan_id=scan_id, camera_id=camera_id, started_at=obs[0].ts, ended_at=obs[-1].ts,
                              n_obs=len(obs), max_conf=round(max(o.conf for o in obs), 3))
            s.add(tr)
            s.flush()
            for o in chosen:
                sha = hashlib.sha256(o.jpeg).hexdigest()
                img = s.scalar(select(TrainImage).where(TrainImage.sha256 == sha))
                if img is None:
                    rel = (Path("egitim") / "arsiv" / camera_id / o.ts.strftime("%Y-%m-%d")
                           / f"{tr.id}_{o.ts:%H%M%S}_{sha[:12]}.jpg").as_posix()
                    (media / rel).parent.mkdir(parents=True, exist_ok=True)
                    (media / rel).write_bytes(o.jpeg)
                    img = TrainImage(sha256=sha, path=rel, width=dims["w"], height=dims["h"], camera_id=camera_id,
                                     captured_at=o.ts)
                    s.add(img)
                    s.flush()
                x1, y1, x2, y2 = o.bbox
                s.add(Annotation(image_id=img.id, class_id=None, x1=x1, y1=y1, x2=x2, y2=y2, source="arsiv",
                                 model=Path(cfg.model.weights).name, confidence=round(o.conf, 3),
                                 status="onerildi", archive_track_id=tr.id))
                stats["kare"] += 1
            s.commit()
        stats["iz_kayit"] += 1

    try:
        for ts, frame in iter_archive_frames(client, channel_id, start, end, p.sample_fps, stats):
            stats["ornek"] += 1
            dims["h"], dims["w"] = frame.shape[:2]
            small = small_gray(frame, roi)
            moving = p.motion <= 0 or motion_ratio(prev_small, small) >= p.motion
            prev_small = small
            if moving or bufs:
                view = frame[roi[1]:roi[3], roi[0]:roi[2]] if roi else frame
                dets = detect(model, view, cfg, wanted, ts_set.det_conf, offset=(ox, oy))
                dets = drop_blind(dets, camera.ignore_zones, camera.settings.anchor)
                stats["model"] += 1
            else:
                dets = np.zeros((0, 6), np.float32)
            tracks = tracker.update(dets)
            for trk in tracks:
                b = bufs.setdefault(trk.track_id, TrackBuf(trk.track_id))
                o = Obs(ts, tuple(float(v) for v in trk.bbox), float(trk.confidence))
                if trk.confidence >= p.min_conf:
                    o.jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, p.jpeg_quality])[1].tobytes()
                    b.n_jpeg += 1
                b.obs.append(o)
                b.last_ts = ts
                thin_jpegs(b, p.keep_per_track * 4)
            for tid in [t for t, b in bufs.items() if (ts - b.last_ts).total_seconds() > p.gap_s]:
                finish(bufs.pop(tid))
            now = time.monotonic()
            if now - last_log > 30:
                done = (ts - start) / (end - start)
                el = now - wall
                log(f"  {camera_id} {ts:%d.%m %H:%M:%S}  %{done * 100:.0f}  "
                    f"kalan ~{(el / max(done, 1e-6) - el) / 60:.0f} dk  iz {stats['iz_kayit']}  "
                    f"model {stats['model']}/{stats['ornek']}  {stats.get('indirilen_mb', 0):.0f} MB")
                last_log = now
        for b in list(bufs.values()):
            finish(b)
    finally:
        stats["sure_dk"] = round((time.monotonic() - wall) / 60, 1)
        with db.train() as s:
            rec = s.get(ArchiveScan, scan_id)
            rec.stats, rec.ended_at = stats, now_utc()
            s.commit()
    return {"scan_id": scan_id, **stats}
