"""Geçiş sayımı: canlı (kayıt cihazının canlı akışı) ve arşiv (cihaz arşivi) için ortak motor. Cihaz erişimi kayit/.

    liman-api canli-sayim        Servis: paneldeki "Canlı sayım" anahtarı açık kameraları sayar
    liman-api arsiv-isle         Geçmiş kayıtları işler (geçişler panelde görünür, sorular oluşur)

Sayım kuralları `liman run` ile aynıdır (vision/: tespit -> kör bölge eleme -> BoatTracker -> A/B
çizgi geçişi). Çizgiler, kör bölgeler ve yön veritabanından okunur; panelde değişince canlı servis
yeni ayara kendiliğinden geçer. Ham görüntü saklanmaz: geçiş anının karesi gerektiğinde kayıt
cihazından alınır.

Canlıda kamera başına iki iş parçacığı vardır: okuyucu akışı sürekli okuyup yalnızca en son kareyi
tutar (model yavaş kalsa da gecikme birikmez); sayıcı bu kareyi işler.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy import select

from . import gecis_karesi
from .models import CameraStatus, LiveCounting, Passage


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class CountingEngine:
    """Tek kamera için tespit + izleme + çizgi geçişi. process(t, ts, frame) -> geçiş olayları."""

    def __init__(self, cfg, camera, fps: float, imgsz=None) -> None:
        from liman_vision.line_crossing import LineCrossingCounter
        from liman_vision.tracking import BoatTracker, TrackerSettings
        from ultralytics import YOLO

        from .settings import ROOT

        self.cfg, self.camera = cfg, camera
        if imgsz:
            self.cfg = replace(cfg, model=replace(cfg.model, imgsz=imgsz))
        w = Path(cfg.model.weights)
        self.model = YOLO(str(w if w.is_absolute() else ROOT / w), task="detect")  # iş parçacığına özel
        self.wanted = sorted(i for i, n in self.model.names.items() if n in cfg.class_map)
        self.ts_set = TrackerSettings.from_dict(cfg.tracking)
        self.tracker = BoatTracker(self.ts_set, fps=fps)
        self.counter = LineCrossingCounter(camera)
        self.roi = camera.roi
        # Tür önerisi (models/tur-v4.pt varsa): sayım kararlarını etkilemez, geçişe öneri olarak yazılır.
        from .tur import TypeVoter, load_type_model

        tm = load_type_model()
        self.types = TypeVoter(tm, cfg.model.device) if tm else None

    def suggest(self, track_id) -> tuple[str, float] | None:
        """İzin tür önerisi (tür, güven); model yoksa ya da oy yoksa None."""
        r = self.types.result(track_id) if self.types and track_id is not None else None
        return (r[0], r[1]) if r else None

    def process(self, t: float, frame):
        from liman_vision.line_crossing import Detection, drop_blind
        from liman_vision.pipeline import detect

        roi = self.roi
        view = frame[roi[1]:roi[3], roi[0]:roi[2]] if roi else frame
        ox, oy = (roi[0], roi[1]) if roi else (0, 0)
        dets = detect(self.model, view, self.cfg, self.wanted, self.ts_set.det_conf, offset=(ox, oy))
        dets = drop_blind(dets, self.camera.ignore_zones, self.camera.settings.anchor)
        tracks = self.tracker.update(dets)
        if self.types and tracks:
            try:
                self.types.update(frame, tracks, now=t)   # t: işlem saati (arşivde video saati)
            except Exception:  # noqa: BLE001 - tür önerisi alınamazsa sayım sürer
                pass
        detections = [Detection(tr.track_id, tr.bbox, self.cfg.class_map.get(self.model.names[tr.cls], "bilinmiyor"),
                                tr.confidence) for tr in tracks]
        return self.counter.update(t, detections), detections


def _camera_cfg(cfg, camera_id: str):
    from .pipeline_sink import camera_config

    return camera_config(cfg, camera_id)


def _cam_stamp(db, camera_id: str):
    """Kameranın çizgi/kör bölge ayarının sürümü (değişince motor yeniden kurulur)."""
    from .models import Camera

    with db.ops() as s:
        c = s.get(Camera, camera_id)
        return (c.updated_at, c.source) if c else None


def source_of(db, camera_id: str):
    """Kameranın kayıt cihazı ve kanalı: (Kaydedici, kanal). Kayıt cihazına bağlı değilse None."""
    from .kayit import KayitHatasi, kaynak_coz
    from .models import Camera

    with db.ops() as s:
        c = s.get(Camera, camera_id)
    try:
        return kaynak_coz(c.source if c else None)
    except KayitHatasi:
        return None


def channel_of(db, camera_id: str):
    """Eski ad: yalnızca kanal (kayıt cihazına bağlı değilse None)."""
    hit = source_of(db, camera_id)
    return hit[1] if hit else None


# ------------------------------------------------------------------ canlı zaman hizalama
#
# Canlı akış sunucudan birkaç saniye gecikmeyle gelir; karenin bize ulaştığı an geçişin gerçek anı
# değildir (ölçüldü: 1,5–3 sn). Geçiş görüntüsü ve eğitim karesi kayıt cihazının arşivinden geçişin
# saatine göre alındığından bu fark kutunun tekneyi ıskalamasına yol açar. Çözüm: geçiş anındaki canlı
# karenin küçük bir gri kopyası bellekte tutulur; arşive yazıldıktan sonra (≈ 40 sn) çevresindeki arşiv
# kareleri içinde birebir aynısı bulunur ve geçişin saati o karenin saatine çekilir. Kutu zaten o canlı
# karede ölçüldüğünden görüntüyle tam örtüşür.

ALIGN_DELAY_S = 40.0          # arşivin geçiş anını kapsaması için bekleme
ALIGN_WINDOW_S = (-8.0, 1.5)  # canlı saatine göre aranan aralık (gecikme hep pozitif; küçük pay)
ALIGN_MAX_DIFF = 6.0          # 160x90 gri görüntüde ortalama piksel farkı (aynı kare ≈ 0–2)
# Kayıp iz çıkarımında olay, izin son görüldüğü ana aittir ve birkaç saniye sonra üretilir (handover_window_s).
# O anın gri kopyası hizalama için bu kadar süre tutulur (kare başına 28 KB).
GRAY_KEEP_S = 20.0
LATE_EVENT_S = 0.05           # olayın t'si işlenen kareden bu kadar eskiyse geçmişe dönük olaydır


def late_event(ev_t: float, t_now: float, ts_now: datetime, grays):
    """Geçmişe dönük olay (kayıp iz çıkarımı): (olayın saati, o anın gri kopyası); olağan olayda None.
    grays: [(motor saati, kare saati, gri kopya)] son kareler. Olayın karesi bellekteyse saati onun saatidir
    (hizalama aynı kareyle yapılır); değilse saat geri hesaplanır ve gri kopya None olur."""
    if t_now - ev_t <= LATE_EVENT_S:
        return None
    if grays:
        t_g, ts_g, g = min(grays, key=lambda x: abs(x[0] - ev_t))
        if abs(t_g - ev_t) < 0.5:
            return ts_g, g
    return ts_now - timedelta(seconds=t_now - ev_t), None


def align_gray(frame):
    import cv2

    return cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90), interpolation=cv2.INTER_AREA).astype("int16")


def best_match(target, candidates) -> tuple[float | None, float]:
    """candidates: [(ms, gri kare)]. En benzer karenin zamanı ve farkı (yoksa None, inf)."""
    import numpy as np

    best, best_d = None, float("inf")
    for ms, g in candidates:
        d = float(np.abs(g - target).mean())
        if d < best_d:
            best, best_d = ms, d
    return best, best_d


class LiveAligner:
    """Canlı geçişlerin saatini arşivdeki aynı kareye göre düzeltir (ayrı iş parçacığı)."""

    def __init__(self, db, kaynak, camera_id: str, log: Callable[[str], None]) -> None:
        import queue

        self.db, self.camera_id, self.log = db, camera_id, log
        self.kaydedici, self.channel = kaynak
        # Arşivsiz kaynakta hizalanacak bir şey yok; arşiv saati yaklaşık olan cihazda hizalama saati bozar.
        self.enabled = bool(self.kaydedici.arsiv_var and self.kaydedici.hassas_zaman)
        self.q: "queue.Queue" = queue.Queue()
        self.stop = threading.Event()
        self.pending = 0
        self.th = threading.Thread(target=self._run, daemon=True, name=f"hizala-{camera_id}")
        self.th.start()

    def add(self, passage_id: int, ts: datetime, frame=None, gray=None) -> None:
        """gray: geçiş anının align_gray kopyası (geçmişe dönük olayda o anın karesi elde yoktur).
        İkisi de yoksa hizalama yapılmaz; geçiş canlı saatiyle kalır."""
        if not self.enabled or (gray is None and frame is None):
            return
        self.pending += 1
        self.q.put((time.monotonic() + ALIGN_DELAY_S, passage_id, ts, gray if gray is not None else align_gray(frame)))

    def close(self, wait: float = 0.0) -> None:
        """Bekleyenler en fazla `wait` sn içinde hizalanır; sonra iş parçacığı durur."""
        deadline = time.monotonic() + wait
        while self.pending and time.monotonic() < deadline:
            time.sleep(0.5)
        self.stop.set()

    def _run(self) -> None:
        import queue

        while not self.stop.is_set():
            try:
                due, pid, ts, g = self.q.get(timeout=1)
            except queue.Empty:
                continue
            while not self.stop.is_set() and time.monotonic() < due:
                time.sleep(0.5)
            if self.stop.is_set():
                break
            try:
                self._align(pid, ts, g)
            except Exception as e:  # noqa: BLE001 - hizalama yapılamazsa geçiş canlı saatiyle kalır
                self.log(f"[{self.camera_id}] geçiş {pid} saati hizalanamadı: {e}")
            finally:
                self.pending -= 1

    def _frames(self, a_ms: float, b_ms: float):
        for ms, f in self.kaydedici.arsiv_kareleri(self.channel, a_ms, b_ms):
            yield ms, align_gray(f)

    def _align(self, pid: int, ts: datetime, g) -> None:
        from .arsiv import local_to_ms, ms_to_local

        t = local_to_ms(ts.replace(tzinfo=None))
        ms, d = best_match(g, self._frames(t + ALIGN_WINDOW_S[0] * 1000, t + ALIGN_WINDOW_S[1] * 1000))
        if ms is None or d > ALIGN_MAX_DIFF:
            self.log(f"[{self.camera_id}] geçiş {pid}: arşivde eş kare bulunamadı (fark {d:.1f}); canlı saati kaldı")
            return
        new_ts = ms_to_local(int(round(ms)))
        with self.db.ops() as s:
            p = s.get(Passage, pid)
            if p is None:
                return
            p.ts = new_ts
            s.commit()
        self._refresh_training(pid)
        self.log(f"[{self.camera_id}] geçiş {pid} saati arşive hizalandı: {(t - ms) / 1000:+.2f} sn (fark {d:.1f})")

    def _refresh_training(self, pid: int) -> None:
        """Geçiş hizalanmadan önce etiketlendiyse eğitim karesini doğru anla yeniler."""
        from .store import PassageStore

        with self.db.ops() as s:
            p = s.get(Passage, pid)
            if p is None:
                return
            s.expunge(p)
        with self.db.train() as t:
            if PassageStore(self.db).refresh_training_image(t, p):
                t.commit()


# ------------------------------------------------------------------ canlı servis

class LatestFrame:
    """Canlı akıştan en son kare (eskileri atılır).

    want_at: sayıcının bir sonraki kareyi isteyeceği an (time.monotonic). Okuyucu her kareyi alır (grab; H.265
    akışı için çözme şart) ama renkli görüntüye yalnızca bu andan sonra çevirir (retrieve): kamera 15 kare/sn
    gönderir, sayım 3 kare/sn işler; çevirme kare başına yarı işlemci süresidir (27.11.2026 ölçüm: kamera başına
    0,33 -> 0,17 çekirdek). Sayıcı aynı kareyi alır: ilk uygun kare, gecikme değişmez."""

    def __init__(self) -> None:
        self.frame, self.ts, self.seq, self.error = None, None, 0, ""
        self.want_at = 0.0
        self.cond = threading.Condition()

    def put(self, frame) -> None:
        with self.cond:
            self.frame, self.ts, self.seq = frame, datetime.now(), self.seq + 1
            self.cond.notify_all()

    def get(self, after: int, timeout: float):
        with self.cond:
            self.cond.wait_for(lambda: self.seq > after, timeout=timeout)
            return self.seq, self.frame, self.ts


def open_live(kaynak):
    """Kayıt cihazının canlı akışını açar: kaynak = (Kaydedici, kanal)."""
    kaydedici, kanal = kaynak
    return kaydedici.canli_ac(kanal)


class CameraWorker:
    """Bir kameranın canlı sayımı. Panelde anahtar kapalıyken bekler; açılınca bağlanır ve sayar."""

    def __init__(self, db, cfg, camera_id: str, env: dict, process_fps: float, imgsz, stop: threading.Event,
                 log: Callable[[str], None]) -> None:
        self.db, self.cfg, self.camera_id, self.env = db, cfg, camera_id, env
        self.process_fps, self.imgsz, self.stop, self.log = process_fps, imgsz, stop, log
        self.latest = LatestFrame()
        self._reader_stop = threading.Event()
        self._last_status = None

    # -------------------------------------------- durum
    def _state(self, **kw) -> bool:
        """Durumu yazar; anahtarın (enabled) güncel değerini döndürür."""
        with self.db.ops() as s:
            st = s.get(LiveCounting, self.camera_id)
            if st is None:
                st = LiveCounting(camera_id=self.camera_id, enabled=False)
                s.add(st)
            for k, v in kw.items():
                setattr(st, k, v)
            st.heartbeat_at = _now_utc()
            new = kw.get("status")
            if new and new != self._last_status and new in ("canlı", "hata"):
                s.add(CameraStatus(camera_id=self.camera_id, status="calisiyor" if new == "canlı" else "goruntu_yok",
                                   detail=(kw.get("detail") or "")[:255]))
            if new:
                self._last_status = new
            s.commit()
            return bool(st.enabled)

    def _enabled(self) -> bool:
        with self.db.ops() as s:
            st = s.get(LiveCounting, self.camera_id)
            return bool(st and st.enabled)

    # -------------------------------------------- okuyucu
    def _reader(self, kaynak) -> None:
        backoff = 2.0
        while not self._reader_stop.is_set():
            try:
                cap = open_live(kaynak)
            except Exception as e:  # noqa: BLE001
                self.latest.error = str(e)[:200]
                time.sleep(backoff)
                backoff = min(30.0, backoff * 2)
                continue
            backoff, fails = 2.0, 0
            self.latest.error = ""
            while not self._reader_stop.is_set():
                ok = cap.grab()
                if ok and time.monotonic() >= self.latest.want_at:
                    ok, frame = cap.retrieve()
                    if ok:
                        self.latest.put(frame)
                if not ok:
                    fails += 1
                    if fails > 25:
                        self.latest.error = "akış kesildi, yeniden bağlanılıyor"
                        break
                    continue
                fails = 0
            del cap

    # -------------------------------------------- sayıcı
    def run(self) -> None:
        """Sayıcı döngüsü; beklenmeyen bir hata (ör. veritabanı anlık erişilemedi) kamerayı kalıcı durdurmasın:
        hata günlüğe yazılır, 10 sn sonra döngü baştan kurulur. Sistem gözetimsiz çalışıyor (14.12.2026)."""
        while not self.stop.is_set():
            try:
                self._run()
                return
            except Exception as e:  # noqa: BLE001
                self.log(f"[{self.camera_id}] sayıcı yeniden kuruluyor: {e}"[:200])
                try:
                    self._state(status="hata", detail=f"yeniden kuruluyor: {e}"[:200])
                except Exception:  # noqa: BLE001 - veritabanı da yoksa yalnızca bekle
                    pass
                self.stop.wait(10)

    def _run(self) -> None:
        from .pipeline_sink import DatabaseSink

        while not self.stop.is_set():
            if not self._state() and not self.stop.is_set():   # kapalı: bekle
                self._state(status="kapalı", fps=0.0, detail="")
                self.stop.wait(3)
                continue
            kaynak = source_of(self.db, self.camera_id)
            if kaynak is None or not kaynak[0].canli_var:
                self._state(status="hata", detail="kaynak canlı akış veren bir kayıt cihazı değil")
                self.stop.wait(10)
                continue
            kaydedici, channel = kaynak
            self._reader_stop.clear()
            reader = threading.Thread(target=self._reader, args=(kaynak,), daemon=True, name=f"okuyucu-{self.camera_id}")
            reader.start()
            camera = _camera_cfg(self.cfg, self.camera_id)
            stamp = _cam_stamp(self.db, self.camera_id)
            engine = CountingEngine(self.cfg, camera, self.process_fps, self.imgsz)
            settings = {"canli": True, "process_fps": self.process_fps, "imgsz": engine.cfg.model.imgsz,
                        "line_a": camera.line_a, "line_b": camera.line_b, "entry_order": camera.entry_order}
            sink = DatabaseSink(self.camera_id, kaydedici.kaynak_adresi(channel), Path(self.cfg.model.weights).name,
                                settings, notify=True)
            aligner = LiveAligner(self.db, kaynak, self.camera_id, self.log)
            self._state(status="bağlanıyor", detail="", run_id=sink.run_id, events=0, started_at=_now_utc(),
                        target_fps=self.process_fps)
            self.log(f"[{self.camera_id}] canlı sayım başladı (kanal {channel}, çalışma {sink.run_id})")
            t0, seq, n, events, win, last_hb = time.monotonic(), 0, 0, 0, [], 0.0
            grays: deque = deque(maxlen=int(self.process_fps * GRAY_KEEP_S) + 5)   # (motor saati, ts, gri kopya)
            # Arşivi olmayan kaynak (doğrudan RTSP): geçiş karesi saklanır; geçmişe dönük olay için son kareler
            # JPEG olarak bellekte tutulur (tam kare yerine; ~20 sn).
            arsivsiz = not kaydedici.arsiv_var
            jpgs: deque = deque(maxlen=grays.maxlen)   # (motor saati, ts, JPEG)
            step, next_at, reason = 1.0 / self.process_fps, 0.0, ""
            try:
                while not self.stop.is_set():
                    seq2, frame, ts = self.latest.get(seq, timeout=5)
                    now = time.monotonic()
                    if seq2 == seq:   # yeni kare yok
                        if now - last_hb > 5:
                            last_hb = now
                            if not self._state(status="hata" if self.latest.error else "bağlanıyor",
                                               detail=self.latest.error or "görüntü bekleniyor", fps=0.0):
                                reason = "kapatıldı"
                                break
                        continue
                    seq = seq2
                    if now < next_at:
                        continue
                    next_at = max(next_at + step, now)   # hedef hızı aşma; geride kalırsa yakala
                    self.latest.want_at = next_at        # okuyucu bu ana kadar kareyi renkliye çevirmez
                    t_eng = now - t0
                    evs, _ = engine.process(t_eng, frame)
                    grays.append((t_eng, ts, align_gray(frame)))
                    if arsivsiz:
                        jpgs.append((t_eng, ts, gecis_karesi.jpeg_kodla(frame)))
                    n += 1
                    win.append(now)
                    for ev in evs:
                        late = late_event(ev.t, t_eng, ts, grays)
                        if late is not None:
                            # Kayıp iz çıkarımı: olay izin son görüldüğü ana aittir; o anın saati ve gri kopyası.
                            # Telegram fotoğrafı o anın karesi elde olmadığından gönderilmez (frame=None).
                            ev_ts, g = late
                            pid = sink.event(ev, ev_ts, None, suggested=engine.suggest(ev.track_id))
                            aligner.add(pid, ev_ts, gray=g)
                            if arsivsiz:
                                hit = min(jpgs, key=lambda x: abs(x[0] - ev.t), default=None)
                                if hit is not None and abs(hit[0] - ev.t) < 0.5:
                                    gecis_karesi.kaydet(self.camera_id, pid, ev_ts, jpeg=hit[2])
                        else:
                            ev_ts = ts
                            pid = sink.event(ev, ts, frame, suggested=engine.suggest(ev.track_id))
                            aligner.add(pid, ts, frame)
                            if arsivsiz:
                                gecis_karesi.kaydet(self.camera_id, pid, ts, jpeg=jpgs[-1][2])
                        events += 1
                        self.log(f"[{self.camera_id}] {ev_ts:%H:%M:%S} {ev.direction} {ev.vessel_class} ({ev.confidence:.2f})"
                                 + (f" [çıkarım: {ev.inferred}]" if ev.inferred else ""))
                        self._state(events=events, last_event_at=ev_ts.replace(tzinfo=None))
                    if now - last_hb > 5:
                        last_hb = now
                        win = [w for w in win if now - w <= 10]
                        fps = len(win) / min(10.0, max(1e-3, now - t0))
                        if not self._state(status="canlı", detail="", fps=round(fps, 2), events=events):
                            reason = "kapatıldı"
                            break
                        if _cam_stamp(self.db, self.camera_id) != stamp:
                            reason = "ayar değişti"
                            break
            except Exception as e:  # noqa: BLE001 - tek kameranın hatası servisi durdurmasın
                reason = f"hata: {e}"[:200]
                self.log(f"[{self.camera_id}] {reason}")
                self._state(status="hata", detail=reason)
                self.stop.wait(5)
            finally:
                self._reader_stop.set()
                aligner.close(wait=ALIGN_DELAY_S + 20)
                sink.end({"islenen_kare": n, "gecis": events, "bitis_nedeni": reason or "servis durdu",
                          "sure_sn": round(time.monotonic() - t0, 1)})
                self.log(f"[{self.camera_id}] çalışma {sink.run_id} bitti: {reason or 'servis durdu'}, {events} geçiş")
                reader.join(timeout=10)
        self._state(status="kapalı", fps=0.0, detail="servis durdu")


def active_camera_ids(db) -> list[str]:
    """Panelde etkin (kaldırılmamış) kameralar."""
    from sqlalchemy import select

    from .models import Camera

    with db.ops() as s:
        return list(s.scalars(select(Camera.id).where(Camera.active.is_(True)).order_by(Camera.id)))


def run_live(camera_ids: list[str] | None = None, process_fps: float = 3.0, imgsz=960, threads: int | None = None,
             log: Callable[[str], None] = print, poll_s: float = 10.0) -> None:
    """camera_ids verilmezse panelde etkin tüm kameralar sayılır; panelden sonradan eklenen kamera da
    servis yeniden başlatılmadan (poll_s içinde) devreye girer. Kaldırılan kameranın anahtarı kapanır,
    çalışanı boşta bekler."""
    import torch
    from liman_vision.config import load_config

    from .pipeline_sink import ensure_ready
    from .settings import get_settings
    from .sources import _luxriot_env

    if threads:
        torch.set_num_threads(threads)
    db = ensure_ready()
    cfg = load_config(get_settings().config_path)
    env = _luxriot_env()
    stop = threading.Event()
    from .ebeveyn import watch_parent

    def parent_gone() -> None:   # görev durduruldu: çalışmaları düzgün bitir (çift servis kalmasın)
        log("Çalıştırıcı betik kapandı (görev durduruldu); servis duruyor...")
        stop.set()

    watch_parent(parent_gone)
    dynamic = not camera_ids
    ths: dict[str, threading.Thread] = {}

    def start_new() -> list[str]:
        new = [c for c in (active_camera_ids(db) if dynamic else camera_ids)
               if c not in ths or not ths[c].is_alive()]   # ölmüş çalışan da yeniden başlatılır
        for cid in new:
            w = CameraWorker(db, cfg, cid, env, process_fps, imgsz, stop, log)
            ths[cid] = threading.Thread(target=w.run, name=f"sayim-{cid}", daemon=True)
            ths[cid].start()
        return new

    start_new()
    log(f"Canlı sayım servisi çalışıyor (pid {os.getpid()}): {', '.join(ths) or 'kamera yok'}. "
        f"Kameralar paneldeki 'Canlı sayım' anahtarıyla açılır/kapanır. Durdurmak için Ctrl+C.")
    try:
        last_poll = time.monotonic()
        while not stop.is_set() and (dynamic or any(t.is_alive() for t in ths.values())):
            time.sleep(1)
            if dynamic and time.monotonic() - last_poll >= poll_s:
                last_poll = time.monotonic()
                try:
                    for cid in start_new():
                        log(f"[{cid}] panelden eklenen kamera sayım servisine alındı")
                except Exception as e:  # noqa: BLE001 - veritabanı anlık erişilemezse sonra yeniden dener
                    log(f"kamera listesi okunamadı: {e}"[:200])
        for t in ths.values():
            t.join(timeout=90)
    except KeyboardInterrupt:
        log("Durduruluyor...")
        stop.set()
        for t in ths.values():
            t.join(timeout=30)


# ------------------------------------------------------------------ arşiv işleme

class ArchiveOverlap(Exception):
    pass


def process_archive(db, cfg, camera_id: str, kaydedici, channel, start: datetime, end: datetime,
                    process_fps: float = 3.0, imgsz=960, force: bool = False,
                    log: Callable[[str], None] = print) -> dict:
    """Arşivdeki [start, end) aralığını sayar; geçişler veritabanına yazılır (yeni bir çalışma olarak)."""
    from sqlalchemy import func

    from .arsiv import iter_archive_frames
    from .pipeline_sink import DatabaseSink

    with db.ops() as s:
        have = s.scalar(select(func.count(Passage.id)).where(Passage.camera_id == camera_id, Passage.ts >= start,
                                                             Passage.ts < end))
    if have and not force:
        raise ArchiveOverlap(f"{camera_id} için {start:%d.%m %H:%M}–{end:%d.%m %H:%M} aralığında zaten {have} geçiş var "
                             f"(çift sayım olmasın diye durdu; yeniden işlemek için --zorla)")
    camera = _camera_cfg(cfg, camera_id)
    engine = CountingEngine(cfg, camera, process_fps, imgsz)
    settings = {"arsiv": True, "baslangic": start.isoformat(), "bitis": end.isoformat(), "process_fps": process_fps,
                "imgsz": engine.cfg.model.imgsz, "line_a": camera.line_a, "line_b": camera.line_b,
                "entry_order": camera.entry_order}
    sink = DatabaseSink(camera_id, kaydedici.kaynak_adresi(channel), Path(cfg.model.weights).name, settings)
    stats: dict = {"kare": 0, "gecis": 0}
    wall, last = time.monotonic(), time.monotonic()
    try:
        for ts, frame in iter_archive_frames(kaydedici, channel, start, end, process_fps, stats):
            evs, _ = engine.process((ts - start).total_seconds(), frame)
            stats["kare"] += 1
            for ev in evs:
                ev_ts = start + timedelta(seconds=ev.t)   # kayıp iz çıkarımında olay geçmişteki bir kareye aittir
                late = abs((ts - ev_ts).total_seconds()) > LATE_EVENT_S
                sink.event(ev, ts if not late else ev_ts, None if late else frame, suggested=engine.suggest(ev.track_id))
                stats["gecis"] += 1
                log(f"  [{camera_id}] {ev_ts:%d.%m %H:%M:%S} {ev.direction} {ev.vessel_class} ({ev.confidence:.2f})"
                    + (f" [çıkarım: {ev.inferred}]" if ev.inferred else ""))
            if time.monotonic() - last > 60:
                last = time.monotonic()
                done = (ts - start) / (end - start)
                el = last - wall
                log(f"  {camera_id} {ts:%d.%m %H:%M}  %{done * 100:.0f}  kalan ~{(el / max(done, 1e-6) - el) / 60:.0f} dk  "
                    f"{stats['gecis']} geçiş  {stats.get('indirilen_mb', 0):.0f} MB")
        stats["tamam"] = True   # aralığın sonuna kadar işlendi (yarıda kesilen çalışmada bu alan olmaz)
    finally:
        stats["sure_dk"] = round((time.monotonic() - wall) / 60, 1)
        sink.end(stats)
    return {"run_id": sink.run_id, **stats}
