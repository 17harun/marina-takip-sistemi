"""Kutunun görüntüye oturması: takipçi kutusu, arşiv parçası zamanları, canlı zaman hizalama."""

import struct

import numpy as np

from liman_api.luxriot import chunk_fragments
from liman_api.sayim import best_match


def _box(typ: str, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ.encode()) + payload


def _fmp4(timescale: int, frags: list[tuple[int, int]]) -> bytes:
    """Sahte parçalı MP4: her parça (tfdt, örnek sayısı). Görüntü verisi yok; yalnızca kutu yapısı."""
    mdhd = _box("mdhd", bytes([0, 0, 0, 0]) + struct.pack(">IIII", 0, 0, timescale, 0) + b"\0" * 4)
    moov = _box("moov", _box("trak", _box("mdia", mdhd)))
    out = _box("ftyp", b"isom\0\0\0\0") + moov
    for bmdt, n in frags:
        tfdt = _box("tfdt", bytes([1, 0, 0, 0]) + struct.pack(">Q", bmdt))
        trun = _box("trun", bytes([0, 0, 0, 0]) + struct.pack(">I", n))
        out += _box("moof", _box("traf", tfdt + trun)) + _box("mdat", b"\0" * 16)
    return out


def test_parca_zamanlari_tfdt_den():
    # Kamera 1 gibi: 50 karelik parçalar, 3,333 sn arayla; kap kare hızı yanlış olsa da zaman doğru çıkmalı.
    data = _fmp4(1000, [(5000, 50), (8333, 50), (11666, 50)])
    s0, e0 = 1_000_000, 1_000_000 + 10_000
    fr = chunk_fragments(data, s0, e0)
    assert [round(a) for a, _, _ in fr] == [s0, s0 + 3333, s0 + 6666]
    assert abs(fr[0][1] - 3333 / 50) < 0.01           # parça içi kare aralığı
    assert abs(fr[2][1] - (e0 - (s0 + 6666)) / 50) < 0.01
    # her parça tek başına çözülebilir olmalı: ftyp + moov + moof + mdat
    for _, _, blob in fr:
        assert blob.startswith(data[:8]) and b"moof" in blob and b"mdat" in blob


def test_parcali_olmayan_mp4_none():
    assert chunk_fragments(_box("ftyp", b"isom\0\0\0\0") + _box("mdat", b"\0" * 8), 0, 1000) is None


def test_takipci_olculen_kutuyu_verir():
    from liman_vision.tracking import _measured_box

    dets = np.array([[100, 100, 200, 160, 0.81, 8], [400, 100, 500, 160, 0.55, 8]], dtype=np.float32)
    kalman = (110, 104, 214, 166, 7, 0.81, 8, 0)      # tahmin tekneden kaymış
    assert _measured_box(dets, kalman) == (100.0, 100.0, 200.0, 160.0)
    # güveni ya da sınıfı tutan tespit yoksa tahmin kalır
    assert _measured_box(dets, (110, 104, 214, 166, 7, 0.33, 8, 0)) == (110.0, 104.0, 214.0, 166.0)


def test_canli_kare_arsivde_bulunur():
    rng = np.random.default_rng(1)
    frames = [(1000.0 + i * 66.7, rng.integers(0, 255, (90, 160)).astype("int16")) for i in range(40)]
    target = frames[23][1] + rng.integers(-2, 3, (90, 160))   # yeniden sıkıştırma gürültüsü
    ms, d = best_match(target, frames)
    assert ms == frames[23][0] and d < 3
    assert best_match(target, []) == (None, float("inf"))


def test_izleme_kendini_isleme_gore_ayarlar():
    from liman_api.izle import DET_MAX_FPS, IMGSZ_STEPS, adapt_imgsz, next_interval

    assert next_interval(0.05) == 1 / DET_MAX_FPS          # hızlı işlemci: üst sınır
    assert next_interval(0.5) > 0.5                          # yavaş: kare akışına zaman bırak
    assert adapt_imgsz(640, 0.40) == 640                     # en küçükten aşağı inilmez
    assert adapt_imgsz(960, 0.40) == 768                     # yavaş: küçült
    assert adapt_imgsz(640, 0.05) == 768                     # hızlı: büyüt
    assert adapt_imgsz(768, 0.18) == 768                     # arada: değiştirme
    assert IMGSZ_STEPS[-1] == 640
