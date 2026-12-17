"""Kimlik doğrulama, roller ve istek güvenliği.

- Parolalar argon2id ile özetlenir; düz metin hiçbir yerde saklanmaz.
- Oturum: 32 baytlık rastgele anahtar HttpOnly + SameSite=Strict çerezde; veritabanında
  yalnızca SHA-256 özeti tutulur (veritabanı sızsa bile oturum çalınamaz).
- CSRF: durum değiştiren her istek `X-Liman: 1` başlığı ister. Tarayıcılar başka siteden
  bu başlıkla istek gönderemez (CORS ön kontrolü); SameSite=Strict ikinci savunmadır.
- Kaba kuvvet: kullanıcı adı + IP başına 5 başarısız denemede 5 dakika kilit; ayrıca aynı IP'den
  15 dakikada 20 başarısız denemede IP kilidi (çok kullanıcı adı deneyen saldırıya karşı).
- Hareketsizlik: LIMAN_IDLE_MINUTES (30) dakika işlem yapılmazsa oturum düşer.
- Geçici parola: must_change_password işaretli kullanıcı parolasını değiştirmeden yalnızca
  /api/ben, /api/parola ve /api/cikis uç noktalarını kullanabilir.
- Parola kuralı: en az 10 karakter, kullanıcı adıyla aynı olamaz, bilinen zayıf parolalar reddedilir.
- Yetki: kullanıcı başına izin listesi (PERM_INFO; eski kayıtlar için rolden çıkarılır). Uç noktalar
  Depends(need('izin')) ile korunur.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select

from .db import get_databases
from .models import AuditLog, User, UserSession

COOKIE = "liman_oturum"
_ph = PasswordHasher()

# İzinler. Her kullanıcıya tek tek verilir (rol yoktur). Her uç nokta bunlardan birini ister.
# PERM_INFO: (kod, grup, panelde görünen ad, ne açtığı, gerektirdiği izinler). Sıra paneldeki sıradır.
PERM_INFO = (
    ("panel", "Görüntüleme", "Panel görüntüleme",
     "Genel bakış ve Geçiş takibi sayfaları: geçiş sayıları, saatlik grafikler, geçiş listeleri. "
     "Her kullanıcıda açıktır; kapatılamaz.", ()),
    ("canli", "Görüntüleme", "Canlı görüntü",
     "Ana sayfadaki ve kamera ekranındaki canlı kamera görüntüsü.", ()),
    ("kayit", "Görüntüleme", "Kayıt izleme",
     "Kamera ekranında geçmiş görüntüyü oynatma (kayıt cihazı arşivi), geçiş anına gitme.", ()),
    ("dogrulama", "Geçiş kayıtları", "Soruları cevaplama",
     "Sorular sayfası: sistemin emin olamadığı geçişlerin tekne olup olmadığını, türünü ve yönünü cevaplama, "
     "son cevabı geri alma.", ()),
    ("duzeltme", "Geçiş kayıtları", "Onaylı kaydı düzeltme",
     "Etiketler sayfası: daha önce doğrulanmış ya da otomatik sayılmış geçişin türünü, yönünü düzeltme; "
     "Sorular'da otomatik sayımları görme.", ("dogrulama",)),
    ("elle_ekleme", "Geçiş kayıtları", "Elle geçiş ekleme",
     "Kamera ekranında sistemin kaçırdığı geçişi listeye elle ekleme.", ()),
    ("goruntu_silme", "Geçiş kayıtları", "Bozuk görüntüyü silme",
     "Görüntüsü bozuk geçişin görüntüsünü silme; geçiş sayımdan çıkarılır. Onaylı kayıtta ayrıca "
     "\"Onaylı kaydı düzeltme\" izni gerekir.", ("dogrulama",)),
    ("veri", "Veri", "Eğitim verisini dışa aktarma",
     "Yönetim: eğitim veri seti sayılarını görme ve veri setini YOLO biçiminde dışa aktarma.", ()),
    ("sayim", "Sistem", "Canlı sayımı yönetme",
     "Yönetim: kameraların canlı sayımını açıp kapatma.", ()),
    ("kamera", "Sistem", "Kamera ayarları",
     "Yönetim: kamera adını ve kayıt cihazı saat farkını değiştirme.", ()),
    ("kullanici", "Sistem", "Kullanıcı yönetimi",
     "Yönetim: kullanıcı ekleme, izin verme, parola sıfırlama, kullanıcıyı kapatma.", ()),
    ("denetim", "Sistem", "Denetim kaydı",
     "Yönetim: kimin ne zaman ne yaptığını gösteren kaydı görme.", ()),
    ("bildirim", "Sistem", "Bildirim yönetimi",
     "Bildirimler sayfası: Telegram alıcıları, kuralları, şablonları, cihaz uyarıları ve gönderim geçmişi; "
     "test mesajı gönderme.", ()),
)
PERMISSIONS = {k: t for k, _, t, _, _ in PERM_INFO}
ALWAYS = frozenset({"panel"})                       # her kullanıcıda açık
REQUIRES = {k: r for k, _, _, _, r in PERM_INFO if r}
# Eski roller: izin listesi kaydedilmemiş (eski) kullanıcıların izinleri bundan çıkarılır.
_BASE = ("panel", "canli", "kayit", "dogrulama", "goruntu_silme", "duzeltme", "elle_ekleme")
ROLE_PERMS = {
    "izleyici": ("panel",),
    "gozetmen": ("panel", "canli", "kayit"),
    "operator": _BASE,
    "veri_sorumlusu": _BASE + ("veri",),
    "yonetici": tuple(PERMISSIONS),
}


def normalize_perms(perms) -> list[str]:
    """Bilinmeyenleri atar, her zaman açık olanları ve gerektirdiği izinleri ekler; PERM_INFO sırasıyla döner."""
    got = {p for p in (perms or ()) if p in PERMISSIONS} | ALWAYS
    for p in list(got):
        got |= set(REQUIRES.get(p, ()))
    return [k for k in PERMISSIONS if k in got]


def user_perms(user: User | None) -> list[str]:
    if user is None:
        return []
    if user.permissions is not None:
        return normalize_perms(user.permissions)
    return normalize_perms(ROLE_PERMS.get(user.role, ()))


def has(user: User | None, perm: str) -> bool:
    return perm in user_perms(user)
# Kullanıcı yokken de aynı sürede cevap vermek için (kullanıcı adı tahminini zorlaştırır).
_DUMMY_HASH = _ph.hash(secrets.token_hex(16))


# Sık kullanılan / tahmin edilebilir parolalar (küçük harfe çevrilerek karşılaştırılır).
COMMON = {"admin", "administrator", "password", "parola", "sifre", "şifre", "123456", "1234567890", "12345678",
          "qwerty", "qwertyuiop", "liman", "marina", "admin123", "admin1234", "password1",
          "parola123", "sifre123", "1q2w3e4r5t", "abc123", "iloveyou", "letmein", "welcome"}


def check_password_policy(password: str, username: str = "") -> None:
    if len(password) < 10:
        raise ValueError("Parola en az 10 karakter olmalı")
    low = password.lower()
    if low in COMMON or (username and username.lower() in low):
        raise ValueError("Bu parola tahmin edilmesi kolay; kullanıcı adını ya da yaygın parolaları içermesin")
    if len(set(password)) < 5:
        raise ValueError("Parola en az 5 farklı karakter içermeli")


def hash_password(password: str, username: str = "", temporary: bool = False) -> str:
    """temporary=True yalnızca ilk girişte değiştirilmesi zorunlu geçici parolalar içindir."""
    if not temporary:
        check_password_policy(password, username)
    return _ph.hash(password)


def verify_password(hashed: str, password: str) -> bool:
    try:
        return _ph.verify(hashed, password)
    except (VerificationError, InvalidHashError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------- kaba kuvvet kilidi

class LoginThrottle:
    def __init__(self, limit: int = 5, window_s: int = 300) -> None:
        self.limit, self.window = limit, window_s
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> list[float]:
        now = time.monotonic()
        return [t for t in self._fails.get(key, []) if now - t < self.window]

    def blocked(self, key: str) -> bool:
        with self._lock:
            self._fails[key] = self._recent(key)
            return len(self._fails[key]) >= self.limit

    def fail(self, key: str) -> None:
        with self._lock:
            self._fails[key] = self._recent(key) + [time.monotonic()]
            if len(self._fails) > 5000:  # çok sayıda farklı anahtar: süresi dolanları at
                for k in [k for k in self._fails if not self._recent(k)]:
                    del self._fails[k]

    def reset(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


throttle = LoginThrottle()
ip_throttle = LoginThrottle(limit=20, window_s=900)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def login(request: Request, response: Response, username: str, password: str) -> User:
    db = get_databases()
    key, ip = f"{username.lower()}|{client_ip(request)}", client_ip(request)
    if throttle.blocked(key):
        raise HTTPException(429, "Çok fazla başarısız deneme. 5 dakika sonra tekrar deneyin.")
    if ip_throttle.blocked(ip):
        raise HTTPException(429, "Bu bağlantıdan çok fazla başarısız deneme. 15 dakika sonra tekrar deneyin.")
    with db.ops() as s:
        user = s.scalar(select(User).where(User.username == username))
        ok = verify_password(user.password_hash if user else _DUMMY_HASH, password)
        if not user or not ok or not user.active:
            throttle.fail(key)
            ip_throttle.fail(ip)
            s.add(AuditLog(username=username[:64], action="giris_basarisiz", ip=client_ip(request)))
            s.commit()
            raise HTTPException(401, "Kullanıcı adı veya parola hatalı")
        throttle.reset(key)
        try:
            check_password_policy(password, user.username)
            user.weak_password = False
        except ValueError:
            user.weak_password = True  # girişi engellemez; arayüz parolayı değiştirmesini önerir
        if _ph.check_needs_rehash(user.password_hash):
            user.password_hash = _ph.hash(password)
        token = secrets.token_urlsafe(32)
        hours = db.settings.session_hours
        s.execute(delete(UserSession).where(UserSession.expires_at < datetime.now(timezone.utc)))
        s.add(UserSession(token_hash=_token_hash(token), user_id=user.id, last_seen=datetime.now(timezone.utc),
                          expires_at=datetime.now(timezone.utc) + timedelta(hours=hours),
                          ip=client_ip(request), user_agent=request.headers.get("user-agent", "")[:255]))
        user.last_login = datetime.now(timezone.utc)
        s.add(AuditLog(username=user.username, action="giris", ip=client_ip(request)))
        s.commit()
        s.refresh(user)
    response.set_cookie(COOKIE, token, max_age=hours * 3600, httponly=True, samesite="strict",
                        secure=db.settings.secure_cookie, path="/")
    return user


def logout(request: Request, response: Response) -> None:
    token = request.cookies.get(COOKIE)
    if token:
        with get_databases().ops() as s:
            s.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))
            s.commit()
    response.delete_cookie(COOKIE, path="/")


def _utc(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:  # SQLite saat dilimini saklamaz
        return dt.replace(tzinfo=timezone.utc)
    return dt


# Parolası değişmesi gereken kullanıcının kullanabileceği uç noktalar.
PASSWORD_CHANGE_PATHS = {"/api/ben", "/api/parola", "/api/cikis"}


def current_user(request: Request) -> User:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Oturum açılmamış")
    db = get_databases()
    with db.ops() as s:
        sess = s.scalar(select(UserSession).where(UserSession.token_hash == _token_hash(token)))
        now = datetime.now(timezone.utc)
        if not sess or _utc(sess.expires_at) < now or not sess.user.active:
            raise HTTPException(401, "Oturum süresi doldu")
        seen = _utc(sess.last_seen) or _utc(sess.created_at)
        if now - seen > timedelta(minutes=db.settings.idle_minutes):
            s.delete(sess)
            s.commit()
            raise HTTPException(401, "Uzun süre işlem yapılmadığı için oturum kapandı")
        if now - seen > timedelta(seconds=60):  # her istekte yazmamak için dakikada bir
            sess.last_seen = now
            s.commit()
        user = sess.user
        s.expunge(user)
    if user.must_change_password and request.url.path not in PASSWORD_CHANGE_PATHS:
        raise HTTPException(403, "Devam etmeden önce parolanızı değiştirin")
    return user


def change_password(request: Request, user: User, current: str, new: str) -> None:
    db = get_databases()
    if ip_throttle.blocked(client_ip(request)):
        raise HTTPException(429, "Bu bağlantıdan çok fazla başarısız deneme. 15 dakika sonra tekrar deneyin.")
    with db.ops() as s:
        u = s.get(User, user.id)
        if not verify_password(u.password_hash, current):
            ip_throttle.fail(client_ip(request))
            raise HTTPException(400, "Mevcut parola hatalı")
        if current == new:
            raise HTTPException(422, "Yeni parola eskisiyle aynı olamaz")
        try:
            u.password_hash = hash_password(new, u.username)
        except ValueError as e:
            raise HTTPException(422, str(e))
        u.must_change_password = False
        u.weak_password = False
        # Bu oturum dışındaki tüm oturumlar düşer.
        token = request.cookies.get(COOKIE, "")
        s.execute(delete(UserSession).where(UserSession.user_id == u.id,
                                            UserSession.token_hash != _token_hash(token)))
        s.add(AuditLog(username=u.username, action="parola_degisti", entity="kullanici", entity_id=u.username,
                       ip=client_ip(request)))
        s.commit()


def need(perm: str):
    """Uç noktaya bu izni şart koşar: Depends(need('dogrulama'))."""
    if perm not in PERMISSIONS:
        raise ValueError(f"Bilinmeyen izin: {perm}")

    def dep(user: User = Depends(current_user)) -> User:
        if not has(user, perm):
            raise HTTPException(403, f"Bu işlem için yetkiniz yok ({PERMISSIONS[perm]})")
        return user
    return dep


def audit(user: User | None, request: Request, action: str, entity: str = "", entity_id: str = "",
          detail: dict | None = None) -> None:
    with get_databases().ops() as s:
        s.add(AuditLog(username=user.username if user else "", action=action, entity=entity,
                       entity_id=str(entity_id), detail=detail or {}, ip=client_ip(request)))
        s.commit()


# --------------------------------------------------------------- ara katman

SECURITY_HEADERS = {
    # Yalnızca kendi kaynaklarımız; satır içi betik yok (XSS'e karşı). Satır içi stil, renk
    # noktaları için açık; stil özniteliği betik çalıştıramaz.
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; media-src 'self'; "
                               "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; "
                               "base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


async def security_middleware(request: Request, call_next):
    from fastapi.responses import JSONResponse

    settings = get_databases().settings
    # DNS rebinding: kötü niyetli bir site kendi alan adını 127.0.0.1'e yönlendirip tarayıcı
    # üzerinden panele istek atamasın diye yalnızca bilinen adres adları kabul edilir.
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
    if settings.allowed_hosts and host not in settings.allowed_hosts:
        return JSONResponse({"detail": "Geçersiz adres"}, status_code=400)
    if request.method not in SAFE_METHODS and request.url.path.startswith("/api/"):
        if request.headers.get("x-liman") != "1":
            return JSONResponse({"detail": "Geçersiz istek"}, status_code=403)
    response = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    if request.url.path.startswith("/api/"):
        # Kişisel/işletme verisi önbellekte kalmasın. Uç nokta kendisi "private" önbellek istediyse
        # (değişmeyen görüntüler: geçiş karesi, kamera karesi) o korunur; paylaşılan önbelleğe girmez.
        if not response.headers.get("cache-control", "").startswith("private"):
            response.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/"):
        # ?v= sürümlü dosyalar (index.html bağlantıları) bir yıl önbellekte kalır: sürüm artınca adres de
        # değişir, eski sürüm kalmaz. Görseller bir gün; diğerleri her açılışta doğrulanır (ETag).
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if request.query_params.get("v")
            else "public, max-age=86400" if request.url.path.startswith("/static/img/") else "no-cache")
    if settings.secure_cookie:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response
