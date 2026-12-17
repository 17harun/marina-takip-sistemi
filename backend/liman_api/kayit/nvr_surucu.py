"""Hikvision ve Dahua kayıt cihazları (NVR/DVR) ile tek başına IP kameraları.

İkisi de canlı görüntüyü ve arşivi RTSP ile verir; kanal listesi cihazın HTTP arayüzünden (Digest kimlik)
alınır. Arşiv RTSP üzerinden oynatılır: cihaz kaydı gerçek hızda gönderir, kare saatleri oynatma başlangıcına
göre hesaplanır (yaklaşık; Luxriot'taki gibi kare kare saat bilgisi yoktur). Bu yüzden canlı sayımda saat
hizalaması bu cihazlarda yapılmaz (hassas_zaman = False).

    KAYIT_DEPO_TUR=hikvision            # ya da dahua
    KAYIT_DEPO_URL=http://10.0.0.5      # cihazın web adresi (kanal listesi); RTSP aynı adrese gider
    KAYIT_DEPO_KULLANICI=izleyici       # yalnızca izleme/oynatma yetkili bir kullanıcı önerilir
    KAYIT_DEPO_PAROLA=...
    KAYIT_DEPO_RTSP_PORT=554            # isteğe bağlı
    KAYIT_DEPO_AKIS=ana                 # ana | alt (alt akış: düşük çözünürlük, az bant)
    KAYIT_DEPO_SAAT=yerel               # cihazın arşiv saati: yerel (varsayılan) | utc
    KAYIT_DEPO_KANALLAR=1,2,3           # cihaz kanal listesini vermezse

Adres biçimleri (üreticilerin yayımladığı):
  Hikvision canlı : rtsp://host:554/Streaming/Channels/<kanal>01   (alt akış <kanal>02)
  Hikvision arşiv : rtsp://host:554/Streaming/tracks/<kanal>01?starttime=YYYYMMDDTHHMMSSZ&endtime=...
  Hikvision kanal : GET /ISAPI/ContentMgmt/InputProxy/channels (NVR) | /ISAPI/System/Video/inputs/channels
  Dahua canlı     : rtsp://host:554/cam/realmonitor?channel=<kanal>&subtype=0   (alt akış subtype=1)
  Dahua arşiv     : rtsp://host:554/cam/playback?channel=<kanal>&starttime=YYYY_MM_DD_HH_MM_SS&endtime=...
  Dahua kanal     : GET /cgi-bin/configManager.cgi?action=getConfig&name=ChannelTitle

Gerçek cihazla denenmedi (geliştirmede yalnızca Luxriot vardı); README'de belirtilir.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Iterator
from urllib.parse import urlsplit

import numpy as np

from .rtsp_surucu import kimlik_ekle, rtsp_ac
from .temel import Kaydedici, KayitHatasi

HTTP_SN = 10
ARSIV_EN_UZUN_SN = 6 * 3600   # bitişi verilmeyen oynatma bu kadar sürer


class RtspArsivliKaydedici(Kaydedici):
    """Canlı ve arşivi RTSP ile veren cihazların ortak kısmı."""

    arsiv_var = True
    hassas_zaman = False

    # ------------------------------------------------------------ alt sınıflar
    def canli_yolu(self, kanal, alt: bool) -> str:
        raise NotImplementedError

    def arsiv_yolu(self, kanal, bas: datetime, bit: datetime) -> str:
        raise NotImplementedError

    def http_kanallar(self) -> list[dict]:
        raise NotImplementedError

    # ------------------------------------------------------------ ortak
    def _host(self) -> str:
        url = self.ayar.get("url") or ""
        h = urlsplit(url if "://" in url else "http://" + url).hostname
        if not h:
            raise KayitHatasi(f"{self.baslik}: cihaz adresi tanımlı değil (KAYIT_{self.ad.upper()}_URL)")
        return h

    def _rtsp(self, yol: str) -> str:
        port = int(self.ayar.get("rtsp_port") or 554)
        return kimlik_ekle(f"rtsp://{self._host()}:{port}{yol}", self.ayar.get("kullanici"), self.ayar.get("parola"))

    def _cihaz_saati(self, ms: float) -> datetime:
        if (self.ayar.get("saat") or "yerel").lower() == "utc":
            return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).replace(tzinfo=None)
        return datetime.fromtimestamp(ms / 1000)

    def _http(self, yol: str) -> str:
        import httpx

        url = (self.ayar.get("url") or "").rstrip("/")
        if "://" not in url:
            url = "http://" + url
        auth = httpx.DigestAuth(self.ayar.get("kullanici") or "", self.ayar.get("parola") or "")
        r = httpx.get(url + yol, auth=auth, timeout=HTTP_SN, verify=False)
        if r.status_code == 401:
            raise KayitHatasi(f"{self.baslik}: kullanıcı adı ya da parola reddedildi")
        r.raise_for_status()
        return r.text

    def kanallar(self) -> list[dict]:
        neden = "cihaz kanal bildirmedi"
        try:
            out = self.http_kanallar()
            if out:
                return out
        except KayitHatasi:
            raise
        except Exception as e:  # noqa: BLE001 - ağ hatası ya da desteklenmeyen model: ayardaki liste
            neden = type(e).__name__
        if not self.ayar.get("kanallar"):
            raise KayitHatasi(f"{self.baslik}: kanal listesi alınamadı ({neden}); "
                              f"KAYIT_{self.ad.upper()}_KANALLAR ile yazın")
        return [{"id": int(k) if k.strip().isdigit() else k.strip(), "ad": f"Kanal {k.strip()}"}
                for k in (self.ayar.get("kanallar") or "").split(",") if k.strip()]

    def canli_ac(self, kanal):
        alt = (self.ayar.get("akis") or "ana").lower() in ("alt", "sub", "ikinci")
        return rtsp_ac(self._rtsp(self.canli_yolu(kanal, alt)))

    def arsiv_kareleri(self, kanal, bas_ms: float, bit_ms: float | None, adim_ms: float = 0.0,
                       istatistik: dict | None = None, uzun: bool = False) -> Iterator[tuple[float, np.ndarray]]:
        import cv2

        stats = istatistik if istatistik is not None else {}
        son = min(float(bit_ms), time.time() * 1000) if bit_ms is not None else min(
            bas_ms + ARSIV_EN_UZUN_SN * 1000, time.time() * 1000)
        if son <= bas_ms:
            return
        url = self._rtsp(self.arsiv_yolu(kanal, self._cihaz_saati(bas_ms), self._cihaz_saati(son + 1000)))
        cap = rtsp_ac(url)
        stats["parca"] = stats.get("parca", 0) + 1
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        fps = fps if 1.0 <= fps <= 120.0 else 25.0
        i, next_ms, son_pos = 0, float(bas_ms), -1.0
        try:
            while cap.grab():
                pos = cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0
                # Akış zaman damgası yoksa ya da geri giderse kare sayısından hesaplanır.
                ofs = pos if pos > son_pos else i * 1000.0 / fps
                son_pos = max(son_pos, pos)
                i += 1
                ms = bas_ms + ofs
                if ms >= son:
                    break
                if ms < next_ms:
                    continue
                ok, frame = cap.retrieve()
                if not ok:
                    continue
                next_ms = ms + adim_ms if adim_ms > 0 else ms
                yield ms, frame
        finally:
            cap.release()


class HikvisionKaydedici(RtspArsivliKaydedici):
    tur = "hikvision"
    baslik = "Hikvision kayıt cihazı"

    def canli_yolu(self, kanal, alt: bool) -> str:
        return f"/Streaming/Channels/{int(kanal)}{'02' if alt else '01'}"

    def arsiv_yolu(self, kanal, bas: datetime, bit: datetime) -> str:
        f = "%Y%m%dT%H%M%SZ"   # Hikvision "Z" yazsa da cihaz saatini bekler (SAAT=utc ile UTC verilir)
        return f"/Streaming/tracks/{int(kanal)}01?starttime={bas:{f}}&endtime={bit:{f}}"

    def http_kanallar(self) -> list[dict]:
        for yol in ("/ISAPI/ContentMgmt/InputProxy/channels", "/ISAPI/System/Video/inputs/channels"):
            try:
                out = hikvision_kanallari(self._http(yol))
            except KayitHatasi:
                raise
            except Exception:  # noqa: BLE001 - bu model bu yolu desteklemiyor: sıradaki
                continue
            if out:
                return out
        return []


class DahuaKaydedici(RtspArsivliKaydedici):
    tur = "dahua"
    baslik = "Dahua kayıt cihazı"

    def canli_yolu(self, kanal, alt: bool) -> str:
        return f"/cam/realmonitor?channel={int(kanal)}&subtype={1 if alt else 0}"

    def arsiv_yolu(self, kanal, bas: datetime, bit: datetime) -> str:
        f = "%Y_%m_%d_%H_%M_%S"
        return f"/cam/playback?channel={int(kanal)}&starttime={bas:{f}}&endtime={bit:{f}}"

    def http_kanallar(self) -> list[dict]:
        return dahua_kanallari(self._http("/cgi-bin/configManager.cgi?action=getConfig&name=ChannelTitle"))


# ------------------------------------------------------------------ yanıt çözümleme (cihazsız test edilir)

def _yerel(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def hikvision_kanallari(xml: str) -> list[dict]:
    """ISAPI kanal listesi (InputProxyChannelList ya da VideoInputChannelList) -> [{"id", "ad"}]."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    out = []
    for el in root.iter():
        if _yerel(el.tag) not in ("InputProxyChannel", "VideoInputChannel"):
            continue
        alan = {_yerel(c.tag): (c.text or "").strip() for c in el}
        if not alan.get("id", "").isdigit():
            continue
        out.append({"id": int(alan["id"]), "ad": alan.get("name") or f"Kanal {alan['id']}"})
    return out


def dahua_kanallari(text: str) -> list[dict]:
    """table.ChannelTitle[0].Name=Giriş -> [{"id": 1, "ad": "Giriş"}] (Dahua kanalları 0'dan, RTSP 1'den sayar)."""
    out = []
    for m in re.finditer(r"^table\.ChannelTitle\[(\d+)\]\.Name=(.*)$", text, re.M):
        n = int(m.group(1)) + 1
        out.append({"id": n, "ad": m.group(2).strip() or f"Kanal {n}"})
    return out
