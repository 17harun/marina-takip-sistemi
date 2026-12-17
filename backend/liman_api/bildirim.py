"""Telegram bildirimleri: geçiş bildirimi, cihaz devre dışı uyarısı, kuyruk ve arka plan işçisi.

Akış:
  1. Canlı sayım bir geçiş kaydederken (store.add, notify=True) kurallar değerlendirilir ve uyan her
     (kural, alıcı) için kuyruğa (bildirim_kuyruk) bir satır yazılır. Yalnızca veritabanı yazması: tespit
     döngüsü Telegram'ı beklemez. Arşivden işlenen geçmiş günler için bildirim gitmez.
  2. Panel sürecindeki işçi (Worker) kuyruğu gönderir. Bir satırı almak koşullu güncellemedir
     (bekliyor -> gonderiliyor): iki işçi aynı mesajı gönderemez. Hata: artan aralıklarla yeniden dener;
     Telegram hız sınırında (429) bildirilen süre kadar bekler; kalıcı hatada (chat yok, bot engelli) durur.
  3. Aynı işçi 10 sn'de bir cihazları denetler (DeviceMonitor): canlı sayımı açık kameranın akışı ya da
     sayım servisi eşik süresi boyunca veri üretmezse kesinti başına tek uyarı, geri gelince kesinti
     süresiyle tek bildirim. Saat kurallarından bağımsız, 7/24.

Saatler Europe/Istanbul. Geçiş saati (Passage.ts) kameranın yerel saatidir (İstanbul).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update

from .models import (Camera, LiveCounting, NotifyMessage, NotifyOutage, NotifyRecipient, NotifyRule,
                     NotifySettings, NotifyTemplate, now_utc)

log = logging.getLogger("liman.bildirim")
TZ = ZoneInfo("Europe/Istanbul")

DAYS = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
DIRECTION_TR = {"entry": "Giriş", "exit": "Çıkış"}
TYPE_TR = {"sisme_bot": "Şişme bot", "motoryat": "Motoryat", "kano_sup": "Kano / SUP", "yelkenli": "Yelkenli",
           "jetski": "Jetski", "surat_teknesi": "Sürat teknesi", "kurek_teknesi": "Kürek teknesi", "balikci_tur": "Balıkçı / tur teknesi",
           "diger_tekne": "Diğer tekne"}
UNKNOWN_TYPE = "Bilinmiyor"

_DAILY = ("gunluk_giris", "gunluk_cikis", "gunluk_fark")
_DEVICE = ("cihaz", "durum", "kesinti_suresi", "tarih", "saat", "gun", "bitis_tarihi", "bitis_saati", "esik_suresi",
           "son_gecis", "son_gecis_saati", "son_gecis_turu", "son_gecis_yonu") + _DAILY
FIELDS = {
    "gecis": ("tarih", "saat", "gun", "tekne_turu", "yon", "kamera", "tahmini_tur", "guven", "sayim_durumu",
              "kural", "gecis_no") + _DAILY,
    "cihaz_kopma": _DEVICE,
    "cihaz_geri": _DEVICE,
}
FIELD_TR = {"tarih": "Tarih", "saat": "Saat", "gun": "Gün", "tekne_turu": "Tekne türü", "yon": "Yön",
            "kamera": "Kamera", "tahmini_tur": "Tür tahmini", "guven": "Güven", "sayim_durumu": "Sayım durumu",
            "kural": "Kural", "gecis_no": "Geçiş no", "gunluk_giris": "Bugün giriş", "gunluk_cikis": "Bugün çıkış",
            "gunluk_fark": "Bugün fark", "cihaz": "Cihaz", "durum": "Durum", "kesinti_suresi": "Kesinti süresi",
            "bitis_tarihi": "Bitiş tarihi", "bitis_saati": "Bitiş saati", "esik_suresi": "Uyarı eşiği", "son_gecis": "Son geçiş",
            "son_gecis_saati": "Son geçiş saati", "son_gecis_turu": "Son geçiş türü",
            "son_gecis_yonu": "Son geçiş yönü"}
FIELD_HELP = {"gun": "Haftanın günü (Pazartesi…)",
              "tekne_turu": "Geçerli tür; onay bekleyen geçişte Bilinmiyor",
              "tahmini_tur": "Sistemin tür tahmini (onay bekleyen geçişte de dolu)",
              "guven": "Tür tahmininin güveni (%94 gibi)",
              "sayim_durumu": "Sistem saydı / Onay bekliyor",
              "kural": "Mesajı gönderen kuralın adı", "gecis_no": "Paneldeki geçiş numarası",
              "gunluk_giris": "Bugün sayılan giriş sayısı (tüm kameralar)",
              "gunluk_cikis": "Bugün sayılan çıkış sayısı (tüm kameralar)",
              "gunluk_fark": "Bugün giriş − çıkış (tüm kameralar)",
              "durum": "Kesintinin nedeni / Yeniden çalışıyor",
              "tarih": "Geçişte geçiş anı; cihaz mesajında kesintinin başladığı an",
              "saat": "Geçişte geçiş anı; cihaz mesajında kesintinin başladığı an",
              "bitis_tarihi": "Kesintinin bittiği tarih (kopma mesajında: Devam ediyor)",
              "bitis_saati": "Kesintinin bittiği saat (kopma mesajında: Devam ediyor)",
              "esik_suresi": "Uyarı için beklenen süre (Cihaz Uyarıları ayarı)",
              "son_gecis": "Bu kameradaki son geçiş: saat · yön · tür",
              "son_gecis_saati": "Bu kameradaki son geçişin saati",
              "son_gecis_turu": "Bu kameradaki son geçişin türü",
              "son_gecis_yonu": "Bu kameradaki son geçişin yönü"}
DAY_NAMES = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
STATUS_TR = {"otomatik": "Sistem saydı", "soru": "Onay bekliyor", "dogrulandi": "Doğrulandı", "elle": "Elle eklendi"}
DEFAULT_TEMPLATES = (
    ("Geçiş", "gecis", "🕒 {tarih} · {saat}\n⚓ {yon} – {tekne_turu}\n📍 {kamera} kamerası"),
    ("Cihaz koptu", "cihaz_kopma",
     "🕒 {tarih} · {saat}\n⚠️ {cihaz} kamerası veri üretmiyor\nNeden: {durum}\nSon geçiş: {son_gecis}"),
    ("Cihaz geri geldi", "cihaz_geri",
     "🕒 {bitis_tarihi} · {bitis_saati}\n✅ {cihaz} kamerası yeniden çalışıyor\n"
     "Kesinti: {saat} – {bitis_saati} ({kesinti_suresi})"),
)
SAMPLE = {"tarih": "30.11.2026", "saat": "22:41:05", "gun": "Pazartesi", "tekne_turu": "Motoryat", "yon": "Giriş",
          "kamera": "Kamera 1", "tahmini_tur": "Motoryat", "guven": "%94", "sayim_durumu": "Sistem saydı",
          "kural": "Gece girişleri", "gecis_no": "15230", "gunluk_giris": "42", "gunluk_cikis": "45",
          "gunluk_fark": "-3", "cihaz": "Kamera 2", "durum": "Kamera görüntüsü yok", "kesinti_suresi": "4 dk 12 sn",
          "bitis_tarihi": "30.11.2026", "bitis_saati": "22:45:17", "esik_suresi": "1 dk", "son_gecis": "22:38:51 · Çıkış · Yelkenli",
          "son_gecis_saati": "22:38:51", "son_gecis_turu": "Yelkenli", "son_gecis_yonu": "Çıkış"}

_FIELD_RE = re.compile(r"\{([^{}]*)\}")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CHAT_ID_RE = re.compile(r"^(-?\d{1,20}|@[A-Za-z0-9_]{5,32})$")

MAX_ATTEMPTS = 12              # ~ 5 sn'den başlayıp 30 dk'ya çıkan aralıklarla birkaç saat
BACKOFF_MAX_S = 1800
LOCK_S = 60                    # gönderim sırasında süreç kapanırsa satır bu süre sonra yeniden alınır
PHOTO_KEEP_H = 24
TICK_S = 2.0
DEVICE_EVERY_S = 10.0
PING_EVERY_S = 60.0


# ---------------------------------------------------------------- şablon

def template_errors(body: str, kind: str) -> list[str]:
    """Bilinmeyen / hatalı alanlar. Boşsa şablon geçerli."""
    allowed = FIELDS.get(kind, ())
    errs = []
    if not body.strip():
        errs.append("Şablon boş olamaz")
    if len(body) > 1000:
        errs.append("Şablon en fazla 1000 karakter olabilir")
    for name in _FIELD_RE.findall(body):
        if name not in allowed:
            errs.append(f"Bilinmeyen alan: {{{name}}}")
    if body.count("{") != body.count("}"):
        errs.append("Süslü parantezler eşleşmiyor")
    return list(dict.fromkeys(errs))


def render(body: str, values: dict) -> str:
    """{alan} yerine değer. str.format kullanılmaz (öznitelik/indeks erişimi olmasın); bilinmeyen alan olduğu
    gibi kalır (kaydederken template_errors ile engellenir)."""
    return _FIELD_RE.sub(lambda m: str(values.get(m.group(1), m.group(0))), body)[:4000]


def fmt_duration(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    parts = [f"{d} gün"] if d else []
    if h:
        parts.append(f"{h} sa")
    if m:
        parts.append(f"{m} dk")
    if s or not parts:
        parts.append(f"{s} sn")
    return " ".join(parts[:3])


def utc(dt: datetime | None) -> datetime | None:
    """Veritabanından gelen saat dilimli alan (SQLite saat dilimsiz döndürür; değer UTC'dir)."""
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def local(dt: datetime) -> datetime:
    """İstanbul saatine çevirir; saat dilimi olmayan değer zaten yerel saattir (kamera saati)."""
    return dt.astimezone(TZ) if dt.tzinfo else dt.replace(tzinfo=TZ)


# ---------------------------------------------------------------- kural

def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def rule_matches_time(days: list[int], ranges: list, ts: datetime) -> bool:
    """Gün ve saat aralığı uyuyor mu. Gece yarısını aşan aralıkta (22:00-06:00) gün, aralığın başladığı
    gündür: Pazartesi seçiliyken Salı 03:00 uyar, Pazartesi 03:00 (Pazar gecesinin devamı) uymaz.
    ranges boşsa bütün gün; başlangıç = bitiş de bütün gün sayılır."""
    t = local(ts)
    day, minute = t.weekday(), t.hour * 60 + t.minute
    dayset = set(days or ())
    if not ranges:
        return day in dayset
    for r in ranges:
        a, b = _minutes(r[0]), _minutes(r[1])
        if a == b:
            if day in dayset:
                return True
        elif a < b:
            if day in dayset and a <= minute < b:
                return True
        else:   # gece yarısını aşıyor
            if minute >= a and day in dayset:
                return True
            if minute < b and (day - 1) % 7 in dayset:
                return True
    return False


def rule_matches(rule: NotifyRule, camera_id: str, direction: str, ts: datetime) -> bool:
    if not rule.active:
        return False
    if rule.direction in ("entry", "exit") and rule.direction != direction:
        return False
    if rule.cameras and camera_id not in rule.cameras:
        return False
    return rule_matches_time(rule.days, rule.ranges, ts)


def type_title(vessel_class: str | None) -> str:
    return TYPE_TR.get(vessel_class or "", UNKNOWN_TYPE)


def passage_values(ts: datetime, direction: str, vessel_class: str | None, camera_name: str) -> dict:
    t = local(ts)
    return {"tarih": t.strftime("%d.%m.%Y"), "saat": t.strftime("%H:%M:%S"), "gun": DAY_NAMES[t.weekday()],
            "tekne_turu": type_title(vessel_class), "yon": DIRECTION_TR.get(direction, direction),
            "kamera": camera_name}


def daily_values(s, day: datetime) -> dict:
    """O günün (İstanbul) sayıma giren giriş/çıkışları, tüm kameralar. Geçiş saatleri yerel ve saat dilimsiz."""
    from sqlalchemy import func

    from .models import Passage
    from .store import COUNTED

    start = local(day).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    rows = dict(s.execute(select(Passage.direction, func.count()).where(
        Passage.ts >= start, Passage.ts < start + timedelta(days=1), Passage.status.in_(COUNTED))
        .group_by(Passage.direction)).all())
    g, c = rows.get("entry", 0), rows.get("exit", 0)
    return {"gunluk_giris": str(g), "gunluk_cikis": str(c), "gunluk_fark": f"{g - c:+d}" if g != c else "0"}


def passage_extra(passage) -> dict:
    conf = passage.system_class_conf
    return {"tahmini_tur": type_title(passage.system_class),
            "guven": f"%{round(conf * 100)}" if conf is not None else "-",
            "sayim_durumu": STATUS_TR.get(passage.status, passage.status), "gecis_no": str(passage.id)}


def last_passage_values(s, camera_id: str, before: datetime | None = None) -> dict:
    from .models import Passage
    from .store import COUNTED

    q = select(Passage).where(Passage.camera_id == camera_id, Passage.status.in_(COUNTED))
    if before is not None:
        q = q.where(Passage.ts <= local(before).replace(tzinfo=None))
    p = s.scalars(q.order_by(Passage.ts.desc()).limit(1)).first()
    if p is None:
        return {"son_gecis": "Kayıt yok", "son_gecis_saati": "-", "son_gecis_turu": "-", "son_gecis_yonu": "-"}
    t, tur, yon = local(p.ts), type_title(p.vessel_class), DIRECTION_TR.get(p.direction, p.direction)
    when = t.strftime("%H:%M:%S") if t.date() == local(before or now_utc()).date() else t.strftime("%d.%m %H:%M")
    return {"son_gecis": f"{when} · {yon} · {tur}", "son_gecis_saati": when, "son_gecis_turu": tur,
            "son_gecis_yonu": yon}


# ---------------------------------------------------------------- varsayılanlar

def ensure_defaults(s) -> NotifySettings:
    """Varsayılan şablonlar ve ayar satırı (yoksa)."""
    have = {t.kind for t in s.scalars(select(NotifyTemplate))}
    made = {}
    for name, kind, body in DEFAULT_TEMPLATES:
        if kind not in have:
            t = NotifyTemplate(name=name, kind=kind, body=body)
            s.add(t)
            made[kind] = t
    st = s.get(NotifySettings, 1)
    if st is None:
        s.flush()
        st = NotifySettings(id=1, device_enabled=False, device_threshold_s=60, device_recipients=[],
                            down_template_id=made["cihaz_kopma"].id if "cihaz_kopma" in made else None,
                            up_template_id=made["cihaz_geri"].id if "cihaz_geri" in made else None)
        s.add(st)
    s.flush()
    return st


def _template(s, template_id: int | None, kind: str) -> tuple[str, bool]:
    """(metin, amblem). Kuralın şablonu yoksa ya da türü uymuyorsa o türün ilk şablonu."""
    t = s.get(NotifyTemplate, template_id) if template_id else None
    if t is None or t.kind != kind:
        t = s.scalar(select(NotifyTemplate).where(NotifyTemplate.kind == kind).order_by(NotifyTemplate.id))
    if t is None:
        return next(b for _, k, b in DEFAULT_TEMPLATES if k == kind), False
    return t.body, bool(t.logo)


def _template_body(s, template_id: int | None, kind: str) -> str:
    return _template(s, template_id, kind)[0]


# ---------------------------------------------------------------- kuyruğa alma

def photo_dir(data_dir: Path) -> Path:
    return data_dir / "bildirim" / "foto"


def enqueue_passage(s, passage, camera_name: str, frame=None, data_dir: Path | None = None) -> int:
    """Geçiş için uyan kurallara göre kuyruğa yazar (çağıranın oturumunda; commit çağıran yapar).
    Tekrar engeli: (geçiş, kural, alıcı) anahtarı tekildir; ayrıca kuralın bekleme süresi içinde aynı kamera,
    yön ve türde kuyruğa alınmış geçiş varsa yeni mesaj yazılmaz. Döner: kuyruğa yazılan mesaj sayısı."""
    rules = [r for r in s.scalars(select(NotifyRule).where(NotifyRule.active.is_(True)))
             if rule_matches(r, passage.camera_id, passage.direction, passage.ts)]
    if not rules:
        return 0
    recips = {r.id: r for r in s.scalars(select(NotifyRecipient).where(NotifyRecipient.active.is_(True)))}
    vals = passage_values(passage.ts, passage.direction, passage.vessel_class, camera_name)
    vals.update(passage_extra(passage))
    vals.update(daily_values(s, passage.ts))
    meta = {"kamera": passage.camera_id, "yon": passage.direction, "tur": passage.vessel_class or "",
            "ts": local(passage.ts).isoformat()}
    photo = None
    n = 0
    for rule in rules:
        if rule.cooldown_s and _recent_same(s, rule.id, meta, passage.ts, rule.cooldown_s):
            continue
        body, logo = _template(s, rule.template_id, "gecis")
        text = render(body, {**vals, "kural": rule.name})
        if rule.photo and photo is None and frame is not None and passage.x1 is not None and data_dir is not None:
            photo = _save_photo(frame, (passage.x1, passage.y1, passage.x2, passage.y2), passage.id, data_dir)
        for rid in dict.fromkeys(rule.recipients or ()):
            rc = recips.get(rid)
            if rc is None:
                continue
            s.add(NotifyMessage(kind="gecis", dedupe_key=f"gecis:{passage.id}:{rule.id}:{rc.id}",
                                passage_id=passage.id, rule_id=rule.id, recipient_id=rc.id, recipient_name=rc.name,
                                chat_id=rc.chat_id, text=text, photo_path=photo if rule.photo else None, logo=logo,
                                meta=meta))
            n += 1
    return n


def _recent_same(s, rule_id: int, meta: dict, ts: datetime, cooldown_s: int) -> bool:
    t = local(ts)
    rows = s.scalars(select(NotifyMessage.meta).where(NotifyMessage.rule_id == rule_id, NotifyMessage.kind == "gecis",
                                                      NotifyMessage.created_at >= now_utc() - timedelta(hours=1)))
    for m in rows:
        try:
            if (m.get("kamera"), m.get("yon"), m.get("tur")) != (meta["kamera"], meta["yon"], meta["tur"]):
                continue
            if abs((datetime.fromisoformat(m["ts"]) - t).total_seconds()) < cooldown_s:
                return True
        except (KeyError, ValueError, TypeError):
            continue
    return False


def _save_photo(frame, box, passage_id: int, data_dir: Path) -> str | None:
    """Geçiş anının kırpılmış görüntüsü (geçici; gönderimden sonra, en geç 24 sa içinde silinir)."""
    try:
        import cv2

        from .sources import crop_box

        d = photo_dir(data_dir)
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{passage_id}.jpg"
        cv2.imencode(".jpg", crop_box(frame, box, 960), [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tofile(str(f))
        return f.name
    except Exception as e:   # noqa: BLE001 - fotoğraf olmazsa mesaj metin gider
        log.warning("bildirim fotoğrafı kaydedilemedi: %s", e)
        return None


def enqueue_device(s, kind: str, outage: NotifyOutage, camera_name: str, now: datetime) -> int:
    """Cihaz kopma (cihaz_kopma) / geri gelme (cihaz_geri) mesajı; ayarlardaki alıcılara."""
    st = ensure_defaults(s)
    if not st.device_enabled:
        return 0
    tid = st.down_template_id if kind == "cihaz_kopma" else st.up_template_id
    end, begin = utc(outage.ended_at) or now, utc(outage.started_at)
    start = local(begin)
    vals = {"cihaz": camera_name, "durum": outage.reason,
            "kesinti_suresi": fmt_duration((end - begin).total_seconds()),
            "tarih": start.strftime("%d.%m.%Y"), "saat": start.strftime("%H:%M:%S"),
            "gun": DAY_NAMES[start.weekday()],
            "bitis_tarihi": local(end).strftime("%d.%m.%Y") if kind == "cihaz_geri" else "Devam ediyor",
            "bitis_saati": local(end).strftime("%H:%M:%S") if kind == "cihaz_geri" else "Devam ediyor",
            "esik_suresi": fmt_duration(st.device_threshold_s or 60)}
    vals.update(last_passage_values(s, outage.device, begin))
    vals.update(daily_values(s, now))
    if kind == "cihaz_geri":
        vals["durum"] = "Yeniden çalışıyor"
    body, logo = _template(s, tid, kind)
    text = render(body, vals)
    n = 0
    for rc in s.scalars(select(NotifyRecipient).where(NotifyRecipient.id.in_(st.device_recipients or [-1]),
                                                     NotifyRecipient.active.is_(True))):
        s.add(NotifyMessage(kind="cihaz", dedupe_key=f"{kind}:{outage.id}:{rc.id}", recipient_id=rc.id,
                            recipient_name=rc.name, chat_id=rc.chat_id, text=text, logo=logo,
                            meta={"cihaz": outage.device, "olay": kind, "kesinti": outage.id}))
        n += 1
    return n


# ---------------------------------------------------------------- cihaz izleme

def device_check(db, now: datetime | None = None) -> None:
    """Canlı sayımı açık her kamera için: servis kalp atışı ve akış durumu. Eşik süresi boyunca veri yoksa
    kesinti açılır ve bir kez uyarılır; düzelince kapanır, uyarılmışsa geri gelme bildirimi gider."""
    now = now or now_utc()
    with db.ops() as s:
        st = ensure_defaults(s)
        thr = max(10, int(st.device_threshold_s or 60))
        names = {c.id: c.name for c in s.scalars(select(Camera))}
        for lc in s.scalars(select(LiveCounting)):
            open_ = s.scalar(select(NotifyOutage).where(NotifyOutage.device == lc.camera_id,
                                                        NotifyOutage.ended_at.is_(None)))
            hb = utc(lc.heartbeat_at)
            if not lc.enabled:   # sayım kapatıldı: izlenmez, açık kesinti sessizce kapanır
                if open_:
                    open_.ended_at = now
                continue
            if hb is None or (now - hb).total_seconds() > thr:
                bad, since, reason = True, hb or now, "Canlı sayım servisi yanıt vermiyor"
            elif lc.status != "canlı":
                bad, since, reason = True, now, f"Kamera görüntüsü yok{': ' + lc.detail if lc.detail else ''}"
            else:
                bad, since, reason = False, None, ""
            if bad:
                if open_ is None:
                    open_ = NotifyOutage(device=lc.camera_id, reason=reason[:255], started_at=since)
                    s.add(open_)
                    s.flush()
                if open_.notified_at is None and (now - utc(open_.started_at)).total_seconds() >= thr:
                    open_.reason = reason[:255]
                    open_.notified_at = now
                    enqueue_device(s, "cihaz_kopma", open_, names.get(lc.camera_id, lc.camera_id), now)
            elif open_ is not None:
                open_.ended_at = now
                if open_.notified_at is not None:
                    enqueue_device(s, "cihaz_geri", open_, names.get(lc.camera_id, lc.camera_id), now)
        s.commit()


# ---------------------------------------------------------------- gönderim

def backoff_s(attempts: int) -> float:
    return min(BACKOFF_MAX_S, 5.0 * (2 ** max(0, attempts - 1)))


def claim(s, msg_id: int, now: datetime) -> bool:
    """Satırı bu işçiye alır (koşullu güncelleme; aynı anda yalnızca biri başarır)."""
    r = s.execute(update(NotifyMessage)
                  .where(NotifyMessage.id == msg_id,
                         or_(NotifyMessage.status == "bekliyor",
                             (NotifyMessage.status == "gonderiliyor") & (NotifyMessage.locked_until < now)))
                  .values(status="gonderiliyor", locked_until=now + timedelta(seconds=LOCK_S),
                          attempts=NotifyMessage.attempts + 1))
    s.commit()
    return r.rowcount == 1


def send_due(db, client, data_dir: Path | None = None, now: datetime | None = None, limit: int = 20) -> int:
    """Zamanı gelmiş mesajları gönderir. Döner: denenen mesaj sayısı."""
    from .telegram import SendError

    now = now or now_utc()
    with db.ops() as s:
        ids = list(s.scalars(select(NotifyMessage.id).where(
            or_((NotifyMessage.status == "bekliyor") & (NotifyMessage.next_try_at <= now),
                (NotifyMessage.status == "gonderiliyor") & (NotifyMessage.locked_until < now)))
            .order_by(NotifyMessage.next_try_at, NotifyMessage.id).limit(limit)))
    done = 0
    for mid in ids:
        with db.ops() as s:
            if not claim(s, mid, now):
                continue
            m = s.get(NotifyMessage, mid)
            done += 1
            try:
                photo = None
                if m.photo_path and data_dir is not None:
                    f = photo_dir(data_dir) / Path(m.photo_path).name
                    photo = f.read_bytes() if f.is_file() else None
                if m.logo:
                    photo = with_logo(photo)
                if photo is not None and len(m.text) <= 1024:
                    try:
                        client.send_photo(m.chat_id, photo, m.text)
                    except SendError as e:
                        if e.retry_after is not None or not e.permanent:
                            raise
                        client.send_message(m.chat_id, m.text)   # fotoğraf reddedildi: metin olarak gönder
                        m.last_error = f"Fotoğraf gönderilemedi, metin gitti: {e}"[:255]
                else:
                    client.send_message(m.chat_id, m.text)
                m.status, m.sent_at, m.locked_until = "gonderildi", now_utc(), None
            except SendError as e:
                m.last_error = str(e)[:255]
                m.locked_until = None
                if e.permanent or m.attempts >= MAX_ATTEMPTS:
                    m.status = "basarisiz"
                else:
                    wait = e.retry_after if e.retry_after is not None else backoff_s(m.attempts)
                    m.status, m.next_try_at = "bekliyor", now + timedelta(seconds=wait)
            except Exception as e:   # noqa: BLE001 - beklenmeyen hata: yeniden dene
                from .telegram import scrub

                m.last_error = scrub(f"Beklenmeyen hata: {e}")[:255]
                m.status, m.locked_until = "bekliyor", None
                m.next_try_at = now + timedelta(seconds=backoff_s(m.attempts))
                if m.attempts >= MAX_ATTEMPTS:
                    m.status = "basarisiz"
            s.commit()
    return done


LOGO_FILE = Path(__file__).resolve().parents[2] / "frontend" / "app" / "img" / "logo.png"   # isteğe bağlı; yoksa yalnızca bant
LOGO_BG = (92, 59, 23)           # #173B5C, panelin koyu laciverti (BGR); koyu yelken de seçilsin
LOGO_RATIO = 0.2                 # bant yüksekliği / genişlik: Telegram'da ince bir başlık şeridi gibi durur
LOGO_FILL = 0.62                 # amblemin bant yüksekliğindeki payı
_logo_cache: dict[int, object] = {}


def logo_banner(width: int):
    """Lacivert zemin üzerinde ortalanmış amblem (BGR; frontend/app/img/logo.png). Amblem beyaz yazılı ve şeffaf olduğu
    için sohbet zemininde kaybolmasın diye panelin lacivert rengiyle bant yapılır."""
    import cv2
    import numpy as np

    width = int(width)
    if width in _logo_cache:
        return _logo_cache[width].copy()
    h = max(60, round(width * LOGO_RATIO))
    band = np.empty((h, width, 3), np.uint8)
    band[:] = LOGO_BG
    src = cv2.imdecode(np.fromfile(str(LOGO_FILE), np.uint8), cv2.IMREAD_UNCHANGED) if LOGO_FILE.exists() else None
    if src is not None:
        if src.ndim == 2:
            src = cv2.cvtColor(src, cv2.COLOR_GRAY2BGRA)
        if src.shape[2] == 3:
            src = np.dstack([src, np.full(src.shape[:2], 255, np.uint8)])
        lh = round(h * LOGO_FILL)
        lw = min(round(src.shape[1] * lh / src.shape[0]), width - 20)
        lh = round(src.shape[0] * lw / src.shape[1])
        logo = cv2.resize(src, (lw, lh), interpolation=cv2.INTER_AREA)
        x, y = (width - lw) // 2, (h - lh) // 2
        a = logo[:, :, 3:4].astype(np.float32) / 255
        roi = band[y:y + lh, x:x + lw].astype(np.float32)
        band[y:y + lh, x:x + lw] = (logo[:, :, :3] * a + roi * (1 - a)).astype(np.uint8)
    _logo_cache[width] = band
    return band.copy()


def with_logo(photo: bytes | None) -> bytes | None:
    """Fotoğraf yoksa yalnız amblem bandı; varsa bant fotoğrafın üstüne eklenir. Hata olursa eski davranış."""
    try:
        import cv2
        import numpy as np

        img = cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR) if photo else None
        if img is None:
            out = logo_banner(1000)
        else:
            if img.shape[1] < 640:
                k = 640 / img.shape[1]
                img = cv2.resize(img, (640, round(img.shape[0] * k)), interpolation=cv2.INTER_CUBIC)
            out = np.vstack([logo_banner(img.shape[1]), img])
        ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 90])
        return buf.tobytes() if ok else photo
    except Exception as e:   # noqa: BLE001 - amblem eklenemezse mesaj yine gider
        log.warning("amblem eklenemedi: %s", e)
        return photo


def cleanup_photos(db, data_dir: Path) -> None:
    """Gönderimi biten ya da 24 saatten eski geçici fotoğrafları siler."""
    d = photo_dir(data_dir)
    if not d.is_dir():
        return
    with db.ops() as s:
        pending = set(s.scalars(select(NotifyMessage.photo_path).where(
            NotifyMessage.photo_path.is_not(None), NotifyMessage.status.in_(("bekliyor", "gonderiliyor")))))
    limit = time.time() - PHOTO_KEEP_H * 3600
    for f in d.glob("*.jpg"):
        try:
            if f.name not in pending or f.stat().st_mtime < limit:
                f.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- işçi

def external_ping_url() -> str:
    import os

    from .settings import ENV_FILE, _load_env_file

    return (os.environ.get("LIMAN_DIS_IZLEME_URL") or _load_env_file(ENV_FILE).get("LIMAN_DIS_IZLEME_URL", "")).strip()


class Worker:
    """Panel sürecinde arka plan işçisi: kuyruğu gönderir, cihazları denetler, dış izlemeye sinyal yollar."""

    def __init__(self, db, client=None) -> None:
        from .telegram import TelegramClient

        self.db, self.client = db, client or TelegramClient()
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.last_tick: datetime | None = None
        self.last_ping_ok: bool | None = None

    def start(self) -> None:
        with self.db.ops() as s:
            ensure_defaults(s)
            s.commit()
        self.thread = threading.Thread(target=self.run, name="bildirim", daemon=True)
        self.thread.start()

    def run(self) -> None:
        last_dev = last_ping = last_clean = last_disk = 0.0
        data_dir = self.db.settings.data_dir
        saklama_gunu = None   # saklama işinin son çalıştığı gün (03:30'dan sonraki ilk tur, günde bir)
        while not self.stop.is_set():
            t = time.monotonic()
            try:
                if t - last_dev >= DEVICE_EVERY_S:
                    last_dev = t
                    device_check(self.db)
                send_due(self.db, self.client, data_dir)
                if t - last_clean >= 600:
                    last_clean = t
                    cleanup_photos(self.db, data_dir)
                if t - last_disk >= 3600:
                    last_disk = t
                    from .saklama import disk_check

                    disk_check(self.db)
                now_l = datetime.now()
                if (now_l.hour, now_l.minute) >= (3, 30) and saklama_gunu != now_l.date():
                    saklama_gunu = now_l.date()
                    from .saklama import run as saklama_run

                    saklama_run(self.db)
                url = external_ping_url()
                if url and t - last_ping >= PING_EVERY_S:
                    last_ping = t
                    from .telegram import ping

                    self.last_ping_ok = ping(url)
                self.last_tick = now_utc()
            except Exception as e:   # noqa: BLE001 - işçi durmasın
                from .telegram import scrub

                log.error("bildirim işçisi: %s", scrub(e))
            self.stop.wait(TICK_S)


_worker: Worker | None = None


def start_worker(db) -> Worker:
    global _worker
    if _worker is None:
        _worker = Worker(db)
        _worker.start()
    return _worker


def worker_state() -> dict:
    w = _worker
    alive = bool(w and w.thread and w.thread.is_alive())
    return {"calisiyor": alive, "son_tur": w.last_tick.isoformat() if w and w.last_tick else None,
            "dis_izleme_son": w.last_ping_ok if w else None}


def today_local() -> date:
    return datetime.now(TZ).date()
