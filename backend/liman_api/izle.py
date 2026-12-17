"""İzlerken tekneleri çerçeveyle takip: kare + kutu akışı (canlı ve arşiv).

Panel bu akışı `fetch` ile okur. Akış `multipart/x-mixed-replace` biçimindedir; iki tür parça gelir:
  image/jpeg        X-Zaman: <ms>                 kare (960 px genişlik), ms = karenin zamanı
  application/json  {"t": ms, "kutular": [...]}   o zamanki karede bulunan tekneler (tam kare pikseli)
  application/json  {"hata": ...} / {"son": true}  bağlantı hatası / arşivin sonu

Akıcılık için her izleyicide iş parçacıkları ayrıdır; hiçbiri diğerini bekletmez:
  indirici  arşiv parçalarını bir adım önden indirir (parça geçişinde duraklama olmaz)
  çözücü    kareleri zamanlarına göre düzenli gönderir (panelin tamponu dolsun diye LEAD sn önden)
  kutucu    en son kareye bakıp tekneleri bulur; ne kadar sürerse sürsün kare akışını durdurmaz

Kutucu kendini işlemciye göre ayarlar (BoxWorker): tespit uzun sürerse seyrekleşir ve model boyutunu
küçültür, işlemci rahatsa yeniden büyütür. Panel kareleri zaman damgasına göre oynatır ve iki tespit
arasında kutuyu kaydırır (her tekne kameraya girdiği andan çıkana kadar aynı numarayla izlenir).
Görüntü diske yazılmaz.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

ARCH_FPS = 15.0            # arşiv oynatmada panele giden kare hızı (1x; kaynak ~15 kare/sn)
LEAD_S = 1.5               # arşivde gerçek zamandan bu kadar önden gönder (panel tamponu)
DET_MAX_FPS = 8.0          # saniyede en fazla tespit (ekran kartında ~20 ms; işlemcide süreyle sınırlanır)
DET_BUSY = 0.45            # tespit, zamanın en fazla bu oranını kullansın (geri kalanı kare akışına)
IMGSZ_STEPS = (960, 768, 640)   # izleme model boyutları (büyükten küçüğe); 640'tan başlanır
SLOW_S, FAST_S = 0.25, 0.10     # bu sürelerin üstünde boyut küçülür, altında büyür
# Ölçüm (i7-1165G7, kare çözme ile birlikte): 960 ≈ 0,5 sn, 640 ≈ 0,13 sn -> 640'ta ~2,5 tespit/sn.

_model = None
_model_lock = threading.Lock()   # tek model; aynı anda tek tespit (işlemci sınırlı)
_type_model = None               # tür sınıflandırıcı (tur.py) | False (dosya yok)
_type_lock = threading.Lock()


def _shared_type_model():
    global _type_model
    from .tur import load_type_model

    with _type_lock:
        if _type_model is None:
            _type_model = load_type_model() or False
        return _type_model or None


def _shared_model():
    global _model
    from liman_vision.config import load_config
    from ultralytics import YOLO

    from .settings import ROOT, get_settings

    with _model_lock:
        if _model is None:
            cfg = load_config(get_settings().config_path)
            w = Path(cfg.model.weights)
            _model = (YOLO(str(w if w.is_absolute() else ROOT / w), task="detect"), cfg)
        return _model


class Tracker:
    """Bir izleme oturumu için tespit + takip (kamera ayarları veritabanından)."""

    def __init__(self, camera_id: str, fps: float) -> None:
        from liman_vision.tracking import BoatTracker, TrackerSettings

        from .pipeline_sink import camera_config

        self.model, self.base_cfg = _shared_model()
        self.camera = camera_config(self.base_cfg, camera_id)
        self.wanted = sorted(i for i, n in self.model.names.items() if n in self.base_cfg.class_map)
        self.ts_set = TrackerSettings.from_dict(self.base_cfg.tracking)
        self.tracker = BoatTracker(self.ts_set, fps=max(1.0, fps))
        # Ekran kartında en büyük boyuttan, işlemcide en küçükten başla (BoxWorker sonra ayarlar).
        self.imgsz = IMGSZ_STEPS[0] if str(self.base_cfg.model.device) != "cpu" else IMGSZ_STEPS[-1]
        from .tur import TypeVoter

        tm = _shared_type_model()
        self.types = TypeVoter(tm, self.base_cfg.model.device, _model_lock) if tm else None

    def boxes(self, frame) -> list[dict]:
        from dataclasses import replace

        from liman_vision.line_crossing import drop_blind
        from liman_vision.pipeline import detect

        cfg = replace(self.base_cfg, model=replace(self.base_cfg.model, imgsz=self.imgsz))
        roi = self.camera.roi
        view = frame[roi[1]:roi[3], roi[0]:roi[2]] if roi else frame
        with _model_lock:
            dets = detect(self.model, view, cfg, self.wanted, self.ts_set.det_conf,
                          offset=(roi[0], roi[1]) if roi else (0, 0))
        dets = drop_blind(dets, self.camera.ignore_zones, self.camera.settings.anchor)
        tracks = self.tracker.update(dets)
        if self.types and tracks:
            try:
                self.types.update(frame, tracks)
            except Exception:  # noqa: BLE001 - tür bulunamazsa kutu yine gösterilir
                pass
        out = []
        for tr in tracks:
            # guven: tespit güveni (bu karede tekne olma olasılığı)
            # tur_guven: tür kararının güveni (iz boyunca oylama: ortalama olasılık x oy payı)
            box = {"id": tr.track_id, "kutu": [round(v, 1) for v in tr.bbox],
                   "tur": cfg.class_map.get(self.model.names[tr.cls], "bilinmiyor"), "guven": round(tr.confidence, 2)}
            v = self.types.result(tr.track_id) if self.types else None
            if v is not None:
                box["tur"], box["tur_guven"], box["tur_oy"] = v
            out.append(box)
        return out


class Latest:
    """En son kare (eskiler atılır)."""

    def __init__(self) -> None:
        self.seq, self.frame, self.ms = 0, None, 0.0
        self.cond = threading.Condition()

    def put(self, frame, ms: float) -> None:
        with self.cond:
            self.seq, self.frame, self.ms = self.seq + 1, frame, ms
            self.cond.notify_all()

    def get(self, after: int, timeout: float):
        with self.cond:
            self.cond.wait_for(lambda: self.seq > after, timeout=timeout)
            return self.seq, self.frame, self.ms


def next_interval(det_s: float) -> float:
    """İki tespit arası bekleme: hızlı işlemcide DET_MAX_FPS, yavaşta tespit süresiyle orantılı."""
    return max(1.0 / DET_MAX_FPS, det_s / DET_BUSY - det_s)


def adapt_imgsz(cur: int, avg_s: float) -> int:
    i = IMGSZ_STEPS.index(cur) if cur in IMGSZ_STEPS else 0
    if avg_s > SLOW_S and i + 1 < len(IMGSZ_STEPS):
        return IMGSZ_STEPS[i + 1]
    if avg_s < FAST_S and i > 0:
        return IMGSZ_STEPS[i - 1]
    return cur


class BoxWorker(threading.Thread):
    """`latest` içindeki en son karede tekneleri bulur ve `emit(ms, kutular)` ile bildirir."""

    def __init__(self, camera_id: str, latest: Latest, emit, alive, name: str) -> None:
        super().__init__(daemon=True, name=name)
        self.camera_id, self.latest, self.emit, self.alive = camera_id, latest, emit, alive
        self.avg = 0.0     # tespit süresi (üstel ortalama)
        self.error = ""

    def run(self) -> None:
        tracker, seen, next_at, n = None, 0, 0.0, 0
        while self.alive():
            seq, frame, ms = self.latest.get(seen, timeout=1.0)
            if seq == seen or frame is None:
                continue
            seen = seq
            wait = next_at - time.monotonic()
            if wait > 0:
                time.sleep(min(wait, 1.0))
                seq, frame, ms = self.latest.get(0, timeout=0)   # beklerken gelen en son kare
                seen = seq
            t = time.monotonic()
            try:
                if tracker is None:
                    tracker = Tracker(self.camera_id, DET_MAX_FPS)
                boxes = tracker.boxes(frame)
            except Exception as e:  # noqa: BLE001 - kutu bulunamazsa görüntü yine akar
                self.error, boxes = f"kutu: {e}"[:200], []
            dt = time.monotonic() - t
            self.avg = dt if n == 0 else self.avg * 0.8 + dt * 0.2
            n += 1
            if tracker is not None and n % 3 == 0:
                tracker.imgsz = adapt_imgsz(tracker.imgsz, self.avg)
            next_at = time.monotonic() + next_interval(self.avg)
            self.emit(ms, boxes)


def jpeg_part(data: bytes, ms: float) -> bytes:
    return (b"--kare\r\nContent-Type: image/jpeg\r\nX-Zaman: " + str(int(ms)).encode()
            + b"\r\nContent-Length: " + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")


def json_part(obj) -> bytes:
    data = json.dumps(obj, ensure_ascii=False).encode()
    return (b"--kare\r\nContent-Type: application/json\r\nContent-Length: " + str(len(data)).encode()
            + b"\r\n\r\n" + data + b"\r\n")


def encode_small(frame, width: int = 960, quality: int = 75) -> bytes:
    import cv2

    h, w = frame.shape[:2]
    small = cv2.resize(frame, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


# ------------------------------------------------------------------ canlı

class LiveBoxes:
    """Canlı aktarıcının karelerinde tekne arar; izleyici kutu istedikçe çalışır (kamera başına tek)."""

    def __init__(self, relay) -> None:
        self.relay = relay
        self.seq, self.result = 0, None   # (ms, kutular)
        self.cond = threading.Condition()
        self._last_access = 0.0
        self._worker: BoxWorker | None = None
        self._feed: threading.Thread | None = None
        self._lock = threading.Lock()
        self.latest = Latest()

    def _alive(self) -> bool:
        return time.monotonic() - self._last_access < 10

    def touch(self) -> None:
        self._last_access = time.monotonic()
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._feed = threading.Thread(target=self._copy, daemon=True, name=f"kutu-besle-{self.relay.camera_id}")
                self._feed.start()
                self._worker = BoxWorker(self.relay.camera_id, self.latest, self._emit, self._alive,
                                         name=f"kutu-{self.relay.camera_id}")
                self._worker.start()

    def _copy(self) -> None:
        """Aktarıcının son tam boy karesini kutucuya taşır."""
        seen, st = 0, self.relay.state
        while self._alive():
            with st.cond:
                st.cond.wait_for(lambda: st.seq > seen, timeout=1.0)
                seq, frame, ms = st.seq, st.frame, st.ms
            if seq != seen and frame is not None:
                seen = seq
                self.latest.put(frame, ms)

    def _emit(self, ms, boxes) -> None:
        with self.cond:
            self.seq, self.result = self.seq + 1, (ms, boxes)
            self.cond.notify_all()


_live_boxes: dict[str, LiveBoxes] = {}


def live_boxes_for(relay) -> LiveBoxes:
    lb = _live_boxes.get(relay.camera_id)
    if lb is None or lb.relay is not relay:
        lb = _live_boxes[relay.camera_id] = LiveBoxes(relay)
    return lb


def live_stream(relay, with_boxes: bool, disconnected):
    """Canlı kare + kutu parçaları (eşzamanlı üreteç; iş parçacığında çalışır)."""
    lb = live_boxes_for(relay) if with_boxes else None
    fseq = bseq = 0
    st = relay.state
    while not disconnected():
        relay.touch()
        if lb:
            lb.touch()
        with st.cond:
            st.cond.wait_for(lambda: st.seq > fseq or (lb is not None and lb.seq > bseq), timeout=1.0)
            new_f = st.seq > fseq
            fseq, data, ms = st.seq, st.jpeg, st.ms
        sent = False
        if lb is not None and lb.seq > bseq:
            with lb.cond:
                bseq, res = lb.seq, lb.result
            if res:
                sent = True
                yield json_part({"t": res[0], "kutular": res[1]})
        if new_f and data is not None:
            sent = True
            yield jpeg_part(data, ms)
        if not sent:
            yield b""   # yeni bir şey yok: çağıran bağlantının kopup kopmadığını denetleyebilsin


# ------------------------------------------------------------------ arşiv

def archive_stream(camera, start: datetime, speed: float, with_boxes: bool, disconnected):
    """Kayıt cihazı arşivini `start` anından oynatır (gerçek hızın `speed` katı)."""
    from .arsiv import local_to_ms
    from .luxriot import archive_client, iter_chunk_frames
    from .sources import FrameUnavailable, _luxriot_env, source_for

    src = source_for(camera)
    if src.kind != "luxriot" or src.channel is None:
        raise FrameUnavailable("Bu kameranın arşivi yok")
    ch = src.channel
    off_ms = float(camera.clock_offset_s or 0.0) * 1000
    start_ms = float(local_to_ms(start)) + off_ms
    stop = threading.Event()
    out: queue.Queue = queue.Queue(maxsize=120)
    chunks: queue.Queue = queue.Queue(maxsize=2)    # bir parça önden
    latest = Latest()
    # İzleyici ayrılınca iş parçacıkları kendiliğinden durur (üreteç kapatılamasa bile).
    dead = lambda: stop.is_set() or disconnected()  # noqa: E731
    alive = lambda: not dead()  # noqa: E731

    def put(part) -> None:
        while not dead():
            try:
                out.put(part, timeout=0.5)
                return
            except queue.Full:
                continue

    def fetcher() -> None:
        client = None
        try:
            client = archive_client(_luxriot_env(), ch)
            client.login()
            t, misses, first = int(start_ms), 0, True
            while not dead():
                part = client.archive_chunk(ch, t)
                if part is None:
                    nf = client.next_frame_time(ch, t)
                    misses += 1
                    if nf is None or misses > 3:
                        break
                    # İstenen anda kayıt yoksa en fazla 2 dk sonrasına atlanır: daha ilerisi (ör. saatler
                    # sonraki kayıt) başka bir an olur; kullanıcı tıkladığı geçiş yerine onu izlemesin.
                    if first and nf - start_ms > 120_000:
                        put(json_part({"hata": "bu anda kayıt yok"}))
                        break
                    t = max(int(nf), t + 1000)
                    continue
                misses, first = 0, False
                while not dead():
                    try:
                        chunks.put(part, timeout=0.5)
                        break
                    except queue.Full:
                        continue
                t = max(int(part[2]) + 1, t + 1000)
        except Exception as e:  # noqa: BLE001
            put(json_part({"hata": f"kayıt cihazı: {type(e).__name__}"}))
        finally:
            try:
                chunks.put(None, timeout=2)
            except queue.Full:
                pass
            if client is not None:
                client.close()

    def decoder() -> None:
        out_step = 1000.0 / ARCH_FPS * speed
        next_out, t0_wall, t0_ms = start_ms, None, start_ms
        try:
            while not dead():
                try:
                    part = chunks.get(timeout=0.5)
                except queue.Empty:
                    continue
                if part is None:
                    put(json_part({"son": True, "t": next_out - off_ms}))
                    return
                data, s0, e0 = part

                def want(ms):
                    return ms >= next_out - 1

                for ms, frame in iter_chunk_frames(data, s0, e0, want=want, between=(next_out, e0 + 1)):
                    if dead():
                        return
                    if t0_wall is None:
                        t0_wall, t0_ms = time.monotonic(), ms
                    ahead = (ms - t0_ms) / speed / 1000 - (time.monotonic() - t0_wall) - LEAD_S
                    if ahead > 0:
                        time.sleep(min(ahead, 2.0))
                    elif ahead < -3:      # çok geride kaldık (yavaş ağ): saati yeniden ayarla
                        t0_wall, t0_ms = time.monotonic() - LEAD_S, ms
                    next_out = ms + out_step
                    show = ms - off_ms
                    if with_boxes:
                        latest.put(frame, show)
                    put(jpeg_part(encode_small(frame), show))
        except Exception as e:  # noqa: BLE001
            put(json_part({"hata": f"görüntü çözülemedi: {e}"[:200]}))
        finally:
            put(None)

    ths = [threading.Thread(target=fetcher, daemon=True, name="izle-indir"),
           threading.Thread(target=decoder, daemon=True, name="izle-coz")]
    if with_boxes:
        ths.append(BoxWorker(camera.id, latest, lambda ms, b: put(json_part({"t": ms, "kutular": b})), alive,
                             name="izle-kutu"))
    for t in ths:
        t.start()
    try:
        while not disconnected():
            try:
                part = out.get(timeout=0.5)
            except queue.Empty:
                yield b""
                continue
            if part is None:
                return
            yield part
    finally:
        stop.set()


def preload() -> None:
    """Modeli ve kütüphaneleri önceden yükler (sunucu açılışında arka planda)."""
    try:
        import numpy as np

        m, cfg = _shared_model()
        with _model_lock:
            m.predict(np.zeros((64, 64, 3), np.uint8), imgsz=64, device=cfg.model.device, verbose=False)
        tm = _shared_type_model()
        if tm:
            with _model_lock:
                tm.predict(np.zeros((64, 64, 3), np.uint8), imgsz=224, device=cfg.model.device, verbose=False)
    except Exception:  # noqa: BLE001 - model yoksa izleme kutusuz çalışır
        pass
