"""Sistem çıktısını elle hazırlanmış referans listesiyle karşılaştırır."""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Passage:
    camera_id: str
    timestamp: datetime
    direction: str
    vessel_class: str
    note: str = ""


@dataclass
class EvalResult:
    gt_count: int
    pred_count: int
    matched: list[tuple[Passage, Passage]] = field(default_factory=list)
    missed: list[Passage] = field(default_factory=list)
    false: list[Passage] = field(default_factory=list)

    @property
    def recall(self) -> float:
        """Geçiş yakalama oranı."""
        return len(self.matched) / self.gt_count if self.gt_count else 0.0

    @property
    def false_rate(self) -> float:
        """Yanlış / mükerrer kayıt oranı."""
        return len(self.false) / self.pred_count if self.pred_count else 0.0

    @property
    def direction_accuracy(self) -> float:
        if not self.matched:
            return 0.0
        return sum(g.direction == p.direction for g, p in self.matched) / len(self.matched)

    @property
    def class_accuracy(self) -> float:
        if not self.matched:
            return 0.0
        return sum(g.vessel_class == p.vessel_class for g, p in self.matched) / len(self.matched)

    def per_class(self) -> dict[str, tuple[int, int]]:
        """Referans sınıfı -> (doğru, toplam eşleşen)."""
        out: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for g, p in self.matched:
            out[g.vessel_class][1] += 1
            out[g.vessel_class][0] += g.vessel_class == p.vessel_class
        return {k: (v[0], v[1]) for k, v in sorted(out.items())}


def load_passages(path: str | Path) -> list[Passage]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if not r.get("camera_id"):
                continue
            rows.append(
                Passage(
                    camera_id=r["camera_id"].strip(),
                    timestamp=datetime.fromisoformat(r["timestamp"].strip()),
                    direction=r["direction"].strip(),
                    vessel_class=(r.get("vessel_class") or "").strip(),
                    note=(r.get("note") or "").strip(),
                )
            )
    return rows


def evaluate(gt: list[Passage], pred: list[Passage], tolerance_s: float = 10.0) -> EvalResult:
    """Kamera bazında, zaman farkı en küçük çiftlerden başlayarak birebir eşleştirir.

    Yön eşleştirmede dikkate alınmaz: yönü yanlış bulunan geçiş "kaçırılmış"
    değil, "yönü hatalı" sayılır.
    """
    result = EvalResult(gt_count=len(gt), pred_count=len(pred))

    pairs = []
    for i, g in enumerate(gt):
        for j, p in enumerate(pred):
            if g.camera_id != p.camera_id:
                continue
            dt = abs((g.timestamp - p.timestamp).total_seconds())
            if dt <= tolerance_s:
                pairs.append((dt, i, j))
    pairs.sort()

    used_g, used_p = set(), set()
    for _, i, j in pairs:
        if i in used_g or j in used_p:
            continue
        used_g.add(i)
        used_p.add(j)
        result.matched.append((gt[i], pred[j]))

    result.missed = [g for i, g in enumerate(gt) if i not in used_g]
    result.false = [p for j, p in enumerate(pred) if j not in used_p]
    result.matched.sort(key=lambda gp: gp[0].timestamp)
    return result


def format_report(r: EvalResult, tolerance_s: float) -> str:
    lines = [
        "# Değerlendirme raporu",
        "",
        f"Eşleştirme toleransı: ±{tolerance_s:g} sn",
        "",
        "| Ölçüt | Değer |",
        "| --- | --- |",
        f"| Referans geçiş sayısı | {r.gt_count} |",
        f"| Sistem kaydı sayısı | {r.pred_count} |",
        f"| Eşleşen | {len(r.matched)} |",
        f"| Geçiş yakalama oranı | %{r.recall * 100:.1f} |",
        f"| Yanlış / mükerrer kayıt oranı | %{r.false_rate * 100:.1f} |",
        f"| Yön doğruluğu | %{r.direction_accuracy * 100:.1f} |",
        f"| Sınıflandırma doğruluğu | %{r.class_accuracy * 100:.1f} |",
        "",
    ]
    per_class = r.per_class()
    if per_class:
        lines += ["## Sınıf bazında", "", "| Sınıf | Doğru / Eşleşen |", "| --- | --- |"]
        lines += [f"| {k} | {ok} / {n} |" for k, (ok, n) in per_class.items()]
        lines.append("")
    wrong_dir = [(g, p) for g, p in r.matched if g.direction != p.direction]
    for title, items in (
        ("Kaçırılan geçişler", [f"- {g.camera_id} {g.timestamp:%Y-%m-%d %H:%M:%S} {g.direction} {g.vessel_class} {g.note}" for g in r.missed]),
        ("Yanlış / mükerrer kayıtlar", [f"- {p.camera_id} {p.timestamp:%Y-%m-%d %H:%M:%S} {p.direction} {p.vessel_class}" for p in r.false]),
        ("Yönü hatalı", [f"- {g.camera_id} {g.timestamp:%H:%M:%S} referans={g.direction} sistem={p.direction}" for g, p in wrong_dir]),
    ):
        if items:
            lines += [f"## {title}", "", *items, ""]
    return "\n".join(lines)
