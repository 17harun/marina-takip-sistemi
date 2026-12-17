"""Bildirim yönetimi uçları (/api/bildirim/...). Hepsi "bildirim" iznini ister; değişiklikler denetim kaydına yazılır.

Girdiler burada doğrulanır: chat ID biçimi, saat (SS:DD), günler (0-6), kameralar, alıcılar, şablon alanları.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import uuid4
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select

from . import bildirim as B
from .db import get_databases
from .models import (Camera, NotifyMessage, NotifyOutage, NotifyRecipient, NotifyRule, NotifySettings,
                     NotifyTemplate, User, now_utc)
from .security import audit, need

router = APIRouter(prefix="/api/bildirim")
Kind = Literal["gecis", "cihaz_kopma", "cihaz_geri"]


def _iso(dt):
    return dt.isoformat() if dt else None


# ---------------------------------------------------------------- şemalar

class RecipientIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    chat_id: str = Field(min_length=1, max_length=32)
    active: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Ad boş olamaz")
        return v

    @field_validator("chat_id")
    @classmethod
    def _chat(cls, v: str) -> str:
        v = v.strip()
        if not B.CHAT_ID_RE.match(v):
            raise ValueError("Chat ID sayı olmalı (grup için başında - olur) ya da @kanal_adi")
        return v


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    active: bool = True
    direction: Literal["entry", "exit", "both"] = "both"
    days: list[int] = Field(default_factory=lambda: list(range(7)), max_length=7)
    ranges: list[tuple[str, str]] = Field(default_factory=list, max_length=8)
    cameras: list[str] = Field(default_factory=list, max_length=16)
    recipients: list[int] = Field(default_factory=list, max_length=50)
    template_id: Optional[int] = None
    photo: bool = False
    cooldown_s: int = Field(default=30, ge=0, le=3600)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Kural adı boş olamaz")
        return v

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("Gün 0 (Pzt) ile 6 (Paz) arasında olmalı")
        return sorted(set(v))

    @field_validator("ranges")
    @classmethod
    def _ranges(cls, v):
        for a, b in v:
            if not B.TIME_RE.match(a) or not B.TIME_RE.match(b):
                raise ValueError("Saat SS:DD biçiminde olmalı (ör. 22:00)")
        return [[a, b] for a, b in v]


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: Kind = "gecis"
    body: str = Field(min_length=1, max_length=1000)
    logo: bool = False


class TestIn(BaseModel):
    recipients: list[int] = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=4000)
    logo: bool = False

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Mesaj boş olamaz")
        return v


class PreviewIn(BaseModel):
    kind: Kind = "gecis"
    body: str = Field(default="", max_length=2000)


class DeviceIn(BaseModel):
    device_enabled: bool
    device_threshold_s: int = Field(ge=10, le=86400)
    device_recipients: list[int] = Field(default_factory=list, max_length=50)
    down_template_id: Optional[int] = None
    up_template_id: Optional[int] = None


# ---------------------------------------------------------------- çıktılar

def recipient_out(r: NotifyRecipient) -> dict:
    return {"id": r.id, "name": r.name, "chat_id": r.chat_id, "active": r.active}


def rule_out(r: NotifyRule) -> dict:
    return {"id": r.id, "name": r.name, "active": r.active, "direction": r.direction, "days": r.days or [],
            "ranges": r.ranges or [], "cameras": r.cameras or [], "recipients": r.recipients or [],
            "template_id": r.template_id, "photo": r.photo, "cooldown_s": r.cooldown_s}


def template_out(t: NotifyTemplate) -> dict:
    return {"id": t.id, "name": t.name, "kind": t.kind, "body": t.body, "logo": bool(t.logo)}


def message_out(m: NotifyMessage) -> dict:
    return {"id": m.id, "kind": m.kind, "status": m.status, "recipient": m.recipient_name, "recipient_id": m.recipient_id,
            "text": m.text, "photo": bool(m.photo_path), "attempts": m.attempts, "error": m.last_error,
            "created_at": _iso(m.created_at), "sent_at": _iso(m.sent_at), "next_try_at": _iso(m.next_try_at),
            "passage_id": m.passage_id, "rule_id": m.rule_id}


# ---------------------------------------------------------------- yardımcılar

def _check_refs(s, recipients: list[int], template_id: int | None, kind: str, cameras: list[str] | None = None):
    if recipients:
        have = set(s.scalars(select(NotifyRecipient.id).where(NotifyRecipient.id.in_(recipients))))
        if set(recipients) - have:
            raise HTTPException(422, "Seçilen alıcılardan biri bulunamadı")
    if template_id is not None:
        t = s.get(NotifyTemplate, template_id)
        if t is None or t.kind != kind:
            raise HTTPException(422, "Seçilen şablon bu bildirim türüne ait değil")
    if cameras:
        have = set(s.scalars(select(Camera.id)))
        if set(cameras) - have:
            raise HTTPException(422, "Seçilen kameralardan biri bulunamadı")


def _get(s, model, oid: int, what: str):
    o = s.get(model, oid)
    if o is None:
        raise HTTPException(404, f"{what} bulunamadı")
    return o


# ---------------------------------------------------------------- durum

@router.get("/durum")
def api_state(user: User = Depends(need("bildirim"))):
    from .telegram import bot_token

    with get_databases().ops() as s:
        B.ensure_defaults(s)
        s.commit()
        counts = dict(s.execute(select(NotifyMessage.status, func.count()).group_by(NotifyMessage.status)).all())
        cams = [{"id": c.id, "name": c.name} for c in s.scalars(select(Camera).order_by(Camera.id))]
    return {"token": bool(bot_token()), "dis_izleme": bool(B.external_ping_url()), "isci": B.worker_state(),
            "sayilar": counts, "kameralar": cams, "alanlar": B.FIELDS, "alan_adlari": B.FIELD_TR, "alan_aciklama": B.FIELD_HELP,
            "ornek": B.SAMPLE, "gunler": B.DAYS}


# ---------------------------------------------------------------- alıcılar

@router.get("/alicilar")
def api_recipients(user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        return [recipient_out(r) for r in s.scalars(select(NotifyRecipient).order_by(NotifyRecipient.name))]


@router.post("/alicilar")
def api_recipient_add(body: RecipientIn, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        r = NotifyRecipient(name=body.name, chat_id=body.chat_id, active=body.active)
        s.add(r)
        s.commit()
        out = recipient_out(r)
    audit(user, request, "bildirim_alici_eklendi", "bildirim_alici", out["id"], {"ad": body.name})
    return out


@router.put("/alicilar/{rid}")
def api_recipient_edit(rid: int, body: RecipientIn, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        r = _get(s, NotifyRecipient, rid, "Alıcı")
        r.name, r.chat_id, r.active, r.updated_at = body.name, body.chat_id, body.active, now_utc()
        s.commit()
        out = recipient_out(r)
    audit(user, request, "bildirim_alici_degisti", "bildirim_alici", rid, {"ad": body.name, "aktif": body.active})
    return out


@router.delete("/alicilar/{rid}")
def api_recipient_delete(rid: int, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        r = _get(s, NotifyRecipient, rid, "Alıcı")
        name = r.name
        for rule in s.scalars(select(NotifyRule)):
            if rid in (rule.recipients or []):
                rule.recipients = [x for x in rule.recipients if x != rid]
        st = B.ensure_defaults(s)
        if rid in (st.device_recipients or []):
            st.device_recipients = [x for x in st.device_recipients if x != rid]
        s.delete(r)
        s.commit()
    audit(user, request, "bildirim_alici_silindi", "bildirim_alici", rid, {"ad": name})
    return {"ok": True}


@router.post("/alicilar/{rid}/test")
def api_recipient_test(rid: int, request: Request, user: User = Depends(need("bildirim"))):
    """Test mesajını hemen gönderir (sonuç ekranda görünür) ve geçmişe yazar."""
    now = now_utc()
    with get_databases().ops() as s:
        r = _get(s, NotifyRecipient, rid, "Alıcı")
        text = f"Marina Takip Sistemi: test mesajı ({B.local(now).strftime('%d.%m.%Y %H:%M:%S')}, {user.username})"
        ok, err = _send_now(s, r, text, False)
    audit(user, request, "bildirim_test", "bildirim_alici", rid, {"sonuc": "gonderildi" if ok else "basarisiz"})
    if not ok:
        raise HTTPException(502, err)
    return {"ok": True}


def _send_now(s, r: NotifyRecipient, text: str, logo: bool) -> tuple[bool, str]:
    """Kuyruğu beklemeden gönderir (sonuç ekranda görünür) ve geçmişe "test" olarak yazar."""
    from .telegram import SendError, TelegramClient

    now = now_utc()
    m = NotifyMessage(kind="test", dedupe_key=f"test:{r.id}:{uuid4().hex}", recipient_id=r.id,
                      recipient_name=r.name, chat_id=r.chat_id, text=text, logo=logo, status="gonderiliyor",
                      attempts=1, locked_until=now + timedelta(seconds=B.LOCK_S))
    s.add(m)
    s.commit()
    try:
        client = TelegramClient()
        if logo:
            try:
                client.send_photo(r.chat_id, B.with_logo(None), text)
            except SendError as e:
                if e.retry_after is not None or not e.permanent:
                    raise
                client.send_message(r.chat_id, text)
                m.last_error = f"Amblem gönderilemedi, metin gitti: {e}"[:255]
        else:
            client.send_message(r.chat_id, text)
        m.status, m.sent_at, m.locked_until = "gonderildi", now_utc(), None
        ok, err = True, ""
    except SendError as e:
        m.status, m.last_error, m.locked_until = "basarisiz", str(e)[:255], None
        ok, err = False, str(e)
    s.commit()
    return ok, err


@router.post("/test-mesaji")
def api_custom_test(body: TestIn, request: Request, user: User = Depends(need("bildirim"))):
    """Yazılan metni seçilen alıcılara hemen gönderir. Alıcı başına sonuç döner."""
    if body.logo and len(body.text) > 1024:
        raise HTTPException(422, "Amblemli mesaj en fazla 1024 karakter olabilir (Telegram görsel altı sınırı)")
    results = []
    with get_databases().ops() as s:
        for rid in dict.fromkeys(body.recipients):
            r = _get(s, NotifyRecipient, rid, "Alıcı")
            ok, err = _send_now(s, r, body.text, body.logo)
            results.append({"id": r.id, "name": r.name, "ok": ok, "error": err})
    audit(user, request, "bildirim_test", "bildirim_alici", "",
          {"alicilar": [x["id"] for x in results], "gonderilen": sum(x["ok"] for x in results),
           "amblem": body.logo, "uzunluk": len(body.text)})
    return {"results": results, "sent": sum(x["ok"] for x in results)}


# ---------------------------------------------------------------- kurallar

@router.get("/kurallar")
def api_rules(user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        return [rule_out(r) for r in s.scalars(select(NotifyRule).order_by(NotifyRule.name))]


def _rule_apply(s, r: NotifyRule, body: RuleIn) -> None:
    _check_refs(s, body.recipients, body.template_id, "gecis", body.cameras)
    r.name, r.active, r.direction, r.days, r.ranges = body.name, body.active, body.direction, body.days, body.ranges
    r.cameras, r.recipients, r.template_id = body.cameras, list(dict.fromkeys(body.recipients)), body.template_id
    r.photo, r.cooldown_s, r.updated_at = body.photo, body.cooldown_s, now_utc()


@router.post("/kurallar")
def api_rule_add(body: RuleIn, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        r = NotifyRule()
        _rule_apply(s, r, body)
        s.add(r)
        s.commit()
        out = rule_out(r)
    audit(user, request, "bildirim_kural_eklendi", "bildirim_kural", out["id"], out)
    return out


@router.put("/kurallar/{rid}")
def api_rule_edit(rid: int, body: RuleIn, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        r = _get(s, NotifyRule, rid, "Kural")
        _rule_apply(s, r, body)
        s.commit()
        out = rule_out(r)
    audit(user, request, "bildirim_kural_degisti", "bildirim_kural", rid, out)
    return out


@router.delete("/kurallar/{rid}")
def api_rule_delete(rid: int, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        r = _get(s, NotifyRule, rid, "Kural")
        name = r.name
        s.delete(r)
        s.commit()
    audit(user, request, "bildirim_kural_silindi", "bildirim_kural", rid, {"ad": name})
    return {"ok": True}


# ---------------------------------------------------------------- şablonlar

@router.get("/sablonlar")
def api_templates(user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        B.ensure_defaults(s)
        s.commit()
        return [template_out(t) for t in s.scalars(select(NotifyTemplate).order_by(NotifyTemplate.kind, NotifyTemplate.id))]


@router.post("/sablonlar/onizleme")
def api_template_preview(body: PreviewIn, user: User = Depends(need("bildirim"))):
    return {"errors": B.template_errors(body.body, body.kind), "text": B.render(body.body, B.SAMPLE)}


def _template_check(body: TemplateIn) -> None:
    errs = B.template_errors(body.body, body.kind)
    if errs:
        raise HTTPException(422, "; ".join(errs))


@router.post("/sablonlar")
def api_template_add(body: TemplateIn, request: Request, user: User = Depends(need("bildirim"))):
    _template_check(body)
    with get_databases().ops() as s:
        t = NotifyTemplate(name=body.name.strip(), kind=body.kind, body=body.body, logo=body.logo)
        s.add(t)
        s.commit()
        out = template_out(t)
    audit(user, request, "bildirim_sablon_eklendi", "bildirim_sablon", out["id"], {"ad": out["name"]})
    return out


@router.put("/sablonlar/{tid}")
def api_template_edit(tid: int, body: TemplateIn, request: Request, user: User = Depends(need("bildirim"))):
    _template_check(body)
    with get_databases().ops() as s:
        t = _get(s, NotifyTemplate, tid, "Şablon")
        if t.kind != body.kind and _template_used(s, tid):
            raise HTTPException(422, "Kullanımdaki şablonun türü değiştirilemez")
        t.name, t.kind, t.body, t.logo, t.updated_at = body.name.strip(), body.kind, body.body, body.logo, now_utc()
        s.commit()
        out = template_out(t)
    audit(user, request, "bildirim_sablon_degisti", "bildirim_sablon", tid, {"ad": out["name"]})
    return out


def _template_used(s, tid: int) -> bool:
    st = s.get(NotifySettings, 1)
    return bool(s.scalar(select(func.count()).select_from(NotifyRule).where(NotifyRule.template_id == tid))
                or (st and tid in (st.down_template_id, st.up_template_id)))


@router.delete("/sablonlar/{tid}")
def api_template_delete(tid: int, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        t = _get(s, NotifyTemplate, tid, "Şablon")
        if _template_used(s, tid):
            raise HTTPException(422, "Şablon bir kuralda ya da cihaz uyarısında kullanılıyor; önce oradan değiştirin")
        if s.scalar(select(func.count()).select_from(NotifyTemplate).where(NotifyTemplate.kind == t.kind)) <= 1:
            raise HTTPException(422, "Bu türün son şablonu silinemez")
        name = t.name
        s.delete(t)
        s.commit()
    audit(user, request, "bildirim_sablon_silindi", "bildirim_sablon", tid, {"ad": name})
    return {"ok": True}


# ---------------------------------------------------------------- cihaz uyarıları

def _device_out(s) -> dict:
    from .saklama import floor_utc

    st = B.ensure_defaults(s)
    recent = or_(NotifyOutage.started_at >= floor_utc(), NotifyOutage.ended_at.is_(None))   # son 30 gün + süren
    outages = [{"id": o.id, "device": o.device, "reason": o.reason, "started_at": _iso(o.started_at),
                "notified_at": _iso(o.notified_at), "ended_at": _iso(o.ended_at)}
               for o in s.scalars(select(NotifyOutage).where(recent).order_by(NotifyOutage.id.desc()).limit(20))]
    return {"device_enabled": st.device_enabled, "device_threshold_s": st.device_threshold_s,
            "device_recipients": st.device_recipients or [], "down_template_id": st.down_template_id,
            "up_template_id": st.up_template_id, "kesintiler": outages}


@router.get("/cihaz")
def api_device(user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        out = _device_out(s)
        s.commit()
        return out


@router.put("/cihaz")
def api_device_edit(body: DeviceIn, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        _check_refs(s, body.device_recipients, body.down_template_id, "cihaz_kopma")
        _check_refs(s, [], body.up_template_id, "cihaz_geri")
        st = B.ensure_defaults(s)
        st.device_enabled, st.device_threshold_s = body.device_enabled, body.device_threshold_s
        st.device_recipients = list(dict.fromkeys(body.device_recipients))
        st.down_template_id, st.up_template_id, st.updated_at = body.down_template_id, body.up_template_id, now_utc()
        s.commit()
        out = _device_out(s)
    audit(user, request, "bildirim_cihaz_ayar", "bildirim_ayar", 1,
          {k: v for k, v in body.model_dump().items()})
    return out


# ---------------------------------------------------------------- geçmiş

@router.get("/gecmis")
def api_history(durum: Optional[Literal["bekliyor", "gonderiliyor", "gonderildi", "basarisiz"]] = None,
                tur: Optional[Literal["gecis", "cihaz", "test"]] = None, alici: Optional[int] = None,
                baslangic: Optional[date] = None, bitis: Optional[date] = None,
                limit: int = Query(200, ge=1, le=1000), user: User = Depends(need("bildirim"))):
    from .saklama import floor_utc

    q = select(NotifyMessage).where(NotifyMessage.created_at >= floor_utc())   # saklama sınırı (30 gün)
    if durum:
        q = q.where(NotifyMessage.status == durum)
    if tur:
        q = q.where(NotifyMessage.kind == tur)
    if alici:
        q = q.where(NotifyMessage.recipient_id == alici)
    if baslangic:
        q = q.where(NotifyMessage.created_at >= datetime.combine(baslangic, datetime.min.time(), B.TZ))
    if bitis:
        q = q.where(NotifyMessage.created_at < datetime.combine(bitis + timedelta(days=1), datetime.min.time(), B.TZ))
    with get_databases().ops() as s:
        return [message_out(m) for m in s.scalars(q.order_by(NotifyMessage.id.desc()).limit(limit))]


@router.post("/gecmis/{mid}/yeniden")
def api_resend(mid: int, request: Request, user: User = Depends(need("bildirim"))):
    with get_databases().ops() as s:
        m = _get(s, NotifyMessage, mid, "Mesaj")
        if m.status == "gonderiliyor":
            raise HTTPException(409, "Mesaj şu an gönderiliyor")
        if m.recipient_id is not None:
            rc = s.get(NotifyRecipient, m.recipient_id)
            if rc is not None:
                m.chat_id, m.recipient_name = rc.chat_id, rc.name   # chat ID düzeltildiyse yenisine
        m.status, m.attempts, m.last_error, m.next_try_at, m.locked_until = "bekliyor", 0, "", now_utc(), None
        s.commit()
        out = message_out(m)
    audit(user, request, "bildirim_yeniden_gonder", "bildirim_mesaj", mid)
    return out


def register(app) -> None:
    app.include_router(router)
