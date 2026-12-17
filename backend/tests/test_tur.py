"""Tür sınıflandırıcı kırpım hazırlığı: kare dolgu ve modele göre seçim."""
import numpy as np

from liman_api import tur
from liman_api.export import square_pad


def test_square_pad_keeps_whole_crop():
    img = np.full((40, 260, 3), 7, np.uint8)   # uzun-ince (kano gibi)
    out = square_pad(img)
    assert out.shape == (260, 260, 3)
    y = (260 - 40) // 2
    assert (out[y:y + 40] == 7).all()           # kırpımın tamamı yerinde
    assert (out[:y] == 114).all() and (out[y + 40:] == 114).all()


def test_square_pad_already_square():
    img = np.zeros((50, 50, 3), np.uint8)
    assert (square_pad(img) == img).all()


def test_prepare_crop_follows_model_setting():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    box = (100, 500, 400, 540)
    plain = tur.prepare_crop(frame, box, square=False)
    sq = tur.prepare_crop(frame, box, square=True)
    assert plain.shape[0] != plain.shape[1]
    assert sq.shape[0] == sq.shape[1] == max(plain.shape[:2])


def test_crop_settings_defaults_without_metadata(monkeypatch):
    monkeypatch.setattr(tur, "type_model_info", lambda: None)
    assert tur.crop_settings() == (False, 224)
    monkeypatch.setattr(tur, "type_model_info", lambda: {"hazirlik": "kare", "imgsz": 224})
    assert tur.crop_settings() == (True, 224)
