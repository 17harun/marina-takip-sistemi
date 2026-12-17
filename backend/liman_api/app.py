"""HTTP sunucusu: arayüz (frontend/app) + /api uç noktaları + korumalı medya.

Çalıştırma:  .venv\\Scripts\\liman-api calistir     (varsayılan http://127.0.0.1:8780)
Yalnızca yerel ağdan erişilmesi gerekiyorsa LIMAN_HOST=0.0.0.0 ve önünde HTTPS ters vekil
(ör. Caddy/nginx) önerilir; çerezler o durumda LIMAN_SECURE_COOKIE=true ile gönderilmeli.
"""

from __future__ import annotations

import mimetypes
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update

from . import security, sources
from .db import get_databases
from .models import Annotation, AuditLog, Camera, LabelClass, Passage, TrainImage, User
from .security import audit, current_user, has, need
from .settings import ROOT, get_settings
from .store import COUNTED, PassageStore
from .suzgec import Suzgec

FRONTEND = ROOT / "frontend" / "app"


def _quiet_disconnects() -> None:
    """Windows'ta tarayıcı videoda ileri-geri atlarken yarım isteği keser; asyncio bunu
    ConnectionResetError olarak günlüğe yazar. Zararsızdır ama gerçek hataları gizler; yalnızca bu susturulur."""
    import asyncio

    loop = asyncio.get_running_loop()

    def handler(lp, ctx):
        if isinstance(ctx.get("exception"), (ConnectionResetError, ConnectionAbortedError)):
            return
        lp.default_exception_handler(ctx)

    loop.set_exception_handler(handler)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _quiet_disconnects()
    db = get_databases()
    db.create_all()
    db.seed_cameras_from_config()
    db.settings.media_dir.mkdir(parents=True, exist_ok=True)
    if os.environ.get("LIMAN_IZLE_ONYUKLE", "1") == "1" and "pytest" not in sys.modules:
        # İzlemedeki kutular için modeli arka planda yükle (ilk izleyici ~15 sn beklemesin).
        import threading

        from . import izle

        threading.Thread(target=lambda: izle.preload(), daemon=True, name="model-yukle").start()
    if os.environ.get("LIMAN_BILDIRIM", "1") == "1" and "pytest" not in sys.modules:
        from . import bildirim   # Telegram kuyruğu ve cihaz izleme (arka plan işçisi)

        bildirim.start_worker(db)
    yield


# API belgesi sayfaları kapalı: dışarıya uç nokta listesi sunulmaz.
app = FastAPI(title="Marina Takip Sistemi", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.middleware("http")(security.security_middleware)


class _ApiGZip:
    """/api/ JSON yanıtlarını (ör. Etiketler'in ~1 MB geçiş listesi ~10 kat küçülür) ve panelin metin
    dosyalarını (/static altındaki .js, .css, .svg; ~320 KB -> ~80 KB) sıkıştırır (önbellek süresi: security.py).
    Görüntü uçları (zaten JPEG/WebP) ve canlı akışlar (/canli, /izle: bekletilmeden aktarılmalı) dokunulmadan geçer."""

    def __init__(self, app_):
        from starlette.middleware.gzip import GZipMiddleware

        self.app, self.gz = app_, GZipMiddleware(app_, minimum_size=2048)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if path.startswith("/api/") and "/goruntu" not in path and not path.endswith("/kare"):
            return await self.gz(scope, receive, send)
        if path.startswith("/static/") and path.endswith((".js", ".css", ".svg")):
            return await self.gz(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(_ApiGZip)

from . import bildirim_api, kamera_api  # noqa: E402

# Arşiv izleri uçları ve eğitim seti dışa aktarımı 14.12.2026 kaldırıldı (eğitim verisi toplanmıyor).
bildirim_api.register(app)
kamera_api.register(app)   # kamera ekleme, çizgiler, kaldırma (Yönetim > Kameralar)


def store() -> PassageStore:
    return PassageStore(get_databases())


# ================================================================== oturum

class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


def user_out(u: User) -> dict:
    return {"username": u.username, "full_name": u.full_name, "role": u.role,
            "must_change_password": bool(u.must_change_password), "weak_password": bool(u.weak_password)}


@app.post("/api/giris")
def api_login(body: LoginIn, request: Request, response: Response):
    u = security.login(request, response, body.username, body.password)
    return {**user_out(u), "izinler": security.user_perms(u)}


@app.post("/api/cikis")
def api_logout(request: Request, response: Response):
    security.logout(request, response)
    return {"ok": True}


@app.get("/api/ben")
def api_me(user: User = Depends(current_user)):
    from .security import ALWAYS, PERM_INFO, PERMISSIONS

    from .saklama import floor_local

    return {**user_out(user), "izinler": security.user_perms(user), "izin_adlari": PERMISSIONS,
            "saklama_gun": get_settings().saklama_gun, "en_eski_gun": floor_local().date().isoformat(),
            "izin_bilgisi": [{"kod": k, "grup": g, "ad": t, "aciklama": d, "gerektirir": list(r), "sabit": k in ALWAYS}
                             for k, g, t, d, r in PERM_INFO]}


class PasswordIn(BaseModel):
    current: str = Field(min_length=1, max_length=256)
    new: str = Field(min_length=1, max_length=256)


@app.post("/api/parola")
def api_change_password(body: PasswordIn, request: Request, user: User = Depends(current_user)):
    security.change_password(request, user, body.current, body.new)
    return {"ok": True}


# ============================================================ ana sayfa özeti

@app.get("/api/ozet")
def api_summary(f: Suzgec = Depends(), gun: Optional[date] = None, user: User = Depends(need("panel"))):
    """Ortak süzgeçle (kamera, tür, yön, tarih-saat, gün içi saat) sayılar. Süzgeç yoksa tüm kayıtlar.
    gun: eski kullanım (tek gün); baslangic/bitis verilmemişse o günün aralığı olur."""
    db = get_databases()
    if gun and not (f.baslangic or f.bitis):
        f.baslangic = datetime.combine(gun, datetime.min.time())
        f.bitis = f.baslangic + timedelta(days=1)
    with db.ops() as s:
        days = [str(d) for (d,) in s.execute(select(func.date(Passage.ts)).distinct().order_by(func.date(Passage.ts).desc()).limit(366))]
        cams = s.scalars(f.cameras(select(Camera).where(Camera.active.is_(True)), Camera.id).order_by(Camera.id)).all()
        # Sayımlar veritabanında gruplanır (kamera, yön, saat, tür); tüm satırlar Python'a taşınmaz.
        hour = func.extract("hour", Passage.ts)
        q = f.passages(select(Passage.camera_id, Passage.direction, hour.label("h"), Passage.vessel_class,
                              func.count().label("n")).where(Passage.status.in_(COUNTED)))
        groups = s.execute(q.group_by(Passage.camera_id, Passage.direction, hour, Passage.vessel_class)).all()
        pending = dict(s.execute(f.passages(select(Passage.camera_id, func.count()).where(Passage.status == "soru"),
                                            with_type=False).group_by(Passage.camera_id)).all())
        last = {c.id: s.scalar(select(Passage.ts).where(Passage.camera_id == c.id, Passage.status.in_(COUNTED))
                               .order_by(Passage.ts.desc()).limit(1)) for c in cams}
    empty = lambda: {"entry": 0, "exit": 0, "hourly": [[0, 0] for _ in range(24)],  # noqa: E731
                     "by_type": {}, "hourly_type": [{} for _ in range(24)]}
    stats: dict[str, dict] = {}
    for g in groups:
        st = stats.setdefault(g.camera_id, empty())
        k, t, h, n = 0 if g.direction == "entry" else 1, g.vessel_class or "bilinmiyor", int(g.h), g.n
        st["entry" if k == 0 else "exit"] += n
        st["hourly"][h][k] += n
        st["by_type"].setdefault(t, [0, 0])[k] += n  # tür -> [giriş, çıkış]
        st["hourly_type"][h].setdefault(t, [0, 0])[k] += n  # saat -> tür -> [giriş, çıkış]
    can_live = has(user, "canli")
    out = []
    for c in cams:
        out.append({"id": c.id, "name": c.name, **(stats.get(c.id) or empty()), "pending": pending.get(c.id, 0),
                    "last": last[c.id].isoformat() if last[c.id] else None,
                    "thumb": f"/api/kameralar/{c.id}/kare" if can_live else None})
    return {"day": str(gun) if gun else None, "days": days, "cameras": out, "pending_total": sum(pending.values()),
            "range": [f.baslangic.isoformat() if f.baslangic else None, f.bitis.isoformat() if f.bitis else None]}


# =================================================================== kameralar

def camera_out(c: Camera) -> dict:
    src = sources.source_for(c)
    return {"id": c.id, "name": c.name, "location": c.location or "", "entry_order": c.entry_order,
            "line_a": c.line_a, "line_b": c.line_b,
            "source_kind": src.kind, "playback": bool(src.can_playback and src.playback_file()),
            "clock_offset_s": c.clock_offset_s or 0.0,
            "roi": c.roi, "width": c.frame_width, "height": c.frame_height,
            # Kör bölgeler: bu alanlardaki tespitler takipçiye verilmez (iskele, ön plan...).
            "blind_zones": c.ignore_zones or [],
            "recording_start": c.recording_start.isoformat() if c.recording_start else None,
            "live": c.source.lower().startswith(("rtsp://", "http")), "video": f"/video/{c.id}",
            # Canlı görüntü (MJPEG): kaynak kayıt cihazıysa sunucu aktarır.
            "live_url": f"/canli/{c.id}" if src.has_live else None,
            # Kayıt cihazı arşivi: geçmiş kare, arşiv oynatma ve tarama (doğrudan RTSP'de yok).
            "has_live": bool(src.has_live), "has_archive": bool(src.has_archive),
            # Görüntü kaynağının ekranda gösterilen adı (kaynak adresi/parolası gönderilmez).
            "source_title": src.title,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None, "updated_by": c.updated_by}


@app.get("/api/kameralar")
def api_cameras(user: User = Depends(need("panel"))):
    with get_databases().ops() as s:
        return [camera_out(c) for c in s.scalars(select(Camera).where(Camera.active.is_(True)).order_by(Camera.id))]


# Kamera ekleme, sayım çizgileri, kör bölgeler ve kaldırma: kamera_api.py (Yönetim > Kameralar).


@app.get("/api/kameralar/{cam_id}/kare")
def api_camera_frame(cam_id: str, an: Literal["otomatik", "simdi", "son"] = "otomatik",
                     genislik: int = Query(640, ge=320, le=1920), user: User = Depends(need("canli"))):
    """Kameranın bir karesi (diske yazılmaz).
    simdi: kayıt cihazındaki en yeni kare (~20 sn önce); son: son geçiş anı;
    otomatik: kayıt cihazı bağlıysa şimdi, değilse son geçiş."""
    with get_databases().ops() as s:
        c = s.get(Camera, cam_id)
        ts = s.scalar(select(Passage.ts).where(Passage.camera_id == cam_id, Passage.x1.is_not(None))
                      .order_by(Passage.ts.desc()).limit(1))
        if c is None:
            raise HTTPException(404, "Kamera yok")
        s.expunge(c)
    tries = []
    if an != "son" and sources.source_for(c).has_archive:
        now = datetime.now() - timedelta(seconds=20)
        tries.append(now.replace(second=now.second // 10 * 10, microsecond=0))  # 10 sn'lik önbellek adımı
    if an != "simdi" and ts is not None:
        tries.append(ts)
    err = "Görüntü yok"
    for t in tries:
        try:
            data = sources.jpeg(c, t, width=genislik)
            return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=10"})
        except sources.FrameUnavailable as e:
            err = str(e)
    raise HTTPException(404, err)


class OffsetIn(BaseModel):
    offset_s: float = Field(ge=-3600, le=3600)


@app.put("/api/kameralar/{cam_id}/saat-farki")
def api_set_clock_offset(cam_id: str, body: OffsetIn, request: Request, user: User = Depends(need("kamera"))):
    """Kayıt cihazı saati - bizim saat (sn). Etiketler saatle eşleştiği için görüntü bu kadar kaydırılarak alınır."""
    with get_databases().ops() as s:
        c = s.get(Camera, cam_id)
        if c is None:
            raise HTTPException(404, "Kamera yok")
        old = c.clock_offset_s or 0.0
        c.clock_offset_s, c.updated_by, c.updated_at = body.offset_s, user.username, datetime.now().astimezone()
        s.commit()
        out = camera_out(c)
    audit(user, request, "saat_farki_degisti", "kamera", cam_id, {"onceki": old, "yeni": body.offset_s})
    return out


@app.get("/api/kameralar/{cam_id}/izler")
def api_tracks(cam_id: str, baslangic: datetime, sure: float = Query(120, gt=0, le=600),
               user: User = Depends(need("kayit"))):
    """İzleme ekranı için iz kutuları: [baslangic, baslangic+sure) aralığında, saniyede ~5.
    points: [sn (baslangıca göre), iz no, x1, y1, x2, y2]; passages: o izlere ait geçişler."""
    from .models import TrackPoint

    lo = baslangic.replace(tzinfo=None)
    hi = lo + timedelta(seconds=sure)
    with get_databases().ops() as s:
        rows = s.execute(select(TrackPoint.ts, TrackPoint.track_id, TrackPoint.x1, TrackPoint.y1, TrackPoint.x2,
                                TrackPoint.y2).where(TrackPoint.camera_id == cam_id, TrackPoint.ts >= lo,
                                                     TrackPoint.ts < hi).order_by(TrackPoint.ts)).all()
        ids = {r.track_id for r in rows}
        ps = s.scalars(select(Passage).where(Passage.camera_id == cam_id, Passage.track_id.in_(ids),
                                             Passage.ts >= lo - timedelta(minutes=5),
                                             Passage.ts < hi + timedelta(minutes=5))).all() if ids else []
        passages = {str(p.track_id): {"id": p.id, "type": p.vessel_class, "direction": p.direction,
                                      "status": p.status} for p in ps}
    return {"start": lo.isoformat(), "points": [[round((r.ts - lo).total_seconds(), 2), r.track_id, r.x1, r.y1,
                                                  r.x2, r.y2] for r in rows], "passages": passages}


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@app.put("/api/kameralar/{cam_id}/ad")
def api_rename_camera(cam_id: str, body: NameIn, request: Request, user: User = Depends(need("kamera"))):
    """Kameranın ekranda görünen adı. Kimlik (kamera1) değişmez; kayıtlar kimliğe bağlıdır."""
    name = " ".join(body.name.split())
    if not name or any(ord(ch) < 32 for ch in name):
        raise HTTPException(422, "Geçerli bir ad yazın")
    with get_databases().ops() as s:
        c = s.get(Camera, cam_id)
        if c is None:
            raise HTTPException(404, "Kamera yok")
        if s.scalar(select(Camera.id).where(func.lower(Camera.name) == name.lower(), Camera.id != cam_id)):
            raise HTTPException(409, "Bu ad başka bir kamerada kullanılıyor")
        old = c.name
        c.name, c.updated_by, c.updated_at = name, user.username, datetime.now().astimezone()
        s.commit()
        out = camera_out(c)
    audit(user, request, "kamera_adi_degisti", "kamera", cam_id, {"onceki": old, "yeni": name})
    return out


# ==================================================================== geçişler

def passage_out(p: Passage, images: bool = True) -> dict:
    """images=False: kullanıcının "Kayıt izleme" izni yoksa görüntü adresleri verilmez (img_denied)."""
    has_img = images and p.x1 is not None and not p.image_deleted
    return {"id": p.id, "camera": p.camera_id, "ts": p.ts.isoformat(), "direction": p.direction,
            "system_direction": p.system_direction, "type": p.vessel_class, "system_type": p.system_class,
            "system_type_conf": p.system_class_conf,
            "confidence": round(p.confidence, 2) if p.confidence is not None else None, "status": p.status,
            # Kullanıcının doğruladığı kayıt kesindir; sistemin güveni yalnızca kendi kararları için anlamlıdır.
            "certain": p.status in ("dogrulandi", "arac_degil", "elle"),
            "stitched": p.stitched, "box_wrong": p.box_wrong, "verified_by": p.verified_by,
            "bbox": [p.x1, p.y1, p.x2, p.y2] if p.x1 is not None else None,
            # Görüntü kaynaktan istenince çekilir (kayıt cihazı ya da dosya); diskte geçiş görüntüsü tutulmaz.
            # Kullanıcının bozuk diye sildiği görüntü gösterilmez.
            "image_deleted": bool(p.image_deleted),
            "img": f"/api/gecisler/{p.id}/goruntu?tur=tam" if has_img else None,
            "crop": f"/api/gecisler/{p.id}/goruntu?tur=kirp" if has_img else None,
            "img_denied": p.x1 is not None and not p.image_deleted and not images}


@app.get("/api/gecisler")
def api_passages(f: Suzgec = Depends(), durum: Optional[str] = None, limit: int = Query(1000, le=5000),
                 yeni: bool = False, user: User = Depends(need("panel"))):
    q = f.passages(select(Passage))
    if durum:
        q = q.where(Passage.status == durum)
    with get_databases().ops() as s:
        # yeni=1: en yeni kayıtlar önce (ana sayfa listesi); varsayılan zaman sırası.
        img = has(user, "kayit")
        return [passage_out(p, img) for p in s.scalars(q.order_by(Passage.ts.desc() if yeni else Passage.ts).limit(limit))]


@app.get("/api/sorular/sonraki")
def api_next_question(f: Suzgec = Depends(), atla: list[int] = Query(default=[]),
                      durum: Literal["soru", "otomatik"] = "soru", user: User = Depends(need("dogrulama"))):
    """Sıradaki kayıt. durum=soru: cevap bekleyenler; durum=otomatik: sistemin sormadan saydıkları (isteğe bağlı
    kontrol; cevaplanınca doğrulanmış olur). Görüntüsü silinmiş kayıt gösterilmez."""
    # Soru bekleyen kaydın türü sistemin tahminidir; tür süzgeci o tahmine uygulanır.
    q = f.passages(select(Passage).where(Passage.status == durum, Passage.image_deleted.is_not(True)))
    with get_databases().ops() as s:
        # Kayıt cihazının arşivinden silinmiş (görüntüsü artık alınamayan) geçişler gösterilmez.
        expired = []
        for c in s.scalars(select(Camera)):
            start = sources.archive_start(c)
            if start is not None:
                expired.append((Passage.camera_id == c.id) & (Passage.ts < start))
        n_expired = 0
        if expired:
            old = or_(*expired)
            n_expired = s.scalar(select(func.count()).select_from(q.where(old).subquery()))
            q = q.where(~old)
        if atla:
            q = q.where(Passage.id.not_in(atla[:500]))
        total = s.scalar(select(func.count()).select_from(q.subquery()))
        # Önce birleştirilmiş izler ve en düşük güvenliler.
        p = s.scalar(q.order_by(Passage.stitched.desc(), Passage.confidence.asc().nulls_first(), Passage.ts).limit(1))
        return {"remaining": total, "expired": n_expired, "passage": passage_out(p, has(user, "kayit")) if p else None}


@app.get("/api/gecisler/{pid}/goruntu")
def api_passage_image(pid: int, tur: Literal["tam", "kirp"] = "kirp", user: User = Depends(need("kayit"))):
    """Geçiş anının görüntüsü. Etiketlenmiş geçişin saklanan tek karesi varsa ondan üretilir (diskten,
    ~20 ms; kayıt cihazından kare almak ağ + H.265 çözme ile 1-2,5 sn sürüyordu). Saklı kare yoksa kayıt
    cihazından alınır. Saklı kare, geçişin saati/çerçevesi düzeltilince yenilenir (refresh_training_image).
    Sonuç yalnızca bellekte tutulur."""
    import cv2
    import numpy as np

    from .models import TrainImage

    with get_databases().ops() as s:
        p = s.get(Passage, pid)
        if p is None or p.x1 is None:
            raise HTTPException(404, "Görüntü yok")
        if p.image_deleted:
            raise HTTPException(404, "Görüntü silindi")
        c = s.get(Camera, p.camera_id)
        s.expunge(c)
        box = (p.x1, p.y1, p.x2, p.y2) if tur == "kirp" else None
        ts, labeled = p.ts, p.status in ("dogrulandi", "arac_degil")
    headers = {"Cache-Control": "private, max-age=600"}
    stored = None
    if labeled:   # yalnızca etiketlenmiş geçişin saklı karesi olur; diğerlerinde eğitim DB'sine hiç sorulmaz
        with get_databases().train() as t:
            rel = t.scalar(select(TrainImage.path).where(TrainImage.source_passage_id == pid))
        f = get_databases().settings.media_dir / rel if rel else None
        stored = f if f and f.is_file() else None
    if stored is not None:
        key = ("sakli", stored.name, box, 960)
        data = sources._jpegs.get(key)
        if data is None:
            frame = cv2.imdecode(np.fromfile(str(stored), np.uint8), cv2.IMREAD_COLOR)
            img = sources.crop_box(frame, box) if box else cv2.resize(frame, (960, round(frame.shape[0] * 960 / frame.shape[1])))
            data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()
            sources._jpegs.put(key, data)
        return Response(data, media_type="image/jpeg", headers=headers)
    try:
        data = sources.jpeg(c, ts, box=box, width=960)
    except sources.FrameUnavailable as e:
        raise HTTPException(404, str(e))
    return Response(data, media_type="image/jpeg", headers=headers)


@app.delete("/api/gecisler/{pid}/goruntu")
def api_delete_passage_image(pid: int, request: Request, user: User = Depends(need("goruntu_silme"))):
    """Bozuk görüntüyü siler (panelde onaylandıktan sonra çağrılır). Geçiş sayımda kalır.
    Soru bekleyen kayıtta doğrulama, onaylanmış kayıtta kayıt düzeltme yetkisi gerekir (cevapla aynı kural)."""
    with get_databases().ops() as s:
        cur = s.get(Passage, pid)
        if cur is None:
            raise HTTPException(404, "Geçiş yok")
        if cur.status != "soru" and not has(user, "duzeltme"):
            raise HTTPException(403, "Onaylanmış kaydı değiştirmek için yetkiniz yok (Kayıt düzeltme)")
    res = store().delete_image(pid)
    audit(user, request, "goruntu_silindi", "gecis", pid, res)
    with get_databases().ops() as s:
        return passage_out(s.get(Passage, pid), has(user, "kayit"))


class AnswerIn(BaseModel):
    answer: str = Field(min_length=2, max_length=32)


@app.post("/api/gecisler/{pid}/cevap")
def api_answer(pid: int, body: AnswerIn, user: User = Depends(need("dogrulama"))):
    with get_databases().ops() as s:
        cur = s.get(Passage, pid)
        if cur is not None and cur.status != "soru" and not has(user, "duzeltme"):
            raise HTTPException(403, "Onaylanmış kaydı değiştirmek için yetkiniz yok (Kayıt düzeltme)")
    try:
        p = store().answer(pid, body.answer, user.username)
        return {**passage_out(p, has(user, "kayit")), "image_saved": getattr(p, "image_saved", None),
                "image_skipped": getattr(p, "image_skipped", None)}
    except LookupError:
        raise HTTPException(404, "Geçiş yok")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/gecisler/{pid}/geri-al")
def api_undo(pid: int, user: User = Depends(need("dogrulama"))):
    try:
        return passage_out(store().undo(pid, user.username, can_fix=has(user, "duzeltme")), has(user, "kayit"))
    except LookupError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))


class ManualIn(BaseModel):
    camera: str = Field(max_length=32)
    ts: datetime
    direction: Literal["entry", "exit"]
    type: str = Field(max_length=32)


@app.post("/api/gecisler")
def api_add_manual(body: ManualIn, request: Request, user: User = Depends(need("elle_ekleme"))):
    with get_databases().ops() as s:
        if s.get(Camera, body.camera) is None:
            raise HTTPException(404, "Kamera yok")
    with get_databases().train() as t:
        if not t.scalar(select(LabelClass.id).where(LabelClass.name == body.type, LabelClass.kind == "arac")):
            raise HTTPException(422, "Bilinmeyen tür")
    pid = store().add_manual(body.camera, body.ts.replace(tzinfo=None), body.direction, body.type, user.username)
    audit(user, request, "elle_gecis", "gecis", pid)
    with get_databases().ops() as s:
        return passage_out(s.get(Passage, pid), has(user, "kayit"))


# =============================================================== eğitim verisi

@app.get("/api/siniflar")
def api_classes(user: User = Depends(need("panel"))):
    with get_databases().train() as s:
        return [{"name": c.name, "title": c.title, "kind": c.kind, "key": c.key}
                for c in s.scalars(select(LabelClass).where(LabelClass.active.is_(True)).order_by(LabelClass.order))]


@app.get("/api/dogruluk")
def api_accuracy(f: Suzgec = Depends(), user: User = Depends(need("panel"))):
    """Kullanıcı cevaplarından çıkan doğruluk bilgisi (ortak süzgeçle). Kaçırılan geçiş oranı yalnızca elle
    eklenen geçişlerden ve referans listeden bilinebilir; burada ölçülmüş olan ile ölçülmemiş olan ayrı verilir."""
    from sqlalchemy import case

    # Sayımlar veritabanında yapılır (tüm satırlar Python'a taşınmaz).
    fixed = func.sum(case((Passage.direction.is_distinct_from(Passage.system_direction), 1), else_=0))
    # Tür önerisinin sahadaki doğruluğu: önerisi olan ve kullanıcının kontrol ettiği geçişler. Kamera ekranındaki
    # güven dilimleriyle (store.type_calibration) aynı tanım: başka tür ya da "araç değil" cevabı yanlış sayılır.
    right = func.sum(case(((Passage.status == "dogrulandi") & (Passage.system_class == Passage.vessel_class), 1), else_=0))
    with get_databases().ops() as s:
        per = {st: (n, fx or 0) for st, n, fx in s.execute(
            f.passages(select(Passage.status, func.count(), fixed), with_type=False).group_by(Passage.status))}
        checked, correct = s.execute(f.passages(
            select(func.count(), right).where(Passage.status.in_(("dogrulandi", "arac_degil")),
                                              Passage.system_class_conf.is_not(None),
                                              Passage.system_class.not_in(("", "bilinmiyor"))), with_type=False)).one()
    n = lambda st: per.get(st, (0, 0))[0]  # noqa: E731
    vessel, not_vessel = n("dogrulandi"), n("arac_degil")
    return {
        "total": sum(c for st, (c, _) in per.items() if st != "elle"),
        "answered": vessel + not_vessel,
        "vessel": vessel,
        "not_vessel": not_vessel,
        "direction_fixed": per.get("dogrulandi", (0, 0))[1],
        "manual_added": n("elle"),  # sistemin kaçırdığı, elle eklenen
        "pending": n("soru"),
        "type_checked": int(checked or 0),
        "type_correct": int(correct or 0),
        "type_calibration": _type_calibration(),
    }


def _type_calibration() -> list[dict]:
    """Tür önerisinin güven dilimleri ve sahadaki doğruluğu (bkz. store.type_calibration)."""
    from .store import type_calibration

    return type_calibration(get_databases())


@app.get("/api/egitim/ozet")
def api_training_summary(f: Suzgec = Depends(), user: User = Depends(need("panel"))):
    """Eğitim verisi sayıları (ortak süzgeç: kamera, tarih-saat, gün içi saat ve tür)."""
    def img(q):
        return f.time(f.cameras(q, TrainImage.camera_id), TrainImage.captured_at)

    with get_databases().train() as s:
        q = (select(LabelClass.name, func.count(Annotation.id)).join(Annotation, Annotation.class_id == LabelClass.id)
             .join(TrainImage, Annotation.image_id == TrainImage.id)
             .where(Annotation.status == "kabul", Annotation.box_wrong.is_(False)))
        if f.tur:
            q = q.where(LabelClass.name.in_(f.tur))
        per = dict(s.execute(img(q).group_by(LabelClass.name)).all())
        with get_databases().ops() as o:
            pending = o.scalar(f.passages(select(func.count(Passage.id)).where(Passage.status == "soru"),
                                          with_type=False))
        return {"images": s.scalar(img(select(func.count(TrainImage.id)))),
                "proposed": pending,  # cevap bekleyen geçiş (görüntüsü kayıt cihazında)
                "accepted": sum(per.values()),
                "box_wrong": s.scalar(img(select(func.count(Annotation.id)).join(TrainImage, Annotation.image_id == TrainImage.id)
                                          .where(Annotation.box_wrong.is_(True)))),
                "per_class": per}


# ================================================================= kullanıcılar

PermCode = Literal["panel", "canli", "kayit", "dogrulama", "duzeltme", "elle_ekleme", "goruntu_silme",
                   "veri", "sayim", "kamera", "kullanici", "denetim", "bildirim"]


class UserIn(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,64}$")
    full_name: str = Field(default="", max_length=128)
    password: str = Field(min_length=10, max_length=256)
    permissions: list[PermCode] = Field(default_factory=list, max_length=32)


class UserPatch(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=128)
    active: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=10, max_length=256)
    permissions: Optional[list[PermCode]] = Field(default=None, max_length=32)


@app.get("/api/kullanicilar")
def api_users(user: User = Depends(need("kullanici"))):
    with get_databases().ops() as s:
        return [{**user_out(u), "izinler": security.user_perms(u), "active": u.active,
                 "last_login": u.last_login.isoformat() if u.last_login else None}
                for u in s.scalars(select(User).order_by(User.username))]


@app.post("/api/kullanicilar")
def api_add_user(body: UserIn, request: Request, user: User = Depends(need("kullanici"))):
    with get_databases().ops() as s:
        if s.scalar(select(User.id).where(User.username == body.username)):
            raise HTTPException(409, "Bu kullanıcı adı var")
        try:
            pw = security.hash_password(body.password, body.username)
        except ValueError as e:
            raise HTTPException(422, str(e))
        # Yöneticinin belirlediği parola geçicidir: kullanıcı ilk girişte kendi parolasını seçer.
        # Parola argon2id özeti olarak saklanır (security.hash_password); düz metin tutulmaz.
        perms = security.normalize_perms(body.permissions)
        s.add(User(username=body.username, full_name=body.full_name.strip(), role="ozel", permissions=perms,
                   password_hash=pw, must_change_password=True))
        s.commit()
    audit(user, request, "kullanici_eklendi", "kullanici", body.username, {"izinler": perms})
    return {"ok": True}


@app.patch("/api/kullanicilar/{username}")
def api_patch_user(username: str, body: UserPatch, request: Request, user: User = Depends(need("kullanici"))):
    with get_databases().ops() as s:
        u = s.scalar(select(User).where(User.username == username))
        if u is None:
            raise HTTPException(404, "Kullanıcı yok")
        perms = security.normalize_perms(body.permissions) if body.permissions is not None else None
        if u.username == user.username and ((perms is not None and "kullanici" not in perms) or body.active is False):
            raise HTTPException(422, "Kendi kullanıcı yönetimi izninizi kaldıramaz, kendinizi kapatamazsınız")
        if perms is not None:
            u.permissions = perms
        if body.full_name is not None:
            u.full_name = body.full_name.strip()
        if body.active is not None:
            u.active = body.active
        if body.password:
            try:
                u.password_hash = security.hash_password(body.password, u.username)
            except ValueError as e:
                raise HTTPException(422, str(e))
            u.must_change_password = True
        if body.active is False or body.password:
            from .models import UserSession
            s.execute(update(UserSession).where(UserSession.user_id == u.id).values(expires_at=datetime(2000, 1, 1)))
        s.commit()
    audit(user, request, "kullanici_degisti", "kullanici", username,
          {**{k: v for k, v in body.model_dump().items() if v is not None and k not in ("password", "permissions")},
           **({"izinler": perms} if perms is not None else {}), **({"parola": "sifirlandi"} if body.password else {})})
    return {"ok": True}


@app.delete("/api/kullanicilar/{username}")
def api_delete_user(username: str, request: Request, user: User = Depends(need("kullanici"))):
    """Kullanıcıyı siler (geri alınamaz). Oturumları da silinir. Geçmiş kayıtlar (denetim kaydı, verdiği
    cevaplar) kullanıcı adıyla kalır. Kişi kendini silemez."""
    from .models import UserSession

    with get_databases().ops() as s:
        u = s.scalar(select(User).where(User.username == username))
        if u is None:
            raise HTTPException(404, "Kullanıcı yok")
        if u.username == user.username:
            raise HTTPException(422, "Kendinizi silemezsiniz")
        s.execute(delete(UserSession).where(UserSession.user_id == u.id))
        s.delete(u)
        s.commit()
    audit(user, request, "kullanici_silindi", "kullanici", username)
    return {"ok": True}


@app.get("/api/denetim")
def api_audit(limit: int = Query(200, le=1000), baslangic: Optional[datetime] = None, bitis: Optional[datetime] = None,
              kullanici: Optional[str] = Query(None, max_length=64), kamera: list[str] = Query(default=[]),
              user: User = Depends(need("denetim"))):
    """Denetim kaydı; baslangic/bitis yerel saat (kayıt UTC tutulur, burada çevrilir)."""
    from datetime import timezone

    q = select(AuditLog)
    to_utc = lambda d: (d if d.tzinfo else d.astimezone()).astimezone(timezone.utc)  # noqa: E731
    from .saklama import floor_utc

    q = q.where(AuditLog.ts >= floor_utc())   # saklama sınırı (30 gün)
    if baslangic:
        q = q.where(AuditLog.ts >= to_utc(baslangic))
    if bitis:
        q = q.where(AuditLog.ts < to_utc(bitis))
    if kullanici:
        q = q.where(AuditLog.username == kullanici)
    if kamera:
        q = q.where(AuditLog.entity == "kamera", AuditLog.entity_id.in_(kamera[:20]))
    with get_databases().ops() as s:
        return [{"ts": a.ts.isoformat(), "user": a.username, "action": a.action, "entity": a.entity,
                 "entity_id": a.entity_id, "detail": a.detail, "ip": a.ip}
                for a in s.scalars(q.order_by(AuditLog.id.desc()).limit(limit))]


# ============================================================= medya ve video

def _safe(base: Path, rel: str) -> Path:
    """Yol geçişi (../) saldırısına karşı: dosya mutlaka base altında olmalı."""
    p = (base / rel).resolve()
    if not p.is_relative_to(base.resolve()) or not p.is_file():
        raise HTTPException(404, "Dosya yok")
    return p


def _media_response(rel: str) -> FileResponse:
    p = _safe(get_databases().settings.media_dir, rel)
    # Geçiş görüntüleri değişmez: tarayıcı önbelleğinde tutulabilir (yalnızca bu kullanıcıda).
    return FileResponse(p, headers={"Cache-Control": "private, max-age=86400, immutable"})


@app.get("/medya/{rel:path}")
def media(rel: str, user: User = Depends(need("veri"))):
    return _media_response(rel)


@app.get("/canli/{cam_id}")
async def live_mjpeg(cam_id: str, request: Request, user: User = Depends(need("canli"))):
    """Canlı görüntü (MJPEG, canli.OUT_FPS kare/sn; ana sayfa kamera kartları). Kayıt cihazının akışı sunucuda
    çözülür; diske yazılmaz. Tarayıcı sekmesi kapanınca akış biter; son izleyiciden canli.IDLE_S sn sonra
    cihaz bağlantısı kapanır."""
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import StreamingResponse

    from . import canli

    with get_databases().ops() as s:
        c = s.get(Camera, cam_id)
        if c is None:
            raise HTTPException(404, "Kamera yok")
        s.expunge(c)
    relay = canli.relay_for(c)
    if relay is None:
        raise HTTPException(404, "Bu kameranın canlı kaynağı yok")
    relay.touch()

    async def frames():
        seq = 0
        while not await request.is_disconnected():
            seq, data = await run_in_threadpool(relay.wait_frame, seq, 5.0)
            if data is None:
                continue
            yield (b"--kare\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode()
                   + b"\r\n\r\n" + data + b"\r\n")

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=kare",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/izle/{cam_id}")
async def watch_stream(cam_id: str, request: Request, bas: datetime | None = None,
                       hiz: float = Query(1.0, ge=0.5, le=8.0), kutular: bool = True,
                       user: User = Depends(current_user)):
    """İzleme akışı: kareler + tekne kutuları (bkz. izle.py). `bas` verilmezse canlı, verilirse o andan
    itibaren kayıt cihazı arşivi `hiz` katı hızda oynatılır. Görüntü diske yazılmaz."""
    import threading

    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import StreamingResponse

    from . import canli, izle

    with get_databases().ops() as s:
        c = s.get(Camera, cam_id)
        if c is None:
            raise HTTPException(404, "Kamera yok")
        s.expunge(c)
    if not has(user, "canli" if bas is None else "kayit"):
        raise HTTPException(403, "Bu işlem için yetkiniz yok (" + ("Canlı izleme" if bas is None else "Kayıt izleme") + ")")
    src = sources.source_for(c)
    if not (src.has_live if bas is None else src.has_archive):
        raise HTTPException(404, "Bu kameranın kayıt cihazı bağlantısı yok" if bas is None
                            else "Bu kameranın kayıt arşivi yok")
    stop = threading.Event()
    if bas is None:
        relay = canli.relay_for(c)
        relay.touch()
        gen = izle.live_stream(relay, kutular, stop.is_set)
    else:
        gen = izle.archive_stream(c, bas.replace(tzinfo=None), hiz, kutular, stop.is_set)

    async def body():
        try:
            while not await request.is_disconnected():
                try:
                    part = await run_in_threadpool(next, gen, None)
                except Exception as e:  # noqa: BLE001 - kayıt cihazı/ağ hatası: panele bildir
                    yield izle.json_part({"hata": str(e)[:200]})
                    break
                if part is None:
                    break
                if part:
                    yield part
        finally:
            stop.set()
            await run_in_threadpool(gen.close)

    return StreamingResponse(body(), media_type="multipart/x-mixed-replace; boundary=kare",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _live_out(cam: Camera, st) -> dict:
    """Canlı sayım durumu. Servis (liman-api canli-sayim) 20 sn'den uzun süredir yazmadıysa çalışmıyor sayılır."""
    from datetime import timezone

    hb = st.heartbeat_at if st else None
    if hb is not None and hb.tzinfo is None:
        hb = hb.replace(tzinfo=timezone.utc)
    alive = hb is not None and (datetime.now(timezone.utc) - hb).total_seconds() < 20
    enabled = bool(st and st.enabled)
    status = (st.status if alive else ("servis_yok" if enabled else "kapalı")) if st else "kapalı"
    return {"camera": cam.id, "name": cam.name, "enabled": enabled, "service": alive, "status": status,
            "detail": (st.detail if st and alive else "") or "", "fps": st.fps if st and alive else 0.0,
            "target_fps": st.target_fps if st else 0.0, "events": st.events if st else 0,
            "run_id": st.run_id if st else None,
            "started_at": st.started_at.isoformat() if st and st.started_at else None,
            "last_event_at": st.last_event_at.isoformat() if st and st.last_event_at else None,
            "heartbeat_at": hb.isoformat() if hb else None, "changed_by": st.changed_by if st else ""}


@app.get("/api/canli-sayim")
def api_live_counting(user: User = Depends(need("panel"))):
    from .models import LiveCounting

    with get_databases().ops() as s:
        cams = s.scalars(select(Camera).where(Camera.active.is_(True)).order_by(Camera.id)).all()
        return [_live_out(c, s.get(LiveCounting, c.id)) for c in cams]


class LiveToggleIn(BaseModel):
    enabled: bool


@app.put("/api/canli-sayim/{cam_id}")
def api_live_toggle(cam_id: str, body: LiveToggleIn, request: Request, user: User = Depends(need("sayim"))):
    from .models import LiveCounting

    with get_databases().ops() as s:
        c = s.get(Camera, cam_id)
        if c is None:
            raise HTTPException(404, "Kamera yok")
        st = s.get(LiveCounting, cam_id) or LiveCounting(camera_id=cam_id)
        s.add(st)
        st.enabled, st.changed_by = body.enabled, user.username
        s.commit()
        audit(user, request, "canli_sayim_ac" if body.enabled else "canli_sayim_kapat", "kamera", cam_id)
        return _live_out(c, st)


@app.get("/api/kameralar/{cam_id}/canli-durum")
def api_live_status(cam_id: str, user: User = Depends(need("panel"))):
    from . import canli

    r = canli._relays.get(cam_id)
    if r is None:
        return {"status": "kapalı", "error": "", "last_frame": None}
    st = r.state
    return {"status": st.status, "error": st.error, "reconnects": st.reconnects,
            "last_frame": st.ts.isoformat() if st.ts else None}


@app.get("/video/{cam_id}")
def video(cam_id: str, user: User = Depends(need("kayit"))):
    """Geçmiş görüntüyü oynatma. Dosya kaynağında Range destekli sunulur. Luxriot arşivi H.265
    parçalar halinde geldiği için tarayıcıda oynatma (H.264'e dönüştürerek aktarma) henüz yok;
    o kaynakta panel tek kare gösterir (/api/kameralar/{id}/kare, /api/gecisler/{id}/goruntu)."""
    with get_databases().ops() as s:
        c = s.get(Camera, cam_id)
        if c is None:
            raise HTTPException(404, "Kamera yok")
        s.expunge(c)
    path = sources.source_for(c).playback_file()
    if path is None:
        raise HTTPException(404, "Bu kaynaktan oynatma henüz bağlı değil")
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})


# ==================================================================== arayüz

@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(FRONTEND / "img" / "favicon.svg", media_type="image/svg+xml")


@app.get("/giris")
def login_page():
    return RedirectResponse("/#/giris")


# Windows'un tür kaydında .webp yok: giriş fotoğrafı application/octet-stream gidiyordu.
mimetypes.add_type("image/webp", ".webp")
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
