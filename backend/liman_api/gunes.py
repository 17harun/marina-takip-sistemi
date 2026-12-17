"""Gün doğumu / batımı ve sivil alacakaranlık (NOAA güneş hesabı; internet gerekmez).

Doğruluk ±1–2 dk. Varsayılan konum İstanbul ve Türkiye saati (UTC+3, yaz saati yok);
`LIMAN_ENLEM`, `LIMAN_BOYLAM`, `LIMAN_UTC_FARK` ortam değişkenleriyle değiştirilebilir.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta

LAT = float(os.environ.get("LIMAN_ENLEM", "41.01"))
LON = float(os.environ.get("LIMAN_BOYLAM", "28.98"))
UTC_OFFSET_H = float(os.environ.get("LIMAN_UTC_FARK", "3"))

ZEN_SUN = 90.833     # güneşin üst kenarı ufukta (kırılma dahil)
ZEN_CIVIL = 96.0     # sivil alacakaranlık: güneş ufkun 6° altında


@dataclass(frozen=True)
class SunTimes:
    dawn: datetime      # sivil şafak
    sunrise: datetime
    sunset: datetime
    dusk: datetime      # sivil alacakaranlık sonu


def _minutes(d: date, zenith: float, lat: float, lon: float, tz_h: float) -> tuple[float, float]:
    """(doğuş, batış) yerel saatte gece yarısından itibaren dakika."""
    jd = d.toordinal() + 1721424.5 + 0.5 - tz_h / 24          # yerel öğlen civarı Jülyen günü
    jc = (jd - 2451545) / 36525
    l0 = (280.46646 + jc * (36000.76983 + jc * 0.0003032)) % 360
    m = 357.52911 + jc * (35999.05029 - 0.0001537 * jc)
    e = 0.016708634 - jc * (0.000042037 + 0.0000001267 * jc)
    rm = math.radians(m)
    c = (math.sin(rm) * (1.914602 - jc * (0.004817 + 0.000014 * jc)) + math.sin(2 * rm) * (0.019993 - 0.000101 * jc)
         + math.sin(3 * rm) * 0.000289)
    app = l0 + c - 0.00569 - 0.00478 * math.sin(math.radians(125.04 - 1934.136 * jc))
    obl = 23 + (26 + (21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))) / 60) / 60
    obl += 0.00256 * math.cos(math.radians(125.04 - 1934.136 * jc))
    dec = math.asin(math.sin(math.radians(obl)) * math.sin(math.radians(app)))
    y = math.tan(math.radians(obl / 2)) ** 2
    rl = math.radians(l0)
    eq = 4 * math.degrees(y * math.sin(2 * rl) - 2 * e * math.sin(rm) + 4 * e * y * math.sin(rm) * math.cos(2 * rl)
                          - 0.5 * y * y * math.sin(4 * rl) - 1.25 * e * e * math.sin(2 * rm))
    la = math.radians(lat)
    cos_ha = math.cos(math.radians(zenith)) / (math.cos(la) * math.cos(dec)) - math.tan(la) * math.tan(dec)
    ha = math.degrees(math.acos(max(-1.0, min(1.0, cos_ha))))
    noon = 720 - 4 * lon - eq + tz_h * 60
    return noon - 4 * ha, noon + 4 * ha


def sun_times(d: date, lat: float = LAT, lon: float = LON, tz_h: float = UTC_OFFSET_H) -> SunTimes:
    base = datetime(d.year, d.month, d.day)
    at = lambda mins: base + timedelta(minutes=round(mins, 1))  # noqa: E731
    r, s = _minutes(d, ZEN_SUN, lat, lon, tz_h)
    dw, dk = _minutes(d, ZEN_CIVIL, lat, lon, tz_h)
    return SunTimes(at(dw), at(r), at(s), at(dk))
