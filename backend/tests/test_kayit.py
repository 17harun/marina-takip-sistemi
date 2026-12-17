"""Kayıt sistemi sürücü katmanı (kayit/): cihaz ayarları, kaynak çözme, RTSP adresi, arşivsiz kaynakta geçiş
karesi ve saklama süresi."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from test_arsiv import FakeLux, _mp4

ENV = {
    "LUXRIOT_URL": "http://lux:8080", "LUXRIOT_USER": "u", "LUXRIOT_PASS": "p",
    "KAYIT_DEPO_TUR": "rtsp", "KAYIT_DEPO_URL": "rtsp://10.0.0.9:554/ch{kanal}/main",
    "KAYIT_DEPO_KULLANICI": "izle@yici", "KAYIT_DEPO_PAROLA": "p:a/ss", "KAYIT_DEPO_KANALLAR": "1, 2",
    "KAYIT_TEK_TUR": "rtsp", "KAYIT_TEK_URL": "rtsp://10.0.0.8/stream1",
    "KAYIT_YARIM_URL": "rtsp://tursuz",   # türü yok: yok sayılır
}


def test_cihaz_ayarlari():
    from liman_api.kayit import cihaz_ayarlari

    a = cihaz_ayarlari(ENV)
    assert set(a) == {"luxriot", "depo", "tek"}
    assert a["luxriot"] == {"tur": "luxriot", "url": "http://lux:8080", "kullanici": "u", "parola": "p"}
    assert a["depo"]["kanallar"] == "1, 2" and a["depo"]["kullanici"] == "izle@yici"
    assert set(cihaz_ayarlari({"KAYIT_TEK_TUR": "rtsp"})) == {"tek"}   # LUXRIOT_* yoksa luxriot cihazı da yok


def test_kaynak_coz_ve_onbellek():
    from liman_api.kayit import KayitHatasi, kaynak_coz
    from liman_api.kayit.luxriot_surucu import LuxriotKaydedici
    from liman_api.kayit.rtsp_surucu import DogrudanRtsp, RtspKaydedici

    k, ch = kaynak_coz("luxriot://11", ENV)
    assert isinstance(k, LuxriotKaydedici) and ch == 11 and k.arsiv_var and k.canli_var
    assert k.kaynak_adresi(11) == "luxriot://11"
    k2, ch2 = kaynak_coz("kayit://DEPO/2/", ENV)
    assert isinstance(k2, RtspKaydedici) and ch2 == 2 and not k2.arsiv_var
    assert k2.kaynak_adresi(2) == "kayit://depo/2"
    assert kaynak_coz("kayit://depo/2", ENV)[0] is k2                       # aynı ayar: aynı örnek
    assert kaynak_coz("kayit://depo/2", {**ENV, "KAYIT_DEPO_PAROLA": "yeni"})[0] is not k2   # ayar değişti
    d, dch = kaynak_coz("rtsp://10.1.1.1/live", ENV)
    assert isinstance(d, DogrudanRtsp) and dch == 1 and d.kaynak_adresi(1) == "rtsp://10.1.1.1/live"
    assert kaynak_coz("video/a.mp4", ENV) is None and kaynak_coz("", ENV) is None
    for bad in ("kayit://yok/1", "kayit://depo", "luxriot://abc"):
        with pytest.raises(KayitHatasi):
            kaynak_coz(bad, ENV)


def test_rtsp_adresi():
    from liman_api.kayit import KayitHatasi, kaynak_coz
    from liman_api.kayit.rtsp_surucu import gizle

    depo = kaynak_coz("kayit://depo/2", ENV)[0]
    url = depo.akis_adresi(2)
    assert url == "rtsp://izle%40yici:p%3Aa%2Fss@10.0.0.9:554/ch2/main"
    assert gizle(url) == "rtsp://10.0.0.9:554/ch2/main"
    assert [c["id"] for c in depo.kanallar()] == ["1", "2"]
    tek = kaynak_coz("kayit://tek/1", ENV)[0]
    assert tek.akis_adresi(1) == "rtsp://10.0.0.8/stream1" and tek.kanallar() == [{"id": "1", "ad": "Akış"}]
    with pytest.raises(KayitHatasi):
        tek.akis_adresi(2)
    with pytest.raises(KayitHatasi):
        tek.arsiv_kareleri(1, 0, 1000).__next__()


def test_luxriot_surucu_uzun_ve_kisa_okuma(tmp_path):
    """Sürücü kayıtsız aralığı atlar; uzun (ayrı bağlantı, önden indirme) ve kısa okuma aynı kareleri verir."""
    from liman_api.arsiv import local_to_ms
    from liman_api.kayit.luxriot_surucu import LuxriotKaydedici

    lux = FakeLux(_mp4(tmp_path, 5))
    k = LuxriotKaydedici("test", {})
    k._istemci = lambda ch: lux
    k._yeni_istemci = lambda ch: lux
    a = local_to_ms(datetime(2026, 11, 17, 10))
    kisa, st = list(k.arsiv_kareleri(1, a, a + 40_000, 500, istatistik=(st0 := {}))), st0
    uzun = list(k.arsiv_kareleri(1, a, a + 40_000, 500, uzun=True))
    assert [m for m, _ in kisa] == [m for m, _ in uzun] and len(kisa) >= 55
    assert st["bosluk_sn"] >= 9
    f = k.kare(1, a + 12_345)
    assert f.shape == kisa[0][1].shape
    # uzun okuma yarıda bırakılınca indirme iş parçacığı durur
    g = k.arsiv_kareleri(1, a, None, 0, uzun=True)
    next(g)
    g.close()


def test_gecis_karesi_kaydet_ve_bul(tmp_path):
    from liman_api import gecis_karesi as gk

    f = np.zeros((40, 60, 3), np.uint8)
    f[:, :30] = 200
    ts = datetime(2026, 12, 17, 23, 59, 59, 600_000)
    p = gk.kaydet("kamera/9", 42, ts, frame=f, kok=tmp_path)
    assert p.name == "235959_600_42.jpg" and p.parent.name == "2026-12-17" and p.parent.parent.name == "kamera_9"
    got = gk.saklanan_kare("kamera/9", ts + timedelta(seconds=1.5), kok=tmp_path)   # gün dönümünden sonra
    assert got is not None and got.shape == f.shape and abs(int(got[5, 5, 0]) - 200) < 10
    assert gk.saklanan_kare("kamera/9", ts + timedelta(seconds=3), kok=tmp_path) is None
    assert gk.saklanan_kare("baska", ts, kok=tmp_path) is None


def test_arsivsiz_kaynak_karesi(tmp_path, monkeypatch):
    from liman_api import gecis_karesi as gk
    from liman_api import sources
    from liman_api.kayit import kaynak_coz

    monkeypatch.setattr(gk, "klasor", lambda: tmp_path)
    k, ch = kaynak_coz("kayit://tek/1", ENV)
    src = sources.KayitKaynagi(k, ch, 0.0, "kamera5")
    assert (src.kind, src.has_live, src.has_archive, src.title) == ("rtsp", True, False, "RTSP akışı")
    ts = datetime(2026, 12, 17, 10, 0, 0)
    with pytest.raises(sources.FrameUnavailable):
        src.frame_at(ts)
    gk.kaydet("kamera5", 1, ts, frame=np.full((20, 20, 3), 90, np.uint8))
    assert src.frame_at(ts + timedelta(seconds=0.4)).shape == (20, 20, 3)


def test_hizalama_arsivsiz_kaynakta_kapali():
    from liman_api.kayit import kaynak_coz
    from liman_api.sayim import LiveAligner

    al = LiveAligner(None, kaynak_coz("kayit://tek/1", ENV), "kamera5", print)
    al.add(1, datetime.now(), np.zeros((10, 10, 3), np.uint8))
    assert not al.enabled and al.pending == 0


def test_saklama_gecis_kareleri(tmp_path):
    from liman_api import saklama

    eski = tmp_path / "media" / "gecis" / "kamera5" / "2026-10-01" / "100000_000_1.jpg"
    yeni = tmp_path / "media" / "gecis" / "kamera5" / "2026-12-17" / "100000_000_2.jpg"
    for f in (eski, yeni):
        f.parent.mkdir(parents=True)
        f.write_bytes(b"jpg")
    t = (datetime.now() - timedelta(days=40)).timestamp()
    os.utime(eski, (t, t))
    st = SimpleNamespace(data_dir=tmp_path, media_dir=tmp_path / "media")
    assert saklama.purge_files(st, 30, dry=True)["dosya"] == 1 and eski.exists()
    saklama.purge_files(st, 30)
    assert not eski.exists() and not eski.parent.exists() and yeni.exists()


# ------------------------------------------------------------------ Hikvision / Dahua

NVR = {"KAYIT_HIK_TUR": "hikvision", "KAYIT_HIK_URL": "http://10.0.0.5", "KAYIT_HIK_KULLANICI": "admin",
       "KAYIT_HIK_PAROLA": "x", "KAYIT_HIK_AKIS": "alt",
       "KAYIT_DAH_TUR": "dahua", "KAYIT_DAH_URL": "10.0.0.6", "KAYIT_DAH_RTSP_PORT": "8554", "KAYIT_DAH_SAAT": "utc",
       "KAYIT_DAH_KANALLAR": "1,2"}


def test_nvr_adresleri(monkeypatch):
    from liman_api.kayit import kaynak_coz
    from liman_api.kayit import nvr_surucu as nv

    acilan = []
    monkeypatch.setattr(nv, "rtsp_ac", lambda url: acilan.append(url) or (_ for _ in ()).throw(RuntimeError()))
    hik, ch = kaynak_coz("kayit://hik/3", NVR)
    assert (hik.tur, hik.arsiv_var, hik.hassas_zaman, ch) == ("hikvision", True, False, 3)
    with pytest.raises(RuntimeError):
        hik.canli_ac(3)
    assert acilan[-1] == "rtsp://admin:x@10.0.0.5:554/Streaming/Channels/302"   # alt akış
    bas = datetime(2026, 12, 17, 10, 0, 0)
    assert hik.arsiv_yolu(3, bas, bas + timedelta(minutes=5)) == \
        "/Streaming/tracks/301?starttime=20261217T100000Z&endtime=20261217T100500Z"
    dah = kaynak_coz("kayit://dah/2", NVR)[0]
    with pytest.raises(RuntimeError):
        dah.canli_ac(2)
    assert acilan[-1] == "rtsp://10.0.0.6:8554/cam/realmonitor?channel=2&subtype=0"
    assert dah.arsiv_yolu(2, bas, bas + timedelta(seconds=30)) == \
        "/cam/playback?channel=2&starttime=2026_12_17_10_00_00&endtime=2026_12_17_10_00_30"
    ms = bas.timestamp() * 1000
    assert hik._cihaz_saati(ms) == bas                                    # yerel
    assert dah._cihaz_saati(ms) == datetime.utcfromtimestamp(bas.timestamp())   # utc


def test_nvr_kanal_listesi(monkeypatch):
    from liman_api.kayit import KayitHatasi, kaynak_coz
    from liman_api.kayit.nvr_surucu import dahua_kanallari, hikvision_kanallari

    xml = """<?xml version="1.0"?><InputProxyChannelList xmlns="http://www.hikvision.com/ver20/XMLSchema">
      <InputProxyChannel><id>1</id><name>Giris</name></InputProxyChannel>
      <InputProxyChannel><id>2</id><name></name></InputProxyChannel></InputProxyChannelList>"""
    assert hikvision_kanallari(xml) == [{"id": 1, "ad": "Giris"}, {"id": 2, "ad": "Kanal 2"}]
    txt = "table.ChannelTitle[0].Name=Iskele\r\ntable.ChannelTitle[1].Name=\r\n"
    assert dahua_kanallari(txt) == [{"id": 1, "ad": "Iskele"}, {"id": 2, "ad": "Kanal 2"}]
    hik = kaynak_coz("kayit://hik/1", NVR)[0]
    monkeypatch.setattr(type(hik), "_http", lambda self, yol: xml if "InputProxy" in yol else "")
    assert [c["id"] for c in hik.kanallar()] == [1, 2]
    dah = kaynak_coz("kayit://dah/1", NVR)[0]

    def kopuk(self, yol):
        raise OSError("ulaşılamadı")

    monkeypatch.setattr(type(dah), "_http", kopuk)
    assert dah.kanallar() == [{"id": 1, "ad": "Kanal 1"}, {"id": 2, "ad": "Kanal 2"}]   # ayardaki liste
    monkeypatch.setattr(type(hik), "_http", kopuk)
    with pytest.raises(KayitHatasi):
        hik.kanallar()


def test_nvr_arsiv_kareleri(tmp_path, monkeypatch):
    """RTSP oynatmanın kare saatleri başlangıca göre; seyreltme ve bitiş."""
    import cv2

    from liman_api.kayit import kaynak_coz
    from liman_api.kayit import nvr_surucu as nv

    f = tmp_path / "oynatma.mp4"
    f.write_bytes(_mp4(tmp_path, 6))   # 6 sn, 10 kare/sn
    monkeypatch.setattr(nv, "rtsp_ac", lambda url: cv2.VideoCapture(str(f)))
    hik = kaynak_coz("kayit://hik/1", NVR)[0]
    bas = datetime(2026, 12, 17, 10).timestamp() * 1000
    st = {}
    fr = list(hik.arsiv_kareleri(1, bas, bas + 4000, 500, istatistik=st))
    ms = [m - bas for m, _ in fr]
    assert 7 <= len(fr) <= 9 and ms[0] < 150 and max(ms) < 4000 and st["parca"] == 1
    assert all(b - a >= 490 for a, b in zip(ms, ms[1:]))
    # Sahte oynatıcı istenen ana atlamaz: kare(t) oynatmayı t-1 sn'den açar, t anı akışın 1. saniyesidir.
    cap = cv2.VideoCapture(str(f))
    cap.set(cv2.CAP_PROP_POS_MSEC, 1000)
    beklenen = cap.read()[1]
    k = hik.kare(1, bas + 2000)
    assert k.shape == (120, 160, 3) and np.array_equal(k, beklenen)


# ------------------------------------------------------------------ ONVIF

ONVIF_SAAT = """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema">
<s:Body><GetSystemDateAndTimeResponse><SystemDateAndTime><tt:UTCDateTime><tt:Time><tt:Hour>10</tt:Hour>
<tt:Minute>5</tt:Minute><tt:Second>0</tt:Second></tt:Time><tt:Date><tt:Year>2026</tt:Year><tt:Month>12</tt:Month>
<tt:Day>17</tt:Day></tt:Date></tt:UTCDateTime></SystemDateAndTime></GetSystemDateAndTimeResponse></s:Body></s:Envelope>"""
ONVIF_YETENEK = """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema">
<s:Body><GetCapabilitiesResponse><Capabilities><tt:Media><tt:XAddr>http://192.168.1.64/onvif/Media</tt:XAddr>
</tt:Media></Capabilities></GetCapabilitiesResponse></s:Body></s:Envelope>"""
ONVIF_PROFIL = """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema"
xmlns:trt="http://www.onvif.org/ver10/media/wsdl"><s:Body><trt:GetProfilesResponse>
<trt:Profiles token="Profile_1"><tt:Name>mainStream</tt:Name><tt:VideoEncoderConfiguration><tt:Resolution>
<tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution></tt:VideoEncoderConfiguration></trt:Profiles>
<trt:Profiles token="Profile_2"><tt:Name>subStream</tt:Name></trt:Profiles></trt:GetProfilesResponse></s:Body></s:Envelope>"""
ONVIF_URI = """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema">
<s:Body><GetStreamUriResponse><MediaUri><tt:Uri>rtsp://192.168.1.64:554/Streaming/Channels/101</tt:Uri></MediaUri>
</GetStreamUriResponse></s:Body></s:Envelope>"""


def test_onvif_kimlik_basligi():
    import base64
    import hashlib

    from liman_api.kayit.onvif_surucu import kimlik_basligi

    nonce = b"0123456789abcdef"
    h = kimlik_basligi("admin", "parola", datetime(2026, 12, 17, 10, 0, tzinfo=__import__("datetime").timezone.utc),
                       nonce)
    beklenen = base64.b64encode(hashlib.sha1(nonce + b"2026-12-17T10:00:00.000Z" + b"parola").digest()).decode()
    assert f">{beklenen}</Password>" in h and "<Username>admin</Username>" in h and "parola" not in h


def test_onvif_akis(monkeypatch):
    import httpx

    from liman_api.kayit import kaynak_coz

    istekler = []

    def post(url, content, **kw):
        body = content.decode()
        istekler.append((url, body))
        for anahtar, yanit in (("GetSystemDateAndTime", ONVIF_SAAT), ("GetCapabilities", ONVIF_YETENEK),
                               ("GetProfiles", ONVIF_PROFIL), ("GetStreamUri", ONVIF_URI)):
            if anahtar in body:
                return httpx.Response(200, text=yanit, request=httpx.Request("POST", url))
        return httpx.Response(500, text="?", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    env = {"KAYIT_KAM_TUR": "onvif", "KAYIT_KAM_URL": "http://dis.adres:8080", "KAYIT_KAM_KULLANICI": "admin",
           "KAYIT_KAM_PAROLA": "gizli"}
    k, ch = kaynak_coz("kayit://kam/2", env)
    assert (k.tur, k.arsiv_var, k.canli_var) == ("onvif", False, True)
    assert k.kanallar() == [{"id": 1, "ad": "mainStream (1920x1080)"}, {"id": 2, "ad": "subStream"}]
    assert istekler[0][0] == "http://dis.adres:8080/onvif/device_service" and "Security" not in istekler[0][1]
    assert istekler[2][0] == "http://dis.adres:8080/onvif/Media"   # cihazın iç adresi yerine ayardaki adres
    assert "Security" in istekler[1][1] and "gizli" not in istekler[1][1]
    assert k.akis_adresi(2) == "rtsp://admin:gizli@192.168.1.64:554/Streaming/Channels/101"
    assert "<trt:ProfileToken>Profile_2</trt:ProfileToken>" in istekler[-1][1]
    n = len(istekler)
    k.akis_adresi("Profile_2")   # token ile; adres önbellekte
    assert len(istekler) == n
