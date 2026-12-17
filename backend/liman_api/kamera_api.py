"""Kamera yönetimi (panel: Yönetim > Kameralar): kayıt cihazından kamera ekleme, sayım çizgileri,
kaldırma ve geri alma. Kayıt cihazları backend/.env'de tanımlanır (bkz. kayit/temel.py); panel yalnızca
cihazın adını ve türünü görür, adresini ve parolasını görmez.

Kaldırılan kamera silinmez: listelerden ve canlı sayımdan çıkar (active=False), geçişleri raporlarda
kalır, istenirse geri alınır. Kimlik (kamera3...) bir kez verilir ve yeniden kullanılmaz; geçişler
kimliğe bağlıdır.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import sources
from .db import get_databases
from .models import Camera, CameraLineHistory, LiveCounting, User
from .security import audit, need

router = APIRouter()

MIN_LINE_PX = 20  # çizginin en kısa boyu (tam kare pikseli)


def _luxriot_channels() -> list[dict]:
    from .kayit import KayitHatasi, kaydedici_al

    try:
        return [{"id": int(ch["id"]), "title": ch["ad"]} for ch in kaydedici_al("luxriot").kanallar()]
    except KayitHatasi as e:
        raise HTTPException(503, str(e)) from e
    except Exception as e:  # noqa: BLE001 - httpx bağlantı hataları vb.
        raise HTTPException(503, f"Kayıt cihazına ulaşılamadı: {e}") from e


VARSAYILAN_CIHAZ = "luxriot"
KANAL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _kaydedici(cihaz: str):
    from .kayit import KayitHatasi, kaydedici_al

    try:
        return kaydedici_al(cihaz)
    except KayitHatasi as e:
        raise HTTPException(404, str(e)) from e


def _cihaz_kanallari(cihaz: str) -> list[dict]:
    if cihaz == VARSAYILAN_CIHAZ:
        return _luxriot_channels()
    from .kayit import KayitHatasi

    k = _kaydedici(cihaz)   # tanımsız cihaz: 404
    try:
        return [{"id": ch["id"], "title": ch["ad"]} for ch in k.kanallar()]
    except KayitHatasi as e:
        raise HTTPException(503, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Kayıt cihazına ulaşılamadı: {e}") from e


def _anahtar(source: str | None) -> tuple[str, str] | None:
    """Kaynak adresinden (cihaz, kanal): aynı kanalın iki kamerada kullanılmasını önlemek için."""
    src = (source or "").strip()
    m = re.match(r"^luxriot://(\d+)/?$", src, re.I)
    if m:
        return VARSAYILAN_CIHAZ, m.group(1)
    m = re.match(r"^kayit://([^/]+)/([^/]+)/?$", src, re.I)
    if m:
        return m.group(1).lower(), m.group(2)
    if src.lower().startswith(("rtsp://", "rtsps://")):
        return "_rtsp:" + src, "1"
    return None


def _channel(cam: Camera):
    """Ekranda gösterilen kanal (sayıysa sayı)."""
    k = _anahtar(cam.source)
    if k is None:
        return None
    return int(k[1]) if k[1].isdigit() else k[1]


def _probe(kanal, cihaz: str = VARSAYILAN_CIHAZ) -> SimpleNamespace:
    """Henüz kamera olmayan bir kanal için geçici kaynak (önizleme ve kare boyutu)."""
    src = f"luxriot://{kanal}" if cihaz == VARSAYILAN_CIHAZ else _kaydedici(cihaz).kaynak_adresi(kanal)
    return SimpleNamespace(id=f"_{cihaz}_{kanal}", source=src, clock_offset_s=0.0, recording_start=None)


def _recent_ts() -> datetime:
    now = datetime.now() - timedelta(seconds=20)   # arşive yeni yazılmış en son an
    return now.replace(second=now.second // 10 * 10, microsecond=0)


def _anlik(cihaz: str) -> bool:
    """Önizleme canlı akıştan mı alınır: arşivi olmayan ya da arşivden kare almanın yavaş olduğu cihazlarda."""
    if cihaz == VARSAYILAN_CIHAZ:
        return False
    k = _kaydedici(cihaz)
    return not (k.arsiv_var and k.hassas_zaman)


def _canli_kare(cihaz: str, kanal):
    """Canlı akıştan tek kare (en fazla birkaç saniye bekler)."""
    import time

    cap = _kaydedici(cihaz).canli_ac(kanal)
    try:
        t_end = time.monotonic() + 8
        while time.monotonic() < t_end:
            ok, f = cap.read()
            if ok and f is not None:
                return f
        raise RuntimeError("akıştan kare gelmedi")
    finally:
        cap.release()


def _kanal_karesi(cihaz: str, kanal):
    if _anlik(cihaz):
        return _canli_kare(cihaz, kanal)
    return sources.get_frame(_probe(kanal, cihaz), _recent_ts())


def _frame_size(kanal, cihaz: str = VARSAYILAN_CIHAZ) -> tuple[int, int]:
    try:
        f = _kanal_karesi(cihaz, kanal)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"Bu kanaldan görüntü alınamadı: {e}") from e
    return int(f.shape[1]), int(f.shape[0])


def _cross(a, b) -> bool:
    o = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])  # noqa: E731
    return o(a[0], a[1], b[0]) * o(a[0], a[1], b[1]) < 0 and o(b[0], b[1], a[0]) * o(b[0], b[1], a[1]) < 0


def _check_lines(line_a, line_b, w: int, h: int) -> tuple[list, list]:
    out = []
    for name, seg in (("A", line_a), ("B", line_b)):
        if len(seg) != 2 or any(len(p) != 2 for p in seg):
            raise HTTPException(422, f"{name} çizgisi iki noktadan oluşmalı")
        pts = [[round(float(x)), round(float(y))] for x, y in seg]
        if any(not (0 <= x <= w and 0 <= y <= h) for x, y in pts):
            raise HTTPException(422, f"{name} çizgisi görüntünün dışına taşıyor")
        if ((pts[0][0] - pts[1][0]) ** 2 + (pts[0][1] - pts[1][1]) ** 2) ** 0.5 < MIN_LINE_PX:
            raise HTTPException(422, f"{name} çizgisi çok kısa")
        out.append(pts)
    if _cross(*out):
        raise HTTPException(422, "A ve B çizgileri kesişmemeli: tekne önce birini sonra diğerini geçmeli")
    return out[0], out[1]


MAX_ZONES, MIN_CORNERS, MAX_CORNERS = 20, 3, 40


def _check_zones(zones, w: int, h: int) -> list:
    """Kör bölgeler: her biri 3-40 köşeli çokgen, tamamı görüntünün içinde."""
    if len(zones) > MAX_ZONES:
        raise HTTPException(422, f"En fazla {MAX_ZONES} kör bölge çizilebilir")
    out = []
    for z in zones:
        if not MIN_CORNERS <= len(z) <= MAX_CORNERS or any(len(p) != 2 for p in z):
            raise HTTPException(422, f"Her kör bölge {MIN_CORNERS} ile {MAX_CORNERS} arasında köşeden oluşmalı")
        pts = [[round(float(x)), round(float(y))] for x, y in z]
        if any(not (0 <= x <= w and 0 <= y <= h) for x, y in pts):
            raise HTTPException(422, "Kör bölge görüntünün dışına taşıyor")
        out.append(pts)
    return out


def _clean_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or any(ord(ch) < 32 for ch in name):
        raise HTTPException(422, "Geçerli bir ad yazın")
    return name


def _name_taken(s, name: str, except_id: str | None = None) -> bool:
    q = select(Camera.id).where(func.lower(Camera.name) == name.lower(), Camera.active.is_(True))
    if except_id:
        q = q.where(Camera.id != except_id)
    return s.scalar(q) is not None


def _channel_user(s, anahtar: tuple[str, str], except_id: str | None = None) -> Camera | None:
    for c in s.scalars(select(Camera).where(Camera.active.is_(True))):
        if c.id != except_id and _anahtar(c.source) == anahtar:
            return c
    return None


def _next_id(s) -> str:
    used = set(s.scalars(select(Camera.id)))
    n = 1
    while f"kamera{n}" in used:
        n += 1
    return f"kamera{n}"


Point = list[float]


class LinesIn(BaseModel):
    line_a: list[Point] = Field(min_length=2, max_length=2)
    line_b: list[Point] = Field(min_length=2, max_length=2)
    entry_order: str = Field(pattern="^(AB|BA)$")


class ZonesIn(BaseModel):
    zones: list[list[Point]] = Field(max_length=MAX_ZONES)


class CameraIn(LinesIn):
    blind_zones: list[list[Point]] = Field(default_factory=list, max_length=MAX_ZONES)
    name: str = Field(min_length=1, max_length=60)
    location: str = Field("", max_length=128)
    kanal: int | str
    cihaz: str = Field(VARSAYILAN_CIHAZ, pattern=r"^[A-Za-z0-9]{1,32}$")


def camera_out(c: Camera) -> dict:
    from .app import camera_out as out   # app bu modülü yüklerken henüz tanımlı değil

    return out(c)


def register(app) -> None:
    @router.get("/api/kameralar/cihazlar")
    def api_devices(user: User = Depends(need("kamera"))):
        """backend/.env'de tanımlı kayıt cihazları (adres ve parola gönderilmez)."""
        from .kayit import KayitHatasi, cihaz_ayarlari, kaydedici_al

        out = []
        for ad in sorted(cihaz_ayarlari(), key=lambda a: (a != VARSAYILAN_CIHAZ, a)):
            try:
                k = kaydedici_al(ad)
            except KayitHatasi as e:
                out.append({"ad": ad, "tur": None, "baslik": str(e), "hata": True})
                continue
            out.append({"ad": ad, "tur": k.tur, "baslik": k.baslik, "arsiv_var": k.arsiv_var,
                        "canli_var": k.canli_var})
        return out

    @router.get("/api/kameralar/kaynaklar")
    def api_sources(cihaz: str = Query(VARSAYILAN_CIHAZ, pattern=r"^[A-Za-z0-9]{1,32}$"),
                    user: User = Depends(need("kamera"))):
        """Kayıt cihazındaki kanallar; kullanılanlar hangi kamerada olduğuyla."""
        cihaz = cihaz.lower()
        chans = _cihaz_kanallari(cihaz)
        with get_databases().ops() as s:
            cams = list(s.scalars(select(Camera)))
        by_ch: dict[tuple, Camera] = {}
        for c in cams:
            k = _anahtar(c.source)
            if k is not None and (k not in by_ch or c.active):
                by_ch[k] = c
        out = []
        for ch in chans:
            c = by_ch.get((cihaz, str(ch["id"])))
            out.append({**ch, "camera": c.id if c else None, "camera_name": c.name if c else None,
                        "camera_active": bool(c and c.active)})
        return out

    @router.get("/api/kameralar/kaynaklar/{kanal}/kare")
    def api_source_frame(kanal: str, genislik: int = Query(1280, ge=320, le=1920),
                         cihaz: str = Query(VARSAYILAN_CIHAZ, pattern=r"^[A-Za-z0-9]{1,32}$"),
                         user: User = Depends(need("kamera"))):
        """Kanalın en yeni karesi (çizgi çizmek için). Başlıklarda tam kare boyutu döner."""
        import cv2

        from .kayit import kanal_degeri

        cihaz = cihaz.lower()
        if not KANAL_RE.match(kanal):
            raise HTTPException(422, "Geçersiz kanal")
        kanal = kanal_degeri(kanal)
        try:
            if _anlik(cihaz):
                frame = _canli_kare(cihaz, kanal)
                img = cv2.resize(frame, (genislik, round(frame.shape[0] * genislik / frame.shape[1])))
                data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()
            else:
                ts = _recent_ts()
                frame = sources.get_frame(_probe(kanal, cihaz), ts)
                data = sources.jpeg(_probe(kanal, cihaz), ts, width=genislik)
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            raise HTTPException(404, f"Bu kanaldan görüntü alınamadı: {e}") from e
        return Response(data, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Kare-Genislik": str(frame.shape[1]),
                                 "X-Kare-Yukseklik": str(frame.shape[0])})

    @router.post("/api/kameralar", status_code=201)
    def api_add_camera(body: CameraIn, request: Request, user: User = Depends(need("kamera"))):
        name = _clean_name(body.name)
        with get_databases().ops() as s:
            if _name_taken(s, name):
                raise HTTPException(409, "Bu ad başka bir kamerada kullanılıyor")
            cihaz, kanal = body.cihaz.lower(), body.kanal
            if isinstance(kanal, str):
                if not KANAL_RE.match(kanal):
                    raise HTTPException(422, "Geçersiz kanal")
                from .kayit import kanal_degeri

                kanal = kanal_degeri(kanal)
            if isinstance(kanal, int) and kanal <= 0:
                raise HTTPException(422, "Geçersiz kanal")
            source = _probe(kanal, cihaz).source
            other = _channel_user(s, _anahtar(source))
            if other:
                raise HTTPException(409, f"Bu kanal zaten \"{other.name}\" kamerasında kullanılıyor")
        w, h = _frame_size(kanal, cihaz)
        line_a, line_b = _check_lines(body.line_a, body.line_b, w, h)
        zones = _check_zones(body.blind_zones, w, h)
        now = datetime.now().astimezone()
        with get_databases().ops() as s:
            cid = _next_id(s)
            c = Camera(id=cid, name=name, location=" ".join(body.location.split()), source=source,
                       entry_order=body.entry_order, line_a=line_a, line_b=line_b, roi=None, ignore_zones=zones,
                       frame_width=w, frame_height=h, active=True, updated_at=now, updated_by=user.username)
            s.add(c)
            s.flush()
            s.add(CameraLineHistory(camera_id=cid, line_a=line_a, line_b=line_b, entry_order=body.entry_order,
                                    changed_by=user.username))
            if s.get(LiveCounting, cid) is None:
                s.add(LiveCounting(camera_id=cid, enabled=False, changed_by=user.username))
            s.commit()
            out = camera_out(c)
        audit(user, request, "kamera_eklendi", "kamera", cid, {"ad": name, "cihaz": cihaz, "kanal": kanal})
        return out

    @router.put("/api/kameralar/{cam_id}/cizgiler")
    def api_set_lines(cam_id: str, body: LinesIn, request: Request, user: User = Depends(need("kamera"))):
        """Sayım çizgileri ve giriş yönü. Canlı sayım yeni çizgilerle kendiliğinden yeniden başlar;
        önceki çizgiler geçmişte (camera_line_history) saklanır."""
        with get_databases().ops() as s:
            c = s.get(Camera, cam_id)
            if c is None or not c.active:
                raise HTTPException(404, "Kamera yok")
            line_a, line_b = _check_lines(body.line_a, body.line_b, c.frame_width or 1920, c.frame_height or 1080)
            old = {"line_a": c.line_a, "line_b": c.line_b, "entry_order": c.entry_order}
            if [line_a, line_b, body.entry_order] == [c.line_a, c.line_b, c.entry_order]:
                return camera_out(c)
            c.line_a, c.line_b, c.entry_order = line_a, line_b, body.entry_order
            c.updated_by, c.updated_at = user.username, datetime.now().astimezone()
            s.add(CameraLineHistory(camera_id=cam_id, line_a=line_a, line_b=line_b, entry_order=body.entry_order,
                                    changed_by=user.username))
            s.commit()
            out = camera_out(c)
        audit(user, request, "cizgiler_degisti", "kamera", cam_id,
              {"onceki": old, "yeni": {"line_a": line_a, "line_b": line_b, "entry_order": body.entry_order}})
        return out

    @router.put("/api/kameralar/{cam_id}/kor-bolgeler")
    def api_set_blind_zones(cam_id: str, body: ZonesIn, request: Request, user: User = Depends(need("kamera"))):
        """Kör bölgeler: bu alanlardaki tespitler takipçiye hiç verilmez (iskele, bağlı tekneler, ön plan).
        Canlı sayım yeni bölgelerle kendiliğinden yeniden başlar; eski bölgeler denetim kaydında kalır."""
        with get_databases().ops() as s:
            c = s.get(Camera, cam_id)
            if c is None or not c.active:
                raise HTTPException(404, "Kamera yok")
            zones = _check_zones(body.zones, c.frame_width or 1920, c.frame_height or 1080)
            old = c.ignore_zones or []
            if zones == old:
                return camera_out(c)
            c.ignore_zones, c.updated_by, c.updated_at = zones, user.username, datetime.now().astimezone()
            s.commit()
            out = camera_out(c)
        audit(user, request, "kor_bolge_degisti", "kamera", cam_id, {"onceki": old, "yeni": zones})
        return out

    @router.delete("/api/kameralar/{cam_id}")
    def api_remove_camera(cam_id: str, request: Request, user: User = Depends(need("kamera"))):
        """Kamerayı kaldırır: listelerden ve canlı sayımdan çıkar, geçişleri kalır."""
        with get_databases().ops() as s:
            c = s.get(Camera, cam_id)
            if c is None or not c.active:
                raise HTTPException(404, "Kamera yok")
            c.active, c.updated_by, c.updated_at = False, user.username, datetime.now().astimezone()
            st = s.get(LiveCounting, cam_id)
            if st is not None:
                st.enabled, st.changed_by = False, user.username
            s.commit()
            name = c.name
        audit(user, request, "kamera_kaldirildi", "kamera", cam_id, {"ad": name})
        return {"ok": True}

    @router.get("/api/kameralar/kaldirilan")
    def api_removed_cameras(user: User = Depends(need("kamera"))):
        with get_databases().ops() as s:
            cams = s.scalars(select(Camera).where(Camera.active.is_(False)).order_by(Camera.id)).all()
            return [{"id": c.id, "name": c.name, "kanal": _channel(c), "updated_by": c.updated_by,
                     "updated_at": c.updated_at.isoformat() if c.updated_at else None} for c in cams]

    @router.post("/api/kameralar/{cam_id}/geri-al")
    def api_restore_camera(cam_id: str, request: Request, user: User = Depends(need("kamera"))):
        """Kaldırılan kamerayı geri getirir (canlı sayım anahtarı kapalı gelir)."""
        with get_databases().ops() as s:
            c = s.get(Camera, cam_id)
            if c is None or c.active:
                raise HTTPException(404, "Kaldırılmış böyle bir kamera yok")
            if _name_taken(s, c.name, cam_id):
                raise HTTPException(409, f"\"{c.name}\" adı başka bir kamerada kullanılıyor; önce onu yeniden adlandırın")
            k = _anahtar(c.source)
            other = _channel_user(s, k, cam_id) if k is not None else None
            if other:
                raise HTTPException(409, f"Bu kameranın kanalı şu an \"{other.name}\" kamerasında kullanılıyor")
            c.active, c.updated_by, c.updated_at = True, user.username, datetime.now().astimezone()
            s.commit()
            out = camera_out(c)
        audit(user, request, "kamera_geri_alindi", "kamera", cam_id, {"ad": out["name"]})
        return out

    app.include_router(router)
