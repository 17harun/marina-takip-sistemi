"""Tüm listelerde ortak süzgeç: kamera, tür, yön, tarih-saat aralığı ve gün içi saat aralığı.

Panelin her ekranı (ana sayfa, kamera, sorular, etiketler, denetim kaydı) aynı
sorgu parametrelerini kullanır:
  kamera=<id>&kamera=<id>     birden çok kamera
  tur=<ad>&tur=<ad>           "bilinmiyor": türü belirlenmemiş; "arac_degil": araç olmadığı doğrulanmış
  yon=entry|exit
  baslangic, bitis            kameranın yerel saati; [baslangic, bitis)
  saat_bas, saat_bit          gün içi saat aralığı "SS" ya da "SS:DD", [bas, bit); bas > bit ise gece
                              yarısını aşar (ör. 19:00–07:00); bas = bit geçersizdir (422)
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from fastapi import HTTPException, Query
from sqlalchemy import and_, extract, or_

from .models import Passage


def _minute_of_day(raw: Optional[str], name: str, end: bool) -> Optional[int]:
    """"8", "08", "08:30" -> günün dakikası. Bitiş için 24 (ya da 24:00) gün sonu demektir."""
    if raw is None or raw == "":
        return None
    try:
        h, _, m = raw.partition(":")
        h, m = int(h), int(m or 0)
    except ValueError:
        h, m = -1, 0
    v = h * 60 + m
    if not (0 <= m < 60 and 0 <= v <= (1440 if end else 1439)):
        raise HTTPException(422, f"{name}: geçersiz saat ({raw})")
    return v


class Suzgec:
    def __init__(self, kamera: list[str] = Query(default=[]), tur: list[str] = Query(default=[]),
                 yon: Optional[Literal["entry", "exit"]] = None, baslangic: Optional[datetime] = None,
                 bitis: Optional[datetime] = None, saat_bas: Optional[str] = Query(None, max_length=5),
                 saat_bit: Optional[str] = Query(None, max_length=5)) -> None:
        self.kamera = [k for k in kamera if k][:20]
        self.tur = [t for t in tur if t][:30]
        self.yon = yon
        self.dk_bas = _minute_of_day(saat_bas, "saat_bas", end=False)
        self.dk_bit = _minute_of_day(saat_bit, "saat_bit", end=True)
        if self.dk_bas is not None and self.dk_bas == self.dk_bit:
            raise HTTPException(422, "Saat aralığının başlangıcı ve bitişi aynı olamaz")
        self.baslangic = baslangic.replace(tzinfo=None) if baslangic else None
        self.bitis = bitis.replace(tzinfo=None) if bitis else None
        if self.baslangic and self.bitis and self.bitis <= self.baslangic:
            raise HTTPException(422, "Bitiş tarihi başlangıçtan sonra olmalı")

    def time(self, q, col):
        """Tarih-saat ve gün içi saat koşulları (col: kameranın yerel saati). Saklama sınırından (30 gün)
        eski kayıt hiçbir listede ve sayıda görünmez."""
        from .saklama import floor_local

        q = q.where(col >= floor_local())
        if self.baslangic:
            q = q.where(col >= self.baslangic)
        if self.bitis:
            q = q.where(col < self.bitis)
        if self.dk_bas is not None or self.dk_bit is not None:
            m1, m2 = self.dk_bas or 0, 1440 if self.dk_bit is None else self.dk_bit
            mod = extract("hour", col) * 60 + extract("minute", col)
            q = q.where(and_(mod >= m1, mod < m2)) if m1 <= m2 else q.where(or_(mod >= m1, mod < m2))
        return q

    def cameras(self, q, col):
        return q.where(col.in_(self.kamera)) if self.kamera else q

    def passages(self, q, with_type: bool = True, with_dir: bool = True):
        q = self.cameras(q, Passage.camera_id)
        if with_dir and self.yon:
            q = q.where(Passage.direction == self.yon)
        if with_type and self.tur:
            vt, conds = [t for t in self.tur if t != "arac_degil"], []
            if vt:
                conds.append(and_(Passage.vessel_class.in_(vt), Passage.status != "arac_degil"))
            if "arac_degil" in self.tur:
                conds.append(Passage.status == "arac_degil")
            q = q.where(or_(*conds))
        return self.time(q, Passage.ts)

    def in_hours(self, ts: datetime) -> bool:
        """Python tarafında saat süzgeci (sorgu dışında süzülen satırlar için)."""
        if self.dk_bas is None and self.dk_bit is None:
            return True
        m1, m2, v = self.dk_bas or 0, 1440 if self.dk_bit is None else self.dk_bit, ts.hour * 60 + ts.minute
        return m1 <= v < m2 if m1 <= m2 else (v >= m1 or v < m2)
