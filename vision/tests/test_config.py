from pathlib import Path

from liman_vision.config import load_config

ROOT = Path(__file__).resolve().parents[2]


def test_repo_config_loads():
    cfg = load_config(ROOT / "configs" / "cameras.yaml")
    assert [c.id for c in cfg.cameras] == ["kamera1", "kamera2"]
    cam = cfg.camera("kamera1")
    assert cam.entry_order in ("AB", "BA")
    assert cam.settings.hysteresis_px > 0
    assert cfg.class_map["boat"] == "bilinmiyor"
