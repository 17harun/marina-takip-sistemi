"""Arşiv taraması (Luxriot), arşiv izlerinin etiketlenmesi ve sınıflandırıcı veri seti testleri."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from test_api import H, env, login  # noqa: F401  (pytest düzeneği)


# ------------------------------------------------------------------ Luxriot istemcisi (saf işlevler)

def test_digest_matches_rfc2617_example():
    from liman_api import luxriot as L

    c = L.LuxriotClient("http://x", "Mufasa", "Circle Of Life")
    c._dg = L._Digest("testrealm@host.com", "dcd98b7102dd2f0e8b11d0f600bfb0c093", "5ccc069c403ebaf9f0171e9517f40e41",
                      "auth", nc=0, cnonce="0a4f113b")
    assert 'response="6629fae49393a05397450978507c4ef1"' in c._digest_header("GET", "/dir/index.html")


def test_rsa_pkcs1_roundtrip():
    from liman_api.luxriot import rsa_encrypt_pkcs1

    def prime(bits):
        while True:
            p = random.getrandbits(bits) | (1 << bits - 1) | 1
            if all(pow(a, p - 1, p) == 1 for a in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31)):
                return p

    p, q, e = prime(512), prime(512), 65537
    n = p * q
    d = pow(e, -1, (p - 1) * (q - 1))
    msg = b"kullanici\nparola\nabc"
    em = pow(int.from_bytes(rsa_encrypt_pkcs1(n, e, msg), "big"), d, n).to_bytes(128, "big")
    assert em[:2] == b"\x00\x02" and em.split(b"\x00", 2)[2] == msg


def test_channel_map():
    from liman_api.luxriot import parse_channel_map

    assert parse_channel_map("kamera1=11, kamera2=12") == {"kamera1": 11, "kamera2": 12}
    assert parse_channel_map(None) == {}


# ------------------------------------------------------------------ iz seçimi

def _obs(n, dx=0.0, conf=0.6):
    from liman_api.arsiv import Obs

    t0 = datetime(2026, 11, 17, 10)
    return [Obs(t0 + timedelta(seconds=i), (100 + i * dx, 300, 300 + i * dx, 380), conf, jpeg=f"k{i}".encode())
            for i in range(n)]


def test_stationary_track_is_rejected():
    from liman_api.arsiv import moved_enough

    assert not moved_enough(_obs(10, dx=1.0), 60)   # iskelede kıpırdayan bağlı tekne
    assert moved_enough(_obs(10, dx=20.0), 60)      # geçen tekne


def test_pick_frames_distinct_and_ordered():
    from liman_api.arsiv import pick_frames

    obs = _obs(20, dx=10)
    obs[7].conf = 0.95
    got = pick_frames(obs, 4)
    assert len(got) == 4 and len({id(o) for o in got}) == 4
    assert [o.ts for o in got] == sorted(o.ts for o in got)
    assert any(o is obs[7] for o in got)        # en yüksek güven
    assert any(o is obs[19] for o in got)       # izin sonu (zamanca en uzak)
    assert max(o.ts for o in got) - min(o.ts for o in got) >= timedelta(seconds=15)


def test_thin_jpegs_keeps_boxes():
    from liman_api.arsiv import TrackBuf, thin_jpegs

    b = TrackBuf(1, obs=_obs(20))
    b.n_jpeg = 20
    thin_jpegs(b, 8)
    assert len(b.obs) == 20 and b.n_jpeg == 10


# ------------------------------------------------------------------ arşivden kare akışı

def _mp4(tmp_path: Path, seconds: int, fps: int = 10) -> bytes:
    import cv2

    p = tmp_path / "parca.mp4"
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), fps, (160, 120))
    for i in range(seconds * fps):
        w.write(np.full((120, 160, 3), i % 255, np.uint8))
    w.release()
    data = p.read_bytes()
    p.unlink()
    return data


class FakeLux:
    """Kayıt cihazı yerine: 5 sn'lik parçalar; 10:00:20–10:00:30 arası kayıt yok."""

    def __init__(self, data, chunk_ms=5000):
        self.data, self.chunk_ms, self.calls = data, chunk_ms, []

    def _gap(self, t):
        from liman_api.arsiv import local_to_ms

        g0 = local_to_ms(datetime(2026, 11, 17, 10, 0, 20))
        return g0 <= t < g0 + 10_000, g0 + 10_000

    def archive_chunk(self, ch, t):
        self.calls.append(t)
        in_gap, _ = self._gap(t)
        if in_gap:
            return None
        return self.data, t, t + self.chunk_ms - 1

    def next_frame_time(self, ch, t):
        return self._gap(t)[1]


def test_archive_frames_sampling_and_gap(tmp_path):
    from liman_api.arsiv import iter_archive_frames

    lux = FakeLux(_mp4(tmp_path, 5))
    start = datetime(2026, 11, 17, 10)
    stats = {}
    frames = list(iter_archive_frames(lux, 1, start, start + timedelta(seconds=60), 1.0, stats))
    ts = [t for t, _ in frames]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)
    # 60 sn'nin 10 sn'si kayıtsız: ~50 örnek (saniyede bir)
    assert 47 <= len(frames) <= 51
    assert not any(datetime(2026, 11, 17, 10, 0, 20) <= t < datetime(2026, 11, 17, 10, 0, 30) for t in ts)
    assert stats["bosluk_sn"] >= 9 and stats["parca"] >= 10
    gaps = [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
    assert max(g for g in gaps if g < 5) <= 1.2


# ------------------------------------------------------------------ etiketleme ve dışa aktarma

def _add_track(db, camera="kamera1", day=datetime(2026, 11, 17, 10), n=3):
    import cv2

    from liman_api.models import Annotation, ArchiveScan, ArchiveTrack, TrainImage

    with db.train() as s:
        scan = ArchiveScan(camera_id=camera, start=day, end=day + timedelta(hours=1))
        s.add(scan)
        s.flush()
        tr = ArchiveTrack(scan_id=scan.id, camera_id=camera, started_at=day, ended_at=day + timedelta(seconds=n),
                          n_obs=n, max_conf=0.8)
        s.add(tr)
        s.flush()
        for i in range(n):
            f = np.full((1080, 1920, 3), 60, np.uint8)
            f[300:380, 400 + i * 50:600 + i * 50] = 220
            f[0, 0] = (tr.id * 10 + i) % 255
            data = cv2.imencode(".jpg", f)[1].tobytes()
            rel = f"egitim/arsiv/{camera}/{day:%Y-%m-%d}/{tr.id}_{i}.jpg"
            p = db.settings.media_dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            img = TrainImage(sha256=f"{tr.id:032d}{i:032d}", path=rel, width=1920, height=1080, camera_id=camera,
                             captured_at=day + timedelta(seconds=i))
            s.add(img)
            s.flush()
            s.add(Annotation(image_id=img.id, x1=400 + i * 50, y1=300, x2=600 + i * 50, y2=380, source="arsiv",
                             confidence=0.8, status="onerildi", archive_track_id=tr.id))
        s.commit()
        return tr.id

