"""Pipeline çalıştırmalarını (data/outputs/<kamera>_<zaman>/) veritabanına aktarır.

Görüntü aktarılmaz: veritabanına yalnızca kamera + saat + yön + çerçeve yazılır, görüntü gerektiğinde
kaynaktan saatle çekilir. Bu yüzden saatin kareyle birebir eşleşmesi gerekir. Eski çalıştırmalarda saat
saniyeye yuvarlanmıştı; kontrol görüntüsü (ya da kaydedilmiş kare) o anın birebir kopyası olduğundan,
kaynakta o saniyedeki kareler arasından ona en çok benzeyen bulunur ve saat saniye altına düzeltilir.
Kutu CSV'de varsa oradan, yoksa kontrol görüntüsündeki yeşil çerçeveden okunur.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import select

from .db import Databases
from .models import Camera, ProcessingRun
from .settings import ROOT
from .store import PassageStore


def green_box(img: np.ndarray):
    m = (img[:, :, 1] > 230) & (img[:, :, 0] < 40) & (img[:, :, 2] < 40)
    ys, xs = np.nonzero(m)
    if len(xs) < 20:
        return None
    rows = np.bincount(ys, minlength=img.shape[0])
    cols = np.bincount(xs, minlength=img.shape[1])
    r = np.nonzero(rows > 0.5 * rows.max())[0]
    c = np.nonzero(cols > 0.5 * cols.max())[0]
    return float(c.min()), float(r.min()), float(c.max()), float(r.max())


def matching_frame(cap, fps: float, t: float, snapshot: np.ndarray | None, span_s: float = 1.2):
    """Döner: (kare, karenin videodaki saniyesi)."""
    """Saat saniyeye yuvarlandığı için geçiş anı t..t+1 sn arasındadır. Kontrol görüntüsü o anın
    üzerine çizim yapılmış kopyası olduğundan, aralıktaki kareler içinden ona en çok benzeyen seçilir.
    Hızlı teknede 1 sn kayma 100+ piksel eder; kutu ile görüntü örtüşmezse eğitim verisi bozulur."""
    import cv2

    def small(img):
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (240, 135), interpolation=cv2.INTER_AREA).astype(np.float32)

    first = max(0, int((t - 0.2) * fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, first)
    if snapshot is None:
        ok, frame = cap.read()
        return (frame if ok else None), first / fps
    ref = small(snapshot)
    best, best_err, best_t = None, float("inf"), t
    for i in range(int(span_s * fps) + 2):
        ok, frame = cap.read()
        if not ok:
            break
        # Medyan fark: çizgiler ve yazılar gibi az sayıdaki çizimli pikselden etkilenmez.
        err = float(np.median(np.abs(small(frame) - ref)))
        if err < best_err:
            best, best_err, best_t = frame, err, (first + i) / fps
    return best, best_t


def _summary(run_dir: Path) -> dict:
    out = {}
    f = run_dir / "summary.txt"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                try:
                    out[k.strip()] = float(v) if "." in v else int(v)
                except ValueError:
                    out[k.strip()] = v.strip()
    return out


def import_run(db: Databases, run_dir: Path, camera_id: str | None = None, precise: bool = True) -> int:
    import cv2

    camera_id = camera_id or run_dir.name.split("_")[0]
    note = f"ice_aktarim:{run_dir.name}"
    with db.ops() as s:
        cam = s.get(Camera, camera_id)
        if cam is None:
            raise LookupError(f"Kamera yok: {camera_id}")
        if s.scalar(select(ProcessingRun.id).where(ProcessingRun.note == note)):
            print(f"{run_dir.name} daha önce aktarılmış, atlandı")
            return 0
        source, start = cam.source, cam.recording_start
    store = PassageStore(db)
    run_id = store.start_run(camera_id, source, "models/yolo11s.pt", {}, note=note)
    src = Path(source) if Path(source).is_absolute() else ROOT / source
    cap = cv2.VideoCapture(str(src))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    n = 0
    rows = list(csv.DictReader(open(run_dir / "events.csv", encoding="utf-8")))
    for r in sorted(rows, key=lambda r: r["timestamp"]):
        ts = datetime.fromisoformat(r["timestamp"])
        bbox = None
        if r.get("x1"):
            bbox = tuple(float(r[k]) for k in ("x1", "y1", "x2", "y2"))
        elif r.get("snapshot"):
            snap = cv2.imread(str(run_dir / r["snapshot"]))
            bbox = green_box(snap) if snap is not None else None
        # Saat saniyeye yuvarlanmışsa, kaydedilmiş kareyle (yoksa kontrol görüntüsüyle) eşleşen
        # karenin saatine düzelt: görüntü sonradan bu saatle kaynaktan çekilecek.
        if precise and start is not None and cap.isOpened() and ts.microsecond == 0:
            ref = None
            for col in ("frame", "snapshot"):
                if r.get(col) and (run_dir / r[col]).exists():
                    ref = cv2.imread(str(run_dir / r[col]))
                    break
            if ref is not None:
                _, t_exact = matching_frame(cap, fps, (ts - start).total_seconds(), ref)
                ts = start + timedelta(seconds=t_exact)
        store.add(camera_id, run_id, ts, r["direction"], r.get("vessel_class") or "bilinmiyor",
                  float(r["confidence"]) if r.get("confidence") else None,
                  int(r["track_id"]) if r.get("track_id") else None, bbox,
                  bool(int(r.get("stitched") or 0)), None, model="models/yolo11s.pt")
        n += 1
    cap.release()
    tracks = run_dir / "tracks.csv"
    if tracks.is_file():
        with open(tracks, encoding="utf-8") as tf:
            r = csv.reader(tf)
            next(r, None)
            chunk = []
            for row in r:
                chunk.append(row)
                if len(chunk) >= 5000:
                    store.add_tracks(camera_id, run_id, chunk)
                    chunk = []
            store.add_tracks(camera_id, run_id, chunk)
    store.end_run(run_id, _summary(run_dir))
    print(f"{run_dir.name}: {n} geçiş aktarıldı")
    return n


def replace_with_run(db: Databases, run_dir: Path, camera_id: str | None = None, window_s: float = 10.0,
                     precise: bool = True) -> dict:
    """Kameranın önceki pipeline kayıtlarını yeni bir çalıştırmayla değiştirir, kullanıcı cevaplarını korur.

    - Yeni çalıştırma aktarılır.
    - Önceki kayıtlardan kullanıcının cevapladıkları (doğrulandı / araç değil) yeni çalıştırmadaki
      aynı yönlü, en yakın (<= window_s sn) geçişe aktarılır; eğitim etiketleri de taşınır.
    - Eşi bulunamayan cevaplı kayıt silinmez (insan doğruladı: gerçek bir geçiş). "kaçırılmış" notuyla kalır.
    - Cevaplanmamış eski kayıtlar ve görüntüleri silinir. Elle eklenen geçişlere dokunulmaz.
    - Eski eğitim görüntülerinden etiketlenmiş olanlar korunur.
    """
    from sqlalchemy import delete

    from .models import Passage, TrackPoint, TrainImage

    camera_id = camera_id or run_dir.name.split("_")[0]
    with db.ops() as s:
        old_runs = [r for (r,) in s.execute(select(ProcessingRun.id).where(ProcessingRun.camera_id == camera_id))]
    n_new = import_run(db, run_dir, camera_id, precise=precise)
    with db.ops() as s:
        new_run = s.scalar(select(ProcessingRun.id).where(ProcessingRun.note == f"ice_aktarim:{run_dir.name}"))
        old = s.scalars(select(Passage).where(Passage.run_id.in_(old_runs))).all() if old_runs else []
        new = s.scalars(select(Passage).where(Passage.run_id == new_run)).all()
        taken: set[int] = set()
        moved = kept = removed = 0
        removed_ids: list[int] = []
        removed_files: list[str] = []
        transfers: list[tuple[int, int]] = []
        for o in sorted(old, key=lambda p: p.ts):
            if o.status in ("dogrulandi", "arac_degil"):
                cands = [n for n in new if n.id not in taken and n.system_direction == o.system_direction
                         and abs((n.ts - o.ts).total_seconds()) <= window_s]
                if cands:
                    n = min(cands, key=lambda c: abs((c.ts - o.ts).total_seconds()))
                    taken.add(n.id)
                    n.vessel_class, n.status, n.direction = o.vessel_class, o.status, o.direction
                    n.verified_by, n.verified_at, n.box_wrong = o.verified_by, o.verified_at, o.box_wrong
                    transfers.append((o.id, n.id))
                    removed_ids.append(o.id)
                    moved += 1
                else:
                    o.run_id = None  # çalıştırmadan bağımsız, doğrulanmış kayıt olarak kalır
                    kept += 1
            else:
                removed_ids.append(o.id)
                removed_files += [f for f in (o.frame_path, o.crop_path) if f]
                removed += 1
        s.commit()
        if removed_ids:
            s.execute(delete(Passage).where(Passage.id.in_(removed_ids)))
        if old_runs:  # eski çalıştırmanın iz kutuları yenisiyle değişir
            s.execute(delete(TrackPoint).where(TrackPoint.run_id.in_(old_runs)))
        for rid in old_runs:
            if not s.scalar(select(Passage.id).where(Passage.run_id == rid).limit(1)):
                s.execute(delete(ProcessingRun).where(ProcessingRun.id == rid))
        s.commit()
    # Eğitim verisi: etiketli eski kare (saklanan tek kare) yeni geçişe bağlanır; cevapsız eski
    # kareler (eski sürümün sakladığı) silinir.
    with db.train() as t:
        for old_id, new_id in transfers:
            for img in t.scalars(select(TrainImage).where(TrainImage.source_passage_id == old_id)):
                img.source_passage_id = new_id
        # Yeni geçişin saati ve çerçevesi daha doğru: etiketli kare o ana göre yeniden alınır.
        from .store import PassageStore
        store, refreshed = PassageStore(db), 0
        with db.ops() as s:
            fresh = {p.id: p for p in s.scalars(select(Passage).where(Passage.id.in_([n for _, n in transfers])))}
            for p in fresh.values():
                s.expunge(p)
        for _, new_id in transfers:
            if new_id in fresh and store.refresh_training_image(t, fresh[new_id]):
                refreshed += 1
        drop = [i for i in t.scalars(select(TrainImage).where(TrainImage.source_passage_id.in_(removed_ids)))
                if not any(a.status == "kabul" for a in i.annotations)] if removed_ids else []
        for i in drop:
            removed_files.append(i.path)
            t.delete(i)
        t.commit()
    for rel in set(removed_files):
        f = db.settings.media_dir / rel
        if f.is_file():
            f.unlink()
    return {"yeni": n_new, "cevap_aktarildi": moved, "eslesmeyen_cevapli_korundu": kept, "silinen_cevapsiz": removed,
            "kare_yenilendi": refreshed}


def purge_unlabeled_media(db: Databases) -> dict:
    """Ham görüntü saklamama kuralına geçiş: etiketlenmemiş geçişlerin diskteki kare ve kırpımlarını,
    onlara ait (etiketsiz) eğitim görüntülerini siler. Etiketli geçişlerin tek karesi kalır."""
    from .models import Passage, TrainImage

    media = db.settings.media_dir
    files, n_pass = set(), 0
    with db.ops() as s:
        for p in s.scalars(select(Passage).where((Passage.frame_path.is_not(None)) | (Passage.crop_path.is_not(None)))):
            if p.crop_path:
                files.add(p.crop_path)  # kırpım her zaman istenince üretilir
            if p.status not in ("dogrulandi", "arac_degil") and p.frame_path:
                files.add(p.frame_path)
            p.frame_path = p.crop_path = None
            n_pass += 1
        s.commit()
    keep, n_img = set(), 0
    with db.train() as t:
        for img in t.scalars(select(TrainImage)):
            if any(a.status == "kabul" for a in img.annotations):
                keep.add(img.path)
            else:
                files.add(img.path)
                t.delete(img)
                n_img += 1
        t.commit()
    deleted = 0
    for rel in files - keep:
        f = media / rel
        if f.is_file():
            f.unlink()
            deleted += 1
    return {"gecis": n_pass, "silinen_etiketsiz_egitim_goruntusu": n_img, "silinen_dosya": deleted,
            "kalan_etiketli_kare": len(keep)}
