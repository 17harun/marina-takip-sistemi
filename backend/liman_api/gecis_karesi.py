"""Arşivi olmayan kaynaklar (doğrudan RTSP kamera) için geçiş anının karesi.

Kayıt cihazı arşivi olan kaynaklarda görüntü saklanmaz; kare gerektiğinde cihazdan alınır. Arşivi olmayan
kaynakta ise geçişin soru kartında, Telegram'da ve etiketlemede gösterilebilmesi için sayım sırasında o anın
karesi JPEG olarak yazılır:

    data/media/gecis/<kamera>/<YYYY-MM-DD>/<HHMMSS_mmm>_<geçiş no>.jpg   (dosya adındaki saat: yerel saat)

Diğer veriler gibi saklama süresi (saklama_gun, varsayılan 30 gün) dolunca silinir (bkz. saklama.py).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

KALITE = 90          # JPEG kalitesi (tam çözünürlük: kırpma ve etiketleme için)
YAKIN_SN = 2.0       # istenen ana bu kadar yakın saklı kare kabul edilir
_AD = re.compile(r"^(\d{6})_(\d{3})_\d+\.jpg$")


def klasor() -> Path:
    from .settings import get_settings

    return Path(get_settings().media_dir) / "gecis"


def _guvenli(camera_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", camera_id)


def jpeg_kodla(frame: np.ndarray) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, KALITE])
    if not ok:
        raise ValueError("kare JPEG'e çevrilemedi")
    return buf.tobytes()


def kaydet(camera_id: str, passage_id: int, ts: datetime, frame: np.ndarray | None = None,
           jpeg: bytes | None = None, kok: Path | None = None) -> Path | None:
    """Geçiş karesini yazar (frame ya da hazır JPEG). Yazılamazsa None (sayım durmaz)."""
    if jpeg is None:
        if frame is None:
            return None
        jpeg = jpeg_kodla(frame)
    ts = ts.replace(tzinfo=None)
    d = (kok or klasor()) / _guvenli(camera_id) / f"{ts:%Y-%m-%d}"
    p = d / f"{ts:%H%M%S}_{ts.microsecond // 1000:03d}_{int(passage_id)}.jpg"
    try:
        d.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(jpeg)
        tmp.replace(p)
    except OSError:
        return None
    return p


def saklanan_kare(camera_id: str, ts: datetime, kok: Path | None = None) -> np.ndarray | None:
    """ts anına en yakın saklı kare (±YAKIN_SN); yoksa None."""
    import cv2

    ts = ts.replace(tzinfo=None)
    base = (kok or klasor()) / _guvenli(camera_id)
    best, best_d = None, YAKIN_SN
    gunler = {(ts + timedelta(seconds=s)).date() for s in (-YAKIN_SN, 0, YAKIN_SN)}
    for gun in gunler:
        d = base / f"{gun:%Y-%m-%d}"
        if not d.is_dir():
            continue
        for f in d.iterdir():
            m = _AD.match(f.name)
            if not m:
                continue
            h = m.group(1)
            t = datetime(gun.year, gun.month, gun.day, int(h[:2]), int(h[2:4]), int(h[4:]),
                         int(m.group(2)) * 1000)
            dd = abs((t - ts).total_seconds())
            if dd <= best_d:
                best, best_d = f, dd
    if best is None:
        return None
    img = cv2.imdecode(np.fromfile(str(best), dtype=np.uint8), cv2.IMREAD_COLOR)
    return img
