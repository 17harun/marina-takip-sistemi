"""Kayıtlı geçişlerin saatini ve kutusunu kayıt cihazındaki görüntüye oturtma (`liman-api kutu-hizala`).

Neden: Eski kayıtlarda geçişin saati ile kutu aynı kareye ait değildi (arşiv parçası yanlış zamanlanıyordu,
canlı akış gecikmesi, takipçinin geriden gelen kutusu). Panel görüntüyü ve eğitim karesini kayıt
cihazından geçişin saatine göre aldığı için kutu tekneyi ıskalıyordu.

Yöntem: Geçiş saatinin ±`pencere` sn çevresinde arşiv kareleri taranır (önce kaba, sonra en iyi anın
çevresinde her kare), her karede model çalıştırılır ve kayıtlı kutuyla en çok örtüşen tespit aranır.
Örtüşme (IoU) eşiği geçerse geçişin saati o kareye, kutusu tespit kutusuna çekilir; eğitim karesi o
kareden yeniden yazılır (eski dosya SİLİNMEZ, yerinde kalır).

Her değişiklik denetim kaydına eski değerleriyle yazılır; `--geri-al` hepsini eski haline getirir.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from sqlalchemy import select

from .models import Annotation, AuditLog, Camera, Passage, TrainImage

ACTION, UNDO = "kutu_hizala", "kutu_hizala_geri"


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


@dataclass
class Match:
    ms: float
    iou: float
    box: tuple[float, float, float, float]
    frame: object = None


class Aligner:
    def __init__(self, db, cfg, env: dict, window_s: float = 6.0, min_iou: float = 0.5,
                 log: Callable[[str], None] = print) -> None:
        from liman_vision.pipeline import detect  # noqa: F401 (erken içe aktarım: hata erken görünsün)
        from ultralytics import YOLO

        from .settings import ROOT

        self.db, self.cfg, self.env, self.window, self.min_iou, self.log = db, cfg, env, window_s, min_iou, log
        w = Path(cfg.model.weights)
        self.model = YOLO(str(w if w.is_absolute() else ROOT / w), task="detect")
        self.wanted = sorted(i for i, n in self.model.names.items() if n in cfg.class_map)
        self.clients: dict[int, object] = {}
        self.chunks: dict[tuple[int, int], tuple[bytes, int, int]] = {}

    # ---------------------------------------------------------------- arşiv
    def _client(self, ch: int):
        from .luxriot import archive_client

        if ch not in self.clients:
            c = archive_client(self.env, ch)
            c.login()
            self.clients[ch] = c
        return self.clients[ch]

    def _parts(self, ch: int, a_ms: float, b_ms: float):
        """[a, b] aralığını kapsayan arşiv parçaları (bellekte, az sayıda tutulur)."""
        t, out = int(a_ms), []
        while t <= b_ms:
            hit = next((v for (c, _), v in self.chunks.items() if c == ch and v[1] <= t <= v[2]), None)
            if hit is None:
                hit = self._client(ch).archive_chunk(ch, t)
                if hit is None:
                    break
                if len(self.chunks) > 6:
                    self.chunks.pop(next(iter(self.chunks)))
                self.chunks[(ch, hit[1])] = hit
            out.append(hit)
            t = max(int(hit[2]) + 1, t + 1000)
        return out

    def _frames(self, ch: int, a_ms: float, b_ms: float, step_ms: float = 0.0):
        from .luxriot import iter_chunk_frames

        last = -1e18
        for data, s0, e0 in self._parts(ch, a_ms, b_ms):
            def want(ms):
                return a_ms <= ms <= b_ms and ms - last >= step_ms

            for ms, f in iter_chunk_frames(data, s0, e0, want=want, between=(a_ms, b_ms)):
                last = ms
                yield ms, f

    # ---------------------------------------------------------------- tespit
    def _best(self, frame, box, roi) -> tuple[float, tuple | None]:
        from liman_vision.pipeline import detect

        view = frame[roi[1]:roi[3], roi[0]:roi[2]] if roi else frame
        dets = detect(self.model, view, self.cfg, self.wanted, 0.1, offset=(roi[0], roi[1]) if roi else (0, 0))
        best, bb = 0.0, None
        for d in dets:
            v = iou(box, d[:4])
            if v > best:
                best, bb = float(v), tuple(float(x) for x in d[:4])
        return best, bb

    def find(self, ch: int, t_ms: float, box, roi) -> Match | None:
        """Kutunun en iyi oturduğu arşiv karesi: kaba tarama (0,5 sn), sonra çevresinde her kare."""
        w = self.window * 1000
        top: Match | None = None
        for ms, f in self._frames(ch, t_ms - w, t_ms + w, step_ms=500):
            v, bb = self._best(f, box, roi)
            if bb is not None and (top is None or v > top.iou):
                top = Match(ms, v, bb)
        if top is None or top.iou < 0.2:
            return top
        best = top
        for ms, f in self._frames(ch, top.ms - 500, top.ms + 500):
            v, bb = self._best(f, box, roi)
            if bb is not None and v > best.iou:
                best = Match(ms, v, bb, f)
        if best.frame is None:   # kaba taramadaki kare en iyisiydi: kareyi yeniden al
            best.frame = next((f for ms, f in self._frames(ch, best.ms - 1, best.ms + 1)), None)
        return best

    # ---------------------------------------------------------------- uygulama
    def run(self, passage_ids: list[int] | None = None, apply: bool = False) -> dict:
        from .arsiv import local_to_ms, ms_to_local
        from .sayim import _camera_cfg, channel_of

        with self.db.ops() as s:
            q = select(Passage).where(Passage.x1.is_not(None)).order_by(Passage.camera_id, Passage.ts)
            if passage_ids:
                q = q.where(Passage.id.in_(passage_ids))
            items = [(p.id, p.camera_id, p.ts, (p.x1, p.y1, p.x2, p.y2)) for p in s.scalars(q)]
            offs = {c.id: float(c.clock_offset_s or 0.0) for c in s.scalars(select(Camera))}
        stats = {"incelenen": 0, "duzeltilen": 0, "zaten_dogru": 0, "bulunamadi": 0, "arsivde_yok": 0}
        rois, chans = {}, {}
        for pid, cid, ts, box in items:
            stats["incelenen"] += 1
            if cid not in chans:
                chans[cid] = channel_of(self.db, cid)
                rois[cid] = _camera_cfg(self.cfg, cid).roi
            ch = chans[cid]
            if ch is None:
                continue
            off = offs.get(cid, 0.0)
            t_ms = local_to_ms(ts + timedelta(seconds=off))
            try:
                m = self.find(ch, t_ms, box, rois[cid])
            except Exception as e:  # noqa: BLE001
                self.clients.pop(ch, None)
                stats["arsivde_yok"] += 1
                self.log(f"  #{pid} {ts:%d.%m %H:%M:%S}: arşivden alınamadı ({type(e).__name__})")
                continue
            if m is None:
                stats["arsivde_yok"] += 1
                self.log(f"  #{pid} {ts:%d.%m %H:%M:%S}: arşivde görüntü yok")
                continue
            shift = (m.ms - t_ms) / 1000
            if m.iou < self.min_iou:
                stats["bulunamadi"] += 1
                self.log(f"  #{pid} {ts:%d.%m %H:%M:%S}: oturan kutu bulunamadı (en iyi IoU {m.iou:.2f}) — değişmedi")
                continue
            if abs(shift) < 0.05 and m.iou > 0.9:
                stats["zaten_dogru"] += 1
                self.log(f"  #{pid} {ts:%d.%m %H:%M:%S}: zaten doğru (IoU {m.iou:.2f})")
                continue
            stats["duzeltilen"] += 1
            new_ts = ms_to_local(int(round(m.ms))) - timedelta(seconds=off)
            self.log(f"  #{pid} {ts:%d.%m %H:%M:%S}: {shift:+.2f} sn, IoU {m.iou:.2f}"
                     f"{'' if apply else '  (deneme: yazılmadı)'}")
            if apply:
                self._apply(pid, ts, box, new_ts, m)
        return stats

    def _apply(self, pid: int, old_ts: datetime, old_box, new_ts: datetime, m: Match) -> None:
        """Önce eski değerler okunur, sonra geçiş + denetim kaydı, en son eğitim karesi yazılır.
        Eğitim tarafı yarıda kalsa bile denetim kaydı eski değerleri taşıdığından geri alınabilir."""
        import cv2

        new_box = [float(v) for v in m.box]
        media = self.db.settings.media_dir
        plan = None
        with self.db.train() as t:
            img = t.scalar(select(TrainImage).where(TrainImage.source_passage_id == pid))
            old_img, old_ann = None, []
            if img is not None:
                old_ann = [{"id": a.id, "box": [float(a.x1), float(a.y1), float(a.x2), float(a.y2)]}
                           for a in t.scalars(select(Annotation).where(Annotation.image_id == img.id,
                                                                       Annotation.source == "model"))]
                if m.frame is not None:
                    data = cv2.imencode(".jpg", m.frame, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()
                    sha = hashlib.sha256(data).hexdigest()
                    clash = t.scalar(select(TrainImage.id).where(TrainImage.sha256 == sha, TrainImage.id != img.id))
                    if not clash and sha != img.sha256:
                        rel = (Path("egitim") / img.camera_id / new_ts.strftime("%Y-%m-%d") / f"{pid}_{sha[:12]}.jpg").as_posix()
                        old_img = {"path": img.path, "sha256": img.sha256, "captured_at": img.captured_at.isoformat()}
                        plan = (img.id, rel, sha, data, m.frame.shape[:2])
        with self.db.ops() as s:
            p = s.get(Passage, pid)
            p.ts = new_ts
            p.x1, p.y1, p.x2, p.y2 = new_box
            s.add(AuditLog(username="kurulum", action=ACTION, entity="gecis", entity_id=str(pid), detail={
                "eski_ts": old_ts.isoformat(), "eski_kutu": [float(v) for v in old_box], "yeni_ts": new_ts.isoformat(),
                "yeni_kutu": new_box, "iou": round(float(m.iou), 3), "eski_kare": old_img, "eski_etiket": old_ann}))
            s.commit()
        if not old_ann and plan is None:
            return
        with self.db.train() as t:
            if plan is not None and self.db.settings.egitim_topla:   # eğitim verisi toplanmıyor (14.12.2026)
                img_id, rel, sha, data, (h, w) = plan
                (media / rel).parent.mkdir(parents=True, exist_ok=True)
                (media / rel).write_bytes(data)   # eski dosya silinmez
                img = t.get(TrainImage, img_id)
                img.sha256, img.path, img.width, img.height, img.captured_at = sha, rel, w, h, new_ts
            for e in old_ann:
                a = t.get(Annotation, e["id"])
                a.x1, a.y1, a.x2, a.y2 = new_box
            t.commit()


def undo(db, log: Callable[[str], None] = print) -> int:
    """Geri alınmamış tüm hizalamaları eski haline getirir (yeni yazılan kare dosyaları da yerinde kalır)."""
    n = 0
    with db.ops() as s:
        done = {a.detail.get("ref") for a in s.scalars(select(AuditLog).where(AuditLog.action == UNDO))}
        rows = [a for a in s.scalars(select(AuditLog).where(AuditLog.action == ACTION).order_by(AuditLog.id.desc()))
                if a.id not in done]
        for a in rows:
            d, pid = a.detail, int(a.entity_id)
            p = s.get(Passage, pid)
            if p is None:
                continue
            p.ts = datetime.fromisoformat(d["eski_ts"])
            p.x1, p.y1, p.x2, p.y2 = d["eski_kutu"]
            with db.train() as t:
                img = t.scalar(select(TrainImage).where(TrainImage.source_passage_id == pid))
                if img is not None and d.get("eski_kare"):
                    k = d["eski_kare"]
                    img.path, img.sha256, img.captured_at = k["path"], k["sha256"], datetime.fromisoformat(k["captured_at"])
                for e in d.get("eski_etiket") or []:
                    ann = t.get(Annotation, e["id"])
                    if ann is not None:
                        ann.x1, ann.y1, ann.x2, ann.y2 = e["box"]
                t.commit()
            s.add(AuditLog(username="kurulum", action=UNDO, entity="gecis", entity_id=str(pid), detail={"ref": a.id}))
            n += 1
            log(f"  #{pid} eski haline getirildi")
        s.commit()
    return n
