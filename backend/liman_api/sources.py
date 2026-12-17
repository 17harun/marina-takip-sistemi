"""Görüntü kaynakları: görüntü kayıt cihazında (ya da kamerada) kalır, biz yalnızca okuruz.

Ham video hiçbir zaman saklanmaz. Sistemin görüntüye ihtiyaç duyduğu üç an vardır:
  1. Soru kartı: geçiş anının karesi o anda kaynaktan çekilir, yalnızca bellekte tutulur.
  2. Doğrulama: kullanıcı bir geçişi etiketleyince o anın TEK karesi eğitim için saklanır
     (kayıt cihazı eski görüntüyü birkaç hafta sonra siler; etiket görüntüsüz kalmasın).
  3. İzleme: video tarayıcıya sunucumuz üzerinden akar (parola tarayıcıya gitmez).

Kaynak türleri (Camera.source):
  - dosya yolu        : kayıtlı video (geliştirme / test)          -> çalışır
  - rtsp://...        : kameranın canlı akışı                       -> canlı izleme; geçmiş kare yok
  - luxriot://<kanal> : Luxriot EVO kayıt cihazı (arşiv ~32 gün)    -> çalışır (tek kare; tarayıcıda oynatma yok)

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
    can_playback = False  # tarayıcıda geçmiş oynatma

    def frame_at(self, ts: datetime) -> np.ndarray:  # pragma: no cover - arayüz
        raise FrameUnavailable("Görüntü kaynağı tanımlı değil")

    def playback_file(self) -> Path | None:
        return None


class FileSource(VideoSource):
    """Kayıtlı video dosyası. Kare, kayıt başlangıcına göre saniye hesabıyla bulunur."""
    kind = "dosya"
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

    def __init__(self, url: str) -> None:
        self.url = url

    def frame_at(self, ts: datetime) -> np.ndarray:
        raise FrameUnavailable("Kameranın canlı akışından geçmiş kare alınamaz; kayıt cihazı bağlantısı gerekli")


class LuxriotSource(VideoSource):
    """Luxriot EVO kayıt cihazı: luxriot://<kanal no>  (ör. luxriot://11).

    Kare, o anı içeren ~23 sn'lik arşiv parçası bellekte çözülerek alınır; parça diske yazılmaz.
    Kimlik bilgileri backend/.env'den (LUXRIOT_URL, LUXRIOT_USER, LUXRIOT_PASS) okunur; kullanıcı
    salt okuma yetkilidir. Arşiv saklama süresi (~32 gün) dolmuş saatler için kare alınamaz; o
    durumda çağıran taraf etiketli geçişin saklanan tek karesine düşer."""
    kind = "luxriot"
    _clients: dict[int, object] = {}
    _chunks = None  # _LRU: (kanal, başlangıç ms, bitiş ms, baytlar)
    _lock = threading.Lock()

    def __init__(self, url: str, offset_s: float = 0.0) -> None:
        self.url, self.offset = url, offset_s
        try:
            self.channel = int(url.split("://", 1)[1].strip("/").split("/")[-1])
        except ValueError:
            self.channel = None

    @classmethod
    def _client(cls, channel: int):
        from .luxriot import archive_client

        with cls._lock:
            c = cls._clients.get(channel)
            if c is None:
                c = cls._clients[channel] = archive_client(_luxriot_env(), channel)
            return c

    def frame_at(self, ts: datetime) -> np.ndarray:
        from .luxriot import LuxriotError, iter_chunk_frames

        if self.channel is None:
            raise FrameUnavailable(f"Geçersiz Luxriot kaynağı: {self.url}")
        if LuxriotSource._chunks is None:
            LuxriotSource._chunks = _LRU(3)
        target = (ts + timedelta(seconds=self.offset)).timestamp() * 1000
        part = next((p for p in LuxriotSource._chunks._d.values()
                     if p[0] == self.channel and p[1] <= target <= p[2]), None)
        if part is None:
            try:
                got = self._client(self.channel).archive_chunk(self.channel, int(target), timeout=60)
            except (LuxriotError, OSError, Exception) as e:  # bağlantı/kimlik hatası: kare yok
                with LuxriotSource._lock:
                    LuxriotSource._clients.pop(self.channel, None)  # bir sonraki istekte yeniden bağlan
                raise FrameUnavailable(f"Kayıt cihazına ulaşılamadı: {type(e).__name__}") from e
            if got is None or not (got[1] - 2000 <= target <= got[2] + 2000):
                raise FrameUnavailable("Kayıt cihazında bu saat yok (arşiv süresi dolmuş olabilir)")
            part = (self.channel, got[1], got[2], got[0])
            LuxriotSource._chunks.put((self.channel, got[1]), part)
        _, s0, e0, data = part
        # Hedefe en yakın kare (zamanlar parçanın kendi zaman damgalarından; bkz. luxriot.iter_chunk_frames).
        best, best_d = None, float("inf")
        for ms, frame in iter_chunk_frames(data, s0, e0, between=(target - 1000, target + 1000)):
            d = abs(ms - target)
            if d < best_d:
                best, best_d = frame, d
            elif ms > target:
                break
        if best is None:
            raise FrameUnavailable("Kare çözülemedi")
        return best


def _luxriot_env() -> dict:
    import os

    from dotenv import dotenv_values

    from .settings import ENV_FILE

    return {**dotenv_values(ENV_FILE), **{k: v for k, v in os.environ.items() if k.startswith("LUXRIOT_")}}


_starts: dict[str, tuple[float, datetime | None]] = {}


def archive_start(camera) -> datetime | None:
    """Kayıt cihazında görüntüsü bulunan en eski an (kameranın yerel saatiyle; 10 dk önbellekli).
    Bundan eski geçişlerin karesi artık alınamaz. Luxriot dışı kaynakta ya da cihaza ulaşılamazsa None."""
    import time

    src = (camera.source or "").strip().lower()
    if not src.startswith("luxriot://"):
        return None
    hit = _starts.get(camera.id)
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1]
    start = None
    try:
        s = LuxriotSource(camera.source)
        b = LuxriotSource._client(s.channel).boundaries(s.channel)
        offset = float(getattr(camera, "clock_offset_s", 0.0) or 0.0)
        # Arşivin ilk dakikaları güvenilmez (silme sürerken parça eksik olabilir): 10 dk pay.
        start = datetime.fromtimestamp(int(b["from"]) / 1000) - timedelta(seconds=offset) + timedelta(minutes=10)
    except Exception:  # noqa: BLE001 - cihaza ulaşılamadı: bilinmiyor
        start = None
    _starts[camera.id] = (time.monotonic(), start)
    return start


def source_for(camera) -> VideoSource:
    src = (camera.source or "").strip()
    offset = float(getattr(camera, "clock_offset_s", 0.0) or 0.0)
    low = src.lower()
    if low.startswith("luxriot://"):
        return LuxriotSource(src, offset)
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

