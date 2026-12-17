-- PostgreSQL şema TASLAĞI (Faz 3). Faz 1'de olaylar CSV'ye yazılıyor.

CREATE TABLE cameras (
    id            TEXT PRIMARY KEY,              -- 'kamera1'
    name          TEXT NOT NULL,
    stream_url    TEXT,
    entry_order   CHAR(2) NOT NULL CHECK (entry_order IN ('AB', 'BA')),
    line_a        JSONB NOT NULL,                -- [[x1,y1],[x2,y2]]
    line_b        JSONB NOT NULL,
    active        BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE users (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'operator', 'viewer'))
);

CREATE TYPE passage_status AS ENUM ('auto', 'verified', 'corrected', 'cancelled');

CREATE TABLE passages (
    id            BIGSERIAL PRIMARY KEY,
    camera_id     TEXT NOT NULL REFERENCES cameras(id),
    direction     TEXT NOT NULL CHECK (direction IN ('entry', 'exit')),
    vessel_class  TEXT NOT NULL,                 -- yat, tekne, bot, kano, jetski, diger, bilinmiyor
    confidence    REAL NOT NULL,
    occurred_at   TIMESTAMPTZ NOT NULL,
    snapshot_path TEXT,
    track_id      INTEGER,
    status        passage_status NOT NULL DEFAULT 'auto',
    corrected_by  INTEGER REFERENCES users(id),
    corrected_at  TIMESTAMPTZ
);
CREATE INDEX passages_occurred_at_idx ON passages (occurred_at);
CREATE INDEX passages_filter_idx ON passages (camera_id, direction, vessel_class, occurred_at);

CREATE TABLE camera_status_log (
    id            BIGSERIAL PRIMARY KEY,
    camera_id     TEXT NOT NULL REFERENCES cameras(id),
    status        TEXT NOT NULL CHECK (status IN ('online', 'offline', 'reconnecting')),
    changed_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Limandaki tahmini araç sayısının elle düzeltilmesi.
-- Tahmini doluluk = SUM(delta) + giriş sayısı - çıkış sayısı (iptal edilenler hariç).
CREATE TABLE occupancy_adjustments (
    id            SERIAL PRIMARY KEY,
    delta         INTEGER NOT NULL,              -- ilk kayıt: başlangıç sayımı
    reason        TEXT NOT NULL,
    user_id       INTEGER REFERENCES users(id),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
