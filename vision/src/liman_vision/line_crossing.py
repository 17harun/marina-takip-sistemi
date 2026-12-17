"""İki sanal çizgiyle giriş-çıkış belirleme (durum makinesi).

Her takip numarası (iz) için:

    BOŞTA --(A veya B geçildi)--> BEKLİYOR(ilk çizgi)
    BEKLİYOR(A) --(B geçildi)--> OLAY (A->B) --> BOŞTA
    BEKLİYOR(A) --(A tekrar geçildi = geri manevra)--> BOŞTA (iptal)
    BEKLİYOR(*) --(zaman aşımı)--> BOŞTA (belirsiz)

Sahadaki sorunlar için ek kurallar:
- Tolerans bandı (histerezis): nokta çizgi üzerinde titrerse geçiş sayılmaz.
- Çizgiler sonsuz değil, parçadır: uzantısından geçen hareket sayılmaz.
- Aynı karede iki çizgi birden geçilirse sıra, hareket doğrusu üzerindeki
  kesişim konumuna göre belirlenir.
- Takip numarası değişirse (ByteTrack ID kaybı), yakın zamanda ve yakın
  konumda kaybolan izin bekleyen geçişi yeni ize aktarılır.
- Bir olaydan sonra aynı iz, bekleme süresi dolmadan yeni olay üretmez.
- Çok kısa izler (yansıma, dalga) olay üretmez.
- İz birleştirme: ilk çizgiyi geçip çizgilerin arasında kaybolan iz bir süre
  "yetim" olarak saklanır. Çizgilerin arasında (çizgi parçalarının boyu içinde)
  doğan yeni bir iz ikinci çizgiyi geçerse yetimle eşleştirilir. Kısa süreli
  devirden farkı: süre ve uzaklık sınırı yerine konum mantığı kullanır.
- Aynı tekneye düşen iki kutu (iki ayrı iz) aynı yönde, birkaç saniye içinde ve
  üst üste binen kutularla olay üretirse yalnızca ilki sayılır.
- Görülmeyen çizgi geçişi (gece, yansıma): tekne bir çizgiyi tespit edilmeden geçebilir.
  * Doğan iz: çizgilerin arasında, diğer çizgiye infer_born_px kadar yakın doğan
    ve hiçbir çizgiyi geçmemiş iz ikinci çizgiyi geçerse görülmeyen ilk çizgi
    geçilmiş sayılır.
  * Kayıp iz: ilk çizgiyi geçmiş iz, ikinci çizgiye infer_lost_px kadar yakında
    ve ona doğru ilerlerken kaybolur, devralınmazsa ikinci çizgi geçilmiş sayılır.
    Olay iz silinirken (handover_window_s sonra) üretilir; saati ve kutusu izin
    son görüldüğü andır (PassageEvent.t geçmişte kalır).
  İkisi de kontrol için işaretlenir (stitched, inferred). 0 = kapalı.
  (16.12.2026: gece kıyıdaki kaya yanlış devralmayla bu geçişleri tesadüfen
  tamamlıyordu; kaya kör bölgeye alınınca geçişler kaçmasın diye.)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .class_vote import ClassVote
from .config import CameraConfig, Point
from .geometry import BBox, anchor_point, distance, point_in_polygon, segment_param, side_of, signed_distance


HIST_LEN = 6  # hareket yönü için saklanan son gözlem sayısı (3 kare/sn'de 2 sn)
INFER_MIN_APPROACH_PX = 10.0  # kayıp iz: son gözlemlerde çizgiye en az bu kadar yaklaşmış olmalı (titreme değil)


@dataclass(frozen=True)
class Detection:
    track_id: int
    bbox: BBox
    vessel_class: str
    confidence: float


@dataclass(frozen=True)
class PassageEvent:
    camera_id: str
    track_id: int
    direction: str  # "entry" | "exit"
    vessel_class: str
    confidence: float
    t: float  # saniye (videonun başından ya da epoch)
    bbox: BBox
    stitched: bool = False  # iki iz birleştirilerek tamamlandı (doğrulama için öncelikli)
    inferred: str = ""  # "" | "dogan_iz" | "kayip_iz": bir çizgi geçişi görülmedi, çıkarıldı (stitched de True)


@dataclass
class _TrackState:
    track_id: int
    first_seen: float
    last_seen: float
    last_point: Point
    last_bbox: BBox
    first_point: Point = (0.0, 0.0)
    frames: int = 0
    side_a: Optional[int] = None
    side_b: Optional[int] = None
    pending: Optional[str] = None  # "A" | "B"
    pending_t: float = 0.0
    last_event_t: Optional[float] = None
    stitched: bool = False
    votes: ClassVote = field(default_factory=ClassVote)
    hist: list = field(default_factory=list)  # son gözlemler [(t, nokta)], hareket yönü için
    inferred: str = ""  # bekleyen geçiş çıkarımla mı başladı ("dogan_iz")
    born_checked: bool = False  # doğan iz kuralı bu iz için bir kez denenir


@dataclass
class CrossingStats:
    events: int = 0
    reversals: int = 0  # ilk çizgiden geri dönüş
    timeouts: int = 0  # ikinci çizgi hiç geçilmedi
    lost_with_pending: int = 0  # iz kayboldu, bekleyen geçiş devralınmadı
    handovers: int = 0  # bekleyen geçiş yeni ID'ye aktarıldı
    suppressed_cooldown: int = 0
    suppressed_short_track: int = 0
    suppressed_duplicate: int = 0
    stitched: int = 0  # yetim izle birleştirilerek tamamlanan geçiş
    inferred_born: int = 0  # doğan iz: görülmeyen ilk çizgi geçişi çıkarıldı
    inferred_lost: int = 0  # kayıp iz: görülmeyen ikinci çizgi geçişi çıkarıldı


def drop_blind(dets, zones, anchor: str = "bottom_center"):
    """Kör bölgedeki tespitleri atar (dets: N x 6 [x1, y1, x2, y2, güven, sınıf]).
    Takipçi bu alanları hiç görmez; iskelede kıpırdayan tekneler iz oluşturmaz."""
    if not zones or len(dets) == 0:
        return dets
    keep = [not any(point_in_polygon(anchor_point(tuple(d[:4]), anchor), z) for z in zones) for d in dets]
    return dets[keep]


class LineCrossingCounter:
    def __init__(self, camera: CameraConfig) -> None:
        self.camera = camera
        self.s = camera.settings
        self._tracks: dict[int, _TrackState] = {}
        self.stats = CrossingStats()
        self._recent: list[PassageEvent] = []
        self._latest_t = float("-inf")
        self._orphans: list[_TrackState] = []
        a, b = camera.line_a, camera.line_b
        mid = lambda seg: ((seg[0][0] + seg[1][0]) / 2, (seg[0][1] + seg[1][1]) / 2)  # noqa: E731
        # Çizgilerin arasındaki bölge: A'ya göre B'nin tarafı, B'ye göre A'nın tarafı.
        self._between_sign = (signed_distance(mid(b), a) > 0, signed_distance(mid(a), b) > 0)

    # ------------------------------------------------------------------ public

    def update(self, t: float, detections: list[Detection]) -> list[PassageEvent]:
        """Bir karedeki tespitleri işler, tamamlanan geçişleri döndürür."""
        events: list[PassageEvent] = []

        valid = [d for d in detections if d.confidence >= self.s.min_confidence and not self._ignored(d)]
        # Önce bilinen izler, sonra yeniler: devralma adayları bu karede
        # görülmemiş izlerden seçilir.
        known = [d for d in valid if d.track_id in self._tracks]
        new = [d for d in valid if d.track_id not in self._tracks]

        for det in known:
            events.extend(self._observe(self._tracks[det.track_id], det, t))
        for det in new:
            state = self._create(det, t)
            events.extend(self._observe(state, det, t))

        events.extend(self._expire(t))   # kayıp iz çıkarımı: olayın t'si izin son görüldüğü an
        events = [e for e in events if not self._is_duplicate(e)]
        self.stats.events += len(events)
        return events

    @property
    def active_tracks(self) -> int:
        return len(self._tracks)

    # ----------------------------------------------------------------- private

    def _is_duplicate(self, ev: PassageEvent) -> bool:
        # Kayıp iz olayının saati geçmişte kalır (izin son görüldüğü an): olaylar saat
        # sırasıyla gelmeyebilir, bu yüzden farklar mutlak alınır ve eskiler en yeni
        # olaya göre temizlenir.
        w, wi = self.s.duplicate_window_s, self.s.infer_duplicate_window_s
        self._latest_t = max(self._latest_t, ev.t)
        self._recent = [e for e in self._recent if self._latest_t - e.t <= max(w, wi)]
        for e in self._recent:
            if e.direction != ev.direction or e.track_id == ev.track_id:
                continue
            dt = abs(ev.t - e.t)
            same_box = dt <= w and _overlap(e.bbox, ev.bbox) >= self.s.duplicate_overlap
            # Çıkarımlı olayın kutusu/saati gerçek geçişten kayabilir: örtüşme aranmaz.
            inferred_twin = wi > 0 and (ev.inferred or e.inferred) and dt <= wi
            if same_box or inferred_twin:
                self.stats.suppressed_duplicate += 1
                return True
        self._recent.append(ev)
        return False

    def _ignored(self, det: Detection) -> bool:
        if not self.camera.ignore_zones:
            return False
        p = anchor_point(det.bbox, self.s.anchor)
        return any(point_in_polygon(p, zone) for zone in self.camera.ignore_zones)

    def _create(self, det: Detection, t: float) -> _TrackState:
        p = anchor_point(det.bbox, self.s.anchor)
        state = _TrackState(track_id=det.track_id, first_seen=t, last_seen=t, last_point=p, last_bbox=det.bbox,
                            first_point=p)

        donor = self._find_handover_donor(p, t)
        if donor is not None:
            del self._tracks[donor.track_id]
            state.first_seen = donor.first_seen
            state.first_point = donor.first_point
            state.frames = donor.frames
            state.side_a, state.side_b = donor.side_a, donor.side_b
            state.pending, state.pending_t = donor.pending, donor.pending_t
            state.last_event_t = donor.last_event_t
            state.last_point = donor.last_point
            state.votes.merge(donor.votes)
            state.hist = list(donor.hist)
            state.inferred, state.born_checked = donor.inferred, donor.born_checked
            if donor.pending is not None:
                self.stats.handovers += 1

        self._tracks[det.track_id] = state
        return state

    def _find_handover_donor(self, p: Point, t: float) -> Optional[_TrackState]:
        best: Optional[_TrackState] = None
        best_dist = self.s.handover_max_dist_px
        for st in self._tracks.values():
            if st.last_seen >= t:  # bu karede zaten görüldü
                continue
            if t - st.last_seen > self.s.handover_window_s:
                continue
            d = distance(st.last_point, p)
            if d <= best_dist:
                best, best_dist = st, d
        return best

    def _observe(self, st: _TrackState, det: Detection, t: float) -> list[PassageEvent]:
        p = anchor_point(det.bbox, self.s.anchor)
        prev_p = st.last_point
        st.frames += 1
        st.votes.add(det.vessel_class, det.confidence)

        crossings: list[tuple[float, str]] = []  # (hareket üzerindeki konum 0..1, çizgi)
        for name, line in (("A", self.camera.line_a), ("B", self.camera.line_b)):
            new_side = side_of(p, line, self.s.hysteresis_px)
            if new_side == 0:
                continue  # bant içinde: karar yok, önceki yan korunur
            old_side = st.side_a if name == "A" else st.side_b
            if old_side is not None and old_side != new_side:
                frac = _crossing_fraction(prev_p, p, line)
                cross_pt = (prev_p[0] + frac * (p[0] - prev_p[0]), prev_p[1] + frac * (p[1] - prev_p[1]))
                # Yalnızca çizgi parçasının iki ucu arasından geçiş sayılır;
                # uzantısından geçen (örn. iskeleye yanaşan) tekne sayılmaz.
                if 0.0 <= segment_param(cross_pt, line) <= 1.0:
                    crossings.append((frac, name))
            if name == "A":
                st.side_a = new_side
            else:
                st.side_b = new_side

        events = []
        for _, name in sorted(crossings):
            ev = self._on_cross(st, name, t, det.bbox)
            if ev is not None:
                events.append(ev)

        st.last_seen = t
        st.last_point = p
        st.last_bbox = det.bbox
        st.hist.append((t, p))
        del st.hist[:-HIST_LEN]
        return events

    def _on_cross(self, st: _TrackState, line: str, t: float, bbox: BBox) -> Optional[PassageEvent]:
        first_cross, st.born_checked = not st.born_checked, True
        if st.pending is None:
            orphan = self._find_orphan(st, line, t)
            if orphan is None:
                other = "B" if line == "A" else "A"
                if first_cross and self._born_near(st.first_point, other):
                    # Doğan iz: tekne diğer çizgiyi görülmeden geçmiş, ilk kez çizgilerin arasında görüldü.
                    st.pending, st.pending_t = other, st.first_seen
                    st.inferred, st.stitched = "dogan_iz", True
                else:
                    st.pending, st.pending_t = line, t
                    return None
            else:
                # Bu iz, ilk çizgiyi başka numarayla geçmiş ve arada kaybolmuş teknenin devamı.
                self._orphans.remove(orphan)
                self.stats.stitched += 1
                st.votes.merge(orphan.votes)
                st.frames += orphan.frames
                st.pending, st.pending_t = orphan.pending, orphan.pending_t
                st.stitched = True
        if st.pending == line:
            # Aynı çizgiden geri dönüldü: geri manevra, olay yok.
            st.pending = None
            st.inferred = ""
            self.stats.reversals += 1
            return None

        order = st.pending + line
        st.pending = None
        return self._emit(st, order, t, bbox)

    def _emit(self, st: _TrackState, order: str, t: float, bbox: BBox, inferred: str = "") -> Optional[PassageEvent]:
        inferred = inferred or st.inferred
        st.inferred = ""
        if st.frames < self.s.min_track_frames:
            self.stats.suppressed_short_track += 1
            return None
        if st.last_event_t is not None and t - st.last_event_t < self.s.event_cooldown_s:
            self.stats.suppressed_cooldown += 1
            return None

        st.last_event_t = t
        stitched, st.stitched = st.stitched or bool(inferred), False
        if inferred == "dogan_iz":
            self.stats.inferred_born += 1
        elif inferred == "kayip_iz":
            self.stats.inferred_lost += 1
        vessel_class, conf = st.votes.result()
        return PassageEvent(
            camera_id=self.camera.id,
            track_id=st.track_id,
            direction="entry" if order == self.camera.entry_order else "exit",
            vessel_class=vessel_class,
            confidence=conf,
            t=t,
            bbox=bbox,
            stitched=stitched,
            inferred=inferred,
        )

    def _line(self, name: str):
        return self.camera.line_a if name == "A" else self.camera.line_b

    def _near_line(self, p: Point, name: str, max_px: float) -> bool:
        """Nokta çizgilerin arasında, `name` çizgisinin parça boyu içinde ve ona en fazla max_px uzakta mı?"""
        line = self._line(name)
        return (max_px > 0 and self._between(p) and 0.0 <= segment_param(p, line) <= 1.0
                and abs(signed_distance(p, line)) <= max_px)

    def _born_near(self, p: Point, other: str) -> bool:
        return self._near_line(p, other, self.s.infer_born_px)

    def _infer_lost(self, st: _TrackState) -> Optional[PassageEvent]:
        """Kayıp iz: ilk çizgiyi geçmiş iz ikinci çizgiye yakında ve ona doğru ilerlerken kayboldu."""
        if st.pending is None:
            return None
        other = "B" if st.pending == "A" else "A"
        if not self._near_line(st.last_point, other, self.s.infer_lost_px) or len(st.hist) < 2:
            return None
        line = self._line(other)
        (t0, p0), (t1, p1) = st.hist[0], st.hist[-1]
        approach = abs(signed_distance(p0, line)) - abs(signed_distance(p1, line))
        if t1 <= t0 or approach < INFER_MIN_APPROACH_PX or approach / (t1 - t0) < self.s.infer_min_speed:
            return None
        order = st.pending + other
        st.pending = None
        return self._emit(st, order, st.last_seen, st.last_bbox, inferred="kayip_iz")

    def _between(self, p: Point) -> bool:
        """Nokta iki çizginin arasında ve çizgi parçalarının boyu içinde mi?"""
        a, b = self.camera.line_a, self.camera.line_b
        if (signed_distance(p, a) > 0, signed_distance(p, b) > 0) != self._between_sign:
            return False
        return -0.05 <= segment_param(p, a) <= 1.05 or -0.05 <= segment_param(p, b) <= 1.05

    def _find_orphan(self, st: _TrackState, line: str, t: float) -> Optional[_TrackState]:
        if self.s.stitch_window_s <= 0 or not self._orphans or not self._between(st.first_point):
            return None
        other = "B" if line == "A" else "A"
        best = None
        for o in self._orphans:
            if o.pending == other and o.last_seen <= st.first_seen and t - o.last_seen <= self.s.stitch_window_s:
                if best is None or o.last_seen > best.last_seen:
                    best = o
        return best

    def _expire(self, t: float) -> list[PassageEvent]:
        events: list[PassageEvent] = []
        self._orphans = [o for o in self._orphans if t - o.last_seen <= self.s.stitch_window_s]
        for st in list(self._tracks.values()):
            if st.pending is not None and t - st.pending_t > self.s.pending_timeout_s:
                st.pending = None
                st.inferred = ""
                self.stats.timeouts += 1
            if t - st.last_seen > self.s.handover_window_s:
                if st.pending is not None:
                    ev = self._infer_lost(st)   # çıkarım yapılırsa pending boşalır (olay bastırılsa da)
                    if ev is not None:
                        events.append(ev)
                    elif st.pending is not None:
                        self.stats.lost_with_pending += 1
                        if self.s.stitch_window_s > 0 and self._between(st.last_point):
                            self._orphans.append(st)
                del self._tracks[st.track_id]
        return events


def _crossing_fraction(p0: Point, p1: Point, line) -> float:
    """p0->p1 hareketinin çizgiyi hangi oranda (0..1) kestiği."""
    d0 = signed_distance(p0, line)
    d1 = signed_distance(p1, line)
    if d0 == d1:
        return 0.5
    return max(0.0, min(1.0, d0 / (d0 - d1)))


def _overlap(a: BBox, b: BBox) -> float:
    """Kesişim alanı / küçük kutunun alanı (biri diğerinin içindeyse 1)."""
    iw = min(a[2], b[2]) - max(a[0], b[0])
    ih = min(a[3], b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return iw * ih / small if small > 0 else 0.0
