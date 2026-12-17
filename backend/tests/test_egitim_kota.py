"""Eğitim karesi saklama sınırları (egitim_kota.py)."""

from __future__ import annotations

import pytest

from test_api import H, FakeSource, add_passage, env, login  # noqa: F401 - env fikstürü


@pytest.fixture(autouse=True)
def distinct_frames(monkeypatch):
    """Sahte kareler JPEG'de aynı dosyaya düşmesin (aynı kare tek eğitim görüntüsü sayılır)."""
    orig = FakeSource.frame_at

    def frame_at(self, ts):
        f = orig(self, ts)
        n = len(FakeSource.calls)
        f[400:480, (n * 37) % 1800:(n * 37) % 1800 + 80] = (n * 53) % 255
        return f
    monkeypatch.setattr(FakeSource, "frame_at", frame_at)


def _answer(client, db, ts, cls="motoryat"):
    pid = add_passage(db, ts=ts)
    r = client.post(f"/api/gecisler/{pid}/cevap", json={"answer": cls}, headers=H)
    assert r.status_code == 200, r.text
    return pid, r.json()


def _set(client, **kw):
    body = {"slot_cap": 10, "rare_limit": 0, "warn_gb": 8, "max_gb": 10, **kw}
    r = client.put("/api/egitim/kota", json=body, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def _images(db):
    from liman_api.models import TrainImage
    from sqlalchemy import select
    with db.train() as t:
        return {i.source_passage_id: (i.path, i.protected) for i in t.scalars(select(TrainImage))}


def test_existing_images_protected_when_quota_starts(env):
    """Kota ilk kurulduğunda (canlı sistemde 09.12.2026) o ana kadarki tüm kareler korunur."""
    client, db = env
    login(client, "yonetici1")
    from liman_api import egitim_kota
    from liman_api.models import TrainingQuota
    _answer(client, db, "2026-10-01T11:00:00")
    with db.train() as t:                                       # kota hiç kurulmamış gibi
        t.delete(t.get(TrainingQuota, 1))
        t.commit()
    with db.train() as t:
        egitim_kota.quota(t)
        t.commit()
    assert all(p for _, p in _images(db).values())
    _answer(client, db, "2026-10-02T11:00:00")
    assert sorted(p for _, p in _images(db).values()) == [False, True]
