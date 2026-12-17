"""Rota taraması: çizgileri yerleştirmeden önce teknelerin gerçekte nereden geçtiğini bulur.

Videonun tamamında YOLO + ByteTrack çalıştırır, her tekne izinin noktalarını
CSV'ye yazar, ardından anlamlı yol kat eden izleri bir referans kare üzerine çizer.
Bağlı (hareketsiz) tekneler ve iskele gibi sabit yanlış tespitler hareket
etmediği için çizimde elenir.
"""

from __future__ import annotations

import csv
import math
import time
from collections import defaultdict
from pathlib import Path


def collect(source: str, out_csv: Path, weights: str, fps_target: float, imgsz: int, device: str,
            conf: float, classes=("boat",), max_seconds: float | None = None) -> None:
    import cv2
    from ultralytics import YOLO

    cap = cv2.VideoCapture(source)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    stride = max(1, round(fps / fps_target))
    model = YOLO(weights)
    wanted = {i for i, n in model.names.items() if n in classes}

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    idx = 0
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t", "track_id", "cls", "conf", "x1", "y1", "x2", "y2"])
        while True:
            if idx % stride:
                if not cap.grab():
                    break
                idx += 1
                continue
            ok, frame = cap.read()
            if not ok:
                break
            t = idx / fps
            idx += 1
            if max_seconds is not None and t > max_seconds:
                break
            r = model.track(frame, persist=True, tracker="bytetrack.yaml", conf=conf, imgsz=imgsz,
                            device=device, classes=sorted(wanted), verbose=False)[0]
            b = r.boxes
            if b is not None and b.id is not None:
                for xyxy, tid, c, s in zip(b.xyxy.tolist(), b.id.int().tolist(), b.cls.int().tolist(), b.conf.tolist()):
                    w.writerow([f"{t:.2f}", tid, r.names[c], f"{s:.3f}", *(f"{v:.1f}" for v in xyxy)])
            if (idx - 1) % (stride * 1500) == 0:
                el = time.monotonic() - t0
                print(f"  {idx}/{total} kare  ({idx / total * 100:.1f}%)  {el / 60:.1f} dk", flush=True)
    cap.release()
    print(f"Bitti: {out_csv}  ({(time.monotonic() - t0) / 60:.1f} dk)")


def load_tracks(csv_path: Path) -> dict[int, list[tuple[float, float, float, float, float, float]]]:
    """track_id -> [(t, x, y_bottom, conf, w, h), ...]"""
    tracks = defaultdict(list)
    with open(csv_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            x1, y1, x2, y2 = (float(r[k]) for k in ("x1", "y1", "x2", "y2"))
            tracks[int(r["track_id"])].append((float(r["t"]), (x1 + x2) / 2, y2, float(r["conf"]), x2 - x1, y2 - y1))
    return tracks


def moving_tracks(tracks, min_travel_px: float = 150, min_points: int = 6, max_box_frac: float = 0.35,
                  frame_w: int = 1920):
    """Gerçekten yol kat eden izleri döndürür (bağlı tekneleri ve dev kutuları eler)."""
    out = {}
    for tid, pts in tracks.items():
        if len(pts) < min_points:
            continue
        mean_w = sum(p[4] for p in pts) / len(pts)
        if mean_w > max_box_frac * frame_w:
            continue
        travel = math.hypot(pts[-1][1] - pts[0][1], pts[-1][2] - pts[0][2])
        if travel >= min_travel_px:
            out[tid] = pts
    return out


def plot(csv_path: Path, frame_source: str, out_png: Path, at_s: float = 60.0, **filt) -> list[dict]:
    import cv2

    cap = cv2.VideoCapture(frame_source)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(at_s * fps))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError("Referans kare okunamadı")
    h, w = frame.shape[:2]

    tracks = moving_tracks(load_tracks(csv_path), frame_w=w, **filt)
    overlay = frame.copy()
    summary = []
    palette = [(0, 200, 255), (255, 120, 0), (0, 255, 0), (255, 0, 255), (0, 255, 255), (255, 255, 0), (80, 80, 255)]
    for i, (tid, pts) in enumerate(sorted(tracks.items(), key=lambda kv: kv[1][0][0])):
        color = palette[i % len(palette)]
        poly = [(int(p[1]), int(p[2])) for p in pts]
        for a, b in zip(poly, poly[1:]):
            cv2.line(overlay, a, b, color, 3)
        cv2.circle(overlay, poly[0], 8, color, -1)          # başlangıç: dolu daire
        cv2.drawMarker(overlay, poly[-1], color, cv2.MARKER_TILTED_CROSS, 18, 3)  # bitiş: çarpı
        cv2.putText(overlay, str(tid), (poly[0][0] + 10, poly[0][1] - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
        summary.append({
            "track_id": tid, "start_s": round(pts[0][0]), "end_s": round(pts[-1][0]), "points": len(pts),
            "from": poly[0], "to": poly[-1], "mean_conf": round(sum(p[3] for p in pts) / len(pts), 2),
            "mean_box": (round(sum(p[4] for p in pts) / len(pts)), round(sum(p[5] for p in pts) / len(pts))),
        })
    out = cv2.addWeighted(overlay, 0.85, frame, 0.15, 0)
    cv2.putText(out, f"{len(tracks)} hareketli iz", (20, h - 30), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_png), out)
    return summary
