"""Referans liste aracı: sistemin bulduğu geçişleri ve kaçırmış olabileceği
anları kısa kare dizileri olarak bir inceleme sayfasında toplar.

Kullanıcı her öğeyi giriş / çıkış / geçiş değil olarak işaretler; sayfa
sonucu `ground_truth` biçiminde CSV olarak indirir. Böylece videonun tamamını
izlemeden referans liste hazırlanır.

Adaylar rota taramasının (survey) iz CSV'sinden çıkarılır: bir çizgi parçasını
geçen ama yakın zamanda sistem kaydı olmayan izler "kaçırılmış olabilir" sayılır.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .config import CameraConfig
from .geometry import point_in_polygon, segment_param, signed_distance

# Kategori listesi henüz kesinleşmedi; analiz raporundaki taslak.
CLASS_OPTIONS = [
    "yelkenli", "motoryat", "gulet", "balıkçı", "şişme bot", "sürat teknesi",
    "kano/SUP", "jetski", "tur teknesi", "kamu/hizmet", "diğer",
]


@dataclass
class ReviewItem:
    id: str
    camera_id: str
    kind: str  # "olay" | "aday"
    t_ref: float  # videonun başından saniye
    t_start: float
    t_end: float
    direction: Optional[str] = None  # sistemin verdiği yön (olaylar için)
    confidence: Optional[float] = None
    note: str = ""
    frames: list[dict] = field(default_factory=list)


# ------------------------------------------------------------ adaylar


def _crosses(p0, p1, line) -> Optional[float]:
    """p0->p1 hareketi çizgi parçasını kesiyorsa kesişim oranını (0..1) döndürür."""
    d0, d1 = signed_distance(p0, line), signed_distance(p1, line)
    # Çizgi üzerindeki nokta (d == 0) bir yana sayılır; böylece geçiş bir kez yakalanır.
    if (d0 >= 0) == (d1 >= 0):
        return None
    f = d0 / (d0 - d1)
    cross = (p0[0] + f * (p1[0] - p0[0]), p0[1] + f * (p1[1] - p0[1]))
    return f if 0.0 <= segment_param(cross, line) <= 1.0 else None


def line_crossings(tracks: dict[int, list[tuple[float, float, float]]], camera: CameraConfig) -> list[tuple[float, int, str]]:
    """Her izin çizgi geçişleri: (zaman sn, iz, "A"|"B"). İz noktası = (t, x, y_alt)."""
    out = []
    for tid, pts in tracks.items():
        pts = [p for p in pts if not any(point_in_polygon((p[1], p[2]), z) for z in camera.ignore_zones)]
        for a, b in zip(pts, pts[1:]):
            for name, line in (("A", camera.line_a), ("B", camera.line_b)):
                f = _crosses((a[1], a[2]), (b[1], b[2]), line)
                if f is not None:
                    out.append((a[0] + f * (b[0] - a[0]), tid, name))
    return sorted(out)


def find_candidates(crossings: list[tuple[float, int, str]], event_times: list[float],
                    exclude_s: float = 45.0, merge_s: float = 20.0) -> list[tuple[float, float]]:
    """Sistem kaydına yakın olmayan çizgi geçişlerini (başlangıç, bitiş) aralıklarına toplar."""
    lone = [t for t, _, _ in crossings if not any(abs(t - e) <= exclude_s for e in event_times)]
    groups: list[list[float]] = []
    for t in lone:
        if groups and t - groups[-1][-1] <= merge_s:
            groups[-1].append(t)
        else:
            groups.append([t])
    return [(g[0], g[-1]) for g in groups]


def load_track_points(csv_path: Path) -> dict[int, list[tuple[float, float, float]]]:
    tracks: dict[int, list] = {}
    with open(csv_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            x1, x2, y2 = float(r["x1"]), float(r["x2"]), float(r["y2"])
            tracks.setdefault(int(r["track_id"]), []).append((float(r["t"]), (x1 + x2) / 2, y2))
    return tracks


# ------------------------------------------------------------- öğeler


def build_items(camera: CameraConfig, events_csv: Path, tracks_csv: Optional[Path],
                before_s: float = 25.0, after_s: float = 6.0, pad_s: float = 8.0,
                max_len_s: float = 60.0) -> list[ReviewItem]:
    start = camera.recording_start
    if start is None:
        raise ValueError(f"{camera.id}: recording_start tanımlı değil")
    items: list[ReviewItem] = []
    event_times = []
    with open(events_csv, encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f)):
            t = (datetime.fromisoformat(r["timestamp"]) - start).total_seconds()
            event_times.append(t)
            items.append(ReviewItem(
                id=f"{camera.id}-o{i + 1:03d}", camera_id=camera.id, kind="olay", t_ref=t,
                t_start=max(0.0, t - before_s), t_end=t + after_s,
                direction=r["direction"], confidence=float(r["confidence"]),
            ))
    if tracks_csv is not None and tracks_csv.exists():
        crossings = line_crossings(load_track_points(tracks_csv), camera)
        for j, (a, b) in enumerate(find_candidates(crossings, event_times)):
            lo, hi = max(0.0, a - pad_s), b + pad_s
            if hi - lo > max_len_s:  # çok uzun aday: ortasını göster
                mid = (a + b) / 2
                lo, hi = max(0.0, mid - max_len_s / 2), mid + max_len_s / 2
            items.append(ReviewItem(
                id=f"{camera.id}-a{j + 1:03d}", camera_id=camera.id, kind="aday", t_ref=(a + b) / 2,
                t_start=lo, t_end=hi,
                note="Bir iz çizgiyi geçmiş ama sistem kaydı yok: kaçırılmış geçiş olabilir.",
            ))
    items.sort(key=lambda it: it.t_ref)
    return items


def extract_frames(camera: CameraConfig, source: str, items: list[ReviewItem], out_dir: Path,
                   step_s: float = 1.0, width: int = 640) -> None:
    """Her öğe için step_s aralıkla kare kaydeder (çizgiler üstünde)."""
    import cv2

    from .pipeline import draw_overlay

    cap = cv2.VideoCapture(source)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    start = camera.recording_start
    for it in items:
        d = out_dir / it.id
        d.mkdir(parents=True, exist_ok=True)
        f0, f1 = int(it.t_start * fps), int(it.t_end * fps)
        stride = max(1, round(step_s * fps))
        cap.set(cv2.CAP_PROP_POS_FRAMES, f0)
        it.frames = []
        for idx in range(f0, f1 + 1):
            ok = cap.grab()
            if not ok:
                break
            if (idx - f0) % stride:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                break
            draw_overlay(frame, camera)
            h, w = frame.shape[:2]
            frame = cv2.resize(frame, (width, round(h * width / w)))
            name = f"{len(it.frames):03d}.jpg"
            cv2.imwrite(str(d / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
            ts = start + timedelta(seconds=idx / fps)
            it.frames.append({"src": f"{it.id}/{name}", "ts": ts.isoformat(timespec="seconds")})
    cap.release()


def item_to_json(it: ReviewItem, camera: CameraConfig) -> dict:
    ref = camera.recording_start + timedelta(seconds=it.t_ref)
    return {
        "id": it.id, "camera": it.camera_id, "kind": it.kind, "ref_ts": ref.isoformat(timespec="seconds"),
        "direction": it.direction, "confidence": it.confidence, "note": it.note, "frames": it.frames,
    }


def write_page(items_json: list[dict], out_dir: Path, title: str) -> Path:
    from .review_page import TEMPLATE

    data = {"title": title, "classes": CLASS_OPTIONS, "items": items_json,
            "generated": datetime.now().isoformat(timespec="seconds")}
    html = TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    page = out_dir / "index.html"
    page.write_text(html, encoding="utf-8")
    return page
