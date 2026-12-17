"""30 günlük saklama (saklama.py), ekranlardaki 30 gün sınırı ve kapalı eğitim karesi (14.12.2026)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from test_api import H, add_passage, env, login  # noqa: F401 - pytest fikstürü


@pytest.fixture()
def db30(env, monkeypatch):   # noqa: F811
    """test_api'nin ortamı, ama gerçek ayarlarla: 30 gün, eğitim karesi kapalı."""
    from liman_api import db as dbmod
    from liman_api import settings as setmod

    monkeypatch.setenv("LIMAN_SAKLAMA_GUN", "30")
    monkeypatch.setenv("LIMAN_EGITIM_TOPLA", "0")
    setmod.get_settings.cache_clear()
    dbmod.get_databases.cache_clear()
    client, _ = env
    return client, dbmod.get_databases()


def _old(days: int, hour: int = 11) -> str:
    d = datetime.now() - timedelta(days=days)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0).isoformat()


def _seed_old_rows(db, old_dir):
    """40 gün önceye ait denetim, bildirim, kesinti, eğitim karesi (dosyasıyla) ve arşiv çıktısı."""
    from liman_api.models import AuditLog, NotifyMessage, NotifyOutage, TrainImage

    old_utc = datetime.now(timezone.utc) - timedelta(days=40)
    with db.ops() as s:
        s.add(AuditLog(ts=old_utc, username="x", action="eski"))
        s.add(AuditLog(username="x", action="yeni"))
        s.add(NotifyMessage(kind="test", dedupe_key="eski", chat_id="1", text="eski", status="gonderildi",
                            created_at=old_utc))
        s.add(NotifyMessage(kind="test", dedupe_key="eski-bekleyen", chat_id="1", text="eski", status="bekliyor",
                            created_at=old_utc))
        s.add(NotifyMessage(kind="test", dedupe_key="yeni", chat_id="1", text="yeni", status="gonderildi"))
        s.add(NotifyOutage(device="kamera1", started_at=old_utc, ended_at=old_utc + timedelta(minutes=5)))
        s.add(NotifyOutage(device="kamera2", started_at=old_utc))   # sürüyor: silinmez
        s.commit()
    media = db.settings.media_dir
    f = media / "egitim" / "kamera1" / "eski" / "1_abc.jpg"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"jpg")
    t = (datetime.now() - timedelta(days=40)).timestamp()
    os.utime(f, (t, t))
    with db.train() as s:
        s.add(TrainImage(sha256="a" * 64, path="egitim/kamera1/eski/1_abc.jpg", width=1, height=1, camera_id="kamera1",
                         captured_at=datetime.now() - timedelta(days=40)))
        s.commit()
    old_dir.mkdir(parents=True)
    (old_dir / "events.csv").write_text("x")
    os.utime(old_dir / "events.csv", (t, t))
    os.utime(old_dir, (t, t))
    return f


def test_retention_dry_run_then_purge_keeps_daily_totals(db30, tmp_path):
    from liman_api import saklama
    from liman_api.models import AuditLog, DailySummary, NotifyMessage, NotifyOutage, Passage, TrainImage

    client, db = db30
    old1, old2 = add_passage(db, ts=_old(40, 10)), add_passage(db, ts=_old(40, 12))
    new = add_passage(db, ts=_old(1))
    img = _seed_old_rows(db, tmp_path / "outputs" / "kamera1_eski")

    dry = saklama.run(db, dry=True)
    assert dry["isletim"]["gecis"] == 2 and dry["isletim"]["denetim"] == 1 and dry["isletim"]["bildirim"] == 2
    assert dry["egitim"]["kare"] == 1 and dry["dosyalar"]["dosya"] == 2
    with db.ops() as s:   # deneme hiçbir şey silmez ve özet yazmaz
        assert s.scalar(select(func.count(Passage.id))) == 3
        assert s.scalar(select(func.count()).select_from(DailySummary)) == 0
    assert img.exists()

    res = saklama.run(db)
    assert res["isletim"]["gecis"] == 2 and res["egitim"]["kare"] == 1
    with db.ops() as s:
        assert set(s.scalars(select(Passage.id))) == {new}
        old_day = datetime.fromisoformat(_old(40)).date()
        rows = s.scalars(select(DailySummary).where(DailySummary.tarih == old_day)).all()
        assert sum(r.adet for r in rows) == 2   # silinen günün sayısı kaldı
        assert [a.action for a in s.scalars(select(AuditLog))] == ["yeni"]
        assert [m.dedupe_key for m in s.scalars(select(NotifyMessage))] == ["yeni"]
        assert [o.device for o in s.scalars(select(NotifyOutage))] == ["kamera2"]
    with db.train() as s:
        assert s.scalar(select(func.count(TrainImage.id))) == 0
    assert not img.exists() and not (tmp_path / "outputs" / "kamera1_eski").exists()
    assert old1 not in (new,) and old2 not in (new,)
    # Tekrar çalıştırmak güvenli: silinecek bir şey kalmaz, özet aynı kalır.
    again = saklama.run(db)
    assert again["isletim"]["gecis"] == 0
    with db.ops() as s:
        assert sum(r.adet for r in s.scalars(select(DailySummary).where(DailySummary.tarih == old_day))) == 2


def test_screens_never_show_older_than_retention(db30):
    client, db = db30
    add_passage(db, ts=_old(40))
    new = add_passage(db, ts=_old(2))
    _seed_old_rows(db, db.settings.data_dir / "outputs" / "x")
    login(client, "yonetici1")
    me = client.get("/api/ben").json()
    assert me["saklama_gun"] == 30
    assert me["en_eski_gun"] == (datetime.now().date() - timedelta(days=30)).isoformat()
    ids = [p["id"] for p in client.get("/api/gecisler?limit=100").json()]
    assert ids == [new]
    start = (datetime.now() - timedelta(days=60)).strftime("%Y-%m-%dT00:00:00")
    assert [p["id"] for p in client.get(f"/api/gecisler?limit=100&baslangic={start}").json()] == [new]
    hist = client.get(f"/api/bildirim/gecmis?baslangic={(datetime.now().date() - timedelta(days=40)).isoformat()}").json()
    assert [m["text"] for m in hist] == ["yeni"]
    assert [a["action"] for a in client.get("/api/denetim?limit=100").json()
            if a["action"] in ("eski", "yeni")] == ["yeni"]
    devs = [o["device"] for o in client.get("/api/bildirim/cihaz").json()["kesintiler"]]
    assert devs == ["kamera2"]   # 40 gün önce bitmiş kesinti görünmez, süren görünür


def test_no_training_image_and_removed_endpoints(db30):
    from liman_api.models import TrainImage, Review

    client, db = db30
    pid = add_passage(db, ts=_old(1))
    login(client, "yonetici1")
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": "yelkenli"}, headers=H).json()
    assert r["status"] == "dogrulandi" and r["image_skipped"] == "kapali"
    with db.train() as s:
        assert s.scalar(select(func.count(TrainImage.id))) == 0
        assert s.scalar(select(func.count(Review.id))) == 1   # cevap yine yazılır (geri alma için)
    assert client.post(f"/api/gecisler/{pid}/geri-al", headers=H).status_code == 200
    for method, url in (("POST", "/api/egitim/disa-aktar"), ("GET", "/api/egitim/kota"), ("GET", "/api/arsiv/ozet")):
        assert client.request(method, url, json={}, headers=H).status_code in (404, 405), url
