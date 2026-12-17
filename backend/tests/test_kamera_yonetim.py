"""Yönetim > Kameralar: kamera ekleme, çizgiler, kaldırma ve geri alma."""

from __future__ import annotations

import pytest

from test_api import H, env, login  # noqa: F401 - env fikstürü


@pytest.fixture()
def lux(monkeypatch):
    from liman_api import kamera_api
    chans = [{"id": 13, "title": "KANAL C"}, {"id": 11, "title": "KAMERA 1"}, {"id": 1999, "title": "DIGER"}]
    monkeypatch.setattr(kamera_api, "_luxriot_channels", lambda: list(chans))
    return chans


def _seed_luxriot(db):
    from liman_api.models import Camera
    with db.ops() as s:
        s.get(Camera, "kamera1").source = "luxriot://11"
        s.commit()


NEW = {"name": "Kamera 3", "location": "Yeni iskele", "kanal": 13, "entry_order": "AB",
       "line_a": [[1300, 150], [1300, 600]], "line_b": [[600, 150], [600, 640]]}


def test_add_camera_flow(env, lux):
    client, db = env
    _seed_luxriot(db)
    login(client, "operator1")
    assert client.post("/api/kameralar", json=NEW, headers=H).status_code == 403
    assert client.get("/api/kameralar/kaynaklar").status_code == 403
    login(client, "yonetici1")
    src = {c["id"]: c for c in client.get("/api/kameralar/kaynaklar").json()}
    assert src[11]["camera"] == "kamera1" and src[13]["camera"] is None
    r = client.get("/api/kameralar/kaynaklar/13/kare")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert (r.headers["x-kare-genislik"], r.headers["x-kare-yukseklik"]) == ("1920", "1080")

    # başka kamerada kullanılan kanal reddedilir
    r = client.post("/api/kameralar", json={**NEW, "kanal": 11}, headers=H)
    assert r.status_code == 409 and "kullanılıyor" in r.json()["detail"]


def test_add_validation_and_ids(env, lux):
    client, db = env
    _seed_luxriot(db)
    login(client, "yonetici1")
    name1 = client.get("/api/kameralar").json()[0]["name"]
    assert client.post("/api/kameralar", json={**NEW, "name": name1.upper()}, headers=H).status_code == 409
    crossing = {**NEW, "line_b": [[1000, 100], [1600, 500]], "line_a": [[1000, 500], [1600, 100]]}
    assert client.post("/api/kameralar", json=crossing, headers=H).status_code == 422
    assert client.post("/api/kameralar", json={**NEW, "line_a": [[1300, 150], [1300, 1500]]}, headers=H).status_code == 422
    assert client.post("/api/kameralar", json={**NEW, "line_a": [[1300, 150], [1305, 152]]}, headers=H).status_code == 422
    assert client.post("/api/kameralar", json={**NEW, "entry_order": "XY"}, headers=H).status_code == 422

    r = client.post("/api/kameralar", json=NEW, headers=H)
    assert r.status_code == 201, r.text
    cam = r.json()
    assert cam["id"] == "kamera3" and cam["name"] == "Kamera 3" and cam["location"] == "Yeni iskele"
    assert (cam["width"], cam["height"]) == (1920, 1080)
    assert "kamera3" in [c["id"] for c in client.get("/api/kameralar").json()]
    live = {c["camera"]: c for c in client.get("/api/canli-sayim").json()}
    assert live["kamera3"]["enabled"] is False          # yeni kamera sayıma kapalı gelir
    assert client.post("/api/kameralar", json={**NEW, "name": "Başka"}, headers=H).status_code == 409  # kanal dolu
    assert any(a["action"] == "kamera_eklendi" for a in client.get("/api/denetim").json())


def test_lines_remove_restore(env, lux):
    client, db = env
    _seed_luxriot(db)
    login(client, "yonetici1")
    cid = client.post("/api/kameralar", json=NEW, headers=H).json()["id"]
    body = {"line_a": [[1500, 100], [1500, 700]], "line_b": [[400, 100], [400, 700]], "entry_order": "BA"}
    login(client, "operator1")
    assert client.put(f"/api/kameralar/{cid}/cizgiler", json=body, headers=H).status_code == 403
    login(client, "yonetici1")
    r = client.put(f"/api/kameralar/{cid}/cizgiler", json=body, headers=H)
    assert r.status_code == 200 and r.json()["entry_order"] == "BA" and r.json()["line_a"] == body["line_a"]
    from liman_api.models import CameraLineHistory
    from sqlalchemy import select
    with db.ops() as s:
        assert len(s.scalars(select(CameraLineHistory).where(CameraLineHistory.camera_id == cid)).all()) == 2

    # canlı sayımı açıkken kaldırılan kamera: listeden çıkar, anahtarı kapanır
    assert client.put(f"/api/canli-sayim/{cid}", json={"enabled": True}, headers=H).status_code == 200
    assert client.delete(f"/api/kameralar/{cid}", headers=H).status_code == 200
    assert cid not in [c["id"] for c in client.get("/api/kameralar").json()]
    assert cid not in [c["camera"] for c in client.get("/api/canli-sayim").json()]
    assert [c["id"] for c in client.get("/api/kameralar/kaldirilan").json()] == [cid]
    assert client.delete(f"/api/kameralar/{cid}", headers=H).status_code == 404
    assert client.put(f"/api/kameralar/{cid}/cizgiler", json=body, headers=H).status_code == 404
    src = {c["id"]: c for c in client.get("/api/kameralar/kaynaklar").json()}
    assert src[13]["camera"] == cid and src[13]["camera_active"] is False

    # yeni kamera eski kimliği almaz
    r = client.post("/api/kameralar", json={**NEW, "name": "Diğer", "kanal": 1999}, headers=H)
    assert r.json()["id"] == "kamera4"

    r = client.post(f"/api/kameralar/{cid}/geri-al", headers=H)
    assert r.status_code == 200 and cid in [c["id"] for c in client.get("/api/kameralar").json()]
    live = {c["camera"]: c for c in client.get("/api/canli-sayim").json()}
    assert live[cid]["enabled"] is False
    acts = [a["action"] for a in client.get("/api/denetim").json()]
    assert {"cizgiler_degisti", "kamera_kaldirildi", "kamera_geri_alindi"} <= set(acts)


def test_restore_blocked_by_channel_reuse(env, lux):
    client, db = env
    _seed_luxriot(db)
    login(client, "yonetici1")
    cid = client.post("/api/kameralar", json=NEW, headers=H).json()["id"]
    client.delete(f"/api/kameralar/{cid}", headers=H)
    assert client.post("/api/kameralar", json={**NEW, "name": "Kamera 4"}, headers=H).status_code == 201
    assert client.post(f"/api/kameralar/{cid}/geri-al", headers=H).status_code == 409


def test_camera_config_for_panel_camera(env, lux, monkeypatch):
    """Panelden eklenen kamera yapılandırma dosyasında yok: sayım ayarı veritabanından kurulur."""
    client, db = env
    _seed_luxriot(db)
    login(client, "yonetici1")
    cid = client.post("/api/kameralar", json=NEW, headers=H).json()["id"]
    from liman_api.pipeline_sink import camera_config
    from liman_api.sayim import active_camera_ids
    from liman_api.settings import get_settings
    from liman_vision.config import load_config
    cfg = load_config(get_settings().config_path)
    cam = camera_config(cfg, cid)
    assert cam.line_a == ((1300.0, 150.0), (1300.0, 600.0)) and cam.entry_order == "AB" and cam.roi is None
    assert cam.settings == cfg.defaults and cam.settings.hysteresis_px == 8
    assert camera_config(cfg, "kamera1").roi == (0, 90, 1920, 710)   # dosyadaki kamera eskisi gibi
    assert cid in active_camera_ids(db)
    client.delete(f"/api/kameralar/{cid}", headers=H)
    assert cid not in active_camera_ids(db)


ZONE = [[0, 800], [1920, 640], [1920, 1080], [0, 1080]]


def test_blind_zones(env, lux):
    client, db = env
    _seed_luxriot(db)
    login(client, "operator1")
    assert client.put("/api/kameralar/kamera1/kor-bolgeler", json={"zones": [ZONE]}, headers=H).status_code == 403
    login(client, "yonetici1")
    r = client.put("/api/kameralar/kamera1/kor-bolgeler", json={"zones": [ZONE, [[10, 10], [60, 10], [60.4, 59.6]]]}, headers=H)
    assert r.status_code == 200 and r.json()["blind_zones"] == [ZONE, [[10, 10], [60, 10], [60, 60]]]
    bad = [{"zones": [[[0, 0], [10, 10]]]},                        # 2 köşe
           {"zones": [[[0, 0], [10, 10], [5000, 10]]]},            # görüntü dışı
           {"zones": [ZONE] * 21}]                                 # çok fazla bölge
    for b in bad:
        assert client.put("/api/kameralar/kamera1/kor-bolgeler", json=b, headers=H).status_code == 422
    assert client.put("/api/kameralar/kamera1/kor-bolgeler", json={"zones": []}, headers=H).json()["blind_zones"] == []
    assert any(a["action"] == "kor_bolge_degisti" for a in client.get("/api/denetim").json())

    # yeni kamera kör bölgeleriyle eklenir; sayım ayarına geçer
    cid = client.post("/api/kameralar", json={**NEW, "blind_zones": [ZONE]}, headers=H).json()["id"]
    from liman_api.pipeline_sink import camera_config
    from liman_api.settings import get_settings
    from liman_vision.config import load_config
    cam = camera_config(load_config(get_settings().config_path), cid)
    assert cam.ignore_zones == [[(0.0, 800.0), (1920.0, 640.0), (1920.0, 1080.0), (0.0, 1080.0)]]
    client.delete(f"/api/kameralar/{cid}", headers=H)
    assert client.put(f"/api/kameralar/{cid}/kor-bolgeler", json={"zones": []}, headers=H).status_code == 404


def test_rtsp_cihazindan_kamera_ekleme(env, monkeypatch):  # noqa: F811
    """.env'de tanımlı arşivsiz bir cihaz (RTSP): liste, canlı akıştan önizleme, ekleme ve kanal çakışması."""
    import numpy as np

    from liman_api import kamera_api
    from liman_api.kayit.rtsp_surucu import RtspKaydedici

    monkeypatch.setenv("KAYIT_KAPI_TUR", "rtsp")
    monkeypatch.setenv("KAYIT_KAPI_URL", "rtsp://10.0.0.9/ch{kanal}")
    monkeypatch.setenv("KAYIT_KAPI_KANALLAR", "1,2")
    monkeypatch.setenv("KAYIT_KAPI_PAROLA", "cokgizli")

    class Cap:
        def read(self):
            return True, np.zeros((720, 1280, 3), np.uint8)

        def release(self):
            pass

    monkeypatch.setattr(RtspKaydedici, "canli_ac", lambda self, kanal: Cap())
    client, db = env
    login(client, "yonetici1")
    devs = {d["ad"]: d for d in client.get("/api/kameralar/cihazlar").json()}
    assert devs["kapi"]["tur"] == "rtsp" and devs["kapi"]["arsiv_var"] is False
    assert "cokgizli" not in client.get("/api/kameralar/cihazlar").text
    assert [c["id"] for c in client.get("/api/kameralar/kaynaklar?cihaz=kapi").json()] == ["1", "2"]
    r = client.get("/api/kameralar/kaynaklar/2/kare?cihaz=kapi&genislik=640")
    assert r.status_code == 200 and r.headers["x-kare-genislik"] == "1280"
    assert client.get("/api/kameralar/kaynaklar?cihaz=yok").status_code == 404
    body = {**NEW, "line_a": [[900, 100], [900, 600]], "line_b": [[300, 100], [300, 600]], "cihaz": "kapi", "kanal": 2}
    r = client.post("/api/kameralar", json=body, headers=H)
    assert r.status_code == 201, r.text
    cam = r.json()
    from liman_api import sources
    from liman_api.kayit import kaynak_coz
    from liman_api.models import Camera
    with db.ops() as s:
        assert s.get(Camera, cam["id"]).source == "kayit://kapi/2"
    src = sources.KayitKaynagi(*kaynak_coz("kayit://kapi/2"), 0.0, cam["id"])   # env fikstürü source_for'u değiştirir
    assert (src.has_live, src.has_archive, src.title) == (True, False, "RTSP akışı")
    src = {c["id"]: c for c in client.get("/api/kameralar/kaynaklar?cihaz=kapi").json()}
    assert src["2"]["camera"] == cam["id"] and src["1"]["camera"] is None
    r = client.post("/api/kameralar", json={**body, "name": "Başka"}, headers=H)
    assert r.status_code == 409
    assert client.post("/api/kameralar", json={**body, "name": "X", "kanal": "../1"}, headers=H).status_code == 422
