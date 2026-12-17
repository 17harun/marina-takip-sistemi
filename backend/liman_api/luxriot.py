"""Luxriot EVO kayıt cihazı istemcisi (web istemcisinin kullandığı HTTP API).

Kimlik doğrulama, Luxriot web istemcisinin yaptığının aynısıdır:
  1. GET /xhr (kimliksiz)  -> 401, WWW-Authenticate: Digest ... ve Evo-Token başlığı.
  2. GET /xhr (Digest)     + Streaming-Web-Ver: 1.3.0
                           + Evo-Token-Response: base64(RSA(kullanıcı\\nparola\\nrastgele) + "---" + Evo-Token + "---" + rastgele)
     RSA, sunucunun ana sayfasında yayımladığı açık anahtarla PKCS#1 v1.5 (JSEncrypt) şifrelemesidir.
  3. Sonraki istekler aynı nonce ile, nc artırılarak Digest başlığıyla gönderilir.

Parola yalnızca bellekte tutulur; hiçbir yere yazılmaz ya da günlüğe düşmez. Görüntüler diske yazılmaz.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import string
import threading
import time
from dataclasses import dataclass

import httpx


class LuxriotError(Exception):
    pass


# ------------------------------------------------------------------ RSA (PKCS#1 v1.5, saf Python)

def _der_read(buf: bytes, i: int) -> tuple[int, bytes, int]:
    tag = buf[i]
    ln = buf[i + 1]
    i += 2
    if ln & 0x80:
        k = ln & 0x7F
        ln = int.from_bytes(buf[i:i + k], "big")
        i += k
    return tag, buf[i:i + ln], i + ln


def parse_rsa_public_key(pem: str) -> tuple[int, int]:
    """SubjectPublicKeyInfo PEM -> (n, e)."""
    body = "".join(l for l in pem.strip().splitlines() if "-----" not in l)
    der = base64.b64decode(body)
    _, spki, _ = _der_read(der, 0)                 # SEQUENCE
    _, _alg, j = _der_read(spki, 0)                # AlgorithmIdentifier
    tag, bits, _ = _der_read(spki, j)              # BIT STRING
    if tag != 0x03:
        raise LuxriotError("Açık anahtar biçimi tanınmadı")
    _, rsa, _ = _der_read(bits[1:], 0)             # RSAPublicKey SEQUENCE
    _, n_b, k = _der_read(rsa, 0)
    _, e_b, _ = _der_read(rsa, k)
    return int.from_bytes(n_b, "big"), int.from_bytes(e_b, "big")


def rsa_encrypt_pkcs1(n: int, e: int, msg: bytes) -> bytes:
    k = (n.bit_length() + 7) // 8
    if len(msg) > k - 11:
        raise LuxriotError("RSA için ileti çok uzun")
    ps = bytearray()
    while len(ps) < k - 3 - len(msg):
        b = secrets.token_bytes(1)
        if b != b"\x00":
            ps += b
    em = b"\x00\x02" + bytes(ps) + b"\x00" + msg
    return pow(int.from_bytes(em, "big"), e, n).to_bytes(k, "big")


def _rand36() -> str:
    a = string.digits + string.ascii_lowercase
    return "".join(secrets.choice(a) for _ in range(8))


# ------------------------------------------------------------------ istemci

@dataclass
class _Digest:
    realm: str
    nonce: str
    opaque: str
    qop: str
    nc: int = 0
    cnonce: str = ""


def _parse_www_auth(h: str) -> _Digest:
    kv = dict(re.findall(r'(\w+)="?([^",]*)"?', h.split(" ", 1)[1]))
    return _Digest(kv.get("realm", ""), kv.get("nonce", ""), kv.get("opaque", ""), kv.get("qop", "auth"),
                   cnonce=secrets.token_hex(8))


class LuxriotClient:
    def __init__(self, url: str, username: str, password: str, timeout: float = 30,
                 key_url: str | None = None) -> None:
        """key_url: RSA açık anahtarının alınacağı sunucu (kayıt sunucuları ana sayfa sunmaz; Global sunucu kullanılır)."""
        self.url = url.rstrip("/")
        self._key_url = (key_url or url).rstrip("/")
        self._user, self._pw = username, password
        self._http = httpx.Client(base_url=self.url, timeout=timeout)
        self._dg: _Digest | None = None
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, env: dict | None = None) -> "LuxriotClient":
        env = env if env is not None else os.environ
        url, user, pw = env.get("LUXRIOT_URL"), env.get("LUXRIOT_USER"), env.get("LUXRIOT_PASS")
        if not (url and user and pw):
            raise LuxriotError("LUXRIOT_URL, LUXRIOT_USER ve LUXRIOT_PASS tanımlı değil")
        return cls(url, user, pw)

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # -------------------------------------------------- kimlik
    def _digest_header(self, method: str, uri: str) -> str:
        d = self._dg
        d.nc += 1
        nc = f"{d.nc:08x}"
        ha1 = hashlib.md5(f"{self._user}:{d.realm}:{self._pw}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        resp = hashlib.md5(f"{ha1}:{d.nonce}:{nc}:{d.cnonce}:{d.qop}:{ha2}".encode()).hexdigest()
        return (f'Digest username="{self._user}", realm="{d.realm}", nonce="{d.nonce}", uri="{uri}", '
                f'response="{resp}", opaque="{d.opaque}", qop={d.qop}, nc={nc}, cnonce="{d.cnonce}"')

    def _pubkey(self) -> tuple[int, int]:
        if not hasattr(self, "_pub"):
            page = httpx.get(self._key_url + "/", timeout=30).text
            m = re.search(r'id=["\']pub_key["\'][^>]*>([\s\S]*?)<', page)
            if not m:
                raise LuxriotError("Sunucunun açık anahtarı bulunamadı")
            self._pub = parse_rsa_public_key(m.group(1))
        return self._pub

    def login(self) -> None:
        n, e = self._pubkey()
        r = self._http.get("/xhr")
        if r.status_code != 401 or "www-authenticate" not in r.headers:
            raise LuxriotError(f"Beklenmeyen yanıt: /xhr -> {r.status_code}")
        self._dg = _parse_www_auth(r.headers["www-authenticate"])
        evo_token = r.headers.get("evo-token", "")
        secret = f"{self._user}\n{self._pw}\n{_rand36()}".encode()
        rsa_b64 = base64.b64encode(rsa_encrypt_pkcs1(n, e, secret)).decode()
        evo_resp = base64.b64encode(f"{rsa_b64}---{evo_token}---{_rand36()}".encode()).decode()
        full = f"{self.url}/xhr"
        r = self._http.get("/xhr", headers={"Authorization": self._digest_header("GET", full),
                                             "Streaming-Web-Ver": "1.3.0", "Evo-Token-Response": evo_resp})
        if not (200 <= r.status_code < 400):
            self._dg = None
            raise LuxriotError(f"Luxriot girişi reddedildi ({r.status_code}): kullanıcı adı/parola ya da yetki")

    # -------------------------------------------------- istekler
    def get(self, path: str, **kw) -> httpx.Response:
        with self._lock:
            if self._dg is None:
                self.login()
            for deneme in range(2):
                h = dict(kw.pop("headers", {}) or {})
                h["Authorization"] = self._digest_header("GET", path)
                r = self._http.get(path, headers=h, **kw)
                if r.status_code != 401 or deneme:
                    return r
                self.login()  # nonce süresi dolduysa yeniden giriş
            return r

    def _rsa_b64(self, text: str) -> str:
        n, e = self._pubkey()
        return base64.b64encode(rsa_encrypt_pkcs1(n, e, text.encode())).decode()

    def channel_snapshot(self, wait_s: float = 30) -> dict:
        """Web istemcisinin yaptığı gibi kanal ve sunucu listesini alır:
        /getExplicitEvoToken -> /createAuthToken (Add-Token) -> /channels2?token=... (SSE, ilk 'added' olayı)."""
        import json
        from urllib.parse import quote

        tok = self._http.get("/getExplicitEvoToken").json()["token"]
        user_tok = _rand36()
        r = self.get("/createAuthToken", headers={"Add-Token": self._rsa_b64(f"{user_tok}---{tok}---{_rand36()}")})
        if r.status_code >= 400:
            raise LuxriotError(f"/createAuthToken -> {r.status_code}")
        url = "/channels2?token=" + quote(self._rsa_b64(f"{user_tok}---{tok}---{_rand36()}"), safe="")
        t0, event, data = time.time(), None, []
        with self._http.stream("GET", url, headers={"Accept": "text/event-stream"},
                               timeout=httpx.Timeout(10, read=wait_s)) as resp:
            if resp.status_code != 200:
                raise LuxriotError(f"/channels2 -> {resp.status_code}")
            for line in resp.iter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif line == "" and data:
                    if event in ("added", "updated"):
                        return json.loads("".join(data))
                    event, data = None, []
                if time.time() - t0 > wait_s:
                    break
        raise LuxriotError("Kanal listesi gelmedi")

    def channels(self) -> list[dict]:
        return self.channel_snapshot().get("channels", [])

    def boundaries(self, channel_id) -> dict:
        r = self.get(f"/archive/{channel_id}/boundaries")
        r.raise_for_status()
        return r.json()

    def archive_chunk(self, channel_id, t_ms: int, timeout: float = 120) -> tuple[bytes, int, int] | None:
        """t_ms (UTC ms) anından başlayan arşiv parçası: (mp4 baytları, başlangıç ms, bitiş ms).
        O anda kayıt yoksa None. Parça yalnızca bellekte döner; diske yazılmaz."""
        r = self.get(f"/archive/{channel_id}/stream?time={t_ms}&streamType=mainStream", timeout=timeout)
        if r.status_code != 200 or not r.content or "x-stream-start-time" not in r.headers:
            return None
        return r.content, int(r.headers["x-stream-start-time"]), int(r.headers["x-stream-end-time"])

    def next_frame_time(self, channel_id, t_ms: int) -> int | None:
        r = self.get(f"/archive/{channel_id}/nextFrameTime?time={t_ms}")
        try:
            v = int(r.text.strip()) if r.status_code == 200 else 0
        except ValueError:
            return None
        return v if v > t_ms else None


def parse_channel_map(raw: str | None) -> dict[str, int]:
    """LUXRIOT_KANALLAR="kamera1=11,kamera2=12" -> {"kamera1": 11, ...}"""
    out = {}
    for part in (raw or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = int(v.strip())
    return out


def archive_client(env: dict, channel_id: int) -> LuxriotClient:
    """Kanalın arşivini tutan kayıt sunucusuna bağlı istemci. Global sunucudan kanal listesi alınır;
    arşiv her kanalın kendi kayıt sunucusundan okunur (web istemcisi de böyle yapar)."""
    url, user, pw = env.get("LUXRIOT_URL"), env.get("LUXRIOT_USER"), env.get("LUXRIOT_PASS")
    if not (url and user and pw):
        raise LuxriotError("LUXRIOT_URL, LUXRIOT_USER ve LUXRIOT_PASS tanımlı değil")
    with LuxriotClient(url, user, pw) as g:
        snap = g.channel_snapshot()
    ch = next((c for c in snap.get("channels", []) if c.get("id") == channel_id), None)
    if ch is None:
        raise LuxriotError(f"Kanal {channel_id} bu kullanıcıya görünmüyor")
    servers = {s["id"]: s for s in snap.get("servers", [])}
    sid = (ch.get("archiveServers") or [ch.get("server")])[0]
    ip = (servers.get(sid) or {}).get("ip") or url.split("://", 1)[1]
    scheme = url.split("://", 1)[0]
    return LuxriotClient(f"{scheme}://{ip}", user, pw, key_url=url)


# ------------------------------------------------------------------ arşiv parçasını çözme
#
# Kayıt cihazı arşivi parçalı MP4 (fMP4) olarak gönderir: ftyp + moov ve ardından her biri bir anahtar
# kareyle başlayan moof+mdat parçaları (ör. 50 kare). OpenCV'nin bellekten okuyan yakalayıcısı bu
# parçalardan birini (ikincisini) atlıyor ve kap içindeki kare hızı da gerçeği yansıtmıyor; kare sırası
# ile zaman hesaplamak bu yüzden 3–5 sn kayıyordu. Burada her parça ayrı çözülür ve karenin zamanı
# parçanın kendi başlangıç zamanından (tfdt) hesaplanır.

def _mp4_boxes(b: bytes, off: int = 0, end: int | None = None):
    import struct

    end = len(b) if end is None else end
    while off + 8 <= end:
        size, typ = struct.unpack(">I4s", b[off:off + 8])
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack(">Q", b[off + 8:off + 16])[0], 16
        elif size == 0:
            size = end - off
        if size < hdr:
            return
        yield typ.decode("latin1"), off, size, hdr
        off += size


def _mp4_find(b: bytes, off: int, end: int, path: list[str]):
    for typ, o, size, hdr in _mp4_boxes(b, off, end):
        if typ == path[0]:
            return (o, size, hdr) if len(path) == 1 else _mp4_find(b, o + hdr, o + size, path[1:])
    return None


def chunk_fragments(data: bytes, s0: int, e0: int) -> list[tuple[float, float, bytes]] | None:
    """Parçalı MP4'ü bağımsız çözülebilir parçalara ayırır: [(başlangıç_ms, kare_aralığı_ms, mp4), ...].
    Parçalı değilse None."""
    import struct

    top = list(_mp4_boxes(data))
    head = b"".join(data[o:o + s] for t, o, s, _ in top if t in ("ftyp", "moov"))
    mdhd = _mp4_find(data, 0, len(data), ["moov", "trak", "mdia", "mdhd"])
    if not head or mdhd is None:
        return None
    o = mdhd[0] + mdhd[2]
    timescale = struct.unpack(">I", data[o + 12:o + 16] if data[o] == 0 else data[o + 20:o + 24])[0] or 1000
    frags, base = [], None
    for i, (t, o, size, hdr) in enumerate(top):
        if t != "moof":
            continue
        nxt = top[i + 1] if i + 1 < len(top) else None
        if not nxt or nxt[0] != "mdat":
            continue
        td = _mp4_find(data, o + hdr, o + size, ["traf", "tfdt"])
        tr = _mp4_find(data, o + hdr, o + size, ["traf", "trun"])
        if td is None or tr is None:
            return None
        to = td[0] + td[2]
        bmdt = struct.unpack(">Q", data[to + 4:to + 12])[0] if data[to] == 1 else struct.unpack(">I", data[to + 4:to + 8])[0]
        n = struct.unpack(">I", data[tr[0] + tr[2] + 4:tr[0] + tr[2] + 8])[0]
        base = bmdt if base is None else base
        frags.append([s0 + (bmdt - base) * 1000.0 / timescale, n, head + data[o:nxt[1] + nxt[2]]])
    if not frags:
        return None
    out = []
    for k, (start, n, blob) in enumerate(frags):
        stop = frags[k + 1][0] if k + 1 < len(frags) else max(float(e0), start + 1)
        out.append((start, (stop - start) / max(1, n), blob))
    return out


def iter_chunk_frames(data: bytes, s0: int, e0: int, want=None, between: tuple[float, float] | None = None):
    """Arşiv parçasındaki kareler: (ms, BGR kare), zamana göre sıralı.
    between=(a, b): yalnızca bu aralıkla kesişen parçalar çözülür. want(ms) False dönerse kare atlanır."""
    import io

    import cv2

    frags = chunk_fragments(data, s0, e0)
    if frags is None:   # parçalı değil: kap bilgisine güven
        cap = cv2.VideoCapture(io.BytesIO(data), cv2.CAP_FFMPEG, [])
        frags = [(float(s0), 1000.0 / (cap.get(cv2.CAP_PROP_FPS) or 15.0), cap)]
    for k, (start, step, blob) in enumerate(frags):
        stop = frags[k + 1][0] if k + 1 < len(frags) else float("inf")
        if between and (stop <= between[0] or start > between[1]):
            continue
        cap = cv2.VideoCapture(io.BytesIO(blob), cv2.CAP_FFMPEG, []) if isinstance(blob, (bytes, bytearray)) else blob
        i = 0
        while cap.grab():
            ms = start + i * step
            i += 1
            if want is not None and not want(ms):
                continue
            ok, frame = cap.retrieve()
            if ok:
                yield ms, frame
        del cap  # OpenCV 5: bellek akışında release() istisna fırlatıyor
