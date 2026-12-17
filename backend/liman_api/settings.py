"""Ayarlar: ortam değişkenleri ve backend/.env dosyası.

backend/.env (git dışında) örneği için backend/.env.example dosyasına bakın.
Parolalar ve bağlantı adresleri kodda ya da depoda tutulmaz.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # liman/
ENV_FILE = ROOT / "backend" / ".env"


def _load_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


@dataclass(frozen=True)
class Settings:
    db_url: str  # işletim veritabanı: geçişler, kameralar, kullanıcılar
    train_db_url: str  # eğitim veri seti veritabanı: görüntüler, kutular, etiketler
    host: str
    port: int
    secure_cookie: bool  # HTTPS arkasında true
    session_hours: int
    idle_minutes: int  # bu kadar dakika işlem yapılmazsa oturum kapanır
    allowed_hosts: tuple[str, ...]  # Host başlığı bunlardan biri olmalı (DNS rebinding'e karşı)
    data_dir: Path
    media_dir: Path  # geçiş kareleri, kırpılmış görüntüler
    dataset_dir: Path  # dışa aktarılan eğitim setleri
    config_path: Path  # configs/cameras.yaml (ilk kurulumda kameralar buradan alınır)
    saklama_gun: int = 30  # bu kadar günden eski kayıt ve dosyalar silinir (günlük toplamlar kalır)
    egitim_topla: bool = False  # eğitim karesi kaydedilsin mi (14.12.2026'dan beri kapalı)

    @property
    def is_sqlite(self) -> bool:
        return self.db_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    env = {**_load_env_file(ENV_FILE), **os.environ}
    data = Path(env.get("LIMAN_DATA_DIR", ROOT / "data"))
    return Settings(
        db_url=env.get("LIMAN_DB_URL", f"sqlite:///{(data / 'liman_dev.db').as_posix()}"),
        train_db_url=env.get("LIMAN_EGITIM_DB_URL", f"sqlite:///{(data / 'liman_egitim_dev.db').as_posix()}"),
        host=env.get("LIMAN_HOST", "127.0.0.1"),
        port=int(env.get("LIMAN_PORT", "8780")),
        secure_cookie=env.get("LIMAN_SECURE_COOKIE", "false").lower() == "true",
        session_hours=int(env.get("LIMAN_SESSION_HOURS", "12")),
        idle_minutes=int(env.get("LIMAN_IDLE_MINUTES", "30")),
        allowed_hosts=tuple(h.strip() for h in env.get("LIMAN_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()),
        data_dir=data,
        media_dir=Path(env.get("LIMAN_MEDIA_DIR", data / "media")),
        dataset_dir=Path(env.get("LIMAN_DATASET_DIR", data / "datasets")),
        config_path=Path(env.get("LIMAN_CONFIG", ROOT / "configs" / "cameras.yaml")),
        saklama_gun=max(1, int(env.get("LIMAN_SAKLAMA_GUN", "30"))),
        egitim_topla=env.get("LIMAN_EGITIM_TOPLA", "0").lower() in ("1", "true"),
    )
