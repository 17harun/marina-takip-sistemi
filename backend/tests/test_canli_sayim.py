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
    monkeypatch.setattr(sayim, "open_live", lambda kaynak: cap)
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


def test_arsivsiz_kaynakta_gecis_karesi_saklanir(env, monkeypatch, tmp_path):  # noqa: F811
    """Doğrudan RTSP kaynağında (arşiv yok) canlı sayım geçiş anının karesini diske yazar."""
    import threading
    import time
    from types import SimpleNamespace

    import numpy as np

    from liman_api import gecis_karesi, sayim
    from liman_api.kayit.rtsp_surucu import RtspKaydedici
    from liman_api.models import LiveCounting

    _, db = env
    with db.ops() as s:
        row = s.get(LiveCounting, "kamera2") or LiveCounting(camera_id="kamera2")
        row.enabled = True
        s.merge(row)
        s.commit()

    class FakeCap:
        def grab(self):
            time.sleep(0.01)
            return True

        def retrieve(self):
            return True, np.full((24, 32, 3), 120, np.uint8)

        def release(self):
            pass

    class FakeEngine:
        cfg = SimpleNamespace(model=SimpleNamespace(imgsz=960))

        def __init__(self, *a, **k):
            self.n = 0

        def process(self, t, frame):
            self.n += 1
            ev = SimpleNamespace(t=t, direction="giris", vessel_class="tekne", confidence=0.9, track_id=7,
                                 bbox=(1, 1, 10, 10), stitched=False, inferred=None)
            return ([ev] if self.n == 3 else []), None

        def suggest(self, tid):
            return None

    class FakeSink:
        def __init__(self, *a, **k):
            self.run_id = 1

        def event(self, *a, **k):
            return 555

        def tracks(self, *a):
            pass

        def end(self, summary):
            pass

    rtsp = RtspKaydedici("tek", {"tur": "rtsp", "url": "rtsp://x/y"})
    monkeypatch.setattr(sayim, "source_of", lambda db, cid: (rtsp, 1))
    monkeypatch.setattr(sayim, "open_live", lambda kaynak: FakeCap())
    monkeypatch.setattr(sayim, "CountingEngine", FakeEngine)
    monkeypatch.setattr(sayim, "_camera_cfg", lambda cfg, cid: SimpleNamespace(line_a=None, line_b=None, entry_order="ab"))
    monkeypatch.setattr(sayim, "_cam_stamp", lambda db, cid: 1)
    monkeypatch.setattr("liman_api.pipeline_sink.DatabaseSink", FakeSink)
    monkeypatch.setattr(gecis_karesi, "klasor", lambda: tmp_path)
    stop = threading.Event()
    w = sayim.CameraWorker(db, SimpleNamespace(model=SimpleNamespace(weights="m.pt")), "kamera2", {}, 10.0, 960,
                           stop, lambda m: None)
    th = threading.Thread(target=w.run, daemon=True)
    th.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not list(tmp_path.rglob("*_555.jpg")):
        time.sleep(0.1)
    stop.set()
    th.join(timeout=10)
    files = list(tmp_path.rglob("*_555.jpg"))
    assert len(files) == 1 and files[0].parent.parent.name == "kamera2"
