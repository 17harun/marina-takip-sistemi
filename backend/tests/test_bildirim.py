"""Telegram bildirimleri: kurallar, tekrar engeli, kuyruk/işçi, cihaz izleme, API ve güvenlik.

Telegram'a gerçek istek gitmez: FakeTelegram aynı arayüzü (send_message / send_photo) taklit eder.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from liman_api import bildirim as B
from liman_api.telegram import SendError

from test_api import H, env, login  # noqa: F401 - pytest fikstürü

TZ = B.TZ


class FakeTelegram:
    def __init__(self, fail: list | None = None):
        self.sent: list[tuple] = []
        self.fail = list(fail or [])   # sırayla fırlatılacak hatalar (None = başarılı)

    def _next(self):
        if self.fail:
            e = self.fail.pop(0)
            if e is not None:
                raise e

    def send_message(self, chat_id, text):
        self._next()
        self.sent.append(("msg", chat_id, text))
        return len(self.sent)

    def send_photo(self, chat_id, photo, caption):
        self._next()
        self.sent.append(("photo", chat_id, caption, len(photo)))
        return len(self.sent)


def local_dt(s: str) -> datetime:
    """Kamera saati gibi saat dilimsiz yerel zaman."""
    return datetime.fromisoformat(s)


# ------------------------------------------------------------------ kural zamanı

def test_overnight_range_counts_start_day():
    # 2026-11-30 Pazartesi. Kural yalnızca Pazartesi 22:00-06:00.
    days, ranges = [0], [["22:00", "06:00"]]
    assert B.rule_matches_time(days, ranges, local_dt("2026-11-30T23:30:00"))      # Pzt 23:30
    assert B.rule_matches_time(days, ranges, local_dt("2026-12-01T03:00:00"))      # Salı 03:00 = Pzt gecesi
    assert not B.rule_matches_time(days, ranges, local_dt("2026-11-30T03:00:00"))  # Pzt 03:00 = Pazar gecesi
    assert not B.rule_matches_time(days, ranges, local_dt("2026-12-01T22:30:00"))  # Salı 22:30
    assert not B.rule_matches_time(days, ranges, local_dt("2026-12-01T06:00:00"))  # bitiş hariç
    assert B.rule_matches_time(days, ranges, local_dt("2026-11-30T22:00:00"))      # başlangıç dahil


def test_sunday_night_wraps_to_monday():
    days, ranges = [6], [["21:00", "02:00"]]   # Pazar gecesi
    assert B.rule_matches_time(days, ranges, local_dt("2026-11-30T01:30:00"))      # Pzt 01:30 -> Pazar
    assert not B.rule_matches_time(days, ranges, local_dt("2026-11-30T21:30:00"))  # Pzt 21:30


def test_day_selection_and_multiple_ranges():
    days, ranges = [0, 1, 2, 3, 4], [["08:00", "12:00"], ["14:00", "18:00"]]
    assert B.rule_matches_time(days, ranges, local_dt("2026-12-02T09:00:00"))      # Çarşamba sabah
    assert B.rule_matches_time(days, ranges, local_dt("2026-12-02T15:00:00"))      # Çarşamba öğleden sonra
    assert not B.rule_matches_time(days, ranges, local_dt("2026-12-02T13:00:00"))  # aradaki boşluk
    assert not B.rule_matches_time(days, ranges, local_dt("2026-12-05T09:00:00"))  # Cumartesi
    assert B.rule_matches_time([5], [], local_dt("2026-12-05T03:00:00"))           # aralık yok = bütün gün
    assert not B.rule_matches_time([], [], local_dt("2026-12-05T03:00:00"))        # gün seçilmemiş


def test_aware_utc_time_is_converted_to_istanbul():
    # 2026-11-30 20:30 UTC = 23:30 İstanbul (Pazartesi)
    ts = datetime(2026, 11, 30, 20, 30, tzinfo=timezone.utc)
    assert B.rule_matches_time([0], [["22:00", "06:00"]], ts)


# ------------------------------------------------------------------ şablon

def test_template_validation_and_render():
    assert B.template_errors("{yon} {tekne_turu} {tarih} {saat} {kamera}", "gecis") == []
    assert B.template_errors("{cihaz} {durum} {kesinti_suresi}", "cihaz_kopma") == []
    errs = B.template_errors("{yon} {plaka}", "gecis")
    assert errs == ["Bilinmeyen alan: {plaka}"]
    assert "Bilinmeyen alan: {cihaz}" in B.template_errors("{cihaz}", "gecis")
    assert B.template_errors("", "gecis") == ["Şablon boş olamaz"]
    # str.format kullanılmaz: öznitelik erişimi çalışmaz, metin olduğu gibi kalır
    assert B.render("{yon.__class__} {yon}", {"yon": "Giriş"}) == "{yon.__class__} Giriş"
    assert B.fmt_duration(252) == "4 dk 12 sn"
    assert B.fmt_duration(3600 * 26 + 5) == "1 gün 2 sa 5 sn"


# ------------------------------------------------------------------ uçtan uca: geçiş -> kuyruk -> gönderim

def _setup(db, **rule):
    from liman_api.models import NotifyRecipient, NotifyRule

    with db.ops() as s:
        B.ensure_defaults(s)
        rc = NotifyRecipient(name="Ofis", chat_id="123456")
        s.add(rc)
        s.flush()
        tpl = s.scalar(B.select(B.NotifyTemplate).where(B.NotifyTemplate.kind == "gecis"))
        r = NotifyRule(name="Gece", days=list(range(7)), ranges=[], cameras=[], recipients=[rc.id],
                       template_id=tpl.id, direction="both", cooldown_s=30)
        for k, v in rule.items():
            setattr(r, k, v)
        s.add(r)
        s.commit()
        return rc.id, r.id


def _add(db, ts, direction="entry", cls="motoryat", notify=True, cam="kamera1", suggested=None):
    from liman_api.store import PassageStore

    frame = np.full((1080, 1920, 3), 90, np.uint8)
    return PassageStore(db).add(cam, None, local_dt(ts), direction, cls, 0.9, 1, (500.0, 200.0, 700.0, 260.0),
                                False, frame, model="t", suggested=suggested, notify=notify)


def _msgs(db):
    from sqlalchemy import select

    from liman_api.models import NotifyMessage

    with db.ops() as s:
        return list(s.scalars(select(NotifyMessage).order_by(NotifyMessage.id)))


def test_passage_enqueued_and_sent(env):
    _, db = env
    _setup(db)
    pid = _add(db, "2026-11-30T23:30:00")
    ms = _msgs(db)
    assert len(ms) == 1 and ms[0].passage_id == pid and ms[0].status == "bekliyor"
    assert "Giriş" in ms[0].text and "Motoryat" in ms[0].text and ms[0].text.startswith("🕒 30.11.2026 · 23:30:00")
    tg = FakeTelegram()
    assert B.send_due(db, tg) == 1
    assert tg.sent[0][:2] == ("msg", "123456")
    assert _msgs(db)[0].status == "gonderildi"
    assert B.send_due(db, tg) == 0 and len(tg.sent) == 1   # ikinci kez gitmez


def test_unknown_type_shows_bilinmiyor(env):
    _, db = env
    _setup(db)
    _add(db, "2026-11-30T10:00:00", cls="bilinmiyor")
    assert "Bilinmiyor" in _msgs(db)[0].text


def test_archive_passages_do_not_notify(env):
    _, db = env
    _setup(db)
    _add(db, "2026-11-30T10:00:00", notify=False)
    assert _msgs(db) == []


def test_rule_filters_direction_camera_time(env):
    _, db = env
    _setup(db, direction="exit", cameras=["kamera2"], days=[0], ranges=[["22:00", "06:00"]])
    _add(db, "2026-11-30T23:00:00", direction="entry", cam="kamera2")    # yön uymuyor
    _add(db, "2026-11-30T23:01:00", direction="exit", cam="kamera1")     # kamera uymuyor
    _add(db, "2026-11-30T12:00:00", direction="exit", cam="kamera2")     # saat uymuyor
    assert _msgs(db) == []
    _add(db, "2026-12-01T02:00:00", direction="exit", cam="kamera2")     # Pzt gecesi, Salı 02:00
    assert len(_msgs(db)) == 1


def test_duplicate_and_cooldown(env):
    _, db = env
    _setup(db, cooldown_s=30)
    _add(db, "2026-11-30T10:00:00")
    _add(db, "2026-11-30T10:00:20")                      # 20 sn sonra aynı kamera/yön/tür: tekrar sayılır
    _add(db, "2026-11-30T10:00:20", direction="exit")    # yön farklı: gider
    _add(db, "2026-11-30T10:01:00")                      # 60 sn sonra: gider
    assert len(_msgs(db)) == 3
    # aynı (geçiş, kural, alıcı) iki kez kuyruğa giremez
    from sqlalchemy.exc import IntegrityError

    from liman_api.models import NotifyMessage
    m = _msgs(db)[0]
    with db.ops() as s, pytest.raises(IntegrityError):
        s.add(NotifyMessage(kind="gecis", dedupe_key=m.dedupe_key, chat_id="1", text="x"))
        s.commit()


def test_inactive_recipient_and_rule_skipped(env):
    from liman_api.models import NotifyRecipient, NotifyRule

    _, db = env
    rid, ruid = _setup(db)
    with db.ops() as s:
        s.get(NotifyRecipient, rid).active = False
        s.commit()
    _add(db, "2026-11-30T10:00:00")
    assert _msgs(db) == []
    with db.ops() as s:
        s.get(NotifyRecipient, rid).active = True
        s.get(NotifyRule, ruid).active = False
        s.commit()
    _add(db, "2026-11-30T11:00:00")
    assert _msgs(db) == []


def test_retry_backoff_rate_limit_and_permanent(env):
    _, db = env
    _setup(db)
    _add(db, "2026-11-30T10:00:00")
    t0 = datetime.now(timezone.utc)
    tg = FakeTelegram(fail=[SendError("Bağlantı hatası: ağ yok")])
    B.send_due(db, tg, now=t0)
    m = _msgs(db)[0]
    assert m.status == "bekliyor" and m.attempts == 1 and "ağ yok" in m.last_error
    nxt = m.next_try_at if m.next_try_at.tzinfo else m.next_try_at.replace(tzinfo=timezone.utc)
    assert 4 <= (nxt - t0).total_seconds() <= 6                          # 5 sn sonra
    assert B.send_due(db, tg, now=t0 + timedelta(seconds=1)) == 0       # vakti gelmeden denenmez
    tg.fail = [SendError("Telegram hız sınırı", retry_after=42)]
    B.send_due(db, tg, now=t0 + timedelta(seconds=10))
    m = _msgs(db)[0]
    nxt = m.next_try_at if m.next_try_at.tzinfo else m.next_try_at.replace(tzinfo=timezone.utc)
    assert m.attempts == 2 and abs((nxt - (t0 + timedelta(seconds=10))).total_seconds() - 42) < 1
    B.send_due(db, tg, now=t0 + timedelta(seconds=60))
    assert _msgs(db)[0].status == "gonderildi" and len(tg.sent) == 1
    # kalıcı hata: yeniden denenmez
    _add(db, "2026-11-30T12:00:00")
    tg.fail = [SendError("Telegram reddetti (400): chat not found", permanent=True)]
    B.send_due(db, tg, now=t0 + timedelta(seconds=120))
    assert _msgs(db)[1].status == "basarisiz" and "chat not found" in _msgs(db)[1].last_error
    assert B.backoff_s(1) == 5 and B.backoff_s(20) == B.BACKOFF_MAX_S


def test_two_workers_cannot_send_same_message(env):
    _, db = env
    _setup(db)
    _add(db, "2026-11-30T10:00:00")
    mid = _msgs(db)[0].id
    now = datetime.now(timezone.utc)
    with db.ops() as s1, db.ops() as s2:
        assert B.claim(s1, mid, now) is True
        assert B.claim(s2, mid, now) is False                              # ikinci işçi alamaz
    tg = FakeTelegram()
    assert B.send_due(db, tg, now=now) == 0                                # kilitli satır atlanır
    assert B.send_due(db, tg, now=now + timedelta(seconds=B.LOCK_S + 1)) == 1   # kilit süresi geçince alınır
    assert len(tg.sent) == 1


def test_photo_sent_and_fallback_to_text(env, tmp_path):
    _, db = env
    _setup(db, photo=True)
    from liman_api.store import PassageStore
    frame = np.full((1080, 1920, 3), 90, np.uint8)
    PassageStore(db).add("kamera1", None, local_dt("2026-11-30T10:00:00"), "entry", "motoryat", 0.9, 1,
                         (500.0, 200.0, 700.0, 260.0), False, frame, model="t", notify=True)
    m = _msgs(db)[0]
    assert m.photo_path and (B.photo_dir(db.settings.data_dir) / m.photo_path).is_file()
    tg = FakeTelegram()
    B.send_due(db, tg, db.settings.data_dir)
    assert tg.sent[0][0] == "photo"
    # fotoğraf reddedilirse metin gider
    PassageStore(db).add("kamera1", None, local_dt("2026-11-30T11:00:00"), "entry", "motoryat", 0.9, 1,
                         (500.0, 200.0, 700.0, 260.0), False, frame, model="t", notify=True)
    tg.fail = [SendError("Telegram reddetti (400): IMAGE_PROCESS_FAILED", permanent=True)]
    B.send_due(db, tg, db.settings.data_dir)
    assert tg.sent[-1][0] == "msg" and _msgs(db)[1].status == "gonderildi"
    # fotoğraf dosyası yoksa (silinmiş / alınamamış) metin gider
    PassageStore(db).add("kamera1", None, local_dt("2026-11-30T12:00:00"), "entry", "motoryat", 0.9, 1,
                         (500.0, 200.0, 700.0, 260.0), False, None, model="t", notify=True)
    B.send_due(db, tg, db.settings.data_dir)
    assert tg.sent[-1][0] == "msg"
    B.cleanup_photos(db, db.settings.data_dir)
    assert list(B.photo_dir(db.settings.data_dir).glob("*.jpg")) == []


# ------------------------------------------------------------------ cihaz izleme

def _device_setup(db, enabled=True):
    from liman_api.models import LiveCounting, NotifyRecipient

    with db.ops() as s:
        st = B.ensure_defaults(s)
        rc = NotifyRecipient(name="Teknik", chat_id="-100777")
        s.add(rc)
        s.flush()
        st.device_enabled, st.device_threshold_s, st.device_recipients = enabled, 60, [rc.id]
        s.merge(LiveCounting(camera_id="kamera1", enabled=True, status="canlı",
                             heartbeat_at=datetime.now(timezone.utc)))
        s.commit()


def _hb(db, when, status="canlı"):
    from liman_api.models import LiveCounting

    with db.ops() as s:
        lc = s.get(LiveCounting, "kamera1")
        lc.heartbeat_at, lc.status = when, status
        s.commit()


def test_device_down_once_then_recovery(env):
    _, db = env
    _device_setup(db)
    t0 = datetime.now(timezone.utc)
    _hb(db, t0)
    B.device_check(db, t0 + timedelta(seconds=30))
    assert _msgs(db) == []                                     # 30 sn: eşik altı
    B.device_check(db, t0 + timedelta(seconds=61))
    ms = _msgs(db)
    assert len(ms) == 1 and ms[0].kind == "cihaz" and "veri üretmiyor" in ms[0].text and ms[0].chat_id == "-100777"
    for k in range(5):                                         # kesinti sürüyor: tekrar uyarı yok
        B.device_check(db, t0 + timedelta(seconds=70 + k * 10))
    assert len(_msgs(db)) == 1
    _hb(db, t0 + timedelta(seconds=300))                       # geri geldi
    B.device_check(db, t0 + timedelta(seconds=301))
    ms = _msgs(db)
    assert len(ms) == 2 and "yeniden çalışıyor" in ms[1].text and "5 dk 1 sn" in ms[1].text
    B.device_check(db, t0 + timedelta(seconds=310))
    assert len(_msgs(db)) == 2


def test_stream_down_with_service_alive(env):
    _, db = env
    _device_setup(db)
    t0 = datetime.now(timezone.utc)
    _hb(db, t0, status="hata")
    B.device_check(db, t0)                                     # kesinti açılır
    _hb(db, t0 + timedelta(seconds=65), status="hata")         # servis yaşıyor, görüntü yok
    B.device_check(db, t0 + timedelta(seconds=65))
    ms = _msgs(db)
    assert len(ms) == 1 and "Kamera görüntüsü yok" in ms[0].text


def test_short_blip_and_disabled(env):
    _, db = env
    _device_setup(db)
    t0 = datetime.now(timezone.utc)
    _hb(db, t0, status="bağlanıyor")
    B.device_check(db, t0)
    _hb(db, t0 + timedelta(seconds=20))
    B.device_check(db, t0 + timedelta(seconds=20))             # 20 sn'lik kopma: mesaj yok
    assert _msgs(db) == []
    from liman_api.models import NotifySettings
    with db.ops() as s:
        s.get(NotifySettings, 1).device_enabled = False
        s.commit()
    _hb(db, t0 - timedelta(hours=1))
    B.device_check(db, t0 + timedelta(seconds=200))            # uyarı kapalı: kesinti tutulur, mesaj gitmez
    assert _msgs(db) == []


# ------------------------------------------------------------------ token ve API

def test_token_never_in_errors(monkeypatch):
    from liman_api import telegram

    tok = "123456:ABC-gizli-token"
    monkeypatch.setenv("LIMAN_TELEGRAM_TOKEN", tok)
    assert telegram.scrub(f"https://api.telegram.org/bot{tok}/sendMessage hata") == \
        "https://api.telegram.org/bot***/sendMessage hata"

    def boom(*a, **k):
        from urllib import error
        raise error.URLError(f"bağlanılamadı: /bot{tok}/sendMessage")

    monkeypatch.setattr(telegram.request, "urlopen", boom)
    with pytest.raises(SendError) as ei:
        telegram.TelegramClient().send_message("1", "x")
    assert tok not in str(ei.value) and "***" in str(ei.value)


def test_missing_token_keeps_message_pending(env, monkeypatch):
    from liman_api import telegram

    _, db = env
    monkeypatch.setattr(telegram, "bot_token", lambda: "")
    _setup(db)
    _add(db, "2026-11-30T10:00:00")
    B.send_due(db, telegram.TelegramClient())
    m = _msgs(db)[0]
    assert m.status == "bekliyor" and "token tanımlı değil" in m.last_error


def test_api_permissions_and_validation(env):
    client, db = env
    login(client, "operator1")
    assert client.get("/api/bildirim/kurallar").status_code == 403
    login(client, "yonetici1")
    assert client.get("/api/bildirim/durum").json()["alanlar"]["gecis"]
    bad = client.post("/api/bildirim/alicilar", json={"name": "X", "chat_id": "abc"}, headers=H)
    assert bad.status_code == 422
    rc = client.post("/api/bildirim/alicilar", json={"name": "Ofis", "chat_id": "-100123"}, headers=H).json()
    tpls = client.get("/api/bildirim/sablonlar").json()
    gecis_t = next(t for t in tpls if t["kind"] == "gecis")
    r = client.post("/api/bildirim/kurallar", headers=H, json={"name": "Gece", "days": [0, 6], "ranges": [["22:00", "06:00"]],
                                                              "recipients": [rc["id"]], "template_id": gecis_t["id"]})
    assert r.status_code == 200, r.text
    assert client.post("/api/bildirim/kurallar", headers=H, json={"name": "X", "ranges": [["25:00", "06:00"]]}).status_code == 422
    assert client.post("/api/bildirim/kurallar", headers=H, json={"name": "X", "days": [9]}).status_code == 422
    assert client.post("/api/bildirim/kurallar", headers=H, json={"name": "X", "recipients": [999]}).status_code == 422
    assert client.post("/api/bildirim/kurallar", headers=H, json={"name": "X", "cameras": ["yok"]}).status_code == 422
    # şablon: bilinmeyen alan reddedilir; önizleme hatayı gösterir
    assert client.post("/api/bildirim/sablonlar", headers=H, json={"name": "T", "kind": "gecis", "body": "{plaka}"}).status_code == 422
    pv = client.post("/api/bildirim/sablonlar/onizleme", headers=H, json={"kind": "gecis", "body": "{yon} {plaka}"}).json()
    assert pv["errors"] == ["Bilinmeyen alan: {plaka}"] and pv["text"].startswith("Giriş")
    # kullanımdaki şablon silinemez; alıcı silinince kuraldan da çıkar
    assert client.delete(f"/api/bildirim/sablonlar/{gecis_t['id']}", headers=H).status_code == 422
    assert client.delete(f"/api/bildirim/alicilar/{rc['id']}", headers=H).status_code == 200
    assert client.get("/api/bildirim/kurallar").json()[0]["recipients"] == []
    # cihaz ayarı
    assert client.put("/api/bildirim/cihaz", headers=H, json={"device_enabled": True, "device_threshold_s": 5}).status_code == 422
    assert client.put("/api/bildirim/cihaz", headers=H, json={"device_enabled": True, "device_threshold_s": 90}).json()["device_threshold_s"] == 90
    # denetim kaydına yazıldı
    acts = {a["action"] for a in client.get("/api/denetim?limit=50").json()}
    assert {"bildirim_alici_eklendi", "bildirim_kural_eklendi", "bildirim_alici_silindi"} <= acts


def test_api_history_and_resend(env):
    client, db = env
    _setup(db)
    _add(db, "2026-11-30T10:00:00")
    B.send_due(db, FakeTelegram(fail=[SendError("chat not found", permanent=True)]))
    login(client, "yonetici1")
    rows = client.get("/api/bildirim/gecmis?durum=basarisiz").json()
    assert len(rows) == 1 and rows[0]["error"] == "chat not found"
    assert client.get("/api/bildirim/gecmis?durum=gonderildi").json() == []
    r = client.post(f"/api/bildirim/gecmis/{rows[0]['id']}/yeniden", headers=H).json()
    assert r["status"] == "bekliyor" and r["attempts"] == 0
    tg = FakeTelegram()
    B.send_due(db, tg)
    assert client.get("/api/bildirim/gecmis?durum=gonderildi").json()[0]["id"] == rows[0]["id"]


def test_test_message_endpoint(env, monkeypatch):
    from liman_api import telegram

    client, db = env
    sent = []
    monkeypatch.setattr(telegram.TelegramClient, "send_message", lambda self, c, t: sent.append((c, t)) or 1)
    login(client, "yonetici1")
    rc = client.post("/api/bildirim/alicilar", json={"name": "Ofis", "chat_id": "42"}, headers=H).json()
    assert client.post(f"/api/bildirim/alicilar/{rc['id']}/test", headers=H).status_code == 200
    assert sent and sent[0][0] == "42" and "test mesajı" in sent[0][1]
    assert client.get("/api/bildirim/gecmis?tur=test").json()[0]["status"] == "gonderildi"

    def fail(self, c, t):
        raise SendError("Telegram reddetti (400): chat not found", permanent=True)
    monkeypatch.setattr(telegram.TelegramClient, "send_message", fail)
    r = client.post(f"/api/bildirim/alicilar/{rc['id']}/test", headers=H)
    assert r.status_code == 502 and "chat not found" in r.json()["detail"]


# ------------------------------------------------------------------ ek şablon alanları
def _set_template(db, kind, body):
    from sqlalchemy import select

    with db.ops() as s:
        for t in s.scalars(select(B.NotifyTemplate).where(B.NotifyTemplate.kind == kind)):
            t.body = body
        s.commit()


def test_every_field_has_label_and_sample():
    for kind, fields in B.FIELDS.items():
        for f in fields:
            assert f in B.FIELD_TR and f in B.SAMPLE, (kind, f)
        body = " ".join("{%s}" % f for f in fields)
        assert B.template_errors(body, kind) == []
        assert "{" not in B.render(body, B.SAMPLE)


def test_passage_extra_fields(env):
    _, db = env
    _setup(db, cooldown_s=0)
    _set_template(db, "gecis", "{gun}|{tahmini_tur}|{guven}|{sayim_durumu}|{kural}|{gecis_no}|"
                               "{gunluk_giris}/{gunluk_cikis}/{gunluk_fark}")
    _add(db, "2026-11-30T09:00:00", direction="exit")
    _add(db, "2026-11-29T09:00:00")                      # önceki gün: bugünkü sayıya girmez
    pid = _add(db, "2026-11-30T10:00:00", suggested=("motoryat", 0.94))
    parts = _msgs(db)[-1].text.split("|")
    assert parts[0] == "Pazartesi" and parts[1] == "Motoryat" and parts[2] == "%94"
    assert _msgs(db)[0].text.split("|")[2] == "-"        # tür modeli önerisi yoksa güven boş
    assert parts[3] in ("Sistem saydı", "Onay bekliyor") and parts[4] == "Gece" and parts[5] == str(pid)
    assert parts[6] == "1/1/0"                           # 09:00 çıkış + 10:00 giriş (bu geçiş dahil)


def test_device_extra_fields(env):
    _, db = env
    _device_setup(db)
    now = datetime.now(timezone.utc)
    last = now.astimezone(TZ).replace(tzinfo=None) - timedelta(minutes=5)
    _add(db, last.isoformat(timespec="seconds"), direction="exit", cls="yelkenli", notify=False)
    body = "{gun}|{bitis_saati}|{esik_suresi}|{son_gecis}|{son_gecis_turu}|{son_gecis_yonu}|{gunluk_cikis}"
    _set_template(db, "cihaz_kopma", body)
    _set_template(db, "cihaz_geri", body)
    _hb(db, now)
    B.device_check(db, now + timedelta(seconds=61))
    down = _msgs(db)[-1].text.split("|")
    assert down[0] == B.DAY_NAMES[now.astimezone(TZ).weekday()] and down[1] == "Devam ediyor"
    assert down[2] == "1 dk" and down[3].endswith("Çıkış · Yelkenli") and down[4:6] == ["Yelkenli", "Çıkış"]
    assert down[6] == "1"
    _hb(db, now + timedelta(seconds=200))
    B.device_check(db, now + timedelta(seconds=201))
    up = _msgs(db)[-1].text.split("|")
    assert up[1] == (now + timedelta(seconds=201)).astimezone(TZ).strftime("%H:%M:%S")


# ------------------------------------------------------------------ amblem
def test_default_templates_start_with_date_time():
    for _, kind, body in B.DEFAULT_TEMPLATES:
        assert body.startswith("🕒 {")
        assert B.template_errors(body, kind) == []


def test_logo_banner_size():
    import cv2

    img = cv2.imdecode(np.frombuffer(B.with_logo(None), np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (200, 1000)                     # ince şerit: en/boy 5
    crop = cv2.imencode(".jpg", np.full((300, 500, 3), 120, np.uint8))[1].tobytes()
    img = cv2.imdecode(np.frombuffer(B.with_logo(crop), np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[1] == 640 and img.shape[0] == 128 + 384   # küçük fotoğraf büyütülür, şerit üstte


def test_template_logo_sends_photo_with_text_caption(env):
    _, db = env
    _setup(db)
    with db.ops() as s:
        for t in s.scalars(B.select(B.NotifyTemplate).where(B.NotifyTemplate.kind == "gecis")):
            t.logo = True
        s.commit()
    _add(db, "2026-11-30T10:00:00")
    assert _msgs(db)[0].logo is True
    tg = FakeTelegram()
    B.send_due(db, tg)
    kind, chat, caption, size = tg.sent[0]
    assert kind == "photo" and caption.startswith("🕒 30.11.2026") and size > 1000
    assert _msgs(db)[0].status == "gonderildi"


def test_logo_photo_rejected_falls_back_to_text(env):
    _, db = env
    _setup(db)
    with db.ops() as s:
        for t in s.scalars(B.select(B.NotifyTemplate).where(B.NotifyTemplate.kind == "gecis")):
            t.logo = True
        s.commit()
    _add(db, "2026-11-30T10:00:00")
    tg = FakeTelegram(fail=[SendError("Telegram reddetti (400): bad photo", permanent=True)])
    B.send_due(db, tg)
    assert tg.sent[0][0] == "msg" and _msgs(db)[0].status == "gonderildi"


def test_api_template_logo_roundtrip(env):
    c, _ = env
    login(c, "yonetici1")
    r = c.post("/api/bildirim/sablonlar", json={"name": "Amblemli", "kind": "gecis", "body": "{tarih} {saat}",
                                                "logo": True}, headers=H)
    assert r.status_code == 200 and r.json()["logo"] is True
    tid = r.json()["id"]
    r = c.put(f"/api/bildirim/sablonlar/{tid}", json={"name": "Amblemli", "kind": "gecis", "body": "{tarih}",
                                                       "logo": False}, headers=H)
    assert r.status_code == 200 and r.json()["logo"] is False


# ------------------------------------------------------------------ serbest test mesajı
def test_custom_test_message(env, monkeypatch):
    from liman_api import telegram

    client, db = env
    sent = []
    monkeypatch.setattr(telegram.TelegramClient, "send_message", lambda self, c, t: sent.append(("msg", c, t)) or 1)
    monkeypatch.setattr(telegram.TelegramClient, "send_photo", lambda self, c, p, t: sent.append(("photo", c, t)) or 1)
    login(client, "yonetici1")
    a = client.post("/api/bildirim/alicilar", json={"name": "Ofis", "chat_id": "42"}, headers=H).json()
    b = client.post("/api/bildirim/alicilar", json={"name": "Saha", "chat_id": "43"}, headers=H).json()
    r = client.post("/api/bildirim/test-mesaji", json={"recipients": [a["id"], b["id"]], "text": "Merhaba\nikinci satır"},
                    headers=H)
    assert r.status_code == 200 and r.json()["sent"] == 2
    assert sent == [("msg", "42", "Merhaba\nikinci satır"), ("msg", "43", "Merhaba\nikinci satır")]
    sent.clear()
    r = client.post("/api/bildirim/test-mesaji", json={"recipients": [a["id"]], "text": "Amblemli", "logo": True}, headers=H)
    assert r.status_code == 200 and sent == [("photo", "42", "Amblemli")]
    hist = client.get("/api/bildirim/gecmis?tur=test").json()
    assert len(hist) == 3 and all(h["status"] == "gonderildi" for h in hist)
    # doğrulama
    assert client.post("/api/bildirim/test-mesaji", json={"recipients": [], "text": "x"}, headers=H).status_code == 422
    assert client.post("/api/bildirim/test-mesaji", json={"recipients": [a["id"]], "text": "   "}, headers=H).status_code == 422
    assert client.post("/api/bildirim/test-mesaji", json={"recipients": [a["id"]], "text": "x" * 1025, "logo": True},
                       headers=H).status_code == 422
    assert client.post("/api/bildirim/test-mesaji", json={"recipients": [999], "text": "x"}, headers=H).status_code == 404

    def fail(self, c, t):
        raise SendError("Telegram reddetti (400): chat not found", permanent=True)
    monkeypatch.setattr(telegram.TelegramClient, "send_message", fail)
    r = client.post("/api/bildirim/test-mesaji", json={"recipients": [a["id"]], "text": "x"}, headers=H).json()
    assert r["sent"] == 0 and "chat not found" in r["results"][0]["error"]


def test_custom_test_message_needs_permission(env):
    client, _ = env
    login(client, "operator1")
    r = client.post("/api/bildirim/test-mesaji", json={"recipients": [1], "text": "x"}, headers=H)
    assert r.status_code == 403
