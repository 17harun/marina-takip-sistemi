"""Veri saklama: her şey son `saklama_gun` (varsayılan 30) günle sınırlıdır (kullanıcı kararı 14.12.2026).

Günde bir kez panel sürecindeki işçi (bildirim.Worker) çalıştırır; elle: `liman-api saklama [--deneme]`.

1. Günlük özet (gunluk_ozet): bitmiş her gün için kamera, yön ve tür başına sayılan geçiş yeniden yazılır.
   Geçiş silinmeden önce o günün özeti mutlaka yazılmış olur; eski günlerin sayıları burada kalır.
2. Sınırdan eski kayıtlar silinir: geçişler, boş kalan çalıştırmalar, iz kutuları, kamera durum kaydı,
   denetim kaydı, bildirim geçmişi, biten kesintiler, süresi dolmuş oturumlar; eğitim veritabanında
   kareler (dosyasıyla), cevaplar, arşiv taramaları, dışa aktarım kayıtları.
3. Sınırdan eski dosyalar silinir: data/media/egitim, data/media/gecis (arşivsiz kaynakların geçiş kareleri),
   data/datasets, data/outputs, data/review,
   data/frames, data/egitim_calismalari. models/ ve data/videos'a dokunulmaz.

Sınır, bugünün yerel tarihinden `saklama_gun` gün öncesinin gece yarısıdır (bugün dahil 31 gün görünür).
"""

from __future__ import annotations

import logging
import shutil
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, func, select, update

from .models import (AuditLog, Annotation, ArchiveScan, CameraStatus, DailySummary, DatasetExport, NotifyMessage,
                     NotifyOutage, Passage, ProcessingRun, Review, TrackPoint, TrainImage, UserSession, now_utc)
from .store import COUNTED

log = logging.getLogger("liman.saklama")

BATCH = 1000
FILE_DIRS = ("datasets", "outputs", "review", "frames", "egitim_calismalari")   # data/ altında
DISK_MIN_GB = 10.0     # boş alan bunun altına inerse cihaz uyarısı alıcılarına günde bir mesaj


def today_local() -> date:
    return datetime.now().astimezone().date()


def oldest_day(keep_days: int, today: date | None = None) -> date:
    """Saklanan en eski gün (dahil)."""
    return (today or today_local()) - timedelta(days=keep_days)


def floor_local(settings=None) -> datetime:
    """Ekranlarda ve API'de gösterilen en eski an (yerel saat, saat dilimsiz): saklama sınırı.
    Silme işi henüz çalışmamış olsa da bundan eski kayıt hiçbir yerde görünmez."""
    from .settings import get_settings

    return cutoffs((settings or get_settings()).saklama_gun)[0]


def floor_utc(settings=None) -> datetime:
    return floor_local(settings).astimezone().astimezone(timezone.utc)


def cutoffs(keep_days: int, today: date | None = None) -> tuple[datetime, datetime]:
    """(yerel saat, saat dilimsiz) ve (UTC) sınır: bundan eski olan silinir."""
    local = datetime.combine(oldest_day(keep_days, today), datetime.min.time())
    return local, local.astimezone().astimezone(timezone.utc)


# ---------------------------------------------------------------- günlük özet

def write_summaries(s, today: date | None = None) -> int:
    """Geçişi olan bitmiş her günün özetini yeniden yazar (tekrar çalıştırılabilir). Yazılan gün sayısı."""
    today = today or today_local()
    first = s.scalar(select(func.min(Passage.ts)))
    if first is None:
        return 0
    day, n = first.date(), 0
    while day < today:
        a = datetime.combine(day, datetime.min.time())
        rows = s.execute(select(Passage.camera_id, Passage.direction, Passage.vessel_class, func.count())
                         .where(Passage.ts >= a, Passage.ts < a + timedelta(days=1), Passage.status.in_(COUNTED))
                         .group_by(Passage.camera_id, Passage.direction, Passage.vessel_class)).all()
        s.execute(delete(DailySummary).where(DailySummary.tarih == day))
        for cam, direction, vclass, cnt in rows:
            s.add(DailySummary(tarih=day, camera_id=cam, direction=direction,
                               vessel_class=vclass or "bilinmiyor", adet=int(cnt)))
        n += 1
        day += timedelta(days=1)
    s.flush()
    return n


# ---------------------------------------------------------------- veritabanı

def _count(s, stmt) -> int:
    return int(s.scalar(select(func.count()).select_from(stmt.subquery())) or 0)


def _batched(s, model, where, dry: bool) -> int:
    """`where` koşulundaki satırları bin satırlık partilerle siler. Deneme: yalnızca sayar."""
    if dry:
        return _count(s, select(model.id).where(*where))
    total = 0
    while True:
        ids = list(s.scalars(select(model.id).where(*where).limit(BATCH)))
        if not ids:
            return total
        s.execute(delete(model).where(model.id.in_(ids)))
        s.commit()
        total += len(ids)


def purge_ops(db, keep_days: int, dry: bool = False, today: date | None = None) -> dict:
    loc, utc = cutoffs(keep_days, today)
    out: dict[str, int] = {}
    with db.ops() as s:
        if not dry:
            out["ozet_gun"] = write_summaries(s, today)
            s.commit()
        out["gecis"] = _batched(s, Passage, [Passage.ts < loc], dry)
        out["iz_kutusu"] = _batched(s, TrackPoint, [TrackPoint.ts < loc], dry)
        used = select(Passage.run_id).where(Passage.run_id.is_not(None))
        if dry:   # silinecek geçişler sayılmadan önceki durum: yalnızca şu an geçişsiz olanlar
            used = used.where(Passage.ts >= loc)
        out["calistirma"] = _batched(s, ProcessingRun, [ProcessingRun.ended_at.is_not(None),
                                                        ProcessingRun.ended_at < utc, ProcessingRun.id.not_in(used)], dry)
        out["kamera_durum"] = _batched(s, CameraStatus, [CameraStatus.ts < utc], dry)
        out["denetim"] = _batched(s, AuditLog, [AuditLog.ts < utc], dry)
        out["bildirim"] = _batched(s, NotifyMessage, [NotifyMessage.created_at < utc], dry)
        out["kesinti"] = _batched(s, NotifyOutage, [NotifyOutage.ended_at.is_not(None), NotifyOutage.started_at < utc], dry)
        out["oturum"] = _batched(s, UserSession, [UserSession.expires_at < now_utc()], dry)
    return out


def purge_train(db, keep_days: int, dry: bool = False, today: date | None = None) -> dict:
    loc, utc = cutoffs(keep_days, today)
    media = Path(db.settings.media_dir)
    out = {"kare": 0, "kare_dosya": 0, "cevap": 0, "arsiv_tarama": 0, "disa_aktarim": 0}
    with db.train() as s:
        old = [TrainImage.captured_at < loc]
        if dry:
            out["kare"] = _count(s, select(TrainImage.id).where(*old))
        else:
            while True:
                imgs = list(s.execute(select(TrainImage.id, TrainImage.path).where(*old).limit(BATCH)))
                if not imgs:
                    break
                ids = [i for i, _ in imgs]
                ann = select(Annotation.id).where(Annotation.image_id.in_(ids))
                # Cevap geçmişi kutuya bağlı; kutu silinince cevap da silinmesin (kendi süresi dolunca gider).
                s.execute(update(Review).where(Review.annotation_id.in_(ann)).values(annotation_id=None))
                s.execute(delete(Annotation).where(Annotation.image_id.in_(ids)))
                s.execute(delete(TrainImage).where(TrainImage.id.in_(ids)))
                s.commit()
                out["kare"] += len(ids)
                for _, p in imgs:   # dosya, kayıt silindikten sonra (yarıda kesilirse sahipsiz dosya kalır, aşağıda süpürülür)
                    f = media / p
                    try:
                        if f.is_file():
                            f.unlink()
                            out["kare_dosya"] += 1
                    except OSError as e:
                        log.warning("kare silinemedi %s: %s", f, e)
        out["cevap"] = _batched(s, Review, [Review.answered_at < utc], dry)
        out["arsiv_tarama"] = _batched(s, ArchiveScan, [ArchiveScan.started_at < utc], dry)
        out["disa_aktarim"] = _batched(s, DatasetExport, [DatasetExport.created_at < utc], dry)
    return out


# ---------------------------------------------------------------- dosyalar

def _newest_mtime(p: Path) -> float:
    try:
        m = p.stat().st_mtime
        if p.is_dir():
            for f in p.rglob("*"):
                try:
                    m = max(m, f.stat().st_mtime)
                except OSError:
                    pass
        return m
    except OSError:
        return time.time()


def _size(p: Path) -> int:
    try:
        return p.stat().st_size if p.is_file() else sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    except OSError:
        return 0


def purge_files(settings, keep_days: int, dry: bool = False, today: date | None = None) -> dict:
    """Sınırdan eski dosyalar. Eğitim kareleri dosya dosya (değiştirilme zamanı), diğer klasörler üst düzey
    öğe öğe (içindeki en yeni dosyanın zamanı) silinir."""
    limit = cutoffs(keep_days, today)[0].timestamp()
    data, media = Path(settings.data_dir), Path(settings.media_dir)
    out = {"dosya": 0, "bayt": 0}

    def drop(p: Path) -> None:
        out["dosya"] += 1
        out["bayt"] += _size(p)
        if dry:
            return
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        except OSError as e:
            log.warning("silinemedi %s: %s", p, e)

    for egitim in (media / "egitim", media / "gecis"):   # gecis: arşivsiz kaynakların geçiş kareleri
        if not egitim.is_dir():
            continue
        for f in egitim.rglob("*"):
            try:
                if f.is_file() and f.stat().st_mtime < limit:
                    drop(f)
            except OSError:
                pass
        if not dry:   # boş kalan gün klasörleri
            for d in sorted((d for d in egitim.rglob("*") if d.is_dir()), key=lambda d: len(d.parts), reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass
    for name in FILE_DIRS:
        base = data / name
        if base.is_dir():
            for p in base.iterdir():
                if _newest_mtime(p) < limit:
                    drop(p)
    return out


# ---------------------------------------------------------------- hepsi

def run(db, dry: bool = False, today: date | None = None) -> dict:
    keep = db.settings.saklama_gun
    t0 = time.monotonic()
    res = {"saklama_gun": keep, "en_eski_gun": oldest_day(keep, today).isoformat(), "deneme": dry,
           "isletim": purge_ops(db, keep, dry, today), "egitim": purge_train(db, keep, dry, today),
           "dosyalar": purge_files(db.settings, keep, dry, today)}
    res["sure_sn"] = round(time.monotonic() - t0, 1)
    if not dry:
        log.info("saklama: %s", res)
    return res


# ---------------------------------------------------------------- disk uyarısı

def disk_check(db, min_gb: float = DISK_MIN_GB) -> float:
    """Veri klasörünün diskinde boş alan `min_gb` altındaysa cihaz uyarısı alıcılarına günde bir mesaj."""
    from .bildirim import ensure_defaults
    from .models import NotifyRecipient

    free_gb = shutil.disk_usage(db.settings.data_dir).free / 1e9
    if free_gb >= min_gb:
        return free_gb
    with db.ops() as s:
        st = ensure_defaults(s)
        if not st.device_enabled:
            return free_gb
        day = today_local().isoformat()
        text = (f"⚠️ Marina Takip Sistemi: diskte az yer kaldı ({free_gb:.1f} GB boş, sınır {min_gb:.0f} GB).\n"
                f"Sistem çalışmaya devam ediyor; yer açılmazsa kayıt durabilir.")
        for rc in s.scalars(select(NotifyRecipient).where(NotifyRecipient.id.in_(st.device_recipients or [-1]),
                                                         NotifyRecipient.active.is_(True))):
            key = f"disk:{day}:{rc.id}"
            if s.scalar(select(NotifyMessage.id).where(NotifyMessage.dedupe_key == key)) is None:
                s.add(NotifyMessage(kind="cihaz", dedupe_key=key, recipient_id=rc.id, recipient_name=rc.name,
                                    chat_id=rc.chat_id, text=text, meta={"olay": "disk", "bos_gb": round(free_gb, 1)}))
        s.commit()
    return free_gb
