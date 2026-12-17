"""Canlı sayım: panelden açma/kapama ve servis durumunun gösterimi."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from test_api import H, env, login  # noqa: F401  (pytest düzeneği)


def test_live_toggle_and_status(env):  # noqa: F811
    from liman_api.models import LiveCounting

    client, db = env
    login(client, "operator1")
    assert client.put("/api/canli-sayim/kamera2", json={"enabled": True}, headers=H).status_code == 403
    login(client, "yonetici1")
    st = {s["camera"]: s for s in client.get("/api/canli-sayim").json()}
    assert st["kamera2"]["status"] == "kapalı" and not st["kamera2"]["enabled"]
    r = client.put("/api/canli-sayim/kamera2", json={"enabled": True}, headers=H).json()
    assert r["enabled"] and r["status"] == "servis_yok"          # açık ama servis yazmıyor
    with db.ops() as s:                                          # servis kalp atışı yazar
        row = s.get(LiveCounting, "kamera2")
        row.status, row.fps, row.events, row.heartbeat_at = "canlı", 2.7, 3, datetime.now(timezone.utc)
        s.commit()
    st = {s["camera"]: s for s in client.get("/api/canli-sayim").json()}["kamera2"]
    assert st["status"] == "canlı" and st["fps"] == 2.7 and st["events"] == 3 and st["service"]
    with db.ops() as s:                                          # 20 sn'den eski kalp atışı: servis yok
        s.get(LiveCounting, "kamera2").heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        s.commit()
    assert {s["camera"]: s for s in client.get("/api/canli-sayim").json()}["kamera2"]["status"] == "servis_yok"
    client.put("/api/canli-sayim/kamera2", json={"enabled": False}, headers=H)
    acts = [a["action"] for a in client.get("/api/denetim").json()]
    assert "canli_sayim_ac" in acts and "canli_sayim_kapat" in acts
    assert client.put("/api/canli-sayim/yok", json={"enabled": True}, headers=H).status_code == 404


def test_reader_converts_only_wanted_frames(monkeypatch):
    """Okuyucu her kareyi alır (grab) ama sayıcı istemedikçe renkliye çevirmez (retrieve)."""
    import threading
    import time

    import numpy as np

    from liman_api import sayim

    class FakeCap:
        def __init__(self):
            self.grabs = self.retrieves = 0

        def grab(self):
            self.grabs += 1
            time.sleep(0.002)
            return True

        def retrieve(self):
            self.retrieves += 1
            return True, np.zeros((4, 4, 3), np.uint8)

    cap = FakeCap()
    monkeypatch.setattr(sayim, "open_live", lambda env, ch: cap)
    w = sayim.CameraWorker.__new__(sayim.CameraWorker)
    w.env, w.latest, w._reader_stop = {}, sayim.LatestFrame(), threading.Event()
    w.latest.want_at = time.monotonic() + 3600          # sayıcı şimdilik istemiyor
    t = threading.Thread(target=w._reader, args=(1,), daemon=True)
    t.start()
    time.sleep(0.15)
    assert cap.grabs > 10 and cap.retrieves == 0 and w.latest.seq == 0
    w.latest.want_at = 0.0                               # istendi: bir sonraki kare çevrilir
    seq, frame, ts = w.latest.get(0, timeout=1)
    assert seq >= 1 and frame is not None and cap.retrieves >= 1
    w._reader_stop.set()
    t.join(timeout=2)
