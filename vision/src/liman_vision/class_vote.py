"""Bir izin türünü tüm karelerdeki tahminlerden belirler."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class ClassVote:
    """Güven ağırlıklı çoğunluk oylaması.

    Tür kararı tek kareye bağlı kalmaz: takip boyunca görülen her tahmin
    güven skoruyla oy verir.
    """

    scores: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def add(self, vessel_class: str, confidence: float) -> None:
        self.scores[vessel_class] += confidence
        self.counts[vessel_class] += 1

    def merge(self, other: "ClassVote") -> None:
        for k, v in other.scores.items():
            self.scores[k] += v
        for k, v in other.counts.items():
            self.counts[k] += v

    def result(self) -> tuple[str, float]:
        """(sınıf, güven) döndürür.

        Güven = kazanan sınıfın ortalama tespit güveni × oy payı.
        Hiç oy yoksa ("bilinmiyor", 0.0).
        """
        if not self.scores:
            return "bilinmiyor", 0.0
        total = sum(self.scores.values())
        winner = max(self.scores, key=self.scores.__getitem__)
        mean_conf = self.scores[winner] / self.counts[winner]
        share = self.scores[winner] / total
        return winner, round(mean_conf * share, 4)
