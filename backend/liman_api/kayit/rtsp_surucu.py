"""Doğrudan RTSP akışı (kayıt cihazı olmayan IP kamera ya da cihazın RTSP çıkışı). Arşiv yoktur: canlı sayım
geçiş anının karesini saklar (bkz. gecis_karesi.py).

    KAYIT_KAMERA_TUR=rtsp
    KAYIT_KAMERA_URL=rtsp://10.0.0.9:554/stream1          # tek akış: kanal "1"
    KAYIT_KAMERA_URL=rtsp://10.0.0.9:554/ch{kanal}/main   # çok kanallı: {kanal} yerine kanal yazılır
    KAYIT_KAMERA_KANALLAR=1,2,3                           # {kanal} kullanılıyorsa kamera ekleme listesi
    KAYIT_KAMERA_KULLANICI=... / KAYIT_KAMERA_PAROLA=...  # adrese eklenir; panelde ve veritabanında görünmez

Kaynak: kayit://kamera/1. Veritabanındaki eski `rtsp://...` kaynakları da bu sürücüyle açılır (kimliksiz).
"""

from __future__ import annotations

import os
from urllib.parse import quote, urlsplit, urlunsplit

from .temel import Kaydedici, KayitHatasi

ACILMA_SN = 15   # akış bu sürede açılmazsa hata


def kimlik_ekle(url: str, kullanici: str | None, parola: str | None) -> str:
    """rtsp://host/yol -> rtsp://kullanici:parola@host/yol (adreste kimlik yoksa)."""
    if not kullanici:
        return url
    p = urlsplit(url)
    if "@" in p.netloc:
        return url
    auth = quote(kullanici, safe="") + (":" + quote(parola, safe="") if parola else "")
    return urlunsplit((p.scheme, f"{auth}@{p.netloc}", p.path, p.query, p.fragment))


def gizle(url: str) -> str:
    """Günlüğe yazmak için adresten kimliği çıkarır."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc.rsplit("@", 1)[-1], p.path, p.query, p.fragment))


def rtsp_ac(url: str):
    """RTSP akışını OpenCV/FFmpeg ile açar (TCP: kayıpsız; UDP'de büyük H.265 kareleri bozulur)."""
    import cv2

    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, ACILMA_SN * 1000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, ACILMA_SN * 1000]
    cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
    if not cap.isOpened():
        cap.release()
        raise KayitHatasi(f"akış açılamadı: {gizle(url)}")
    return cap


class RtspKaydedici(Kaydedici):
    tur = "rtsp"
    baslik = "RTSP akışı"
    arsiv_var = False

    def _kanal_listesi(self) -> list[str]:
        url = self.ayar.get("url") or ""
        if "{kanal}" not in url:
            return ["1"]
        return [k.strip() for k in (self.ayar.get("kanallar") or "1").split(",") if k.strip()]

    def kanallar(self) -> list[dict]:
        tek = "{kanal}" not in (self.ayar.get("url") or "")
        return [{"id": k, "ad": "Akış" if tek else f"Kanal {k}"} for k in self._kanal_listesi()]

    def akis_adresi(self, kanal) -> str:
        url = self.ayar.get("url") or ""
        if not url.lower().startswith(("rtsp://", "rtsps://")):
            raise KayitHatasi("RTSP adresi tanımlı değil (KAYIT_<AD>_URL=rtsp://...)")
        if "{kanal}" in url:
            url = url.replace("{kanal}", quote(str(kanal), safe=""))
        elif str(kanal) != "1":
            raise KayitHatasi(f"Bu akışta yalnızca kanal 1 var (istenen: {kanal})")
        return kimlik_ekle(url, self.ayar.get("kullanici"), self.ayar.get("parola"))

    def canli_ac(self, kanal):
        return rtsp_ac(self.akis_adresi(kanal))


class DogrudanRtsp(RtspKaydedici):
    """Veritabanında adresiyle kayıtlı eski `rtsp://` kaynağı (cihaz adı yok)."""

    def kaynak_adresi(self, kanal) -> str:
        return self.ayar["url"]
