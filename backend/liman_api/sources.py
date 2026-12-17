"""Görüntü kaynakları: görüntü kayıt cihazında (ya da kamerada) kalır, biz yalnızca okuruz.

Ham video hiçbir zaman saklanmaz. Sistemin görüntüye ihtiyaç duyduğu üç an vardır:
  1. Soru kartı: geçiş anının karesi o anda kaynaktan çekilir, yalnızca bellekte tutulur.
  2. Doğrulama: kullanıcı bir geçişi etiketleyince o anın TEK karesi eğitim için saklanır
     (kayıt cihazı eski görüntüyü birkaç hafta sonra siler; etiket görüntüsüz kalmasın).
  3. İzleme: video tarayıcıya sunucumuz üzerinden akar (parola tarayıcıya gitmez).

Kaynak türleri (Camera.source):
  - dosya yolu        : kayıtlı video (geliştirme / test)          -> çalışır
  - rtsp://...              : kameranın canlı akışı (adres panelde)   -> canlı izleme; geçmiş kare yok
  - kayit://<cihaz>/<kanal> : .env'de tanımlı kayıt cihazı (Luxriot, Hikvision, Dahua, ONVIF, RTSP; bkz. kayit/)
  - luxriot://<kanal>       : eski biçim; LUXRIOT_* ayarlı Luxriot cihazı

Saat farkı: Camera.clock_offset_s = kayıt cihazı saati - bizim saat (sn). Kaynaktan kare
istenirken etiket saatine eklenir; iki saat NTP ile eşitlense de küçük farklar burada düzeltilir.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from .settings import ROOT


class FrameUnavailable(Exception):
    """İstenen kare kaynaktan alınamadı (bağlantı yok, saklama süresi dolmuş, desteklenmiyor)."""


class VideoSource:
    kind = "yok"
    title = "bağlı değil"   # panelde gösterilen ad
    can_playback = False  # tarayıcıda geçmiş oynatma (dosya)
    has_live = False      # canlı akış (kayıt cihazı ya da kamera)
    has_archive = False   # kayıt cihazı arşivi (geçmiş kare, arşiv oynatma)

    def frame_at(self, ts: datetime) -> np.ndarray:  # pragma: no cover - arayüz
        raise FrameUnavailable("Görüntü kaynağı tanımlı değil")

    def playback_file(self) -> Path | None:
        return None


class FileSource(VideoSource):
    """Kayıtlı video dosyası. Kare, kayıt başlangıcına göre saniye hesabıyla bulunur."""
    kind = "dosya"
    title = "kayıtlı video"
    can_playback = True
    _caps: dict[str, tuple] = {}
    _lock = threading.Lock()

    def __init__(self, path: Path, recording_start: datetime | None, offset_s: float = 0.0) -> None:
        self.path, self.start, self.offset = path, recording_start, offset_s

    def playback_file(self) -> Path | None:
        web = self.path.parent / "web" / self.path.name  # tarayıcının oynatabildiği H.264 kopya varsa
        return web if web.is_file() else (self.path if self.path.is_file() else None)

    def frame_at(self, ts: datetime) -> np.ndarray:
        import cv2

        if self.start is None:
            raise FrameUnavailable("Kayıt başlangıç saati tanımlı değil")
        if not self.path.is_file():
            raise FrameUnavailable(f"Video bulunamadı: {self.path.name}")
        t = (ts - self.start).total_seconds() + self.offset
        key = str(self.path)
        # Aynı dosya için tek açık okuyucu; HEVC'de her seferinde açmak yavaştır.
        with self._lock:
            entry = self._caps.get(key)
            if entry is None:
                cap = cv2.VideoCapture(key)
                entry = (cap, threading.Lock(), cap.get(cv2.CAP_PROP_FPS) or 25.0,
                         cap.get(cv2.CAP_PROP_FRAME_COUNT))
                self._caps[key] = entry
        cap, lock, fps, n = entry
        idx = round(t * fps)
        if idx < 0 or idx >= n:
            raise FrameUnavailable("Bu saat kaydın dışında")
        with lock:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
        if not ok:
            raise FrameUnavailable("Kare okunamadı")
        return frame


class RtspSource(VideoSource):
    kind = "rtsp"
    title = "canlı akış"

    def __init__(self, url: str) -> None:
        self.url = url

    def frame_at(self, ts: datetime) -> np.ndarray:
        raise FrameUnavailable("Kameranın canlı akışından geçmiş kare alınamaz; kayıt cihazı bağlantısı gerekli")


class KayitKaynagi(VideoSource):
    """Kayıt cihazındaki bir kanal (Luxriot, Hikvision, Dahua, ONVIF, RTSP; bkz. kayit/).

    Kare cihazın arşivinden alınır, diske yazılmaz. Arşivi olmayan kaynakta (doğrudan RTSP) geçiş anının
    karesi sayım sırasında saklanır (bkz. gecis_karesi.py); burada o kare aranır."""

    def __init__(self, kaydedici, kanal, offset_s: float = 0.0, camera_id: str | None = None) -> None:
        self.kaydedici, self.channel, self.offset, self.camera_id = kaydedici, kanal, offset_s, camera_id
        self.kind = kaydedici.tur
        self.title = kaydedici.baslik
        self.has_live, self.has_archive = kaydedici.canli_var, kaydedici.arsiv_var

    def frame_at(self, ts: datetime) -> np.ndarray:
        from .kayit import KayitHatasi

        if not self.has_archive:
            from .gecis_karesi import saklanan_kare

            f = saklanan_kare(self.camera_id, ts) if self.camera_id else None
            if f is None:
                raise FrameUnavailable("Bu kaynağın arşivi yok ve geçiş anının karesi saklanmamış")
            return f
        target = (ts + timedelta(seconds=self.offset)).timestamp() * 1000
        try:
            return self.kaydedici.kare(self.channel, target)
        except KayitHatasi as e:
            raise FrameUnavailable(str(e)) from e
        except Exception as e:  # noqa: BLE001 - beklenmeyen bağlantı hatası: kare yok
            raise FrameUnavailable(f"Kayıt cihazına ulaşılamadı: {type(e).__name__}") from e


def _luxriot_env() -> dict:
    """Eski ad (geriye uyum): kayıt cihazı ayarları."""
    from .kayit import ortam

    return ortam()


_starts: dict[str, tuple[float, datetime | None]] = {}


def archive_start(camera) -> datetime | None:
    """Kayıt cihazında görüntüsü bulunan en eski an (kameranın yerel saatiyle; 10 dk önbellekli).
    Bundan eski geçişlerin karesi artık alınamaz. Cihaz bunu bildirmiyorsa ya da ulaşılamazsa None."""
    import time

    hit = _starts.get(camera.id)
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1]
    start = None
    try:
        src = source_for(camera)
        if isinstance(src, KayitKaynagi) and src.has_archive:
            ms = src.kaydedici.arsiv_baslangici(src.channel)
            if ms is not None:
                offset = float(getattr(camera, "clock_offset_s", 0.0) or 0.0)
                # Arşivin ilk dakikaları güvenilmez (silme sürerken parça eksik olabilir): 10 dk pay.
                start = datetime.fromtimestamp(int(ms) / 1000) - timedelta(seconds=offset) + timedelta(minutes=10)
    except Exception:  # noqa: BLE001 - cihaza ulaşılamadı ya da tanımlı değil: bilinmiyor
        start = None
    _starts[camera.id] = (time.monotonic(), start)
    return start


def source_for(camera) -> VideoSource:
    from .kayit import KayitHatasi, kaynak_coz

    src = (camera.source or "").strip()
    offset = float(getattr(camera, "clock_offset_s", 0.0) or 0.0)
    low = src.lower()
    try:
        hit = kaynak_coz(src)
    except KayitHatasi:
        return VideoSource()   # tanımsız cihaz ya da bozuk adres: bağlı değil
    if hit is not None:
        return KayitKaynagi(hit[0], hit[1], offset, getattr(camera, "id", None))
    if low.startswith(("rtsp://", "rtsps://")):
        return RtspSource(src)
    if not src:
        return VideoSource()
    p = Path(src)
    return FileSource(p if p.is_absolute() else ROOT / p, camera.recording_start, offset)


# ------------------------------------------------------------ bellek önbelleği

class _LRU:
    """Küçük, iş parçacığı güvenli LRU. Kareler diske yazılmaz; yalnızca kısa süre bellekte kalır."""

    def __init__(self, size: int) -> None:
        self.size, self._d, self._lock = size, OrderedDict(), threading.Lock()

    def get(self, key):
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                return self._d[key]
        return None

    def put(self, key, value) -> None:
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)


_frames = _LRU(8)     # tam kareler (1080p ~6 MB): az sayıda
_jpegs = _LRU(256)    # soru kartı / küçük resim JPEG'leri


def get_frame(camera, ts: datetime) -> np.ndarray:
    key = (camera.id, camera.source, ts.isoformat(), float(getattr(camera, "clock_offset_s", 0.0) or 0.0))
    f = _frames.get(key)
    if f is None:
        f = source_for(camera).frame_at(ts)
        _frames.put(key, f)
    return f


def crop_box(frame: np.ndarray, box, width: int = 640) -> np.ndarray:
    import cv2

    h, w = frame.shape[:2]
    x1, y1, x2, y2 = (int(round(v)) for v in box)
    pad = max(40, (x2 - x1) // 3)
    cx1, cy1 = max(0, x1 - pad), max(0, y1 - pad)
    c = frame[cy1:min(h, y2 + pad), cx1:min(w, x2 + pad)]
    if c.size == 0:
        c = frame
        cx1 = cy1 = 0
    ch, cw = c.shape[:2]
    k = width / cw
    out = cv2.resize(c, (width, max(1, round(ch * k))))
    cv2.rectangle(out, (round((x1 - cx1) * k), round((y1 - cy1) * k)), (round((x2 - cx1) * k), round((y2 - cy1) * k)),
                  (80, 200, 255), 2)
    return out


def jpeg(camera, ts: datetime, box=None, width: int = 960, cache_key=None) -> bytes:
    """Geçiş anının JPEG'i: box verilirse çerçeve çevresi kırpılır. Diske yazılmaz."""
    import cv2

    key = cache_key or (camera.id, ts.isoformat(), tuple(box) if box else None, width,
                        float(getattr(camera, "clock_offset_s", 0.0) or 0.0))
    data = _jpegs.get(key)
    if data is None:
        frame = get_frame(camera, ts)
        img = crop_box(frame, box) if box else cv2.resize(frame, (width, round(frame.shape[0] * width / frame.shape[1])))
        data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()
        _jpegs.put(key, data)
    return data

