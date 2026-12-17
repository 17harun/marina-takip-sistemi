"""Video / kamera akışı -> YOLO + ByteTrack -> çizgi durum makinesi -> olay kaydı.

Faz 1'de olaylar CSV dosyasına ve geçiş anı kareleri JPEG olarak diske yazılır.
Faz 3'te aynı olaylar veritabanına yazılacak.
"""

from __future__ import annotations

import csv
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .config import AppConfig, CameraConfig
from .line_crossing import Detection, LineCrossingCounter, PassageEvent, drop_blind
from .tracking import BoatTracker, TrackerSettings
from .video import FrameReader

# frame: geçiş anının çizimsiz karesi (eğitim verisi); snapshot: çizgili ve kutulu kontrol görüntüsü.
# x1..y2: kutu, tam kare piksel koordinatları.
EVENT_FIELDS = ["camera_id", "timestamp", "direction", "vessel_class", "confidence", "track_id",
                "x1", "y1", "x2", "y2", "stitched", "snapshot", "frame"]
# İz kutuları (izleme ekranında tekneyi takip eden çerçeve için): saniyede ~TRACK_HZ kez.
TRACK_FIELDS = ["timestamp", "track_id", "x1", "y1", "x2", "y2", "confidence"]
TRACK_HZ = 5.0


def is_live_source(source: str) -> bool:
    return source.lower().startswith(("rtsp://", "rtmp://", "http://", "https://"))


def draw_overlay(frame, camera: CameraConfig, boxes=(), labels=()):
    import cv2

    for name, line, color in (("A", camera.line_a, (0, 200, 255)), ("B", camera.line_b, (255, 120, 0))):
        p1, p2 = (tuple(int(v) for v in pt) for pt in line)
        cv2.line(frame, p1, p2, color, 2)
        cv2.putText(frame, name, (p1[0] + 6, p1[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.9, color, 2)
    if camera.roi:
        x1, y1, x2, y2 = camera.roi
        cv2.rectangle(frame, (x1, y1), (x2 - 1, y2 - 1), (255, 255, 255), 1, cv2.LINE_4)
    for zone in camera.ignore_zones:
        import numpy as np

        cv2.polylines(frame, [np.array(zone, dtype=np.int32)], True, (90, 90, 90), 1)
    for bbox, label in zip(boxes, labels):
        x1, y1, x2, y2 = (int(v) for v in bbox)
        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
        cv2.putText(frame, label, (x1, max(0, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
    return frame


def run(
    cfg: AppConfig,
    camera_id: str,
    out_dir: Path,
    start_time: Optional[datetime] = None,
    source: Optional[str] = None,
    show: bool = False,
    max_seconds: Optional[float] = None,
    skip_seconds: float = 0.0,
    weights: Optional[str] = None,
    sink=None,
    save_images: bool = True,
) -> Path:
    """sink: isteğe bağlı kayıt hedefi (ör. veritabanı). sink.event(ev, ts, frame) her geçişte,
    sink.end(summary) sonda çağrılır. CSV ve görüntüler her durumda yazılır."""
    import cv2
    from ultralytics import YOLO

    camera = cfg.camera(camera_id)
    src = source or camera.source
    live = is_live_source(src)
    if not live and start_time is None:
        raise ValueError("Kayıtlı video için --start (kayıt başlangıç saati) gerekli")

    probe = cv2.VideoCapture(src)
    if not probe.isOpened():
        raise RuntimeError(f"Kaynak açılamadı: {src}")
    fps = probe.get(cv2.CAP_PROP_FPS) or 25.0
    probe.release()
    start_frame = int(skip_seconds * fps) if not live else 0
    max_frames = int(max_seconds * fps) if (max_seconds is not None and not live) else None
    reader = FrameReader(src, target_fps=cfg.model.process_fps or None, start_frame=start_frame, max_frames=max_frames, live=live)

    model = YOLO(weights or cfg.model.weights, task="detect")
    # Yalnızca sınıf eşlemesinde olan (deniz aracı) sınıflara bakılır.
    wanted = sorted(i for i, n in model.names.items() if n in cfg.class_map)
    track_settings = TrackerSettings.from_dict(cfg.tracking)
    tracker = BoatTracker(track_settings, fps=min(fps, cfg.model.process_fps or fps))
    counter = LineCrossingCounter(camera)
    ox, oy = (camera.roi[0], camera.roi[1]) if camera.roi else (0, 0)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = out_dir / f"{camera.id}_{stamp}"
    snap_dir = run_dir / "snapshots"
    frame_dir = run_dir / "frames"
    # save_images=False (veritabanı modu): ham görüntü saklanmaz; görüntü kaynakta kalır.
    run_dir.mkdir(parents=True, exist_ok=True)
    if save_images:
        snap_dir.mkdir(parents=True, exist_ok=True)
        frame_dir.mkdir(parents=True, exist_ok=True)
    events_path = run_dir / "events.csv"
    proc_fps = min(fps, cfg.model.process_fps or fps)
    track_every = max(1, round(proc_fps / TRACK_HZ))

    wall_start = time.monotonic()
    last_report = wall_start
    end_frame = (start_frame + max_frames) if max_frames is not None else reader.total
    processed = 0
    with open(events_path, "w", newline="", encoding="utf-8") as f, \
            open(run_dir / "tracks.csv", "w", newline="", encoding="utf-8") as tf, reader:
        writer = csv.DictWriter(f, fieldnames=EVENT_FIELDS)
        writer.writeheader()
        twriter = csv.writer(tf)
        twriter.writerow(TRACK_FIELDS)

        for frame_idx, frame in reader:
            if live:
                t = time.monotonic() - wall_start
                ts = datetime.now()
            else:
                t = frame_idx / fps
                ts = start_time + timedelta(seconds=t)
            if max_seconds is not None and live and t > max_seconds:
                break

            view = frame[camera.roi[1]:camera.roi[3], camera.roi[0]:camera.roi[2]] if camera.roi else frame
            dets = detect(model, view, cfg, wanted, track_settings.det_conf, offset=(ox, oy))
            dets = drop_blind(dets, camera.ignore_zones, camera.settings.anchor)  # kör bölgeler takip edilmez
            tracks = tracker.update(dets)
            detections = [Detection(tr.track_id, tr.bbox, cfg.class_map.get(model.names[tr.cls], "bilinmiyor"),
                                    tr.confidence) for tr in tracks]
            events = counter.update(t, detections)
            if detections and processed % track_every == 0:
                stamp_ts = ts.isoformat(timespec="milliseconds")
                rows = [(stamp_ts, d.track_id, *(int(round(v)) for v in d.bbox), round(float(d.confidence), 3))
                        for d in detections]
                twriter.writerows(rows)
                if sink is not None and hasattr(sink, "tracks"):
                    sink.tracks(ts, rows)
            processed += 1

            now = time.monotonic()
            if not live and now - last_report >= 60 and end_frame:
                done = (frame_idx - start_frame) / max(1, end_frame - start_frame)
                el = now - wall_start
                eta = el / done - el if done > 0 else 0
                print(f"  ilerleme %{done * 100:.1f}  video {ts:%H:%M:%S}  "
                      f"geçen {el / 60:.0f} dk, kalan ~{eta / 60:.0f} dk  ({processed / el:.1f} kare/sn)", flush=True)
                last_report = now

            for ev in events:
                ev_ts = ts - timedelta(seconds=t - ev.t)   # kayıp iz çıkarımında olay geçmişteki bir kareye aittir
                name = f"{ev_ts:%Y%m%d-%H%M%S}_{ev.direction}_{ev.track_id}.jpg"
                if save_images:
                    cv2.imwrite(str(frame_dir / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
                    annotated = draw_overlay(frame.copy(), camera, [ev.bbox], [f"{ev.vessel_class} {ev.direction}"])
                    cv2.imwrite(str(snap_dir / name), annotated)
                writer.writerow(_event_row(ev, ev_ts, Path("snapshots") / name if save_images else None,
                                           Path("frames") / name if save_images else None))
                if sink is not None:
                    sink.event(ev, ev_ts, frame)
                f.flush()
                print(f"[{ev_ts:%H:%M:%S}] {camera.id} {ev.direction:5s} {ev.vessel_class} ({ev.confidence:.2f}) iz={ev.track_id}", flush=True)

            if show:
                vis = draw_overlay(
                    frame.copy(),
                    camera,
                    [d.bbox for d in detections],
                    [f"#{d.track_id} {d.vessel_class} {d.confidence:.2f}" for d in detections],
                )
                cv2.imshow(f"liman - {camera.id}", vis)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

    if show:
        cv2.destroyAllWindows()

    elapsed = time.monotonic() - wall_start
    summary = {
        "islenen_kare": processed,
        "sure_sn": round(elapsed, 1),
        "islem_fps": round(processed / elapsed, 2) if elapsed else 0,
        **asdict(counter.stats),
    }
    (run_dir / "summary.txt").write_text("\n".join(f"{k}: {v}" for k, v in summary.items()), encoding="utf-8")
    print("\nÖzet:", summary)
    print("Olaylar:", events_path)
    if sink is not None:
        sink.end(summary)
    return events_path


def detect(model, image, cfg: AppConfig, classes: list[int], conf: float, offset=(0, 0)):
    """Tek karede tespit: N x 6 dizi [x1, y1, x2, y2, güven, sınıf], tam kare koordinatlarında."""
    import numpy as np

    r = model.predict(image, conf=conf, imgsz=cfg.model.imgsz, device=cfg.model.device, half=cfg.model.half,
                      classes=classes or None, verbose=False)[0]
    if r.boxes is None or not len(r.boxes):
        return np.zeros((0, 6), np.float32)
    d = r.boxes.data[:, :6].cpu().numpy().astype(np.float32)
    d[:, [0, 2]] += offset[0]
    d[:, [1, 3]] += offset[1]
    return d


def _to_detections(result, class_map: dict[str, str], offset: tuple[float, float] = (0, 0)) -> list[Detection]:
    """Model çıktısını tespitlere çevirir; kırpılmış görüntü koordinatlarını tam kareye taşır."""
    boxes = result.boxes
    if boxes is None or boxes.id is None:
        return []
    out = []
    for xyxy, tid, cls, conf in zip(boxes.xyxy.tolist(), boxes.id.int().tolist(), boxes.cls.int().tolist(), boxes.conf.tolist()):
        mapped = class_map.get(result.names[cls])
        if mapped is None:  # deniz aracı olmayan sınıf (insan, kuş vb.)
            continue
        x1, y1, x2, y2 = xyxy
        dx, dy = offset
        out.append(Detection(track_id=tid, bbox=(x1 + dx, y1 + dy, x2 + dx, y2 + dy), vessel_class=mapped,
                             confidence=float(conf)))
    return out


def _event_row(ev: PassageEvent, ts: datetime, snapshot: Optional[Path], frame: Optional[Path]) -> dict:
    x1, y1, x2, y2 = (round(v, 1) for v in ev.bbox)
    return {
        "camera_id": ev.camera_id,
        # Saniye altı hassasiyet: görüntü sonradan kaynaktan bu saatle çekilir.
        "timestamp": ts.isoformat(timespec="milliseconds"),
        "direction": ev.direction,
        "vessel_class": ev.vessel_class,
        "confidence": ev.confidence,
        "track_id": ev.track_id,
        "x1": x1, "y1": y1, "x2": x2, "y2": y2,
        "stitched": int(ev.stitched),
        "snapshot": snapshot.as_posix() if snapshot else "",
        "frame": frame.as_posix() if frame else "",
    }
