"""Telegram Bot API istemcisi (yalnızca Python standart kütüphanesi + truststore).

Bot token'ı yalnızca ortam değişkeninde / backend/.env dosyasında durur: LIMAN_TELEGRAM_TOKEN.
Token hiçbir yere yazılmaz; hata metinlerinden de temizlenir (scrub).
"""

from __future__ import annotations

import json
import os
import ssl
import uuid
from dataclasses import dataclass
from urllib import error, request

API = "https://api.telegram.org"
TIMEOUT_S = 15


def bot_token() -> str:
    """Token: önce ortam değişkeni, yoksa backend/.env. Bulunamazsa boş."""
    tok = os.environ.get("LIMAN_TELEGRAM_TOKEN", "").strip()
    if tok:
        return tok
    from .settings import ENV_FILE, _load_env_file

    return _load_env_file(ENV_FILE).get("LIMAN_TELEGRAM_TOKEN", "").strip()


def scrub(text: str, token: str | None = None) -> str:
    """Metindeki token'ı gizler (hata mesajı, adres vb.)."""
    token = bot_token() if token is None else token
    text = str(text)
    if token:
        text = text.replace(token, "***")
    return text


@dataclass
class SendError(Exception):
    """Gönderim hatası. permanent: yeniden denemenin anlamı yok (ör. chat bulunamadı, bot engellendi).
    retry_after: Telegram hız sınırı (429) beklenecek saniye."""
    message: str
    permanent: bool = False
    retry_after: float | None = None

    def __str__(self) -> str:
        return self.message


class TelegramClient:
    """send_message / send_photo. Başarıda Telegram mesaj numarasını döndürür, hatada SendError."""

    def __init__(self, token: str | None = None) -> None:
        self._token = token

    @property
    def token(self) -> str:
        return self._token if self._token is not None else bot_token()

    def _ctx(self) -> ssl.SSLContext:
        try:
            import truststore   # şirket ağı: Windows sertifika deposu

            return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:   # noqa: BLE001
            return ssl.create_default_context()

    def _call(self, method: str, data: bytes, content_type: str) -> int:
        token = self.token
        if not token:
            raise SendError("Bot token tanımlı değil (backend/.env: LIMAN_TELEGRAM_TOKEN)")
        req = request.Request(f"{API}/bot{token}/{method}", data=data, method="POST",
                              headers={"Content-Type": content_type})
        try:
            with request.urlopen(req, timeout=TIMEOUT_S, context=self._ctx()) as r:
                body = json.loads(r.read().decode("utf-8"))
        except error.HTTPError as e:
            try:
                body = json.loads(e.read().decode("utf-8"))
            except Exception:   # noqa: BLE001
                body = {"description": f"HTTP {e.code}"}
            code = e.code
            desc = scrub(body.get("description") or f"HTTP {code}", token)[:200]
            if code == 429:
                ra = float((body.get("parameters") or {}).get("retry_after") or 30)
                raise SendError(f"Telegram hız sınırı: {ra:.0f} sn sonra yeniden denenecek", retry_after=ra) from None
            if code in (400, 401, 403, 404):
                raise SendError(f"Telegram reddetti ({code}): {desc}", permanent=True) from None
            raise SendError(f"Telegram hatası ({code}): {desc}") from None
        except (error.URLError, TimeoutError, OSError) as e:
            raise SendError(f"Bağlantı hatası: {scrub(getattr(e, 'reason', e), token)[:180]}") from None
        if not body.get("ok"):
            raise SendError(f"Telegram hatası: {scrub(body.get('description', ''), token)[:200]}")
        return int((body.get("result") or {}).get("message_id") or 0)

    def send_message(self, chat_id: str, text: str) -> int:
        # parse_mode verilmez: metin düz gider, şablondaki karakterler biçim komutu olarak yorumlanmaz.
        data = json.dumps({"chat_id": chat_id, "text": text, "disable_web_page_preview": True}).encode("utf-8")
        return self._call("sendMessage", data, "application/json")

    def send_photo(self, chat_id: str, photo: bytes, caption: str) -> int:
        b = uuid.uuid4().hex
        parts = []
        for k, v in (("chat_id", chat_id), ("caption", caption)):
            parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="photo"; filename="gecis.jpg"\r\n'
                     f"Content-Type: image/jpeg\r\n\r\n".encode() + photo + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        return self._call("sendPhoto", b"".join(parts), f"multipart/form-data; boundary={b}")


def ping(url: str) -> bool:
    """Dışarıdaki izleme servisine (Healthchecks.io vb.) 'çalışıyorum' sinyali. Hata sessizce yutulur."""
    try:
        with request.urlopen(request.Request(url, method="GET"), timeout=10,
                             context=TelegramClient()._ctx()) as r:
            return 200 <= r.status < 300
    except Exception:   # noqa: BLE001
        return False
