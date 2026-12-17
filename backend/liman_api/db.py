"""Veritabanı bağlantıları ve ilk kurulum."""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .models import Camera, LabelClass, OpsBase, TrainBase
from .settings import Settings, get_settings

# Arayüzdeki soru seçenekleri bu tablodan gelir; liste kesinleşince buradan değişir.
DEFAULT_CLASSES = [
    ("yelkenli", "Yelkenli", "arac", "1"), ("motoryat", "Motoryat", "arac", "2"),
    ("sisme_bot", "Şişme bot", "arac", "3"), ("surat_teknesi", "Sürat teknesi", "arac", "4"),
    ("kano_sup", "Kano / SUP", "arac", "5"), ("jetski", "Jetski", "arac", "6"),
    ("balikci_tur", "Balıkçı / tur", "arac", "7"), ("diger_tekne", "Diğer tekne", "arac", "8"),
    ("kus_hayvan", "Kuş / hayvan", "arac_degil", "q"), ("yansima_dalga", "Yansıma / dalga", "arac_degil", "w"),
    ("sabit_nesne", "Sabit nesne", "arac_degil", "e"), ("kisi", "Kişi / yüzen", "arac_degil", "r"),
]


def _make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        eng = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(eng, "connect")
        def _pragmas(conn, _):  # pragma: no cover - bağlantı ayarı
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")  # okuma ve yazma aynı anda
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()
        return eng
    return create_engine(url, pool_size=10, max_overflow=10, pool_pre_ping=True, pool_recycle=1800)


def _add_missing_columns(engine: Engine, base) -> None:
    """Basit şema güncellemesi: modele sonradan eklenen sütunları mevcut tablolara ekler.
    Veri silmez, sütun değiştirmez; yalnızca eksik sütunu varsayılan değeriyle ekler."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        for table in base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = col.type.compile(dialect=engine.dialect)
                default = ""
                if col.default is not None and getattr(col.default, "is_scalar", False):
                    v = col.default.arg
                    default = f" DEFAULT {'TRUE' if v is True else 'FALSE' if v is False else repr(v)}"
                    if engine.dialect.name == "sqlite" and isinstance(v, bool):
                        default = f" DEFAULT {int(v)}"
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}{default}'))
            # Modelde sonradan boş bırakılabilir yapılan sütunlar (yalnızca PostgreSQL; SQLite geliştirme içindir).
            if engine.dialect.name == "postgresql":
                cols = {c["name"]: c for c in insp.get_columns(table.name)}
                for col in table.columns:
                    c = cols.get(col.name)
                    if c is not None and col.nullable and not col.primary_key and not c["nullable"]:
                        conn.execute(text(f'ALTER TABLE "{table.name}" ALTER COLUMN "{col.name}" DROP NOT NULL'))


class Databases:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.ops_engine = _make_engine(settings.db_url)
        self.train_engine = _make_engine(settings.train_db_url)
        self.Ops = sessionmaker(self.ops_engine, expire_on_commit=False)
        self.Train = sessionmaker(self.train_engine, expire_on_commit=False)

    def create_all(self) -> None:
        OpsBase.metadata.create_all(self.ops_engine)
        TrainBase.metadata.create_all(self.train_engine)
        _add_missing_columns(self.ops_engine, OpsBase)
        _add_missing_columns(self.train_engine, TrainBase)
        with self.Train() as s:
            have = {c.name for c in s.scalars(select(LabelClass))}
            for i, (name, title, kind, key) in enumerate(DEFAULT_CLASSES):
                if name not in have:
                    s.add(LabelClass(name=name, title=title, kind=kind, key=key, order=i))
            s.commit()
            # Eğitim kotası: ayar satırı ilk kurulurken o ana kadarki kareler korunan olarak işaretlenir.
            from .egitim_kota import quota

            quota(s)
            s.commit()

    def seed_cameras_from_config(self) -> int:
        """Kamera tablosu boşsa configs/cameras.yaml'dan doldurur. Sonrasında çizgiler arayüzden yönetilir."""
        from liman_vision.config import load_config

        with self.Ops() as s:
            if s.scalar(select(Camera.id).limit(1)):
                return 0
            cfg = load_config(self.settings.config_path)
            for c in cfg.cameras:
                s.add(Camera(id=c.id, name=c.name, source=c.source, entry_order=c.entry_order,
                             line_a=[list(p) for p in c.line_a], line_b=[list(p) for p in c.line_b],
                             roi=list(c.roi) if c.roi else None,
                             ignore_zones=[[list(p) for p in z] for z in c.ignore_zones],
                             recording_start=c.recording_start, updated_by="kurulum"))
            s.commit()
            return len(cfg.cameras)

    @contextmanager
    def ops(self) -> Iterator[Session]:
        with self.Ops() as s:
            yield s

    @contextmanager
    def train(self) -> Iterator[Session]:
        with self.Train() as s:
            yield s


@lru_cache
def get_databases() -> Databases:
    return Databases(get_settings())
