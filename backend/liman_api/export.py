"""Eğitim veritabanından YOLO biçiminde veri seti üretir.

data/datasets/<ad>/
    images/{train,val,test}/*.jpg   (media_dir'deki kareye bağlantı ya da kopya)
    labels/{train,val,test}/*.txt   (sınıf x_merkez y_merkez genişlik yükseklik, 0..1)
    data.yaml

- Yalnızca kabul edilmiş (kullanıcı doğrulamış), kutusu yanlış işaretlenmemiş etiketler alınır.
- "Araç değil" etiketleri iki şekilde kullanılabilir: ayrı sınıf (varsayılan; model martıyı
  tanımayı öğrenir) ya da etiketsiz arka plan görüntüsü (negatives="arka_plan").
- Bölümleme görüntü özetinden türetilir: aynı görüntü her dışa aktarımda aynı bölüme düşer,
  böylece eski ve yeni modeller aynı doğrulama görüntüleriyle karşılaştırılabilir.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select

from .db import Databases
from .models import Annotation, DatasetExport, LabelClass, TrainImage


def split_of(sha256: str, val: float = 0.1, test: float = 0.1) -> str:
    x = int(sha256[:8], 16) / 0xFFFFFFFF
    return "test" if x < test else "val" if x < test + val else "train"


def _link(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)  # aynı diskte yer kaplamaz
    except OSError:
        shutil.copy2(src, dst)


def export_yolo(db: Databases, username: str, name: str | None = None, negatives: str = "sinif") -> dict:
    name = name or datetime.now().strftime("set_%Y%m%d_%H%M%S")
    out = db.settings.dataset_dir / name
    if out.exists():
        raise FileExistsError(f"{out} zaten var")
    with db.train() as s:
        classes = s.scalars(select(LabelClass).where(LabelClass.active.is_(True)).order_by(LabelClass.order)).all()
        use = [c for c in classes if c.kind == "arac" or negatives == "sinif"]
        yolo_id = {c.id: i for i, c in enumerate(use)}
        neg_ids = {c.id for c in classes if c.kind == "arac_degil"}
        rows = s.execute(
            select(Annotation, TrainImage).join(TrainImage, Annotation.image_id == TrainImage.id)
            .where(Annotation.status == "kabul", Annotation.box_wrong.is_(False), TrainImage.excluded.is_(False),
                   # Arşiv karelerinde yalnızca izlenen tekne kutuludur; karedeki diğer tekneler kutusuz
                   # kalır ve tespit modeline "tekne değil" diye öğretilirdi. Bu kutular yalnızca
                   # sınıflandırıcı setine (export_classifier) girer.
                   Annotation.source != "arsiv")
        ).all()
        per_image: dict[int, list] = defaultdict(list)
        images: dict[int, TrainImage] = {}
        for ann, img in rows:
            images[img.id] = img
            per_image[img.id].append(ann)
        counts: Counter = Counter()
        for img_id, anns in per_image.items():
            img = images[img_id]
            split = img.split or split_of(img.sha256)
            img.split = split
            src = db.settings.media_dir / img.path
            if not src.exists():
                counts["eksik_dosya"] += 1
                continue
            (out / "images" / split).mkdir(parents=True, exist_ok=True)
            (out / "labels" / split).mkdir(parents=True, exist_ok=True)
            stem = f"{img.camera_id}_{img.sha256[:16]}"
            _link(src, out / "images" / split / f"{stem}.jpg")
            lines = []
            for a in anns:
                if a.class_id in neg_ids and negatives == "arka_plan":
                    counts["arka_plan"] += 1
                    continue
                cx, cy = (a.x1 + a.x2) / 2 / img.width, (a.y1 + a.y2) / 2 / img.height
                bw, bh = (a.x2 - a.x1) / img.width, (a.y2 - a.y1) / img.height
                lines.append(f"{yolo_id[a.class_id]} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")
                counts[f"{split}:{a.label.name}"] += 1
            (out / "labels" / split / f"{stem}.txt").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            counts[f"gorsel_{split}"] += 1
        class_map = {i: c.name for c, i in ((c, yolo_id[c.id]) for c in use)}
        out.mkdir(parents=True, exist_ok=True)
        (out / "data.yaml").write_text(
            f"path: {out.as_posix()}\ntrain: images/train\nval: images/val\ntest: images/test\n"
            + "names:\n" + "".join(f"  {i}: {n}\n" for i, n in class_map.items()), encoding="utf-8")
        rec = DatasetExport(name=name, created_by=username, path=out.as_posix(), class_map=class_map,
                            counts=dict(counts), params={"negatives": negatives})
        s.add(rec)
        s.commit()
        return {"name": name, "path": out.as_posix(), "counts": dict(counts), "classes": class_map}


def day_split(day: date, val: float = 0.15, test: float = 0.15) -> str:
    """Bölüm güne göre: aynı günün tüm kırpımları aynı bölüme düşer. Aynı teknenin ardışık kareleri
    hem eğitime hem doğrulamaya girip sonucu olduğundan iyi göstermesin diye."""
    return split_of(hashlib.sha256(day.isoformat().encode()).hexdigest(), val=val, test=test)


def crop_for_classifier(frame, box, pad: float = 0.15, max_side: int = 384):
    """Kutuyu her yandan %pad bağlamla kırpar; uzun kenarı max_side'a küçültür. Kutu çizilmez."""
    import cv2

    h, w = frame.shape[:2]
    x1, y1, x2, y2 = box
    px, py = (x2 - x1) * pad, (y2 - y1) * pad
    c = frame[max(0, int(y1 - py)):min(h, int(y2 + py)), max(0, int(x1 - px)):min(w, int(x2 + px))]
    if c.size == 0:
        return None
    k = max_side / max(c.shape[:2])
    return cv2.resize(c, (max(1, round(c.shape[1] * k)), max(1, round(c.shape[0] * k))),
                      interpolation=cv2.INTER_AREA) if k < 1 else c


def square_pad(img, fill: int = 114):
    """Kırpımı ortalayarak gri zeminle kareye tamamlar: sınıflandırıcı ortadan kare kestiğinde uzun-ince
    teknelerin (kano, SUP) uçları kaybolmasın. Ölçek değişmez, hiçbir yer kesilmez."""
    import numpy as np

    h, w = img.shape[:2]
    s = max(h, w)
    out = np.full((s, s, 3), fill, np.uint8)
    y, x = (s - h) // 2, (s - w) // 2
    out[y:y + h, x:x + w] = img
    return out


def export_classifier(db: Databases, username: str, name: str | None = None,
                      val: float = 0.15, test: float = 0.15) -> dict:
    """Tür sınıflandırıcı veri seti (YOLO-cls / ImageFolder biçimi):

    data/datasets/<ad>/{train,val,test}/<sınıf>/<kamera>_<kutu no>.jpg

    Kabul edilmiş, kutusu doğru tüm etiketler (geçiş soruları ve arşiv izleri) alınır. "Araç değil"
    sınıfları da ayrı sınıf olarak girer; model yanlış tespitleri (martı, yansıma) ayırmayı öğrenir.
    """
    import cv2
    import numpy as np

    name = name or datetime.now().strftime("sinif_%Y%m%d_%H%M%S")
    out = db.settings.dataset_dir / name
    if out.exists():
        raise FileExistsError(f"{out} zaten var")
    counts: Counter = Counter()
    days: dict[str, set] = defaultdict(set)
    with db.train() as s:
        rows = s.execute(
            select(Annotation, TrainImage).join(TrainImage, Annotation.image_id == TrainImage.id)
            .where(Annotation.status == "kabul", Annotation.box_wrong.is_(False), Annotation.class_id.is_not(None),
                   TrainImage.excluded.is_(False))
            .order_by(TrainImage.id)
        ).all()
        cache: tuple[int, object] | None = None
        for ann, img in rows:
            src = db.settings.media_dir / img.path
            if not src.is_file():
                counts["eksik_dosya"] += 1
                continue
            if cache is None or cache[0] != img.id:
                cache = (img.id, cv2.imdecode(np.fromfile(str(src), np.uint8), cv2.IMREAD_COLOR))
            crop = crop_for_classifier(cache[1], (ann.x1, ann.y1, ann.x2, ann.y2))
            if crop is None:
                counts["bos_kutu"] += 1
                continue
            day = img.captured_at.date()
            split = day_split(day, val, test)
            d = out / split / ann.label.name
            d.mkdir(parents=True, exist_ok=True)
            cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(str(d / f"{img.camera_id}_{ann.id}.jpg"))
            counts[f"{split}:{ann.label.name}"] += 1
            counts[split] += 1
            days[split].add(day.isoformat())
        class_map = {i: n for i, n in enumerate(sorted({a.label.name for a, _ in rows}))}
        params = {"tur": "siniflandirma", "val": val, "test": test,
                  "gunler": {k: sorted(v) for k, v in days.items()}}
        s.add(DatasetExport(name=name, created_by=username, path=out.as_posix(), class_map=class_map,
                            counts=dict(counts), params=params))
        s.commit()
    return {"name": name, "path": out.as_posix(), "counts": dict(counts), "gunler": params["gunler"]}
