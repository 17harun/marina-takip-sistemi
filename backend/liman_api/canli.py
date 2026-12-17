"""Canlı görüntü aktarımı: Luxriot canlı akışı (H.265 fMP4) sunucuda çözülür, panele MJPEG olarak gider.

Tarayıcıların çoğu H.265 oynatamaz; MJPEG ise her tarayıcıda <img> ile oynar. Kamera başına
Luxriot'a tek bağlantı açılır (izleyici sayısından bağımsız); son izleyici ayrılınca `IDLE_S`
saniye sonra kapanır, koparsa kendiliğinden yeniden bağlanır. Görüntü diske yazılmaz.

Luxriot canlı akış sırası (web istemcisiyle aynı):
  HEAD /live/<kanal>/mainStream            -> 204 (akış kullanılabilir)
  GET  /live/<kanal>/addStreamToken?stream=mainStream&token=<guid>
  GET  /retrieveLiveStreamByToken?token=<guid>   (kimlik istemez; token tek kullanımlık)
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

OUT_FPS = 15.0    # panele giden kare hızı (kamera kaynağı ~15 kare/sn)
OUT_WIDTH = 960   # panele giden kare genişliği
IDLE_S = 300.0    # izleyici yoksa bu kadar sonra bağlantı kapanır (Luxriot akışı 3-7 sn'de açılıyor;
                  # kamera değiştirip dönünce yeniden beklenmesin)
JPEG_Q = 75
ACTIVE_S = 5.0    # son istekten bu kadar sonra izleyici yok sayılır: kareler alınır (akış açık kalır) ama
                  # çözülüp JPEG'e çevrilmez; izleyici dönünce bir sonraki kare yeniden çevrilir


@dataclass
class LiveState:
    seq: int = 0
    jpeg: bytes | None = None
    frame: object = None           # tam boy son kare (kutu araması için; bkz. izle.py)
    ms: float = 0.0                # karenin zamanı (epoch ms)
    ts: datetime | None = None
    status: str = "kapalı"     # kapalı | bağlanıyor | canlı | hata
    error: str = ""
    connected_at: datetime | None = None
    reconnects: int = 0
    cond: threading.Condition = field(default_factory=threading.Condition)


class LiveRelay:
    def __init__(self, camera_id: str, channel: int) -> None:
        self.camera_id, self.channel = camera_id, channel
        self.state = LiveState()
        self._last_access = 0.0
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def touch(self) -> None:
        self._last_access = time.monotonic()
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name=f"canli-{self.camera_id}", daemon=True)
                self._thread.start()

    def _idle(self) -> bool:
        return time.monotonic() - self._last_access > IDLE_S

    def _watched(self) -> bool:
        return time.monotonic() - self._last_access <= ACTIVE_S

    def _set(self, status: str, error: str = "") -> None:
        self.state.status, self.state.error = status, error

    def _open(self):
        import cv2

        from .luxriot import archive_client
        from .sources import _luxriot_env

        client = archive_client(_luxriot_env(), self.channel)
        try:
            client.login()
            path = f"/live/{self.channel}/mainStream"
            with client._lock:
                r = client._http.request("HEAD", path, headers={"Authorization": client._digest_header("HEAD", path)})
            if r.status_code != 204:
                raise RuntimeError(f"canlı akış kullanılamıyor ({r.status_code} {r.headers.get('x-vms-error', '')})")
            tok = str(uuid.uuid4())
            r = client.get(f"/live/{self.channel}/addStreamToken?stream=mainStream&token={tok}")
            if r.status_code >= 400:
                raise RuntimeError(f"akış tokenı alınamadı ({r.status_code})")
            cap = cv2.VideoCapture(f"{client.url}/retrieveLiveStreamByToken?token={tok}", cv2.CAP_FFMPEG)
            if not cap.isOpened():
                raise RuntimeError("akış açılamadı")
            return cap
        finally:
            client.close()

    def _run(self) -> None:
        import cv2

        st, backoff = self.state, 2.0
        while not self._idle():
            self._set("bağlanıyor")
            try:
                cap = self._open()
            except Exception as e:  # noqa: BLE001 - ağ/kimlik hatası: bekleyip yeniden dene
                self._set("hata", str(e)[:200])
                st.reconnects += 1
                time.sleep(backoff)
                backoff = min(30.0, backoff * 2)
                continue
            backoff, st.connected_at, next_out = 2.0, datetime.now(), 0.0
            self._set("canlı")
            fails = 0
            while not self._idle():
                if not cap.grab():
                    fails += 1
                    if fails > 25:
                        break
                    continue
                fails = 0
                # Kare saati sabit adımla ilerler (next_out = now + adım, kaynak hızına yakın OUT_FPS'te
                # her ikinci kareyi atlatıyordu). Biraz erken gelen kare de kabul edilir (ağ titremesi).
                now, step = time.monotonic(), 1.0 / OUT_FPS
                if now < next_out - 0.4 * step or not self._watched():
                    continue
                next_out = max(next_out + step, now - step)
                ok, frame = cap.retrieve()
                if not ok:
                    continue
                h, w = frame.shape[:2]
                small = cv2.resize(frame, (OUT_WIDTH, round(h * OUT_WIDTH / w)), interpolation=cv2.INTER_AREA)
                data = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])[1].tobytes()
                with st.cond:
                    st.seq, st.jpeg, st.frame, st.ts = st.seq + 1, data, frame, datetime.now()
                    st.ms = st.ts.timestamp() * 1000
                    st.cond.notify_all()
            del cap  # bağlantıyı bırak (akış tokenı tek kullanımlık; yeniden bağlanırken yenisi alınır)
            if not self._idle():
                self._set("hata", "akış kesildi, yeniden bağlanılıyor")
                st.reconnects += 1
        self._set("kapalı")
        with st.cond:
            st.jpeg = st.frame = None
            st.cond.notify_all()

    def wait_frame(self, after_seq: int, timeout: float = 10.0) -> tuple[int, bytes | None]:
        self.touch()
        st = self.state
        with st.cond:
            st.cond.wait_for(lambda: st.seq > after_seq or st.status == "kapalı", timeout=timeout)
            return st.seq, st.jpeg


_relays: dict[str, LiveRelay] = {}
_relays_lock = threading.Lock()


def relay_for(camera) -> LiveRelay | None:
    """Kameranın canlı aktarıcısı; kaynak Luxriot değilse None."""
    src = (camera.source or "").strip().lower()
    if not src.startswith("luxriot://"):
        return None
    try:
        channel = int(src.split("://", 1)[1].strip("/").split("/")[-1])
    except ValueError:
        return None
    with _relays_lock:
        r = _relays.get(camera.id)
        if r is None or r.channel != channel:
            r = _relays[camera.id] = LiveRelay(camera.id, channel)
        return r


def status_all() -> dict:
    return {cid: {"status": r.state.status, "error": r.state.error, "reconnects": r.state.reconnects,
                  "last_frame": r.state.ts.isoformat() if r.state.ts else None}
            for cid, r in _relays.items()}
