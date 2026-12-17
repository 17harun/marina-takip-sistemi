"""Sunucu, güvenlik ve veritabanı akışı testleri (geçici SQLite veritabanlarıyla)."""

from __future__ import annotations


from datetime import datetime
from pathlib import Path

import numpy as np
import pytest


class FakeSource:
    """Gerçek video yerine: istenen saati kaydeder, sabit bir kare döner (ya da erişilemez)."""
    kind, can_playback, title, has_live, has_archive = "sahte", False, "sahte", False, False
    calls: list = []
    available = True

    def __init__(self, camera=None):
        self.offset = getattr(camera, "clock_offset_s", 0.0) if camera else 0.0

    def frame_at(self, ts):
        from liman_api.sources import FrameUnavailable
        FakeSource.calls.append((ts, self.offset))
        if not FakeSource.available:
            raise FrameUnavailable("kayıt cihazında bu saat yok")
        f = np.full((1080, 1920, 3), 90, np.uint8)
        f[200:260, 500:700] = 230
        f[0, 0] = len(FakeSource.calls) % 255  # her istekte farklı kare (tekrarsızlık denetimi için)
        return f

    def playback_file(self):
        return None


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LIMAN_DB_URL", f"sqlite:///{(tmp_path / 'ops.db').as_posix()}")
    monkeypatch.setenv("LIMAN_EGITIM_DB_URL", f"sqlite:///{(tmp_path / 'train.db').as_posix()}")
    monkeypatch.setenv("LIMAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIMAN_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")
    # Örnek kayıtlar sabit tarihli (2026-10): 30 gün sınırı ve kapalı eğitim karesi test_saklama.py'de denetlenir.
    monkeypatch.setenv("LIMAN_SAKLAMA_GUN", "10000")   # ~1999: Windows 1970 öncesini çeviremez
    monkeypatch.setenv("LIMAN_EGITIM_TOPLA", "1")
    from liman_api import db as dbmod
    from liman_api import settings as setmod
    from liman_api.security import ip_throttle, throttle

    setmod.get_settings.cache_clear()
    dbmod.get_databases.cache_clear()
    throttle._fails.clear()
    ip_throttle._fails.clear()  # bağlantı başına sayaç da: testler aynı sahte IP'den gelir
    from fastapi.testclient import TestClient

    from liman_api.app import app
    from liman_api.models import User
    from liman_api.security import hash_password

    from liman_api import sources
    FakeSource.calls.clear()
    FakeSource.available = True
    sources._frames = sources._LRU(8)
    sources._jpegs = sources._LRU(256)
    monkeypatch.setattr(sources, "source_for", lambda cam: FakeSource(cam))
    with TestClient(app) as client:
        db = dbmod.get_databases()
        with db.ops() as s:
            for name, role in (("yonetici1", "yonetici"), ("operator1", "operator"), ("izleyici1", "izleyici"),
                               ("veri1", "veri_sorumlusu"), ("gozetmen1", "gozetmen")):
                s.add(User(username=name, role=role, password_hash=hash_password("parola-12345")))
            s.commit()
        yield client, db
    setmod.get_settings.cache_clear()
    dbmod.get_databases.cache_clear()


H = {"X-Liman": "1"}


def login(client, user):
    client.cookies.clear()
    r = client.post("/api/giris", json={"username": user, "password": "parola-12345"}, headers=H)
    assert r.status_code == 200, r.text


def add_passage(db, conf=0.4, ts="2026-10-11T11:00:00"):
    from liman_api.store import PassageStore

    frame = np.full((1080, 1920, 3), 90, np.uint8)
    frame[200:260, 500:700] = 230  # "tekne"
    return PassageStore(db).add("kamera1", None, datetime.fromisoformat(ts), "entry", "bilinmiyor", conf, 7,
                                (500.0, 200.0, 700.0, 260.0), False, frame, model="test")


# ------------------------------------------------------------------ güvenlik

def test_requires_login(env):
    client, _ = env
    assert client.get("/api/ozet").status_code == 401
    assert client.get("/medya/kamera1/x.jpg").status_code == 401


def test_wrong_password_and_lockout(env):
    client, _ = env
    for _ in range(5):
        r = client.post("/api/giris", json={"username": "operator1", "password": "yanlis-parola"}, headers=H)
        assert r.status_code == 401
    r = client.post("/api/giris", json={"username": "operator1", "password": "parola-12345"}, headers=H)
    assert r.status_code == 429


def test_state_change_needs_csrf_header(env):
    client, _ = env
    r = client.post("/api/giris", json={"username": "operator1", "password": "parola-12345"})
    assert r.status_code == 403


def test_session_cookie_is_httponly_strict(env):
    client, _ = env
    r = client.post("/api/giris", json={"username": "operator1", "password": "parola-12345"}, headers=H)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert r.headers["content-security-policy"].startswith("default-src 'self'")


def test_logout_invalidates_session(env):
    client, _ = env
    login(client, "operator1")
    assert client.get("/api/ben").status_code == 200
    client.post("/api/cikis", headers=H)
    assert client.get("/api/ben").status_code == 401


def test_media_path_traversal_blocked(env):
    client, db = env
    login(client, "veri1")   # medya "Veri seti" izni ister; yol saldırısı izinli kullanıcıyla denenir
    (db.settings.data_dir / "gizli.txt").write_text("x")
    assert client.get("/medya/../gizli.txt").status_code == 404
    assert client.get("/medya/..%2Fgizli.txt").status_code == 404


def test_image_endpoints_need_permissions(env):
    """İzleyici (yalnızca panel) kamera karesini, geçiş görüntüsünü ve eğitim görüntülerini alamaz;
    geçiş listesinde görüntü adresi verilmez."""
    client, db = env
    login(client, "izleyici1")
    assert client.get("/medya/x.jpg").status_code == 403
    assert client.get("/api/kameralar/kamera1/kare").status_code == 403
    assert client.get("/api/gecisler/1/goruntu").status_code == 403
    for p in client.get("/api/gecisler").json():
        assert p["img"] is None and p["crop"] is None


# ------------------------------------------------------------------ çizgiler

def lines(a, b, order="AB"):
    return {"line_a": a, "line_b": b, "entry_order": order}


def test_line_editing_admin_only(env):
    """Çizgiler Yönetim > Kameralar'dan değişir (yalnızca "kamera" izniyle)."""
    client, db = env
    body = lines([[1250, 140], [1250, 610]], [[620, 140], [620, 650]], "BA")
    login(client, "operator1")
    assert client.put("/api/kameralar/kamera1/cizgiler", json=body, headers=H).status_code == 403
    login(client, "yonetici1")
    r = client.put("/api/kameralar/kamera1/cizgiler", json=body, headers=H)
    assert r.status_code == 200 and r.json()["line_a"] == [[1250, 140], [1250, 610]] and r.json()["entry_order"] == "BA"


# ------------------------------------------------- geçiş, cevap, eğitim verisi

def test_low_confidence_passage_becomes_question_with_training_proposal(env):
    client, db = env
    pid = add_passage(db, conf=0.4)
    login(client, "operator1")
    q = client.get("/api/sorular/sonraki").json()
    assert q["remaining"] == 1 and q["passage"]["id"] == pid
    assert client.get(q["passage"]["crop"]).status_code == 200
    s = client.get("/api/egitim/ozet").json()
    assert s["images"] == 0 and s["proposed"] == 1 and s["accepted"] == 0   # geçiş kaydında görüntü saklanmaz


def test_answer_updates_passage_and_training_label_and_undo(env):
    client, db = env
    pid = add_passage(db)
    login(client, "operator1")
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yelkenli"}, headers=H).json()
    assert r["status"] == "dogrulandi" and r["type"] == "yelkenli" and r["verified_by"] == "operator1"
    assert client.get("/api/egitim/ozet").json()["per_class"] == {"yelkenli": 1}
    r = client.post(f"/api/gecisler/{pid}/geri-al", headers=H).json()
    assert r["status"] == "soru" and r["type"] == "bilinmiyor"
    assert client.get("/api/egitim/ozet").json()["accepted"] == 0


def test_not_a_vessel_is_excluded_from_counts_but_kept_for_training(env):
    client, db = env
    pid = add_passage(db)
    login(client, "operator1")
    before = client.get("/api/ozet").json()["cameras"][0]["entry"]
    client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "kus_hayvan"}, headers=H)
    after = client.get("/api/ozet").json()["cameras"][0]["entry"]
    assert (before, after) == (1, 0)
    assert client.get("/api/egitim/ozet").json()["per_class"] == {"kus_hayvan": 1}


def test_direction_fix_and_viewer_cannot_answer(env):
    client, db = env
    pid = add_passage(db)
    login(client, "izleyici1")
    assert client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yon_yanlis"}, headers=H).status_code == 403
    login(client, "operator1")
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yon_yanlis"}, headers=H).json()
    assert r["direction"] == "exit" and r["system_direction"] == "entry"
    assert client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "bilinmeyen"}, headers=H).status_code == 422


def test_manual_passage_and_audit(env):
    client, db = env
    login(client, "operator1")
    r = client.post("/api/gecisler", json={"camera": "kamera1", "ts": "2026-10-11T12:00:00", "direction": "exit",
                                           "type": "motoryat"}, headers=H)
    assert r.status_code == 200 and r.json()["status"] == "elle"
    login(client, "yonetici1")
    assert any(a["action"] == "elle_gecis" for a in client.get("/api/denetim").json())


def test_user_admin(env):
    client, _ = env
    login(client, "yonetici1")
    r = client.post("/api/kullanicilar", json={"username": "yeni", "permissions": ["dogrulama"], "password": "kisa"}, headers=H)
    assert r.status_code == 422  # kısa parola
    r = client.post("/api/kullanicilar", json={"username": "yeni", "permissions": ["dogrulama"], "password": "uzun-parola-1"}, headers=H)
    assert r.status_code == 200
    # kendi kullanıcı yönetimi iznini kaldıramaz, kendini kapatamaz
    assert client.patch("/api/kullanicilar/yonetici1", json={"permissions": ["panel"]}, headers=H).status_code == 422
    assert client.patch("/api/kullanicilar/yonetici1", json={"active": False}, headers=H).status_code == 422



def test_pipeline_sink_on_empty_database(tmp_path, monkeypatch):
    """`liman run --db` yeni (tablosuz) veritabanında da çalışmalı; çizgiler veritabanından okunur."""
    monkeypatch.setenv("LIMAN_DB_URL", f"sqlite:///{(tmp_path / 'ops.db').as_posix()}")
    monkeypatch.setenv("LIMAN_EGITIM_DB_URL", f"sqlite:///{(tmp_path / 'train.db').as_posix()}")
    monkeypatch.setenv("LIMAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIMAN_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")
    # Örnek kayıtlar sabit tarihli (2026-10): 30 gün sınırı ve kapalı eğitim karesi test_saklama.py'de denetlenir.
    monkeypatch.setenv("LIMAN_SAKLAMA_GUN", "10000")   # ~1999: Windows 1970 öncesini çeviremez
    monkeypatch.setenv("LIMAN_EGITIM_TOPLA", "1")
    from liman_api import db as dbmod
    from liman_api import settings as setmod

    setmod.get_settings.cache_clear()
    dbmod.get_databases.cache_clear()
    from types import SimpleNamespace

    from liman_vision.config import load_config

    from liman_api.models import Camera, Passage
    from liman_api.pipeline_sink import DatabaseSink, camera_from_db

    cfg = load_config(setmod.ROOT / "configs" / "cameras.yaml")
    cam = camera_from_db(cfg.camera("kamera1"))  # boş veritabanında çökmemeli
    db = dbmod.get_databases()
    with db.ops() as s:
        c = s.get(Camera, "kamera1")
        c.line_a = [[1200, 100], [1200, 500]]
        s.commit()
    assert camera_from_db(cfg.camera("kamera1")).line_a == ((1200.0, 100.0), (1200.0, 500.0))
    sink = DatabaseSink("kamera1", "x.mp4", "test", {})
    ev = SimpleNamespace(direction="exit", vessel_class="bilinmiyor", confidence=0.9, track_id=3,
                         bbox=(100.0, 100.0, 300.0, 160.0), stitched=False)
    sink.event(ev, datetime(2026, 10, 11, 12, 0, 0), np.zeros((1080, 1920, 3), np.uint8))
    sink.end({"events": 1})
    with db.ops() as s:
        p = s.scalars(select_all(Passage)).one()
    assert p.direction == "exit" and p.frame_path is None and p.run_id == sink.run_id   # görüntü yazılmaz
    assert cam.id == "kamera1"
    setmod.get_settings.cache_clear()
    dbmod.get_databases.cache_clear()


def select_all(model):
    from sqlalchemy import select
    return select(model)


# ------------------------------------------------------- güvenlik sıkılaştırma

def _add_temp_user(db, name="admin", pw="admin"):
    from liman_api.models import User
    from liman_api.security import hash_password
    with db.ops() as s:
        s.add(User(username=name, role="yonetici", password_hash=hash_password(pw, name, temporary=True),
                   must_change_password=True))
        s.commit()


def test_temporary_password_must_be_changed_first(env):
    client, db = env
    _add_temp_user(db)
    client.cookies.clear()
    r = client.post("/api/giris", json={"username": "admin", "password": "admin"}, headers=H)
    assert r.status_code == 200 and r.json()["must_change_password"] is True
    assert client.get("/api/ozet").status_code == 403          # başka hiçbir şey açılmaz
    assert client.get("/medya/x.jpg").status_code == 403
    assert client.get("/api/ben").status_code == 200
    bad = client.post("/api/parola", json={"current": "admin", "new": "admin12345"}, headers=H)
    assert bad.status_code == 422                                # kullanıcı adını içeriyor
    assert client.post("/api/parola", json={"current": "yanlis", "new": "Deniz-Feneri-42"}, headers=H).status_code == 400
    assert client.post("/api/parola", json={"current": "admin", "new": "Deniz-Feneri-42"}, headers=H).status_code == 200
    assert client.get("/api/ozet").status_code == 200


def test_password_change_drops_other_sessions(env):
    client, db = env
    from fastapi.testclient import TestClient
    from liman_api.app import app
    login(client, "operator1")
    other = TestClient(app)
    assert other.post("/api/giris", json={"username": "operator1", "password": "parola-12345"}, headers=H).status_code == 200
    assert client.post("/api/parola", json={"current": "parola-12345", "new": "Mavi-Liman-2026"}, headers=H).status_code == 200
    assert client.get("/api/ben").status_code == 200   # bu oturum sürer
    assert other.get("/api/ben").status_code == 401    # diğeri düşer


def test_weak_passwords_rejected_for_new_users(env):
    client, _ = env
    login(client, "yonetici1")
    for pw in ("admin", "1234567890", "aaaaaaaaaaaa", "kullanici1-xyz"):
        r = client.post("/api/kullanicilar", json={"username": "kullanici1", "permissions": ["dogrulama"], "password": pw}, headers=H)
        assert r.status_code == 422, pw
    r = client.post("/api/kullanicilar", json={"username": "kullanici1", "permissions": ["dogrulama"], "password": "Gece-Vardiyasi-7"}, headers=H)
    assert r.status_code == 200
    from liman_api.models import User
    from sqlalchemy import select
    with env[1].ops() as s:
        assert s.scalar(select(User).where(User.username == "kullanici1")).must_change_password is True


def test_idle_timeout(env, monkeypatch):
    client, db = env
    login(client, "operator1")
    from datetime import timedelta, timezone
    from liman_api.models import UserSession
    from sqlalchemy import update
    with db.ops() as s:
        s.execute(update(UserSession).values(last_seen=datetime.now(timezone.utc) - timedelta(minutes=31)))
        s.commit()
    assert client.get("/api/ben").status_code == 401


def test_unknown_host_rejected_and_api_not_cached(env):
    client, _ = env
    assert client.get("/api/ben", headers={"Host": "kotu-site.example"}).status_code == 400
    login(client, "izleyici1")
    r = client.get("/api/ben", headers={"Host": "localhost:8780"})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"


# ------------------------------------------------ yeniden işleme ve cevap aktarımı

def _fake_run(root, name, rows, shade=0):
    """rows: (saat, yön, x1) — çizimsiz kare ve kutu bilgili, yeni pipeline biçiminde çalıştırma klasörü."""
    import csv as _csv
    import cv2
    d = root / name
    (d / "frames").mkdir(parents=True)
    with open(d / "events.csv", "w", newline="", encoding="utf-8") as f:
        w = _csv.writer(f)
        w.writerow(["camera_id", "timestamp", "direction", "vessel_class", "confidence", "track_id",
                    "x1", "y1", "x2", "y2", "stitched", "snapshot", "frame"])
        for i, (clock, direction, x) in enumerate(rows):
            img = np.full((1080, 1920, 3), 60 + i * 20 + shade, np.uint8)
            cv2.imwrite(str(d / "frames" / f"{i}.jpg"), img)
            w.writerow(["kamera1", f"2026-10-11T{clock}", direction, "bilinmiyor", 0.5, i, x, 200, x + 150, 260, 0,
                        "", f"frames/{i}.jpg"])
    (d / "summary.txt").write_text("events: %d" % len(rows))
    return d


def test_replace_run_keeps_answers(env, tmp_path):
    client, db = env
    from liman_api.importer import import_run, replace_with_run
    from liman_api.models import Passage
    from sqlalchemy import select
    old = _fake_run(tmp_path, "kamera1_eski", [("11:00:00", "entry", 300), ("11:05:00", "exit", 500), ("11:10:00", "entry", 700)])
    import_run(db, old, "kamera1", precise=False)
    login(client, "operator1")
    with db.ops() as s:
        ids = {p.ts.strftime("%H:%M"): p.id for p in s.scalars(select(Passage))}
    client.post(f"/api/gecisler/{ids['11:00']}/cevap", json={"answer": "yelkenli"}, headers=H)     # eşi olacak
    client.post(f"/api/gecisler/{ids['11:10']}/cevap", json={"answer": "kus_hayvan"}, headers=H)   # eşi olmayacak
    client.post("/api/gecisler", json={"camera": "kamera1", "ts": "2026-10-11T11:20:00", "direction": "exit",
                                       "type": "motoryat"}, headers=H)
    new = _fake_run(tmp_path, "kamera1_yeni", [("11:00:04", "entry", 310), ("11:05:01", "exit", 505), ("11:30:00", "entry", 900)], shade=7)
    res = replace_with_run(db, new, "kamera1", precise=False)
    assert res == {"yeni": 3, "cevap_aktarildi": 1, "eslesmeyen_cevapli_korundu": 1, "silinen_cevapsiz": 1,
                   "kare_yenilendi": 1}
    with db.ops() as s:
        rows = {p.ts.strftime("%H:%M:%S"): p for p in s.scalars(select(Passage))}
    assert sorted(rows) == ["11:00:04", "11:05:01", "11:10:00", "11:20:00", "11:30:00"]
    assert rows["11:00:04"].status == "dogrulandi" and rows["11:00:04"].vessel_class == "yelkenli"
    assert rows["11:10:00"].status == "arac_degil" and rows["11:10:00"].run_id is None   # korundu
    assert rows["11:20:00"].status == "elle"                                              # dokunulmadı
    s = client.get("/api/egitim/ozet").json()
    assert s["per_class"] == {"yelkenli": 1, "kus_hayvan": 1}   # etiketli tek kareler korundu, yeni geçişe bağlandı
    from liman_api.models import Annotation, TrainImage
    with db.train() as t:
        img = t.scalar(select(TrainImage).where(TrainImage.source_passage_id == rows["11:00:04"].id))
        ann = t.scalar(select(Annotation).where(Annotation.image_id == img.id))
        assert (ann.x1, ann.x2) == (rows["11:00:04"].x1, rows["11:00:04"].x2)   # kutu yeni geçişe göre
        assert (db.settings.media_dir / img.path).is_file()
    acc = client.get("/api/dogruluk").json()
    assert acc["answered"] == 2 and acc["vessel"] == 1 and acc["manual_added"] == 1


def test_weak_password_login_warns_but_does_not_block(env):
    client, db = env
    from liman_api.models import User
    from liman_api.security import hash_password
    with db.ops() as s:
        s.add(User(username="admin", role="yonetici", password_hash=hash_password("admin", "admin", temporary=True)))
        s.commit()
    client.cookies.clear()
    r = client.post("/api/giris", json={"username": "admin", "password": "admin"}, headers=H)
    assert r.status_code == 200 and r.json()["weak_password"] is True and r.json()["must_change_password"] is False
    assert client.get("/api/ozet").status_code == 200   # engellenmez
    assert client.post("/api/parola", json={"current": "admin", "new": "Liman-Gozcu-2026"}, headers=H).status_code == 200
    assert client.get("/api/ben").json()["weak_password"] is False



# ------------------------------------------------ ham görüntü saklanmaz, etiketli tek kare saklanır

def _media_files(db):
    return [f for f in db.settings.media_dir.rglob("*") if f.is_file()]


def test_ingest_stores_no_images_and_question_image_comes_from_source(env):
    client, db = env
    pid = add_passage(db)
    assert _media_files(db) == []
    login(client, "operator1")
    q = client.get("/api/sorular/sonraki").json()["passage"]
    assert q["id"] == pid                       # sorulan, az önce eklenen geçiş
    r = client.get(q["crop"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert client.get(q["img"]).status_code == 200
    assert _media_files(db) == []               # görüntü yalnızca bellekte üretildi


def test_verification_stores_single_still_and_undo_removes_it(env):
    client, db = env
    pid = add_passage(db)
    login(client, "operator1")
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yelkenli"}, headers=H).json()
    assert r["image_saved"] is True
    files = _media_files(db)
    assert len(files) == 1 and files[0].suffix == ".jpg"
    client.post(f"/api/gecisler/{pid}/geri-al", headers=H)
    assert _media_files(db) == []
    assert client.get("/api/egitim/ozet").json()["images"] == 0


def test_delete_bad_image_keeps_passage_and_history(env):
    client, db = env
    pid = add_passage(db)
    login(client, "operator1")
    client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yelkenli"}, headers=H)
    assert len(_media_files(db)) == 1
    before = client.get("/api/ozet").json()["cameras"][0]["entry"]

    login(client, "izleyici1")
    assert client.delete(f"/api/gecisler/{pid}/goruntu", headers=H).status_code == 403
    login(client, "operator1")
    assert client.delete(f"/api/gecisler/{pid}/goruntu").status_code == 403          # CSRF başlığı yok
    r = client.delete(f"/api/gecisler/{pid}/goruntu", headers=H)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["image_deleted"] is True and p["img"] is None and p["crop"] is None
    assert p["status"] == "sayim_disi" and p["type"] == "yelkenli"                  # kayıt durur, sayılmaz
    assert _media_files(db) == []                                                   # eğitim karesi silindi
    assert client.get("/api/egitim/ozet").json()["images"] == 0
    assert client.get(f"/api/gecisler/{pid}/goruntu?tur=kirp").status_code == 404   # kaynaktan da gösterilmez
    assert client.get("/api/ozet").json()["cameras"][0]["entry"] == before - 1      # sayımdan düştü

    # Elle yeniden etiketlenirse sayıma döner ama kare kaynaktan bir daha alınmaz; cevap geçmişi korunur.
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "motoryat"}, headers=H).json()
    assert r["type"] == "motoryat" and r["image_saved"] is False and _media_files(db) == []
    from sqlalchemy import select

    from liman_api.models import Review
    with db.train() as t:
        assert len(t.scalars(select(Review).where(Review.passage_id == pid)).all()) == 2
    login(client, "yonetici1")
    assert any(a["action"] == "goruntu_silindi" for a in client.get("/api/denetim").json())
    assert client.delete("/api/gecisler/999999/goruntu", headers=H).status_code == 404


def test_delete_image_of_question_leaves_queue(env):
    client, db = env
    pid = add_passage(db)
    other = add_passage(db, ts="2026-10-11T12:00:00")
    login(client, "operator1")
    assert client.get("/api/sorular/sonraki").json()["remaining"] == 2
    before = client.get("/api/ozet").json()["cameras"][0]["entry"]
    p = client.delete(f"/api/gecisler/{pid}/goruntu", headers=H).json()
    assert p["status"] == "sayim_disi" and p["image_deleted"] is True    # bir daha sorulmaz, sayılmaz
    q = client.get("/api/sorular/sonraki").json()
    assert q["remaining"] == 1 and q["passage"]["id"] == other
    assert client.get("/api/sorular/sonraki?durum=otomatik").json()["remaining"] == 0
    assert client.get("/api/ozet").json()["cameras"][0]["entry"] == before - 1
    login(client, "yonetici1")
    a = next(a for a in client.get("/api/denetim").json() if a["action"] == "goruntu_silindi")
    assert a["detail"]["onceki_durum"] == "soru"


def test_auto_queue_and_type_calibration(env):
    client, db = env
    from liman_api.store import PassageStore

    st = PassageStore(db)
    frame = np.full((1080, 1920, 3), 90, np.uint8)
    auto = st.add("kamera1", None, datetime.fromisoformat("2026-10-11T13:00:00"), "entry", "yelkenli", 0.95, 8,
                  (500.0, 200.0, 700.0, 260.0), False, frame, suggested=("yelkenli", 0.99))
    asked = add_passage(db)
    login(client, "operator1")
    with db.ops() as s:
        from liman_api.models import Passage
        if s.get(Passage, auto).status != "otomatik":      # rastgele %5 kontrole düştüyse test anlamsız
            pytest.skip("rastgele kontrole düştü")
    q = client.get("/api/sorular/sonraki?durum=otomatik").json()
    assert q["remaining"] == 1 and q["passage"]["id"] == auto
    assert client.get("/api/sorular/sonraki").json()["passage"]["id"] == asked     # varsayılan: soru bekleyenler
    r = client.post(f"/api/gecisler/{auto}/cevap", json={"answer": "yelkenli"}, headers=H).json()
    assert r["status"] == "dogrulandi"
    assert client.get("/api/sorular/sonraki?durum=otomatik").json()["remaining"] == 0
    cal = client.get("/api/dogruluk").json()["type_calibration"]
    top = next(b for b in cal if b["lo"] == 0.95)
    assert top["checked"] == 1 and top["correct"] == 1
    assert client.get("/api/sorular/sonraki?durum=dogrulandi").status_code == 422


def test_expired_archive_passages_not_offered(env, monkeypatch):
    client, db = env
    old = add_passage(db, ts="2026-10-01T10:00:00")
    new = add_passage(db, ts="2026-10-20T10:00:00")
    from liman_api import sources
    monkeypatch.setattr(sources, "archive_start", lambda cam: datetime(2026, 10, 10))
    login(client, "operator1")
    q = client.get("/api/sorular/sonraki").json()
    assert q["remaining"] == 1 and q["expired"] == 1 and q["passage"]["id"] == new
    assert client.get(f"/api/sorular/sonraki?atla={new}").json()["passage"] is None   # eski olan hiç gelmez
    assert old != new


def test_stored_still_preferred_and_json_gzipped(env):
    client, db = env
    pid = add_passage(db)
    login(client, "operator1")
    client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yelkenli"}, headers=H)
    from liman_api import sources
    sources._jpegs = sources._LRU(256); sources._frames = sources._LRU(8)   # bellek önbelleği boş
    n = len(FakeSource.calls)
    r = client.get(f"/api/gecisler/{pid}/goruntu?tur=kirp")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert len(FakeSource.calls) == n                     # saklı kare varken kayıt cihazına gidilmez
    assert "gzip" not in r.headers.get("content-encoding", "")
    for i in range(12):
        add_passage(db, ts=f"2026-10-11T12:{i:02d}:00")
    j = client.get("/api/gecisler?limit=100", headers={"Accept-Encoding": "gzip"})
    assert j.headers.get("content-encoding") == "gzip" and len(j.json()) == 13


def test_label_saved_even_if_recorder_has_no_image(env):
    client, db = env
    pid = add_passage(db)
    FakeSource.available = False
    login(client, "operator1")
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "motoryat"}, headers=H)
    assert r.status_code == 200 and r.json()["status"] == "dogrulandi" and r.json()["image_saved"] is False
    assert client.post(f"/api/gecisler/{pid}/geri-al", headers=H).json()["status"] == "soru"   # geri alma yine çalışır


def test_clock_offset_is_passed_to_source(env):
    client, db = env
    pid = add_passage(db)
    login(client, "yonetici1")
    assert client.put("/api/kameralar/kamera1/saat-farki", json={"offset_s": 2.5}, headers=H).status_code == 200
    assert client.put("/api/kameralar/kamera1/saat-farki", json={"offset_s": 9999}, headers=H).status_code == 422
    client.get(f"/api/gecisler/{pid}/goruntu?tur=tam")
    assert FakeSource.calls[-1][1] == 2.5
    login(client, "operator1")
    assert client.put("/api/kameralar/kamera1/saat-farki", json={"offset_s": 1}, headers=H).status_code == 403


def test_stored_still_used_when_recorder_expired(env):
    client, db = env
    pid = add_passage(db)
    login(client, "operator1")
    client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yelkenli"}, headers=H)
    from liman_api import sources
    sources._jpegs = sources._LRU(256); sources._frames = sources._LRU(8)
    FakeSource.available = False                 # kayıt cihazı eski görüntüyü sildi
    assert client.get(f"/api/gecisler/{pid}/goruntu?tur=kirp").status_code == 200   # saklanan tek kareden


def test_unknown_type_is_asked_and_verified_is_certain(env):
    client, db = env
    # Güveni yüksek olsa da türü belirlenemeyen geçiş soru olur.
    pid = add_passage(db, conf=0.95)
    login(client, "operator1")
    p = next(x for x in client.get("/api/gecisler").json() if x["id"] == pid)
    assert p["status"] == "soru" and p["certain"] is False
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yelkenli"}, headers=H).json()
    assert r["status"] == "dogrulandi" and r["certain"] is True


def test_type_suggestion_does_not_decide(env, monkeypatch):
    """Tür modelinin önerisi system_class'a yazılır; geçerli tür ve soru kararı değişmez.
    Kullanıcının cevabı önerinin sahadaki doğruluğunu ölçer."""
    client, db = env
    from liman_api.store import PassageStore
    st = PassageStore(db)
    a = st.add("kamera1", None, datetime(2026, 10, 11, 11), "entry", "bilinmiyor", 0.95, 1, (1, 1, 5, 5), False,
               model="t", suggested=("motoryat", 0.87))
    b = st.add("kamera1", None, datetime(2026, 10, 11, 12), "entry", "bilinmiyor", 0.95, 2, (1, 1, 5, 5), False,
               model="t", suggested=("yelkenli", 0.6))
    login(client, "operator1")
    ps = {x["id"]: x for x in client.get("/api/gecisler").json()}
    assert ps[a]["status"] == "soru" and ps[a]["type"] == "bilinmiyor"
    assert ps[a]["system_type"] == "motoryat" and ps[a]["system_type_conf"] == 0.87
    client.post(f"/api/gecisler/{a}/cevap", json={"answer": "motoryat"}, headers=H)   # öneri doğru
    client.post(f"/api/gecisler/{b}/cevap", json={"answer": "motoryat"}, headers=H)   # öneri yanlış
    acc = client.get("/api/dogruluk").json()
    assert (acc["type_checked"], acc["type_correct"]) == (2, 1)


def test_confident_type_is_not_asked(env):
    """Tür güveni TYPE_AUTO veya üstünde: tespit güveni düşük ya da iz birleştirilmiş olsa da otomatik kayıt,
    tür kabul. Tür güveni düşükse soru."""
    from liman_api.models import Passage
    from liman_api.store import TYPE_AUTO, PassageStore, should_ask
    client, db = env
    st = PassageStore(db)
    ts = datetime(2026, 11, 21, 11, 16)
    assert not should_ask(0.81, False, f"kamera1|{ts.isoformat()}|9", "sisme_bot")   # rastgele kontrole düşmüyor
    auto = st.add("kamera1", None, ts, "entry", "bilinmiyor", 0.81, 9, (1, 1, 5, 5), False, model="t",
                  suggested=("sisme_bot", 0.998))
    low_type = st.add("kamera1", None, ts, "entry", "bilinmiyor", 0.81, 10, (1, 1, 5, 5), False, model="t",
                      suggested=("sisme_bot", TYPE_AUTO - 0.15))
    low_det = st.add("kamera1", None, ts, "entry", "bilinmiyor", 0.48, 11, (1, 1, 5, 5), False, model="t",
                     suggested=("sisme_bot", 0.999))
    stitched = st.add("kamera1", None, ts, "entry", "bilinmiyor", 0.9, 12, (1, 1, 5, 5), True, model="t",
                      suggested=("sisme_bot", 0.999))
    edge = st.add("kamera1", None, ts, "entry", "bilinmiyor", 0.81, 9, (1, 1, 5, 5), False, model="t",
                  suggested=("motoryat", 0.90))   # eşiğin tam üstü: otomatik
    with db.ops() as s:
        p = {i: s.get(Passage, i) for i in (auto, low_type, low_det, stitched, edge)}
    assert TYPE_AUTO == 0.90
    for i in (auto, low_det, stitched):
        assert (p[i].status, p[i].vessel_class, p[i].system_class) == ("otomatik", "sisme_bot", "sisme_bot")
    assert (p[edge].status, p[edge].vessel_class) == ("otomatik", "motoryat")
    assert (p[low_type].status, p[low_type].vessel_class, p[low_type].system_class) == ("soru", "bilinmiyor", "sisme_bot")


def test_summary_defaults_to_all_days(env):
    client, db = env
    from liman_api.store import PassageStore
    st = PassageStore(db)
    st.add("kamera1", None, datetime(2026, 10, 11, 11), "entry", "yelkenli", 0.9, 1, (1, 1, 5, 5), False, model="t")
    st.add("kamera1", None, datetime(2026, 10, 30, 11), "exit", "yelkenli", 0.9, 2, (1, 1, 5, 5), False, model="t")
    login(client, "izleyici1")
    s = client.get("/api/ozet").json()
    c = next(x for x in s["cameras"] if x["id"] == "kamera1")
    assert s["day"] is None and (c["entry"], c["exit"]) == (1, 1) and s["days"] == ["2026-10-30", "2026-10-11"]
    assert c["by_type"] == {"yelkenli": [1, 1]}
    assert c["hourly_type"][11] == {"yelkenli": [1, 1]} and c["hourly_type"][10] == {}
    c = next(x for x in client.get("/api/ozet?gun=2026-10-30").json()["cameras"] if x["id"] == "kamera1")
    assert (c["entry"], c["exit"]) == (0, 1)


def test_camera_rename(env):
    client, db = env
    login(client, "operator1")
    assert client.put("/api/kameralar/kamera1/ad", json={"name": "Kamera 1"}, headers=H).status_code == 403
    login(client, "yonetici1")
    r = client.put("/api/kameralar/kamera1/ad", json={"name": "  Kamera 1  "}, headers=H)
    assert r.status_code == 200 and r.json()["name"] == "Kamera 1"
    assert client.put("/api/kameralar/kamera2/ad", json={"name": "kamera 1"}, headers=H).status_code == 409
    assert client.put("/api/kameralar/kamera2/ad", json={"name": ""}, headers=H).status_code == 422
    assert next(c for c in client.get("/api/kameralar").json() if c["id"] == "kamera1")["name"] == "Kamera 1"
    assert any(a["action"] == "kamera_adi_degisti" for a in client.get("/api/denetim").json())


def test_track_boxes_import_and_api(env, tmp_path):
    client, db = env
    from liman_api.importer import import_run, replace_with_run
    run = _fake_run(tmp_path, "kamera1_iz", [("11:00:00", "entry", 300)])
    with open(run / "tracks.csv", "w", encoding="utf-8") as f:
        f.write("timestamp,track_id,x1,y1,x2,y2,confidence\n")
        for k in range(10):  # 0. iz (geçişin izi) 2 sn boyunca, 7. iz (başka bir şey) bir kez
            f.write(f"2026-10-11T10:59:59.{k * 2}00,0,{290 + k},200,{440 + k},260,0.8\n" if k < 5 else
                    f"2026-10-11T11:00:0{(k - 5) // 5}.{(k - 5) * 2}00,0,{290 + k},200,{440 + k},260,0.8\n")
        f.write("2026-10-11T11:00:00.500,7,10,10,50,40,0.2\n")
    import_run(db, run, "kamera1", precise=False)
    login(client, "izleyici1")      # izleyici kayıt oynatamaz
    assert client.get("/api/kameralar/kamera1/izler", params={"baslangic": "2026-10-11T10:59:00"}).status_code == 403
    login(client, "gozetmen1")
    r = client.get("/api/kameralar/kamera1/izler", params={"baslangic": "2026-10-11T10:59:00", "sure": 120}).json()
    assert len(r["points"]) == 11 and {p[1] for p in r["points"]} == {0, 7}
    assert r["points"][0][0] == 59.0 and r["points"][0][2:] == [290, 200, 440, 260]
    assert r["passages"]["0"]["direction"] == "entry" and "7" not in r["passages"]
    assert client.get("/api/kameralar/kamera1/izler", params={"baslangic": "2026-10-11T10:59:00", "sure": 601}).status_code == 422
    # Yeniden işleme: eski çalıştırmanın kutuları silinir (yeni çalıştırmada iz dosyası yok).
    replace_with_run(db, _fake_run(tmp_path, "kamera1_iz2", [("11:00:00", "entry", 300)], shade=5), "kamera1", precise=False)
    assert client.get("/api/kameralar/kamera1/izler", params={"baslangic": "2026-10-11T10:59:00"}).json()["points"] == []


def test_blind_zones(env):
    client, db = env
    zone = [[0, 600], [1920, 600], [1920, 1080], [0, 1080]]
    from liman_api.models import Camera
    with db.ops() as s:                       # kör bölgeler panelden değil, veritabanından gelir
        s.get(Camera, "kamera1").ignore_zones = [zone]
        s.commit()
    login(client, "yonetici1")
    assert next(c for c in client.get("/api/kameralar").json() if c["id"] == "kamera1")["blind_zones"] == [zone]
    # İşleme panelin kör bölgelerini kullanır ve bu bölgedeki tespitler takipçiye gitmez
    import numpy as np
    from liman_api.pipeline_sink import camera_from_db
    from liman_vision.config import load_config
    from liman_vision.line_crossing import drop_blind
    from liman_api.settings import get_settings
    cam = camera_from_db(load_config(get_settings().config_path).camera("kamera1"))
    assert cam.ignore_zones == [[(0.0, 600.0), (1920.0, 600.0), (1920.0, 1080.0), (0.0, 1080.0)]]
    d = np.array([[100, 100, 200, 700, .5, 8], [100, 100, 200, 300, .5, 8]], float)
    assert drop_blind(d, cam.ignore_zones, cam.settings.anchor).tolist() == [[100, 100, 200, 300, .5, 8]]


def test_security_hardening(env):
    client, db = env
    # Bilinmeyen Host başlığı (DNS rebinding) reddedilir
    assert client.get("/api/ben", headers={"Host": "kotu-site.example"}).status_code == 400
    r = client.get("/api/ben")
    assert r.headers["Cross-Origin-Resource-Policy"] == "same-origin" and r.headers["X-Frame-Options"] == "DENY"
    # Mevcut parola kaba kuvvetle denenemez: IP kilidi parola değiştirmede de geçerli
    login(client, "operator1")
    codes = [client.post("/api/parola", json={"current": f"yanlis-{i}", "new": "Yeni-Parola-2026"}, headers=H).status_code
             for i in range(22)]
    assert codes[0] == 400 and codes[-1] == 429
    # Kilit sayaçları sınırsız büyümez
    from liman_api.security import LoginThrottle
    t = LoginThrottle(limit=5, window_s=0)
    for i in range(5100):
        t.fail(f"k{i}")
    assert len(t._fails) < 5100


def test_permission_matrix(env):
    client, db = env
    from liman_api.security import PERMISSIONS, ROLE_PERMS
    assert len(PERMISSIONS) == 13 and set(ROLE_PERMS["yonetici"]) == set(PERMISSIONS)
    checks = {   # uç nokta -> {kullanıcı: beklenen izin var mı}
        ("GET", "/api/sorular/sonraki"): {"izleyici1": 0, "gozetmen1": 0, "operator1": 1, "veri1": 1, "yonetici1": 1},
        ("GET", "/api/kullanicilar"): {"izleyici1": 0, "gozetmen1": 0, "operator1": 0, "veri1": 0, "yonetici1": 1},
        ("GET", "/api/denetim"): {"izleyici1": 0, "gozetmen1": 0, "operator1": 0, "veri1": 0, "yonetici1": 1},
        ("GET", "/api/ozet"): {"izleyici1": 1, "gozetmen1": 1, "operator1": 1, "veri1": 1, "yonetici1": 1},
    }
    for (method, url), want in checks.items():
        for user, ok in want.items():
            login(client, user)
            code = client.request(method, url, headers=H).status_code
            assert (code != 403) == bool(ok), (user, url, code)
    login(client, "veri1")
    me = client.get("/api/ben").json()
    assert me["izinler"] == ["panel", "canli", "kayit", "dogrulama", "duzeltme", "elle_ekleme", "goruntu_silme", "veri"]
    assert len(me["izin_bilgisi"]) == 13 and "roller" not in me
    # Onaylanmış kaydı değiştirmek "düzeltme" ister: gözetmen soru bile cevaplayamaz
    login(client, "gozetmen1")
    assert client.post("/api/gecisler/1/cevap", json={"answer": "atla"}, headers=H).status_code == 403


def test_admin_sets_user_permissions(env):
    client, db = env
    login(client, "yonetici1")
    # Rol yok: izinler tek tek verilir; panel her zaman açık, gerektirdiği izin kendiliğinden eklenir
    assert client.post("/api/kullanicilar", json={"username": "nobetci", "full_name": "Gece Nöbetçisi",
                                                  "permissions": ["canli", "duzeltme"],
                                                  "password": "Guclu-Parola-2026"}, headers=H).status_code == 200
    users = {u["username"]: u for u in client.get("/api/kullanicilar").json()}
    assert users["nobetci"]["izinler"] == ["panel", "canli", "dogrulama", "duzeltme"]
    assert users["operator1"]["izinler"] == ["panel", "canli", "kayit", "dogrulama", "duzeltme", "elle_ekleme", "goruntu_silme"]
    assert client.patch("/api/kullanicilar/nobetci", json={"permissions": ["kaptan"]}, headers=H).status_code == 422
    assert client.patch("/api/kullanicilar/operator1", json={"permissions": ["canli"]}, headers=H).status_code == 200
    login(client, "operator1")
    assert client.get("/api/sorular/sonraki").status_code == 403
    assert client.get("/api/ben").json()["izinler"] == ["panel", "canli"]


def test_admin_resets_password_hashed(env):
    client, db = env
    login(client, "yonetici1")
    assert client.patch("/api/kullanicilar/operator1", json={"password": "Yeni-Gecici-2026"}, headers=H).status_code == 200
    from sqlalchemy import select
    from liman_api.models import AuditLog, User
    with db.ops() as s:
        u = s.scalar(select(User).where(User.username == "operator1"))
        assert u.must_change_password and u.password_hash.startswith("$argon2id$")
        a = s.scalars(select(AuditLog).where(AuditLog.action == "kullanici_degisti")).all()[-1]
        assert "Yeni-Gecici-2026" not in str(a.detail)
    r = client.post("/api/giris", json={"username": "operator1", "password": "Yeni-Gecici-2026"}, headers=H)
    assert r.status_code == 200 and r.json()["must_change_password"]


def test_admin_deletes_user(env):
    client, db = env
    login(client, "izleyici1")
    assert client.delete("/api/kullanicilar/operator1", headers=H).status_code == 403
    login(client, "yonetici1")
    assert client.delete("/api/kullanicilar/yonetici1", headers=H).status_code == 422   # kendini silemez
    assert client.delete("/api/kullanicilar/operator1").status_code == 403              # CSRF başlığı yok
    assert client.delete("/api/kullanicilar/operator1", headers=H).status_code == 200
    assert client.delete("/api/kullanicilar/operator1", headers=H).status_code == 404
    assert "operator1" not in {u["username"] for u in client.get("/api/kullanicilar").json()}
    r = client.post("/api/giris", json={"username": "operator1", "password": "parola-12345"}, headers=H)
    assert r.status_code == 401


def test_auto_by_displayed_accuracy():
    """Panelde gösterilen doğruluk (dilim doğruluğu) %90 ve üstüyse otomatik; ölçüm yoksa ham güven eşiği."""
    from liman_api.store import type_is_auto

    bands = [{"lo": 0.95, "checked": 100, "correct": 99}, {"lo": 0.90, "checked": 50, "correct": 48},
             {"lo": 0.80, "checked": 220, "correct": 209}, {"lo": 0.50, "checked": 247, "correct": 200},
             {"lo": 0.0, "checked": 5, "correct": 2}]
    assert type_is_auto(0.894, bands)          # dilim 0,80-0,90: %95 -> otomatik
    assert not type_is_auto(0.70, bands)       # dilim 0,50-0,80: %81 -> soru
    assert not type_is_auto(0.30, bands)       # dilimde yeterli kontrol yok -> ham güven 0,30 < 0,90
    assert type_is_auto(0.93, [])              # hiç ölçüm yok -> ham güven eşiği
    assert type_is_auto(0.85, [{"lo": 0.80, "checked": 100, "correct": 90}])   # tam %90
