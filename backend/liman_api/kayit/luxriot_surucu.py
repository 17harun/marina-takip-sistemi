"""Luxriot EVO sürücüsü. İstemci ve arşiv parçası çözme luxriot.py'dedir; burada yalnızca Kaydedici arayüzüne
bağlanır. Davranış önceki doğrudan kullanımla aynıdır (canlı akış tokenı, kanal başına kayıt sunucusu, arşiv
parçalarının bellekte çözülmesi, kayıtsız aralıkların nextFrameTime ile atlanması)."""

from __future__ import annotations

import math
import queue
import threading
import uuid
from collections import OrderedDict
from typing import Iterator

import numpy as np

from .temel import Kaydedici, KayitHatasi

PARCA_ONBELLEK = 4   # bellekte tutulan arşiv parçası (~23 sn'lik MP4, birkaç MB)


class LuxriotKaydedici(Kaydedici):
    tur = "luxriot"
    baslik = "Luxriot kayıt cihazı"

    def __init__(self, ad: str, ayar: dict) -> None:
        super().__init__(ad, ayar)
        self._env = {"LUXRIOT_URL": ayar.get("url"), "LUXRIOT_USER": ayar.get("kullanici"),
                     "LUXRIOT_PASS": ayar.get("parola")}
        self._istemciler: dict[int, object] = {}
        self._parcalar: OrderedDict = OrderedDict()   # (kanal, başlangıç ms) -> (baytlar, s0, e0)
        self._kilit = threading.Lock()

    def kaynak_adresi(self, kanal) -> str:
        return f"luxriot://{kanal}" if self.ad == "luxriot" else super().kaynak_adresi(kanal)

    # ------------------------------------------------------------ bağlantı
    def _yeni_istemci(self, kanal: int):
        from ..luxriot import archive_client

        c = archive_client(self._env, int(kanal))
        c.login()
        return c

    def _istemci(self, kanal: int):
        with self._kilit:
            c = self._istemciler.get(kanal)
        if c is None:
            c = self._yeni_istemci(kanal)
            with self._kilit:
                self._istemciler[kanal] = c
        return c

    def _istemciyi_birak(self, kanal: int) -> None:
        with self._kilit:
            c = self._istemciler.pop(kanal, None)
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass

    def kapat(self) -> None:
        for k in list(self._istemciler):
            self._istemciyi_birak(k)

    # ------------------------------------------------------------ arayüz
    def kanallar(self) -> list[dict]:
        from ..luxriot import LuxriotClient

        url, user, pw = self._env["LUXRIOT_URL"], self._env["LUXRIOT_USER"], self._env["LUXRIOT_PASS"]
        if not (url and user and pw):
            raise KayitHatasi("Luxriot adresi, kullanıcı adı ve parolası tanımlı değil")
        try:
            with LuxriotClient(url, user, pw) as c:
                return [{"id": int(ch["id"]), "ad": ch.get("title") or f"Kanal {ch['id']}"} for ch in c.channels()]
        except KayitHatasi:
            raise
        except Exception as e:  # noqa: BLE001 - ağ/kimlik hatası
            raise KayitHatasi(f"Kayıt cihazına ulaşılamadı: {e}") from e

    def canli_ac(self, kanal):
        """Luxriot canlı akış sırası (web istemcisiyle aynı):
        HEAD /live/<kanal>/mainStream -> 204; GET /live/<kanal>/addStreamToken?...; GET /retrieveLiveStreamByToken."""
        import cv2

        from ..luxriot import archive_client

        client = archive_client(self._env, int(kanal))
        try:
            client.login()
            path = f"/live/{kanal}/mainStream"
            with client._lock:
                r = client._http.request("HEAD", path, headers={"Authorization": client._digest_header("HEAD", path)})
            if r.status_code != 204:
                raise KayitHatasi(f"canlı akış kullanılamıyor ({r.status_code} {r.headers.get('x-vms-error', '')})".strip())
            tok = str(uuid.uuid4())
            r = client.get(f"/live/{kanal}/addStreamToken?stream=mainStream&token={tok}")
            if r.status_code >= 400:
                raise KayitHatasi(f"akış tokenı alınamadı ({r.status_code})")
            cap = cv2.VideoCapture(f"{client.url}/retrieveLiveStreamByToken?token={tok}", cv2.CAP_FFMPEG)
            if not cap.isOpened():
                raise KayitHatasi("akış açılamadı")
            return cap
        finally:
            client.close()

    def arsiv_baslangici(self, kanal) -> int | None:
        try:
            return int(self._istemci(int(kanal)).boundaries(int(kanal))["from"])
        except Exception:  # noqa: BLE001 - cihaza ulaşılamadı: bilinmiyor
            self._istemciyi_birak(int(kanal))
            return None

    def kare(self, kanal, t_ms: float) -> np.ndarray:
        """O anı içeren arşiv parçası (önbellekte yoksa indirilir) içinde hedefe en yakın kare."""
        from ..luxriot import iter_chunk_frames

        kanal = int(kanal)
        part = self._onbellekte(kanal, t_ms)
        if part is None:
            try:
                got = self._istemci(kanal).archive_chunk(kanal, int(t_ms), timeout=60)
            except Exception as e:  # noqa: BLE001 - bağlantı/kimlik hatası: bir sonraki istekte yeniden bağlan
                self._istemciyi_birak(kanal)
                raise KayitHatasi(f"Kayıt cihazına ulaşılamadı: {type(e).__name__}") from e
            if got is None or not (got[1] - 2000 <= t_ms <= got[2] + 2000):
                raise KayitHatasi("Kayıt cihazında bu saat yok (arşiv süresi dolmuş olabilir)")
            part = got
            self._onbellege(kanal, part)
        data, s0, e0 = part
        best, best_d = None, float("inf")
        for ms, frame in iter_chunk_frames(data, s0, e0, between=(t_ms - 1000, t_ms + 1000)):
            d = abs(ms - t_ms)
            if d < best_d:
                best, best_d = frame, d
            elif ms > t_ms:
                break
        if best is None:
            raise KayitHatasi("Kare çözülemedi")
        return best

    def arsiv_kareleri(self, kanal, bas_ms: float, bit_ms: float | None, adim_ms: float = 0.0,
                       istatistik: dict | None = None, uzun: bool = False) -> Iterator[tuple[float, np.ndarray]]:
        from ..luxriot import iter_chunk_frames

        kanal, stats = int(kanal), (istatistik if istatistik is not None else {})
        son = float("inf") if bit_ms is None else float(bit_ms)
        next_ms, last_ms = float(bas_ms), -1.0
        for part in self._parca_akisi(kanal, int(bas_ms), son, stats, uzun):
            data, s0, e0 = part
            ust = min(son, e0 + 1)

            def want(ms):
                return next_ms <= ms < son and ms > last_ms

            for ms, frame in iter_chunk_frames(data, s0, e0, want=want, between=(next_ms, ust)):
                last_ms = ms
                if adim_ms > 0:
                    next_ms = next_ms + adim_ms * max(1, math.floor((ms - next_ms) / adim_ms) + 1)
                else:
                    next_ms = ms
                yield ms, frame

    # ------------------------------------------------------------ parçalar
    def _onbellekte(self, kanal: int, t_ms: float):
        with self._kilit:
            return next((v for (c, _), v in self._parcalar.items() if c == kanal and v[1] <= t_ms <= v[2]), None)

    def _onbellege(self, kanal: int, part) -> None:
        with self._kilit:
            self._parcalar[(kanal, part[1])] = part
            self._parcalar.move_to_end((kanal, part[1]))
            while len(self._parcalar) > PARCA_ONBELLEK:
                self._parcalar.popitem(last=False)

    def _parca_akisi(self, kanal: int, t: int, son: float, stats: dict, uzun: bool):
        """[t, son) aralığını kapsayan arşiv parçaları, sırayla. Kayıtsız aralıklar nextFrameTime ile atlanır.
        uzun=True: ayrı bağlantı ve bir parça önden indirme (oynatma/tarama); kısa okumalar ortak bağlantı ve
        önbelleği kullanır (soru kartı, saat hizalama)."""
        if not uzun:
            yield from self._parcalar_sirayla(self._istemci(kanal), kanal, t, son, stats, onbellek=True)
            return
        client = self._yeni_istemci(kanal)
        q: queue.Queue = queue.Queue(maxsize=1)
        dur = threading.Event()
        BITTI = object()

        def indir() -> None:
            try:
                for p in self._parcalar_sirayla(client, kanal, t, son, stats, onbellek=False):
                    while not dur.is_set():
                        try:
                            q.put(p, timeout=0.5)
                            break
                        except queue.Full:
                            continue
                    if dur.is_set():
                        return
                q.put(BITTI)
            except Exception as e:  # noqa: BLE001 - çağırana aktar
                q.put(e)

        th = threading.Thread(target=indir, daemon=True, name=f"luxriot-indir-{kanal}")
        th.start()
        try:
            while True:
                p = q.get()
                if p is BITTI:
                    return
                if isinstance(p, Exception):
                    raise KayitHatasi(f"kayıt cihazı: {type(p).__name__}") from p
                yield p
        finally:
            dur.set()
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def _parcalar_sirayla(self, client, kanal: int, t: int, son: float, stats: dict, onbellek: bool):
        while t < son:
            part = self._onbellekte(kanal, t) if onbellek else None
            if part is None:
                part = client.archive_chunk(kanal, t)
                if part is not None:
                    stats["indirilen_mb"] = round(stats.get("indirilen_mb", 0) + len(part[0]) / 1e6, 1)
                    stats["parca"] = stats.get("parca", 0) + 1
                    if onbellek:
                        self._onbellege(kanal, part)
            if part is None:
                nf = client.next_frame_time(kanal, t)
                if nf is None or nf >= son:
                    return
                stats["bosluk_sn"] = stats.get("bosluk_sn", 0) + (nf - t) / 1000
                t = int(nf)
                continue
            yield part
            t = max(int(part[2]) + 1, t + 1000)
