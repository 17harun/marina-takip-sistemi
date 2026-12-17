"""ONVIF uyumlu kamera ya da kayıt cihazı (Profile S: canlı akış).

Akış adresi cihazdan sorulur (GetProfiles + GetStreamUri); üreticiye özgü adres bilinmesi gerekmez.
ONVIF arşiv oynatma (Profile G) RTSP "Range: clock=" başlığı ister; OpenCV/FFmpeg bunu gönderemediği için
ONVIF kaynaklar arşivsiz çalışır: canlı sayım geçiş anının karesini saklar (bkz. gecis_karesi.py).
Cihaz aynı zamanda Hikvision ya da Dahua ise arşiv için o türü seçin.

    KAYIT_KAMERA_TUR=onvif
    KAYIT_KAMERA_URL=http://10.0.0.7            # ONVIF hizmet adresi (/onvif/device_service eklenir)
    KAYIT_KAMERA_KULLANICI=... / KAYIT_KAMERA_PAROLA=...

Kanal: profil sırası (1'den) ya da profil tokenı, ör. kayit://kamera/1. SOAP istekleri elle kurulur (ek paket
gerekmez); kimlik WS-UsernameToken (PasswordDigest), cihaz saati farkı GetSystemDateAndTime ile düzeltilir.

Gerçek cihazla denenmedi (geliştirmede yalnızca Luxriot vardı); README'de belirtilir.
"""

from __future__ import annotations

import base64
import hashlib
import os
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

from .rtsp_surucu import kimlik_ekle, rtsp_ac
from .temel import Kaydedici, KayitHatasi

HTTP_SN = 10
NS = {"s": "http://www.w3.org/2003/05/soap-envelope", "tds": "http://www.onvif.org/ver10/device/wsdl",
      "trt": "http://www.onvif.org/ver10/media/wsdl", "tt": "http://www.onvif.org/ver10/schema"}
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
DIGEST = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"


def kimlik_basligi(kullanici: str, parola: str, simdi: datetime, nonce: bytes | None = None) -> str:
    """WS-Security UsernameToken (PasswordDigest = base64(sha1(nonce + created + parola)))."""
    nonce = nonce if nonce is not None else os.urandom(16)
    created = simdi.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + parola.encode()).digest()).decode()
    esc = lambda v: v.replace("&", "&amp;").replace("<", "&lt;")  # noqa: E731
    return (f'<Security s:mustUnderstand="1" xmlns="{WSSE}"><UsernameToken><Username>{esc(kullanici)}</Username>'
            f'<Password Type="{DIGEST}">{digest}</Password>'
            f'<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">'
            f'{base64.b64encode(nonce).decode()}</Nonce><Created xmlns="{WSU}">{created}</Created>'
            f'</UsernameToken></Security>')


def zarf(govde: str, baslik: str = "") -> str:
    return (f'<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="{NS["s"]}" xmlns:tds="{NS["tds"]}" '
            f'xmlns:trt="{NS["trt"]}" xmlns:tt="{NS["tt"]}"><s:Header>{baslik}</s:Header><s:Body>{govde}</s:Body>'
            f'</s:Envelope>')


def _ad(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _ilk(el, ad: str):
    return next((e for e in el.iter() if _ad(e.tag) == ad), None)


def cihaz_saati(xml: str) -> datetime | None:
    """GetSystemDateAndTimeResponse -> cihazın UTC saati."""
    root = ET.fromstring(xml)
    utc = _ilk(root, "UTCDateTime")
    if utc is None:
        return None
    v = {_ad(e.tag): int(e.text) for e in utc.iter() if (e.text or "").strip().isdigit()}
    try:
        return datetime(v["Year"], v["Month"], v["Day"], v["Hour"], v["Minute"], v["Second"], tzinfo=timezone.utc)
    except KeyError:
        return None


def media_adresi(xml: str) -> str | None:
    """GetCapabilitiesResponse -> Media hizmeti adresi."""
    root = ET.fromstring(xml)
    media = _ilk(root, "Media")
    x = _ilk(media, "XAddr") if media is not None else None
    return (x.text or "").strip() if x is not None else None


def profiller(xml: str) -> list[dict]:
    """GetProfilesResponse -> [{"token", "ad", "genislik", "yukseklik"}] (cihazın verdiği sırayla)."""
    root = ET.fromstring(xml)
    out = []
    for p in root.iter():
        if _ad(p.tag) != "Profiles" or not p.get("token"):
            continue
        name = _ilk(p, "Name")
        res = _ilk(p, "Resolution")
        w = h = None
        if res is not None:
            w = int(_ilk(res, "Width").text) if _ilk(res, "Width") is not None else None
            h = int(_ilk(res, "Height").text) if _ilk(res, "Height") is not None else None
        out.append({"token": p.get("token"), "ad": (name.text or "").strip() if name is not None else p.get("token"),
                    "genislik": w, "yukseklik": h})
    return out


def akis_uri(xml: str) -> str | None:
    root = ET.fromstring(xml)
    u = _ilk(root, "Uri")
    return (u.text or "").strip() if u is not None else None


class OnvifKaydedici(Kaydedici):
    tur = "onvif"
    baslik = "ONVIF kamera"
    arsiv_var = False

    def __init__(self, ad: str, ayar: dict) -> None:
        super().__init__(ad, ayar)
        self._fark = timedelta(0)        # cihaz saati - bizim saat
        self._media: str | None = None
        self._profiller: list[dict] | None = None
        self._uri: dict[str, str] = {}
        self._kilit = threading.Lock()

    # ------------------------------------------------------------ SOAP
    def _cihaz_url(self) -> str:
        url = (self.ayar.get("url") or "").rstrip("/")
        if not url:
            raise KayitHatasi(f"{self.baslik}: adres tanımlı değil (KAYIT_{self.ad.upper()}_URL)")
        if "://" not in url:
            url = "http://" + url
        return url if urlsplit(url).path not in ("", "/") else url + "/onvif/device_service"

    def _soap(self, url: str, govde: str, kimlik: bool = True) -> str:
        import httpx

        baslik = ""
        if kimlik and self.ayar.get("kullanici"):
            baslik = kimlik_basligi(self.ayar["kullanici"], self.ayar.get("parola") or "",
                                    datetime.now(timezone.utc) + self._fark)
        r = httpx.post(url, content=zarf(govde, baslik).encode(), timeout=HTTP_SN, verify=False,
                       headers={"Content-Type": "application/soap+xml; charset=utf-8"})
        if r.status_code in (400, 401, 500) and ("NotAuthorized" in r.text or r.status_code == 401):
            raise KayitHatasi(f"{self.baslik}: kullanıcı adı ya da parola reddedildi")
        r.raise_for_status()
        return r.text

    def _hazirla(self) -> None:
        if self._profiller is not None:
            return
        dev = self._cihaz_url()
        try:
            t = cihaz_saati(self._soap(dev, "<tds:GetSystemDateAndTime/>", kimlik=False))
            if t is not None:
                self._fark = t - datetime.now(timezone.utc)
            media = media_adresi(self._soap(dev, "<tds:GetCapabilities><tds:Category>Media</tds:Category>"
                                                 "</tds:GetCapabilities>"))
            media = self._ayni_ana_bilgisayar(media or dev)
            prof = profiller(self._soap(media, "<trt:GetProfiles/>"))
        except KayitHatasi:
            raise
        except Exception as e:  # noqa: BLE001 - ağ ya da beklenmeyen yanıt
            raise KayitHatasi(f"{self.baslik}: cihaza ulaşılamadı ({type(e).__name__})") from e
        if not prof:
            raise KayitHatasi(f"{self.baslik}: cihaz akış profili bildirmedi")
        self._media, self._profiller = media, prof

    def _ayni_ana_bilgisayar(self, url: str) -> str:
        """NAT/port yönlendirmede cihaz kendi iç adresini bildirir: ana bilgisayar ayardaki adresle değiştirilir."""
        ayar, u = urlsplit(self._cihaz_url()), urlsplit(url)
        return urlunsplit((u.scheme or ayar.scheme, ayar.netloc, u.path, u.query, u.fragment))

    def _profil(self, kanal) -> dict:
        self._hazirla()
        k = str(kanal)
        for p in self._profiller:
            if p["token"] == k:
                return p
        if k.isdigit() and 1 <= int(k) <= len(self._profiller):
            return self._profiller[int(k) - 1]
        raise KayitHatasi(f"{self.baslik}: '{kanal}' adlı profil yok")

    # ------------------------------------------------------------ arayüz
    def kanallar(self) -> list[dict]:
        with self._kilit:
            self._profiller = None   # liste her açılışta yenilenir
            self._hazirla()
            return [{"id": i, "ad": p["ad"] + (f" ({p['genislik']}x{p['yukseklik']})" if p["genislik"] else "")}
                    for i, p in enumerate(self._profiller, 1)]

    def akis_adresi(self, kanal) -> str:
        with self._kilit:
            p = self._profil(kanal)
            uri = self._uri.get(p["token"])
            if uri is None:
                govde = ('<trt:GetStreamUri><trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream><tt:Transport>'
                         '<tt:Protocol>RTSP</tt:Protocol></tt:Transport></trt:StreamSetup>'
                         f'<trt:ProfileToken>{p["token"]}</trt:ProfileToken></trt:GetStreamUri>')
                try:
                    uri = akis_uri(self._soap(self._media, govde))
                except KayitHatasi:
                    raise
                except Exception as e:  # noqa: BLE001
                    raise KayitHatasi(f"{self.baslik}: akış adresi alınamadı ({type(e).__name__})") from e
                if not uri:
                    raise KayitHatasi(f"{self.baslik}: cihaz akış adresi vermedi")
                self._uri[p["token"]] = uri
        return kimlik_ekle(uri, self.ayar.get("kullanici"), self.ayar.get("parola"))

    def canli_ac(self, kanal):
        try:
            return rtsp_ac(self.akis_adresi(kanal))
        except KayitHatasi:
            with self._kilit:   # adres değişmiş olabilir (cihaz yeniden başladı): bir sonraki denemede sorulur
                self._profiller, self._uri = None, {}
            raise
