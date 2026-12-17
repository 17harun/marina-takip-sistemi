"""Tekne türü: tür sınıflandırıcı (models/tur-v4.pt) + iz boyunca oylama.

Hem canlı izleme (izle.py) hem sayım (sayim.py) kullanır. Tür tek kareye bağlı kalmaz: takipteki her
tekne en sık TYPE_EVERY_S aralıkla sınıflandırılır ve tahminler güven ağırlıklı oylanır (class_vote).
Kırpma, eğitim setiyle aynı işlevle yapılır (export.crop_for_classifier); modelin .json bilgisinde
"hazirlik": "kare" varsa kırpım gri zeminle kareye tamamlanır (export.square_pad), "imgsz" görüntü boyudur.
Model dosyası yoksa tür belirlenmez; sistem eskisi gibi çalışır.
"""

from __future__ import annotations

import json
import time

TYPE_WEIGHTS = "models/tur-v4.pt"   # yanında .json bilgisi (sınıflar, doğruluk, hazırlık) 
TYPE_EVERY_S = 0.5                  # aynı iz en sık bu aralıkla sınıflandırılır
TYPE_FORGET_S = 120.0               # bu kadar görülmeyen izin oyları unutulur (iz birleştirme 60 sn)


def type_model_info() -> dict | None:
    """Tür modelinin bilgisi (sınıflar, test doğruluğu); model yoksa None."""
    from .settings import ROOT

    w = ROOT / TYPE_WEIGHTS
    meta = w.with_suffix(".json")
    if not w.is_file() or not meta.is_file():
        return None
    try:
        return json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def crop_settings() -> tuple[bool, int]:
    """(kareye tamamla, görüntü boyu): modelin eğitildiği hazırlık; bilgi yoksa eski davranış."""
    m = type_model_info() or {}
    return m.get("hazirlik") == "kare", int(m.get("imgsz") or 224)


def prepare_crop(frame, box, square: bool):
    """Sınıflandırıcıya giden kırpım (eğitim setiyle aynı hazırlık)."""
    from .export import crop_for_classifier, square_pad

    crop = crop_for_classifier(frame, box)
    return square_pad(crop) if crop is not None and square else crop


def load_type_model():
    """Yeni bir tür modeli örneği; dosya yoksa None."""
    from .settings import ROOT

    w = ROOT / TYPE_WEIGHTS
    if not w.is_file():
        return None
    from ultralytics import YOLO

    return YOLO(str(w), task="classify")


class TypeVoter:
    """İz numarası başına tür oylaması. `lock`: model başka iş parçacıklarıyla paylaşılıyorsa."""

    def __init__(self, model, device, lock=None) -> None:
        self.model, self.device, self.lock = model, device, lock
        self.square, self.imgsz = crop_settings()
        self.votes: dict[int, list] = {}   # iz no -> [ClassVote, son sınıflandırma, son görülme]

    def update(self, frame, tracks, now: float | None = None) -> None:
        """tracks: .track_id ve .bbox (tam kare pikseli) olan izler."""
        from contextlib import nullcontext

        from liman_vision.class_vote import ClassVote

        now = time.monotonic() if now is None else now
        due, crops = [], []
        for tr in tracks:
            v = self.votes.setdefault(tr.track_id, [ClassVote(), -1e9, now])
            v[2] = now
            if now - v[1] >= TYPE_EVERY_S:
                crop = prepare_crop(frame, tr.bbox, self.square)
                if crop is not None:
                    due.append(tr.track_id)
                    crops.append(crop)
        if crops:
            with self.lock or nullcontext():
                res = self.model.predict(crops, imgsz=self.imgsz, device=self.device, verbose=False)
            for tid, r in zip(due, res):
                v = self.votes[tid]
                v[0].add(self.model.names[int(r.probs.top1)], float(r.probs.top1conf))
                v[1] = now
        for tid in [t for t, v in self.votes.items() if now - v[2] > TYPE_FORGET_S]:
            del self.votes[tid]

    def result(self, track_id: int) -> tuple[str, float, int] | None:
        """(tür, güven, oy sayısı); hiç oy yoksa None. Güven = ortalama olasılık x oy payı."""
        v = self.votes.get(track_id)
        if v is None or not v[0].scores:
            return None
        cls, conf = v[0].result()
        return cls, conf, sum(v[0].counts.values())
