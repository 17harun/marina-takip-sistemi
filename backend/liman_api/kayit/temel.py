"""Kayıt sistemi sürücülerinin ortak arayüzü ve cihaz ayarları.

Sistemin geri kalanı (sayım, soru kartı görüntüsü, canlı izleme, arşiv oynatma, arşiv tarama, kamera ekleme)
kamera görüntüsüne yalnızca `Kaydedici` arayüzüyle ulaşır. Her kayıt sistemi (Luxriot, Hikvision, Dahua,
ONVIF, doğrudan RTSP) bu arayüzü uygulayan bir sürücüdür.

Zaman: arşiv zamanları epoch milisaniyedir (UTC tabanlı, `datetime.timestamp() * 1000`). Kameranın yerel
saatine çevirme ve kamera saat farkı (Camera.clock_offset_s) çağıran tarafta kalır.

Cihazlar backend/.env dosyasında ad verilerek tanımlanır; parolalar yalnızca orada durur:

    KAYIT_DEPO_TUR=hikvision            # luxriot | hikvision | dahua | onvif | rtsp
    KAYIT_DEPO_URL=http://10.0.0.5      # rtsp için akış adresi: rtsp://10.0.0.9:554/stream1
    KAYIT_DEPO_KULLANICI=izleyici
    KAYIT_DEPO_PAROLA=...
    KAYIT_DEPO_RTSP_PORT=554            # isteğe bağlı
    KAYIT_DEPO_SAAT=yerel               # arşiv saatleri: yerel | utc (isteğe bağlı)
    KAYIT_DEPO_AKIS=ana                 # canlı akış: ana | alt (isteğe bağlı)
    KAYIT_DEPO_KANALLAR=1,2             # kanal listesini bildirmeyen cihazlarda (isteğe bağlı)

Kamera kaynağı (Camera.source): `kayit://<cihaz>/<kanal>`, ör. `kayit://depo/1`. Geriye uyum: eski
`luxriot://<kanal>` kaynakları ve LUXRIOT_URL / LUXRIOT_USER / LUXRIOT_PASS ayarları "luxriot" adlı bir
cihaz sayılır.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Iterator

import numpy as np

ORTAM_ONEKLERI = ("LUXRIOT_", "KAYIT_")
VARSAYILAN_LUXRIOT = "luxriot"   # LUXRIOT_* ayarlarının cihaz adı


class KayitHatasi(Exception):
    """Kayıt cihazına ulaşılamadı, kimlik reddedildi ya da istenen görüntü yok."""


class Kaydedici:
    """Bir kayıt cihazı (ya da doğrudan kamera). Örnekler iş parçacıkları arasında paylaşılır."""

    tur = "yok"
    baslik = "bağlı değil"     # panelde gösterilen ad (adres/parola gösterilmez)
    canli_var = True           # canlı akış açılabilir
    arsiv_var = True           # geçmiş kare alınabilir
    hassas_zaman = True        # arşiv karelerinin saati kare kare doğru (canlı sayımda saat hizalaması yapılır)

    def __init__(self, ad: str, ayar: dict) -> None:
        self.ad, self.ayar = ad, ayar

    # ------------------------------------------------------------ arayüz
    def kanallar(self) -> list[dict]:
        """Cihazdaki kanallar: [{"id": ..., "ad": ...}] (kamera ekleme ekranı)."""
        raise KayitHatasi(f"{self.baslik}: kanal listesi alınamıyor")

    def canli_ac(self, kanal):
        """Canlı akışı açar; cv2.VideoCapture benzeri (grab/retrieve/read/release) döner."""
        raise KayitHatasi(f"{self.baslik}: canlı akış yok")

    def arsiv_kareleri(self, kanal, bas_ms: float, bit_ms: float | None, adim_ms: float = 0.0,
                       istatistik: dict | None = None, uzun: bool = False) -> Iterator[tuple[float, np.ndarray]]:
        """[bas_ms, bit_ms) aralığındaki arşiv kareleri (ms, BGR kare), zaman sırasıyla. adim_ms > 0 ise kareler
        en az bu aralıkla seyreltilir. bit_ms None: arşivin sonuna kadar. Kayıt olmayan aralıklar atlanır
        (istatistik["bosluk_sn"]). uzun=True: uzun okuma (oynatma, tarama); ayrı bağlantı kullanılır."""
        raise KayitHatasi(f"{self.baslik}: arşiv yok")

    def kare(self, kanal, t_ms: float) -> np.ndarray:
        """t_ms anına en yakın arşiv karesi (±1 sn)."""
        best, best_d = None, float("inf")
        for ms, f in self.arsiv_kareleri(kanal, t_ms - 1000, t_ms + 1000):
            d = abs(ms - t_ms)
            if d < best_d:
                best, best_d = f, d
            elif ms > t_ms:
                break
        if best is None:
            raise KayitHatasi("Kayıt cihazında bu saat yok (arşiv süresi dolmuş olabilir)")
        return best

    def arsiv_baslangici(self, kanal) -> int | None:
        """Arşivdeki en eski anın ms'si; bilinmiyorsa None."""
        return None

    def kaynak_adresi(self, kanal) -> str:
        """Bu cihazın kanalı için Camera.source değeri."""
        return f"kayit://{self.ad}/{kanal}"

    def kapat(self) -> None:
        pass


# ------------------------------------------------------------------ ayarlar

def ortam() -> dict:
    """backend/.env + ortam değişkenleri (yalnızca kayıt cihazı ayarları)."""
    from dotenv import dotenv_values

    from ..settings import ENV_FILE

    return {**dotenv_values(ENV_FILE), **{k: v for k, v in os.environ.items() if k.startswith(ORTAM_ONEKLERI)}}


_ALAN = re.compile(r"^KAYIT_([A-Z0-9]+)_(TUR|URL|KULLANICI|PAROLA|RTSP_PORT|SAAT|AKIS|KANALLAR)$")


def cihaz_ayarlari(env: dict | None = None) -> dict[str, dict]:
    """Tanımlı cihazlar: {ad: {"tur", "url", "kullanici", "parola", ...}}. Ad küçük harfe çevrilir."""
    env = ortam() if env is None else env
    out: dict[str, dict] = {}
    if env.get("LUXRIOT_URL"):
        out[VARSAYILAN_LUXRIOT] = {"tur": "luxriot", "url": env.get("LUXRIOT_URL"),
                                   "kullanici": env.get("LUXRIOT_USER"), "parola": env.get("LUXRIOT_PASS")}
    for k, v in env.items():
        m = _ALAN.match(k)
        if m and v not in (None, ""):
            out.setdefault(m.group(1).lower(), {})[m.group(2).lower()] = v
    return {ad: a for ad, a in out.items() if a.get("tur")}


def _suruculer() -> dict:
    from .luxriot_surucu import LuxriotKaydedici
    from .nvr_surucu import DahuaKaydedici, HikvisionKaydedici
    from .onvif_surucu import OnvifKaydedici
    from .rtsp_surucu import RtspKaydedici

    return {"luxriot": LuxriotKaydedici, "rtsp": RtspKaydedici, "hikvision": HikvisionKaydedici,
            "dahua": DahuaKaydedici, "onvif": OnvifKaydedici}


_ornekler: dict[str, tuple[tuple, Kaydedici]] = {}
_kilit = threading.Lock()


def kaydedici_al(ad: str, env: dict | None = None) -> Kaydedici:
    """Adı verilen cihazın sürücüsü (ayarları değişmedikçe aynı örnek)."""
    ad = ad.lower()
    ayarlar = cihaz_ayarlari(env)
    if ad not in ayarlar:
        raise KayitHatasi(f"'{ad}' adlı kayıt cihazı tanımlı değil (backend/.env: KAYIT_{ad.upper()}_TUR ...)")
    ayar = ayarlar[ad]
    sinif = _suruculer().get(ayar["tur"].lower())
    if sinif is None:
        raise KayitHatasi(f"Bilinmeyen kayıt cihazı türü: {ayar['tur']}")
    imza = tuple(sorted(ayar.items()))
    with _kilit:
        hit = _ornekler.get(ad)
        if hit and hit[0] == imza:
            return hit[1]
        if hit:
            hit[1].kapat()
        k = sinif(ad, ayar)
        _ornekler[ad] = (imza, k)
        return k


def kaynak_coz(kaynak: str | None, env: dict | None = None) -> tuple[Kaydedici, object] | None:
    """Camera.source -> (sürücü, kanal). Kayıt cihazına bağlı olmayan kaynakta (dosya) None."""
    src = (kaynak or "").strip()
    low = src.lower()
    if low.startswith("luxriot://"):
        try:
            kanal = int(src.split("://", 1)[1].strip("/").split("/")[-1])
        except ValueError as e:
            raise KayitHatasi(f"Geçersiz Luxriot kaynağı: {src}") from e
        return kaydedici_al(VARSAYILAN_LUXRIOT, env), kanal
    if low.startswith("kayit://"):
        parca = src.split("://", 1)[1].strip("/").split("/", 1)
        if len(parca) != 2 or not parca[0] or not parca[1]:
            raise KayitHatasi(f"Geçersiz kaynak (kayit://<cihaz>/<kanal> olmalı): {src}")
        k = kaydedici_al(parca[0], env)
        return k, kanal_degeri(parca[1])
    if low.startswith(("rtsp://", "rtsps://")):
        return _dogrudan(src), 1
    return None


def _dogrudan(url: str) -> Kaydedici:
    from .rtsp_surucu import DogrudanRtsp

    with _kilit:
        hit = _ornekler.get("rtsp:" + url)
        if hit is None:
            hit = _ornekler["rtsp:" + url] = ((), DogrudanRtsp("_rtsp", {"tur": "rtsp", "url": url}))
        return hit[1]


def kanal_degeri(s: str):
    """Kanal numarası sayıysa int, değilse (ör. ONVIF profil adı) metin."""
    s = str(s).strip()
    return int(s) if re.fullmatch(r"\d+", s) else s
