"""Eğitim karesi saklama sınırları (kota). Karar 09.12.2026: uzun vadede sınırsız birikmesin.

Soru cevaplanınca geçişin karesi eğitim için saklanır (store.answer). Saklamadan önce burada karar verilir:

1. Bölme: kamera + tür + takvim ayı (ör. "kamera1 · şişme bot · Temmuz"). Her bölmede en fazla `slot_cap` kare.
   Veri 12 aya yayılır; toplam kendiliğinden sınırlıdır (kamera × tür × 12 × slot_cap).
2. Bölme doluysa, önceki yıllardan kalan en eski kare yeni kareye yer açar (silinir). Silinmezler: korunan
   kareler (kota başlamadan önceki tüm kareler), modelin test kareleri, kutusu yanlış işaretli kareler.
   Yer açılamıyorsa yeni kare saklanmaz.
3. Az görülen tür: o kamerada `rare_limit` kareden azı olan tür bölme dolu olsa da her zaman saklanır.
4. Toplam boyut `max_gb`'ı geçerse yalnızca az görülen türler saklanır; `warn_gb`'ta panel uyarır.

Cevap ve sayım etkilenmez; kota yalnızca "bu kare eğitim için saklansın mı" kararını verir.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select, update

from .models import Annotation, LabelClass, Review, TrainImage, TrainingQuota

GB = 1024 ** 3


@dataclass
class Decision:
    action: str               # kaydet | yer_ac | atla
    reason: str               # bos_yer | az_gorulen | kota_dolu | disk_siniri
    replace_id: int | None = None


def quota(t) -> TrainingQuota:
    """Ayar satırı; ilk kez oluşturulurken o ana kadarki tüm kareler korunan olarak işaretlenir."""
    q = t.get(TrainingQuota, 1)
    if q is None:
        q = TrainingQuota(id=1)
        t.add(q)
        t.execute(update(TrainImage).values(protected=True))
        t.flush()
    return q


# ------------------------------------------------------------------ boyut (dosya sisteminden, önbellekli)
_size_lock = threading.Lock()
_size: dict[str, tuple[float, int]] = {}
SIZE_TTL_S = 300


def usage_bytes(media: Path) -> int:
    root = Path(media) / "egitim"
    key = str(root)
    with _size_lock:
        hit = _size.get(key)
        if hit and time.monotonic() - hit[0] < SIZE_TTL_S:
            return hit[1]
    total = 0
    if root.is_dir():
        for dirpath, _, files in os.walk(root):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(dirpath, f))
                except OSError:
                    pass
    with _size_lock:
        _size[key] = (time.monotonic(), total)
    return total


def _size_add(media: Path, delta: int) -> None:
    key = str(Path(media) / "egitim")
    with _size_lock:
        if key in _size:
            ts, v = _size[key]
            _size[key] = (ts, max(0, v + delta))


# ------------------------------------------------------------------ karar
def _labelled(t, camera_id: str, class_id: int):
    return (select(TrainImage.id).join(Annotation, Annotation.image_id == TrainImage.id)
            .where(TrainImage.camera_id == camera_id, Annotation.class_id == class_id, Annotation.status == "kabul"))


def _month(col):
    return func.extract("month", col)


def decide(t, media: Path, camera_id: str, label: LabelClass, ts: datetime) -> Decision:
    q = quota(t)
    base = _labelled(t, camera_id, label.id)
    total = t.scalar(select(func.count()).select_from(base.distinct().subquery())) or 0
    rare = total < q.rare_limit
    if usage_bytes(media) >= q.max_gb * GB:
        return Decision("kaydet", "az_gorulen") if rare else Decision("atla", "disk_siniri")
    if rare:
        return Decision("kaydet", "az_gorulen")
    slot = base.where(_month(TrainImage.captured_at) == ts.month).distinct()
    n = t.scalar(select(func.count()).select_from(slot.subquery())) or 0
    if n < q.slot_cap:
        return Decision("kaydet", "bos_yer")
    # Yer açacak kare: aynı bölmeden, önceki bir yıla ait, korunmayan, test dışı, kutusu doğru olan en eski kare.
    wrong_box = select(Annotation.image_id).where(Annotation.box_wrong.is_(True))
    victim = t.scalar(select(TrainImage.id).where(
        TrainImage.id.in_(slot), TrainImage.protected.is_(False),
        func.coalesce(TrainImage.split, "") != "test", TrainImage.id.not_in(wrong_box),
        _year_before(TrainImage.captured_at, ts.year)).order_by(TrainImage.captured_at).limit(1))
    if victim is None:
        return Decision("atla", "kota_dolu")
    return Decision("yer_ac", "kota_dolu", victim)


def _year_before(col, year: int):
    return func.extract("year", col) < year


def remove_image(t, media: Path, image_id: int) -> str | None:
    """Kareyi (kayıt, kutular, dosya) siler; cevap geçmişi kalır."""
    img = t.get(TrainImage, image_id)
    if img is None:
        return None
    ann_ids = [a.id for a in img.annotations]
    if ann_ids:
        for r in t.scalars(select(Review).where(Review.annotation_id.in_(ann_ids))):
            r.annotation_id = None
        t.flush()
    path = img.path
    t.delete(img)
    t.flush()
    f = Path(media) / path
    if f.is_file():
        size = f.stat().st_size
        f.unlink()
        _size_add(media, -size)
    return path


def note_saved(media: Path, nbytes: int) -> None:
    _size_add(media, nbytes)


# ------------------------------------------------------------------ panel özeti
MONTHS = ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")


def summary(t, media: Path) -> dict:
    q = quota(t)
    rows = t.execute(
        select(TrainImage.camera_id, LabelClass.name, _month(TrainImage.captured_at).label("m"),
               func.count(func.distinct(TrainImage.id)))
        .join(Annotation, Annotation.image_id == TrainImage.id).join(LabelClass, LabelClass.id == Annotation.class_id)
        .where(Annotation.status == "kabul")
        .group_by(TrainImage.camera_id, LabelClass.name, _month(TrainImage.captured_at))).all()
    cells: dict[tuple[str, str], list[int]] = {}
    for cam, cls, m, n in rows:
        cells.setdefault((cam, cls), [0] * 12)[int(m) - 1] += n
    used = usage_bytes(media)
    out = []
    for (cam, cls), months in sorted(cells.items(), key=lambda kv: (kv[0][0], -sum(kv[1]))):
        total = sum(months)
        out.append({"camera": cam, "type": cls, "months": months, "total": total, "rare": total < q.rare_limit})
    images = t.scalar(select(func.count(TrainImage.id))) or 0
    protected = t.scalar(select(func.count(TrainImage.id)).where(TrainImage.protected.is_(True))) or 0
    return {"slot_cap": q.slot_cap, "rare_limit": q.rare_limit, "warn_gb": q.warn_gb, "max_gb": q.max_gb,
            "started_at": q.started_at.isoformat() if q.started_at else None,
            "updated_by": q.updated_by, "used_bytes": used, "images": images, "protected": protected,
            "state": "sinir" if used >= q.max_gb * GB else "uyari" if used >= q.warn_gb * GB else "normal",
            "months": MONTHS, "rows": out}


def set_quota(t, username: str, slot_cap: int, rare_limit: int, warn_gb: float, max_gb: float) -> TrainingQuota:
    q = quota(t)
    q.slot_cap, q.rare_limit, q.warn_gb, q.max_gb = slot_cap, rare_limit, warn_gb, max_gb
    q.updated_by, q.updated_at = username, datetime.now(timezone.utc)
    t.flush()
    return q
