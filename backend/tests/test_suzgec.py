"""Ortak süzgeç (kamera, tür, yön, tarih-saat, gün içi saat) tüm listelerde aynı çalışmalı."""

from __future__ import annotations

from datetime import datetime

from test_api import H, env, login  # noqa: F401  (pytest düzeneği)


def _add(db, cam, ts, direction, cls, status):
    from liman_api.models import Passage

    with db.ops() as s:
        p = Passage(camera_id=cam, ts=datetime.fromisoformat(ts), direction=direction, system_direction=direction,
                    vessel_class=cls, system_class=cls, status=status, confidence=0.9)
        s.add(p)
        s.commit()
        return p.id


def _seed(db):
    return {
        "a": _add(db, "kamera1", "2026-11-10T08:30:00", "entry", "yelkenli", "dogrulandi"),
        "b": _add(db, "kamera1", "2026-11-10T21:15:00", "exit", "motoryat", "otomatik"),
        "c": _add(db, "kamera2", "2026-11-11T09:00:00", "entry", "bilinmiyor", "soru"),
        "d": _add(db, "kamera2", "2026-11-12T02:00:00", "exit", "kus_hayvan", "arac_degil"),
        "e": _add(db, "kamera1", "2026-11-12T13:00:00", "entry", "yelkenli", "dogrulandi"),
    }


def ids(client, qs):
    r = client.get("/api/gecisler?limit=100" + qs)
    assert r.status_code == 200, r.text
    return {p["id"] for p in r.json()}


def test_passage_filters(env):  # noqa: F811
    client, db = env
    p = _seed(db)
    login(client, "izleyici1")
    assert ids(client, "") == set(p.values())
    assert ids(client, "&kamera=kamera2") == {p["c"], p["d"]}
    assert ids(client, "&kamera=kamera1&kamera=kamera2") == set(p.values())
    assert ids(client, "&tur=yelkenli") == {p["a"], p["e"]}
    assert ids(client, "&tur=yelkenli&tur=bilinmiyor") == {p["a"], p["c"], p["e"]}
    assert ids(client, "&tur=arac_degil") == {p["d"]}
    assert ids(client, "&yon=exit") == {p["b"], p["d"]}
    assert ids(client, "&baslangic=2026-11-11T00:00:00&bitis=2026-11-12T00:00:00") == {p["c"]}
    assert ids(client, "&saat_bas=8&saat_bit=10") == {p["a"], p["c"]}
    assert ids(client, "&saat_bas=20&saat_bit=6") == {p["b"], p["d"]}          # gece yarısını aşan aralık
    assert ids(client, "&kamera=kamera1&tur=yelkenli&saat_bas=12") == {p["e"]}  # birleşik
    assert ids(client, "&saat_bas=08:45&saat_bit=09:30") == {p["c"]}           # dakika hassasiyeti
    assert ids(client, "&saat_bas=21:00&saat_bit=24:00") == {p["b"]}
    assert client.get("/api/gecisler?saat_bas=25").status_code == 422
    assert client.get("/api/gecisler?saat_bas=08:60").status_code == 422
    assert client.get("/api/gecisler?saat_bas=08:00&saat_bit=08:00").status_code == 422   # boş aralık
    assert client.get("/api/gecisler?baslangic=2026-11-12T00:00:00&bitis=2026-11-11T00:00:00").status_code == 422


def test_summary_and_questions_use_filters(env):  # noqa: F811
    client, db = env
    p = _seed(db)
    login(client, "operator1")
    s = client.get("/api/ozet?kamera=kamera1&tur=yelkenli").json()
    assert [c["id"] for c in s["cameras"]] == ["kamera1"]
    assert s["cameras"][0]["entry"] == 2 and s["cameras"][0]["exit"] == 0
    s = client.get("/api/ozet?baslangic=2026-11-12T00:00:00").json()
    assert sum(c["entry"] + c["exit"] for c in s["cameras"]) == 1  # araç değil sayılmaz
    assert client.get("/api/ozet?gun=2026-11-10").json()["cameras"][0]["exit"] == 1  # eski kullanım
    assert client.get("/api/sorular/sonraki?kamera=kamera1").json()["remaining"] == 0
    r = client.get("/api/sorular/sonraki?kamera=kamera2&baslangic=2026-11-11T00:00:00").json()
    assert r["remaining"] == 1 and r["passage"]["id"] == p["c"]
    acc = client.get("/api/dogruluk?kamera=kamera1").json()
    assert acc["answered"] == 2
    login(client, "yonetici1")
    assert client.get("/api/denetim?kullanici=yok-boyle").json() == []
    assert client.get("/api/egitim/ozet?kamera=kamera2&tur=yelkenli").status_code == 200
