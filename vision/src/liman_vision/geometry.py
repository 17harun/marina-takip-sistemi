"""Sanal çizgi geometrisi."""

from __future__ import annotations

import math

from .config import Point, Segment

BBox = tuple[float, float, float, float]  # x1, y1, x2, y2


def anchor_point(bbox: BBox, anchor: str) -> Point:
    x1, y1, x2, y2 = bbox
    cx = (x1 + x2) / 2
    if anchor == "bottom_center":
        return cx, y2
    return cx, (y1 + y2) / 2


def signed_distance(p: Point, line: Segment) -> float:
    """Noktanın çizgiye işaretli dik uzaklığı (piksel).

    İşaret, noktanın çizginin hangi yanında olduğunu gösterir.
    """
    (x1, y1), (x2, y2) = line
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length == 0:
        raise ValueError("Çizginin iki ucu aynı nokta olamaz")
    return (dx * (p[1] - y1) - dy * (p[0] - x1)) / length


def side_of(p: Point, line: Segment, band: float) -> int:
    """+1 / -1: çizginin bir yanı; 0: tolerans bandının içinde (karar yok)."""
    d = signed_distance(p, line)
    if d > band:
        return 1
    if d < -band:
        return -1
    return 0


def segment_param(p: Point, line: Segment) -> float:
    """Noktanın çizgi parçası üzerine izdüşümünün konumu: 0 = ilk uç, 1 = ikinci uç."""
    (x1, y1), (x2, y2) = line
    dx, dy = x2 - x1, y2 - y1
    return ((p[0] - x1) * dx + (p[1] - y1) * dy) / (dx * dx + dy * dy)


def point_in_polygon(p: Point, polygon: list[Point]) -> bool:
    x, y = p
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_cross:
                inside = not inside
    return inside


def distance(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])
