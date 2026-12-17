"""Geçiş kaydı, soru seçimi, cevaplar ve eğitim verisine aktarım.

Görüntü kayıt cihazında kalır; burada yalnızca etiketler tutulur (kamera + saat + yön + tür + çerçeve).
1. Pipeline / içe aktarma geçişi işletim veritabanına yazar; görüntü yazmaz.
2. Soru kartı görüntüyü kaynaktan o anda çeker (sources.py), diske yazmaz.
3. Kullanıcı bir geçişi etiketleyince o anın TEK karesi eğitim için saklanır; çünkü kayıt cihazı
   eski görüntüyü birkaç hafta sonra siler ve etiket görüntüsüz kalırdı.
Her cevap ayrıca saklanır (kimin, ne zaman; geri alma için önceki hal).
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from sqlalchemy import select

from .db import Databases
from .models import Annotation, LabelClass, Passage, ProcessingRun, Review, TrainImage

ASK_BELOW = 0.60  # bu güvenin altındaki geçişler sorulur
RANDOM_ASK = 0.05  # emin olunan geçişlerin de bu kadarı rastgele sorulur (hata ölçümü)
# Tür modeli önerisi bu güvenin üstündeyse tür kabul edilir (geçiş, diğer koşullar da uygunsa sorulmaz).
# 21.11.2026 ilk 5 canlı geçiş: doğru öneriler %99,8-100, yanlışlar %71-81 (eşik 0,95).
# 27.11.2026: 0,90'a indirildi (kullanıcı kararı; yanlışlar Etiketler'den düzeltilir). tur-v4 yöntemi gün bazlı
# çapraz doğrulamada güveni 0,90+ olan 2108 tahminin 24'ünde (%1,1) yanıldı.
# Sahada yeterli kontrol varsa karar bu ham güvenle değil, panelde gösterilen doğruluk oranıyla verilir (ACC_AUTO).
TYPE_AUTO = 0.90
# Tür önerisinin panelde gösterilen doğruluğu (önerinin güven dilimindeki kontrol edilmiş önerilerin doğru çıkma
# oranı) bu ve üstündeyse geçiş otomatik sayılır (27.11.2026 kullanıcı kararı: "%90 ve üzeri otomatik").
ACC_AUTO = 0.90
TYPE_BANDS = (0.95, 0.90, 0.80, 0.50, 0.0)   # güven dilimleri (panel de aynılarını kullanır)
CAL_MIN = 20          # dilimde bu kadar kontrol yoksa doğruluk bilinmiyor sayılır (panelde de 20)
CAL_TTL_S = 600       # dilim doğrulukları bu süre önbellekte tutulur
COUNTED = ("otomatik", "soru", "dogrulandi", "elle")  # sayıma girenler (arac_degil ve sayim_disi hariç)


UNKNOWN_CLASSES = {"bilinmiyor", ""}  # sistem türü belirleyemedi


def type_calibration(db: Databases) -> list[dict]:
    """Her güven dilimi için kullanıcının kontrol ettiği öneriler ve doğru çıkanlar (süzgeçsiz, tüm kayıtlar).
    Doğru: kullanıcı aynı türü onayladı. Yanlış: başka tür seçti ya da "araç değil" dedi."""
    with db.ops() as s:
        rows = s.execute(select(Passage.status, Passage.system_class, Passage.system_class_conf, Passage.vessel_class)
                         .where(Passage.status.in_(("dogrulandi", "arac_degil")),
                                Passage.system_class_conf.is_not(None))).all()
    out, hi = [], 1.01
    for lo in TYPE_BANDS:
        band = [r for r in rows if lo <= r.system_class_conf < hi and r.system_class not in ("", "bilinmiyor")]
        ok = sum(r.status == "dogrulandi" and r.vessel_class == r.system_class for r in band)
        out.append({"lo": lo, "hi": min(hi, 1.0), "checked": len(band), "correct": ok})
        hi = lo
    return out


def band_accuracy(bands: list[dict], conf: float) -> float | None:
    """Önerinin güven dilimindeki saha doğruluğu (panelde gösterilen oran); yeterli kontrol yoksa None."""
    b = next((x for x in bands if conf >= x["lo"]), None)
    return b["correct"] / b["checked"] if b and b["checked"] >= CAL_MIN else None


def type_is_auto(conf: float, bands: list[dict] | None) -> bool:
    """Tür önerisi sorulmadan kabul edilir mi: panelde gösterilen doğruluk (yuvarlanmış) %90 ve üstü;
    dilimde yeterli kontrol yoksa ham güven TYPE_AUTO ve üstü."""
    acc = band_accuracy(bands or [], conf)
    return round(acc, 2) >= ACC_AUTO if acc is not None else conf >= TYPE_AUTO


def should_ask(confidence: float | None, stitched: bool, key: str, vessel_class: str | None = None) -> bool:
    """Sorulur: tür belirlenemediyse, sistem emin değilse, iz birleştirildiyse; ayrıca rastgele %5."""
    if (vessel_class or "") in UNKNOWN_CLASSES:
        return True
    if confidence is None or confidence < ASK_BELOW or stitched:
        return True
    # Belirlenimci "rastgele": aynı geçiş her seferinde aynı kararı alır.
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < RANDOM_ASK


class PassageStore:
    def __init__(self, db: Databases) -> None:
        self.db = db
        self.media = db.settings.media_dir
        self._cal: tuple[float, list[dict]] | None = None   # (zaman, dilimler)

    def _bands(self) -> list[dict]:
        import time

        if self._cal is None or time.monotonic() - self._cal[0] > CAL_TTL_S:
            try:
                self._cal = (time.monotonic(), type_calibration(self.db))
            except Exception:   # ölçüm alınamazsa ham güven eşiği geçerli
                return []
        return self._cal[1]

    # -------------------------------------------------------------- çalıştırma
    def start_run(self, camera_id: str, source: str, model: str, settings: dict, note: str = "") -> int:
        with self.db.ops() as s:
            run = ProcessingRun(camera_id=camera_id, source=source, model=model, settings=settings, note=note)
            s.add(run)
            s.commit()
            return run.id

    def add_tracks(self, camera_id: str, run_id: int | None, rows) -> int:
        """rows: (timestamp, track_id, x1, y1, x2, y2, confidence) — tracks.csv satırları."""
        from sqlalchemy import insert

        from .models import TrackPoint

        batch = []
        for ts, tid, x1, y1, x2, y2, conf in rows:
            t = ts if isinstance(ts, datetime) else datetime.fromisoformat(ts)
            batch.append({"camera_id": camera_id, "run_id": run_id, "ts": t.replace(tzinfo=None), "track_id": int(tid),
                          "x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2),
                          "confidence": float(conf) if conf not in (None, "") else None})
        if batch:
            with self.db.ops() as s:
                s.execute(insert(TrackPoint), batch)
                s.commit()
        return len(batch)

    def end_run(self, run_id: int, stats: dict) -> None:
        with self.db.ops() as s:
            run = s.get(ProcessingRun, run_id)
            run.ended_at, run.stats = datetime.now(timezone.utc), stats
            s.commit()

    # ------------------------------------------------------------------- geçiş
    def add(self, camera_id: str, run_id: int | None, ts: datetime, direction: str, vessel_class: str,
            confidence: float | None, track_id: int | None, bbox, stitched: bool, frame: np.ndarray | None = None,
            model: str = "", suggested: tuple[str, float] | None = None, notify: bool = False) -> int:
        """Geçişi kaydeder. Ham görüntü saklanmaz (bkz. modül açıklaması); `frame` yalnızca fotoğraflı Telegram
        bildirimi için geçici kırpım yazmakta kullanılır.

        notify: canlı sayım geçişi; uyan bildirim kurallarına göre mesajlar aynı işlemde kuyruğa yazılır
        (bildirim.py). Bildirim hatası geçişin kaydını engellemez. Arşiv işleme notify vermez.

        suggested: tür modelinin önerisi (tür, güven); system_class'a yazılır. Panelde gösterilen doğruluğu
        (güven dilimindeki saha doğruluğu, type_is_auto) %90 ve üstüyse; ölçüm yoksa güveni TYPE_AUTO veya üstündeyse
        tür kabul edilir ve geçiş sorulmadan otomatik sayılır (27.11.2026 kullanıcı kararı: tespit güveni, iz
        birleştirme ve rastgele kontrol bu durumda soru sebebi değildir; yanlışlar Etiketler'den düzeltilir.
        Geçmiş: tür ≥0,90 ve tespit <0,60 olan 410 cevaplı geçişin 2'si araç değildi). Tür önerisi yoksa ya da
        düşükse should_ask kuralı geçerlidir; sorulan geçişte geçerli tür "bilinmiyor" kalır, kullanıcı seçer."""
        x1, y1, x2, y2 = bbox if bbox is not None else (None,) * 4
        from_suggestion = bool(suggested and vessel_class in UNKNOWN_CLASSES
                               and type_is_auto(float(suggested[1]), self._bands()))
        if from_suggestion:
            vessel_class = suggested[0]
        ask = False if from_suggestion else should_ask(confidence, stitched, f"{camera_id}|{ts.isoformat()}|{track_id}", vessel_class)
        with self.db.ops() as s:
            p = Passage(camera_id=camera_id, run_id=run_id, ts=ts, direction=direction, system_direction=direction,
                        system_class=suggested[0] if suggested else vessel_class,
                        system_class_conf=round(float(suggested[1]), 4) if suggested else None,
                        vessel_class=vessel_class, confidence=confidence,
                        track_id=track_id, x1=x1, y1=y1, x2=x2, y2=y2, stitched=stitched,
                        status="soru" if ask else "otomatik")
            s.add(p)
            if notify:
                s.flush()
                self._enqueue_notifications(s, p, frame)
            s.commit()
            return p.id

    def _enqueue_notifications(self, s, p: Passage, frame) -> None:
        import logging

        from .bildirim import enqueue_passage
        from .models import Camera

        try:
            with s.begin_nested():   # bildirim hatası yalnızca bu kısmı geri alır; geçiş kaydedilir
                cam = s.get(Camera, p.camera_id)
                enqueue_passage(s, p, cam.name if cam else p.camera_id, frame, self.db.settings.data_dir)
        except Exception as e:   # noqa: BLE001
            logging.getLogger("liman.bildirim").error("bildirim kuyruğa alınamadı (geçiş %s): %s", p.id, e)

    # ---------------------------------------------------- eğitim için tek kare
    def _ensure_training_image(self, t, p: Passage, label: LabelClass | None = None
                               ) -> tuple[Annotation | None, bool, str | None]:
        """Geçişin eğitim görüntüsü ve model kutusu yoksa kaynaktan tek kare alıp oluşturur.
        label verilirse önce eğitim kotasına bakılır (egitim_kota.py); kota doluysa kare saklanmaz.
        Döner: (kutu, görüntü bu çağrıda kaydedildi mi, saklanmadıysa nedeni: kota_dolu | disk_siniri)."""
        import cv2

        from . import egitim_kota, sources
        from .models import Camera

        img = t.scalar(select(TrainImage).where(TrainImage.source_passage_id == p.id))
        if img is not None:
            return self._annotation(t, p.id), False, None
        if p.x1 is None or p.image_deleted:
            return None, False, None
        if not self.db.settings.egitim_topla:   # 14.12.2026'dan beri eğitim verisi toplanmıyor
            return None, False, "kapali"
        decision = egitim_kota.decide(t, self.media, p.camera_id, label, p.ts) if label is not None else None
        if decision is not None and decision.action == "atla":
            return None, False, decision.reason
        with self.db.ops() as s:
            cam = s.get(Camera, p.camera_id)
            s.expunge(cam)
        try:
            frame = sources.get_frame(cam, p.ts)
        except sources.FrameUnavailable:
            return None, False, None
        data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()
        sha = hashlib.sha256(data).hexdigest()
        img = t.scalar(select(TrainImage).where(TrainImage.sha256 == sha))
        if img is None:
            if decision is not None and decision.action == "yer_ac":   # bölme dolu: eski kare yer açar
                egitim_kota.remove_image(t, self.media, decision.replace_id)
            rel = (Path("egitim") / p.camera_id / p.ts.strftime("%Y-%m-%d") / f"{p.id}_{sha[:12]}.jpg").as_posix()
            (self.media / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.media / rel).write_bytes(data)
            egitim_kota.note_saved(self.media, len(data))
            h, w = frame.shape[:2]
            img = TrainImage(sha256=sha, path=rel, width=w, height=h, camera_id=p.camera_id, captured_at=p.ts,
                             source_passage_id=p.id)
            t.add(img)
            t.flush()
        ann = Annotation(image_id=img.id, class_id=None, x1=p.x1, y1=p.y1, x2=p.x2, y2=p.y2, source="model",
                         confidence=p.confidence, status="onerildi")
        t.add(ann)
        t.flush()
        return ann, True, None

    def refresh_training_image(self, t, p: Passage) -> bool:
        """Geçişin saati/çerçevesi düzeltildiyse (ör. yeniden işleme) saklanan etiketli kareyi
        kaynaktan yeniden alır ve kutuyu günceller. Kaynakta görüntü yoksa eski kare kalır."""
        import cv2

        from . import sources
        from .models import Camera

        if not self.db.settings.egitim_topla:
            return False
        img = t.scalar(select(TrainImage).where(TrainImage.source_passage_id == p.id))
        if img is None or p.x1 is None or p.image_deleted:
            return False
        with self.db.ops() as s:
            cam = s.get(Camera, p.camera_id)
            s.expunge(cam)
        try:
            frame = sources.get_frame(cam, p.ts)
        except sources.FrameUnavailable:
            return False
        data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != img.sha256:
            if t.scalar(select(TrainImage.id).where(TrainImage.sha256 == sha, TrainImage.id != img.id)):
                return False
            old = self.media / img.path
            rel = (Path("egitim") / p.camera_id / p.ts.strftime("%Y-%m-%d") / f"{p.id}_{sha[:12]}.jpg").as_posix()
            (self.media / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.media / rel).write_bytes(data)
            h, w = frame.shape[:2]
            img.sha256, img.path, img.width, img.height, img.captured_at = sha, rel, w, h, p.ts
            if old.is_file() and old != self.media / rel:
                old.unlink()
        for a in img.annotations:
            if a.source == "model":
                a.x1, a.y1, a.x2, a.y2 = p.x1, p.y1, p.x2, p.y2
        return True

    def _drop_unlabeled_image(self, t, passage_id: int) -> None:
        """Etiketi geri alınan geçişin karesi artık eğitimde kullanılmaz: kayıt ve dosya silinir."""
        img = t.scalar(select(TrainImage).where(TrainImage.source_passage_id == passage_id))
        if img is None or any(a.status == "kabul" for a in img.annotations):
            return
        f = self.media / img.path
        t.delete(img)
        t.flush()
        if f.is_file():
            f.unlink()

    def delete_image(self, passage_id: int) -> dict:
        """Bozuk görüntüyü siler: geçişin saklanan eğitim karesi (kayıt, kutular, dosya) silinir ve geçiş
        "görüntüsü silindi" diye işaretlenir; kare bir daha gösterilmez ve eğitim için yeniden alınmaz.
        Geçiş sayımdan da çıkar (durum "sayim_disi"; kullanıcı kararı 23.11): kayıt silinmez, hiçbir sayıma
        girmez, Sorular'da ve Etiketler'de görünmez. Saati, yönü, türü ve cevap geçmişi korunur; önceki durum
        dönüşte verilir (denetim kaydına yazılır)."""
        with self.db.ops() as s:
            p = s.get(Passage, passage_id)
            if p is None:
                raise LookupError(passage_id)
            prev_status = p.status
            p.image_deleted = True
            p.status = "sayim_disi"
            s.commit()
        removed = None
        with self.db.train() as t:
            img = t.scalar(select(TrainImage).where(TrainImage.source_passage_id == passage_id))
            if img is not None:
                ann_ids = [a.id for a in img.annotations]
                if ann_ids:   # cevap geçmişi kutuyla birlikte silinmesin
                    for r in t.scalars(select(Review).where(Review.annotation_id.in_(ann_ids))):
                        r.annotation_id = None
                    t.flush()
                removed = img.path
                t.delete(img)
                t.commit()
        if removed and (self.media / removed).is_file():
            (self.media / removed).unlink()
        return {"egitim_karesi": removed, "onceki_durum": prev_status, "sayimdan_cikti": True}

    def add_manual(self, camera_id: str, ts: datetime, direction: str, vessel_class: str, username: str) -> int:
        with self.db.ops() as s:
            p = Passage(camera_id=camera_id, ts=ts, direction=direction, system_direction=direction,
                        system_class="", vessel_class=vessel_class, status="elle", verified_by=username,
                        verified_at=datetime.now(timezone.utc))
            s.add(p)
            s.commit()
            return p.id

    # ------------------------------------------------------------------- cevap
    def _annotation(self, s, passage_id: int) -> Annotation | None:
        img = s.scalar(select(TrainImage).where(TrainImage.source_passage_id == passage_id))
        if img is None:
            return None
        return s.scalar(select(Annotation).where(Annotation.image_id == img.id, Annotation.source == "model")
                        .order_by(Annotation.id.desc()).limit(1))

    def answer(self, passage_id: int, answer: str, username: str) -> Passage:
        """answer: sınıf adı (label_classes.name) | yon_yanlis | kutu_yanlis | atla
        Döner: geçiş; `p.image_saved` etiketli karenin saklanıp saklanamadığını söyler."""
        now = datetime.now(timezone.utc)
        with self.db.train() as ts:
            label = ts.scalar(select(LabelClass).where(LabelClass.name == answer, LabelClass.active.is_(True)))
            if label is None and answer not in ("yon_yanlis", "kutu_yanlis", "atla"):
                raise ValueError(f"Bilinmeyen cevap: {answer}")
            with self.db.ops() as s:
                p = s.get(Passage, passage_id)
                if p is None:
                    raise LookupError(passage_id)
                prev = {k: getattr(p, k) for k in ("direction", "vessel_class", "status", "box_wrong", "verified_by")}
                prev["verified_at"] = p.verified_at.isoformat() if p.verified_at else None
                if label is not None:
                    p.vessel_class = label.name
                    p.status = "dogrulandi" if label.kind == "arac" else "arac_degil"
                    p.verified_by, p.verified_at = username, now
                elif answer == "yon_yanlis":
                    p.direction = "exit" if p.direction == "entry" else "entry"
                elif answer == "kutu_yanlis":
                    p.box_wrong = True
                s.commit()
                s.refresh(p)
                s.expunge(p)
            saved, skipped = False, None
            ann = self._annotation(ts, passage_id)
            if label is not None and ann is None:
                ann, saved, skipped = self._ensure_training_image(ts, p, label)
            if ann is not None:
                if label is not None:
                    ann.class_id, ann.status, ann.created_by, ann.updated_at = label.id, "kabul", username, now
                elif answer == "kutu_yanlis":
                    ann.box_wrong, ann.updated_at = True, now
            ts.add(Review(annotation_id=ann.id if ann else None, passage_id=passage_id, username=username,
                          answer=answer, prev=prev))
            ts.commit()
            p.image_saved = ann is not None and ann.status == "kabul"
            p.image_new = saved
            p.image_skipped = skipped   # kota_dolu | disk_siniri | kapali: kare bilerek saklanmadı
        return p

    def undo(self, passage_id: int, username: str, can_fix: bool = True) -> Passage:
        """Bu kullanıcının bu geçişe verdiği son cevabı geri alır.
        Sonradan başka biri aynı geçişi değiştirdiyse geri alınmaz (onun düzeltmesi silinmesin).
        can_fix=False ("Kayıt düzeltme" izni yok): yalnızca soru durumundan verilen cevap geri alınır."""
        with self.db.train() as ts:
            r = ts.scalar(select(Review).where(Review.passage_id == passage_id, Review.username == username,
                                               Review.undone.is_(False)).order_by(Review.id.desc()).limit(1))
            if r is None:
                raise LookupError("Geri alınacak cevap yok")
            later = ts.scalar(select(Review.username).where(Review.passage_id == passage_id, Review.id > r.id,
                                                            Review.undone.is_(False)).limit(1))
            if later is not None:
                raise ValueError(f"Bu geçiş sonradan {later} tarafından değiştirildi; geri alınamaz")
            if not can_fix and (r.prev or {}).get("status") not in (None, "soru"):
                raise PermissionError("Onaylanmış kaydı değiştirmek için yetkiniz yok (Kayıt düzeltme)")
            with self.db.ops() as s:
                p = s.get(Passage, passage_id)
                for k in ("direction", "vessel_class", "status", "box_wrong", "verified_by"):
                    setattr(p, k, r.prev.get(k))
                p.verified_at = datetime.fromisoformat(r.prev["verified_at"]) if r.prev.get("verified_at") else None
                s.commit()
                s.refresh(p)
                s.expunge(p)
            ann = ts.get(Annotation, r.annotation_id) if r.annotation_id else None
            if ann is not None:
                prev_label = ts.scalar(select(LabelClass).where(LabelClass.name == r.prev.get("vessel_class")))
                if p.status in ("dogrulandi", "arac_degil") and prev_label is not None:
                    ann.class_id, ann.status = prev_label.id, "kabul"
                else:
                    ann.class_id, ann.status = None, "onerildi"
                ann.box_wrong = bool(r.prev.get("box_wrong"))
            r.undone = True
            ts.flush()
            if p.status not in ("dogrulandi", "arac_degil"):
                self._drop_unlabeled_image(ts, passage_id)
            ts.commit()
        return p
