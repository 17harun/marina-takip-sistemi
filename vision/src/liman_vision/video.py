"""Arka planda kare okuma: video çözme, model çıkarımıyla aynı anda yapılır.

Atlanan kareler `grab()` ile geçilir (renk dönüşümü ve kopyalama yapılmaz);
bu, 1080p videoda çözme hızını yaklaşık iki katına çıkarır.
"""

from __future__ import annotations

import queue
import threading
from typing import Iterator, Optional

_END = object()


def selected(idx: int, ratio: float) -> bool:
    """Kare numarası idx, ratio (0..1] oranında eşit aralıklı seçime giriyor mu?"""
    return ratio >= 1.0 or int(idx * ratio) > int((idx - 1) * ratio)


class FrameReader:
    """`for idx, frame in FrameReader(...)`: saniyede `target_fps` kare verir.

    Kare seçimi zamana göredir: 15 FPS videoda 10 kare/sn istenirse kareler
    1-atla-1 düzeninde seçilir (tamsayı adım 14,99 FPS'te hiç atlamaz, 15'te 7,5 verir).
    target_fps None ya da kaynak hızından büyükse tüm kareler verilir.
    idx = videonun başından itibaren kare numarası (1'den başlar).
    live=True: işlem gerideyse en eski kare atılır (gecikme birikmez).
    """

    def __init__(self, source: str, target_fps: Optional[float] = None, start_frame: int = 0, max_frames: Optional[int] = None,
                 buffer: int = 8, live: bool = False) -> None:
        import cv2

        self.cap = cv2.VideoCapture(source)
        if not self.cap.isOpened():
            raise RuntimeError(f"Kaynak açılamadı: {source}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 25.0
        self.total = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if start_frame:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
        self.ratio = min(1.0, target_fps / self.fps) if target_fps else 1.0
        self.start_frame = start_frame
        self.max_frames = max_frames
        self.live = live
        self._q: queue.Queue = queue.Queue(maxsize=buffer)
        self._stop = threading.Event()
        self._error: Optional[BaseException] = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        idx = self.start_frame
        try:
            while not self._stop.is_set():
                if self.max_frames is not None and idx - self.start_frame >= self.max_frames:
                    break
                idx += 1
                if not selected(idx, self.ratio):
                    if not self.cap.grab():
                        break
                    continue
                ok, frame = self.cap.read()
                if not ok:
                    break
                self._put((idx, frame))
        except BaseException as exc:  # okuma hatası ana iş parçacığında yeniden yükseltilir
            self._error = exc
        finally:
            self._put(_END)

    def _put(self, item) -> None:
        if self.live and item is not _END:
            while True:
                try:
                    self._q.put_nowait(item)
                    return
                except queue.Full:
                    try:
                        self._q.get_nowait()
                    except queue.Empty:
                        pass
        while not self._stop.is_set():
            try:
                self._q.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    def __iter__(self) -> Iterator[tuple[int, "object"]]:
        while True:
            item = self._q.get()
            if item is _END:
                if self._error is not None:
                    raise self._error
                return
            yield item

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self.cap.release()

    def __enter__(self) -> "FrameReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
