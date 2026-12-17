"""Veritabanı tabloları.

İki ayrı veritabanı vardır:

1. İşletim (OpsBase): sistemin asıl işi. Geçişler, kameralar ve çizgi ayarları,
   kullanıcılar, oturumlar, kamera durumu, denetim kaydı.
2. Eğitim (TrainBase): makine öğrenmesi verisi. Çizimsiz görüntüler, kutular,
   etiketler, her kullanıcı cevabı ve dışa aktarılan veri seti sürümleri.

İki veritabanı arasında yabancı anahtar yoktur; eğitim görüntüsü hangi geçişten
geldiğini `source_passage_id` ile (mantıksal bağlantı) tutar. Böylece eğitim verisi
ayrı yedeklenip başka bir makineye taşınabilir.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, SmallInteger, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class OpsBase(DeclarativeBase):
    pass


class TrainBase(DeclarativeBase):
    pass


# =========================================================== işletim veritabanı

ROLES = ("yonetici", "veri_sorumlusu", "operator", "gozetmen", "izleyici")  # izinler: security.ROLE_PERMS


class User(OpsBase):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    full_name: Mapped[str] = mapped_column(String(128), default="")
    role: Mapped[str] = mapped_column(String(16))  # eski rol; yeni kullanıcılarda "ozel" (izinler permissions'da)
    # Kullanıcının izinleri (security.PERM_INFO kodları). None: eski kullanıcı, izinler rolden çıkarılır.
    permissions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Geçici/varsayılan parola: ilk girişte değiştirilmeden hiçbir ekran açılmaz.
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    # Son girişte kullanılan parola kurala uymuyorsa (ör. varsayılan "admin"): arayüzde uyarı gösterilir.
    weak_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(OpsBase):
    """Sunucu taraflı oturum. Çerezde rastgele anahtar, burada yalnızca özeti tutulur."""
    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # hareketsizlik zaman aşımı
    ip: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(255), default="")
    user: Mapped[User] = relationship()


class Camera(OpsBase):
    """Kamera ve çizgi ayarları. Çizgiler için tek doğru kaynak burasıdır; pipeline da
    buradan okur. İlk kurulumda configs/cameras.yaml'dan doldurulur."""
    __tablename__ = "cameras"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    location: Mapped[str] = mapped_column(String(128), default="")  # konum açıklaması (ör. "Mendirek yat girişi")
    source: Mapped[str] = mapped_column(String(512))  # dosya yolu, rtsp:// ya da luxriot://<kanal>
    entry_order: Mapped[str] = mapped_column(String(2), default="AB")
    line_a: Mapped[list] = mapped_column(JSON)  # [[x1, y1], [x2, y2]] tam kare pikseli
    line_b: Mapped[list] = mapped_column(JSON)
    roi: Mapped[list | None] = mapped_column(JSON)
    ignore_zones: Mapped[list] = mapped_column(JSON, default=list)
    frame_width: Mapped[int] = mapped_column(Integer, default=1920)
    frame_height: Mapped[int] = mapped_column(Integer, default=1080)
    recording_start: Mapped[datetime | None] = mapped_column(DateTime)  # kayıtlı video için yerel saat
    # Kayıt cihazı saati - bizim saat (sn). Etiketler saatle eşleştiği için kare istenirken eklenir.
    clock_offset_s: Mapped[float] = mapped_column(Float, default=0.0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_by: Mapped[str] = mapped_column(String(64), default="")


class CameraLineHistory(OpsBase):
    """Her çizgi değişikliği saklanır: hangi geçiş hangi çizgilerle sayıldı izlenebilir."""
    __tablename__ = "camera_line_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"), index=True)
    line_a: Mapped[list] = mapped_column(JSON)
    line_b: Mapped[list] = mapped_column(JSON)
    entry_order: Mapped[str] = mapped_column(String(2))
    changed_by: Mapped[str] = mapped_column(String(64))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ProcessingRun(OpsBase):
    """Bir pipeline çalıştırması: hangi model ve ayarlarla işlendiği."""
    __tablename__ = "processing_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"), index=True)
    source: Mapped[str] = mapped_column(String(512))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model: Mapped[str] = mapped_column(String(255), default="")
    settings: Mapped[dict] = mapped_column(JSON, default=dict)  # takip ve sayım ayarları
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(255), default="")


# Geçiş durumu
# sayim_disi: kullanıcı sayımdan çıkardı (ör. görüntüsü bozuk diye silinen kayıt); kayıt durur, sayılmaz.
STATUS = ("otomatik", "soru", "dogrulandi", "arac_degil", "elle", "sayim_disi")


class Passage(OpsBase):
    __tablename__ = "passages"
    id: Mapped[int] = mapped_column(primary_key=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("processing_runs.id"))
    ts: Mapped[datetime] = mapped_column(DateTime)  # geçiş anı, kameranın yerel saati
    direction: Mapped[str] = mapped_column(String(8))  # entry | exit (geçerli değer)
    system_direction: Mapped[str] = mapped_column(String(8))  # sistemin ilk kararı
    system_class: Mapped[str] = mapped_column(String(32), default="bilinmiyor")  # sistemin önerisi (tür modeli)
    system_class_conf: Mapped[float | None] = mapped_column(Float)  # önerinin güveni (tür modeli yoksa boş)
    vessel_class: Mapped[str] = mapped_column(String(32), default="bilinmiyor")  # geçerli tür
    confidence: Mapped[float | None] = mapped_column(Float)
    track_id: Mapped[int | None] = mapped_column(Integer)
    x1: Mapped[float | None] = mapped_column(Float)
    y1: Mapped[float | None] = mapped_column(Float)
    x2: Mapped[float | None] = mapped_column(Float)
    y2: Mapped[float | None] = mapped_column(Float)
    stitched: Mapped[bool] = mapped_column(Boolean, default=False)
    frame_path: Mapped[str | None] = mapped_column(String(512))  # çizimsiz tam kare (media_dir'e göre)
    crop_path: Mapped[str | None] = mapped_column(String(512))  # soru kartı için kırpılmış görüntü
    status: Mapped[str] = mapped_column(String(16), default="otomatik")
    box_wrong: Mapped[bool] = mapped_column(Boolean, default=False)
    # Kullanıcı görüntüyü bozuk diye sildi: kare gösterilmez, eğitim için yeniden alınmaz. Geçiş sayımda kalır.
    image_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_by: Mapped[str | None] = mapped_column(String(64))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    __table_args__ = (
        Index("ix_passages_camera_ts", "camera_id", "ts"),  # zaman şeridi ve liste
        Index("ix_passages_status_ts", "status", "ts"),  # soru kuyruğu
        Index("ix_passages_ts", "ts"),  # günlük özet
    )


class TrackPoint(OpsBase):
    """İz kutusu: bir teknenin belli bir andaki çerçevesi (saniyede ~5). Görüntü değil, etikettir;
    izleme ekranında kayıt cihazından gelen videonun üzerine çizilir."""
    __tablename__ = "track_points"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("processing_runs.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime)  # kameranın yerel saati, ms
    track_id: Mapped[int] = mapped_column(Integer)
    x1: Mapped[int] = mapped_column(SmallInteger)
    y1: Mapped[int] = mapped_column(SmallInteger)
    x2: Mapped[int] = mapped_column(SmallInteger)
    y2: Mapped[int] = mapped_column(SmallInteger)
    confidence: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (Index("ix_track_points_camera_ts", "camera_id", "ts"),)


class CameraStatus(OpsBase):
    """Kamera durum değişimleri: çalışıyor / görüntü yok / bozuk. Kopuk süre sayım dışıdır."""
    __tablename__ = "camera_status_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    status: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str] = mapped_column(String(255), default="")
    __table_args__ = (Index("ix_camstatus_camera_ts", "camera_id", "ts"),)


class LiveCounting(OpsBase):
    """Canlı sayım servisinin kamera başına durumu. Panel `enabled` ile açar/kapatır; servis
    (liman-api canli-sayim) bunu okur ve birkaç saniyede bir kalp atışı yazar."""
    __tablename__ = "live_counting"
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="kapalı")  # kapalı | bağlanıyor | canlı | hata
    detail: Mapped[str] = mapped_column(String(255), default="")
    fps: Mapped[float] = mapped_column(Float, default=0.0)            # gerçekleşen işleme hızı
    target_fps: Mapped[float] = mapped_column(Float, default=0.0)
    run_id: Mapped[int | None] = mapped_column(Integer)
    events: Mapped[int] = mapped_column(Integer, default=0)            # bu çalışmada sayılan geçiş
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime)  # kameranın yerel saati
    changed_by: Mapped[str] = mapped_column(String(64), default="")


class DailySummary(OpsBase):
    """Günlük sayım özeti: kamera, yön ve tür başına sayılan geçiş. Geçişler saklama süresi (30 gün,
    saklama.py) dolunca silinir; o günün sayıları bu tabloda kalır. Kameranın yerel günü."""
    __tablename__ = "gunluk_ozet"
    tarih: Mapped[date] = mapped_column(Date, primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    direction: Mapped[str] = mapped_column(String(8), primary_key=True)
    vessel_class: Mapped[str] = mapped_column(String(32), primary_key=True)
    adet: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class AuditLog(OpsBase):
    """Kim, ne zaman, neyi değiştirdi."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    username: Mapped[str] = mapped_column(String(64), default="")
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(32), default="")
    entity_id: Mapped[str] = mapped_column(String(64), default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")


# ============================================================ eğitim veritabanı


class LabelClass(TrainBase):
    """Etiket sınıfları: araç türleri (kind=arac) ve araç olmayanlar (kind=arac_degil)."""
    __tablename__ = "label_classes"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    title: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # arac | arac_degil
    key: Mapped[str] = mapped_column(String(4), default="")  # arayüz kısayolu
    order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class TrainImage(TrainBase):
    """Çizimsiz tam kare. Aynı görüntü iki kez eklenmez (sha256)."""
    __tablename__ = "images"
    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    path: Mapped[str] = mapped_column(String(512))  # media_dir'e göre
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    camera_id: Mapped[str] = mapped_column(String(32), index=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime)
    source_passage_id: Mapped[int | None] = mapped_column(Integer, index=True)  # işletim DB'sindeki geçiş
    split: Mapped[str | None] = mapped_column(String(8))  # train | val | test (dışa aktarımda atanır)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)  # kişisel veri vb. nedenle dışarıda
    # Kota yer açarken silinmez: kota başlamadan önceki tüm kareler (09.12.2026) ve elle korunanlar.
    protected: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    annotations: Mapped[list["Annotation"]] = relationship(back_populates="image", cascade="all, delete-orphan")


class Annotation(TrainBase):
    """Görüntüdeki bir kutu ve etiketi. Model önerisi ve kullanıcı kararı aynı tabloda,
    `source` ve `status` ile ayrılır. Düzeltme yeni satır açar, eskisi `superseded_by` alır."""
    __tablename__ = "annotations"
    id: Mapped[int] = mapped_column(primary_key=True)
    image_id: Mapped[int] = mapped_column(ForeignKey("images.id", ondelete="CASCADE"), index=True)
    class_id: Mapped[int | None] = mapped_column(ForeignKey("label_classes.id"))  # None: tür henüz yok
    x1: Mapped[float] = mapped_column(Float)
    y1: Mapped[float] = mapped_column(Float)
    x2: Mapped[float] = mapped_column(Float)
    y2: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16))  # model | kullanici | ice_aktarim
    model: Mapped[str] = mapped_column(String(255), default="")
    confidence: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="onerildi")  # onerildi | kabul | red
    box_wrong: Mapped[bool] = mapped_column(Boolean, default=False)  # kutu elle düzeltilmeli
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    # Arşiv taramasından gelen kutu: aynı teknenin birkaç karesi bir iz altında toplanır,
    # iz bir kez etiketlenir ve tür tüm karelerine geçer.
    archive_track_id: Mapped[int | None] = mapped_column(ForeignKey("archive_tracks.id", ondelete="CASCADE"),
                                                         index=True)
    image: Mapped[TrainImage] = relationship(back_populates="annotations")
    label: Mapped[LabelClass | None] = relationship()
    __table_args__ = (Index("ix_ann_status_class", "status", "class_id"),)


class ArchiveScan(TrainBase):
    """Kayıt cihazı arşivinin taranmış bir zaman aralığı. Aynı aralık iki kez taranmaz."""
    __tablename__ = "archive_scans"
    id: Mapped[int] = mapped_column(primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(32), index=True)
    start: Mapped[datetime] = mapped_column(DateTime)  # kameranın yerel saati
    end: Mapped[datetime] = mapped_column(DateTime)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(64), default="")


class ArchiveTrack(TrainBase):
    """Arşivde bulunan, hareket eden bir teknenin izi. Etiketleme birimi budur."""
    __tablename__ = "archive_tracks"
    id: Mapped[int] = mapped_column(primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("archive_scans.id", ondelete="CASCADE"), index=True)
    camera_id: Mapped[str] = mapped_column(String(32), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime)
    ended_at: Mapped[datetime] = mapped_column(DateTime)
    n_obs: Mapped[int] = mapped_column(Integer)  # izde görülen örnek sayısı
    max_conf: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="bekliyor", index=True)  # bekliyor | etiketlendi | atlandi
    class_id: Mapped[int | None] = mapped_column(ForeignKey("label_classes.id"))
    answered_by: Mapped[str | None] = mapped_column(String(64))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    label: Mapped[LabelClass | None] = relationship()


class Review(TrainBase):
    """Her kullanıcı cevabı ayrı saklanır: çelişkili cevaplar ve etiket kalitesi izlenir."""
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    # Görüntüsü alınamayan (ör. kayıt süresi dolmuş) geçişin cevabı da saklanır: annotation_id boş olabilir.
    annotation_id: Mapped[int | None] = mapped_column(ForeignKey("annotations.id", ondelete="CASCADE"), index=True)
    username: Mapped[str] = mapped_column(String(64))
    answer: Mapped[str] = mapped_column(String(32))  # sınıf adı | yon_yanlis | kutu_yanlis | atla
    passage_id: Mapped[int | None] = mapped_column(Integer, index=True)
    prev: Mapped[dict] = mapped_column(JSON, default=dict)  # geri alma için geçişin önceki hali
    undone: Mapped[bool] = mapped_column(Boolean, default=False)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class TrainingQuota(TrainBase):
    """Eğitim karesi saklama sınırları (tek satır, id=1). Bkz. egitim_kota.py."""
    __tablename__ = "training_quota"
    id: Mapped[int] = mapped_column(primary_key=True)
    slot_cap: Mapped[int] = mapped_column(Integer, default=100)     # kamera + tür + takvim ayı başına kare
    rare_limit: Mapped[int] = mapped_column(Integer, default=300)   # kamerada bundan az karesi olan tür hep saklanır
    warn_gb: Mapped[float] = mapped_column(Float, default=8.0)      # panelde uyarı
    max_gb: Mapped[float] = mapped_column(Float, default=10.0)      # bunun üstünde yalnızca az görülen türler
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class DatasetExport(TrainBase):
    """Dışa aktarılan her eğitim seti bir sürümdür; hangi modelin hangi veriyle eğitildiği izlenir."""
    __tablename__ = "dataset_exports"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    created_by: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(String(512))
    class_map: Mapped[dict] = mapped_column(JSON)  # yolo sınıf no -> ad
    counts: Mapped[dict] = mapped_column(JSON)
    params: Mapped[dict] = mapped_column(JSON, default=dict)



# =========================================================== Telegram bildirimleri (işletim veritabanı)
# Bkz. bildirim.py. Mesajlar önce kuyruğa (bildirim_kuyruk) yazılır; panel sürecindeki arka plan işçisi gönderir.
# Kuyruk aynı zamanda gönderim geçmişidir.

class NotifyRecipient(OpsBase):
    """Telegram alıcısı: kişi ya da grup (chat ID)."""
    __tablename__ = "bildirim_alicilar"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    chat_id: Mapped[str] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class NotifyTemplate(OpsBase):
    """Mesaj şablonu. kind: gecis | cihaz_kopma | cihaz_geri. Alanlar {tarih} gibi yazılır."""
    __tablename__ = "bildirim_sablonlar"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), default="gecis")
    body: Mapped[str] = mapped_column(String(1000))
    logo: Mapped[bool] = mapped_column(Boolean, default=False)   # mesajın başında amblem (frontend/app/img/logo.png)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class NotifyRule(OpsBase):
    """Geçiş bildirimi kuralı. days: 0=Pzt..6=Paz; ranges: [["22:00","06:00"], ...] (boş = bütün gün;
    gece yarısını aşan aralıkta gün, aralığın başladığı gündür); cameras boş = bütün kameralar."""
    __tablename__ = "bildirim_kurallar"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    direction: Mapped[str] = mapped_column(String(8), default="both")   # entry | exit | both
    days: Mapped[list] = mapped_column(JSON, default=list)
    ranges: Mapped[list] = mapped_column(JSON, default=list)
    cameras: Mapped[list] = mapped_column(JSON, default=list)
    recipients: Mapped[list] = mapped_column(JSON, default=list)        # NotifyRecipient.id listesi
    template_id: Mapped[int | None] = mapped_column(ForeignKey("bildirim_sablonlar.id", ondelete="SET NULL"))
    photo: Mapped[bool] = mapped_column(Boolean, default=False)
    cooldown_s: Mapped[int] = mapped_column(Integer, default=30)   # aynı kamera/yön/türde bu süre içindeki tekrar
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class NotifySettings(OpsBase):
    """Cihaz devre dışı uyarısı ayarları (tek satır, id=1). Saat kurallarından bağımsız, 7/24."""
    __tablename__ = "bildirim_ayar"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    device_threshold_s: Mapped[int] = mapped_column(Integer, default=60)
    device_recipients: Mapped[list] = mapped_column(JSON, default=list)
    down_template_id: Mapped[int | None] = mapped_column(ForeignKey("bildirim_sablonlar.id", ondelete="SET NULL"))
    up_template_id: Mapped[int | None] = mapped_column(ForeignKey("bildirim_sablonlar.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class NotifyOutage(OpsBase):
    """Bir cihazın (kamera akışı / canlı sayım servisi) kesintisi. Kesinti başına tek uyarı ve geri gelince
    tek bildirim bunun üzerinden sağlanır; panel yeniden başlasa da tekrar uyarı gitmez."""
    __tablename__ = "bildirim_kesintiler"
    id: Mapped[int] = mapped_column(primary_key=True)
    device: Mapped[str] = mapped_column(String(32), index=True)      # kamera numarası (kamera1 ...)
    reason: Mapped[str] = mapped_column(String(255), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotifyMessage(OpsBase):
    """Gönderilecek / gönderilmiş mesaj (kuyruk + geçmiş). dedupe_key aynı mesajın iki kez kuyruğa girmesini,
    durum geçişi (bekliyor -> gonderiliyor, koşullu güncelleme) iki işçinin aynı mesajı göndermesini engeller."""
    __tablename__ = "bildirim_kuyruk"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))                    # gecis | cihaz | test
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True)
    passage_id: Mapped[int | None] = mapped_column(Integer, index=True)
    rule_id: Mapped[int | None] = mapped_column(Integer, index=True)
    recipient_id: Mapped[int | None] = mapped_column(Integer)
    recipient_name: Mapped[str] = mapped_column(String(64), default="")
    chat_id: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(String(4096))
    photo_path: Mapped[str | None] = mapped_column(String(255))
    logo: Mapped[bool] = mapped_column(Boolean, default=False)   # gönderirken amblem bandı eklenir
    meta: Mapped[dict] = mapped_column(JSON, default=dict)          # kamera, yön, tür (tekrar engeli için)
    status: Mapped[str] = mapped_column(String(16), default="bekliyor")  # bekliyor | gonderiliyor | gonderildi | basarisiz
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_try_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_bildirim_kuyruk_durum", "status", "next_try_at"),)
