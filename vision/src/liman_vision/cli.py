"""Komut satırı: `liman <komut>`

  liman probe     Video dosyalarının teknik özelliklerini çıkarır
  liman lines     Referans kare üzerine çizgileri çizer / tıklayarak yeni çizgi belirler
  liman extract   Etiketleme için videodan kare çıkarır
  liman run       Pipeline'ı çalıştırır (tespit + takip + geçiş)
  liman export    Modeli TensorRT FP16 motoruna çevirir (2-3 kat hız)
  liman review    Referans liste hazırlamak için inceleme sayfası üretir
  liman lab       Takip ayarı denemeleri (tespitleri kaydet, ayarları referansa göre puanla)
  liman evaluate  Sistem çıktısını referans listesiyle karşılaştırır
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # liman/
DEFAULT_CONFIG = ROOT / "configs" / "cameras.yaml"
OUTPUTS = ROOT / "data" / "outputs"


def _resolve(path: str) -> str:
    """Yapılandırmadaki göreli yolları proje köküne göre çözer."""
    if "://" in path:
        return path
    p = Path(path)
    return str(p if p.is_absolute() else ROOT / p)


# ---------------------------------------------------------------- probe


def cmd_probe(args) -> None:
    import cv2

    files = [Path(f) for f in args.files] or sorted((ROOT / "data" / "videos").glob("*.*"))
    if not files:
        sys.exit("Video bulunamadı. Dosyaları data/videos/ altına koyun ya da yol verin.")
    rows = ["| Dosya | Çözünürlük | FPS | Kare | Süre | Codec |", "| --- | --- | --- | --- | --- | --- |"]
    for f in files:
        cap = cv2.VideoCapture(str(f))
        if not cap.isOpened():
            rows.append(f"| {f.name} | açılamadı | | | | |")
            continue
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fourcc = int(cap.get(cv2.CAP_PROP_FOURCC))
        codec = "".join(chr((fourcc >> 8 * i) & 0xFF) for i in range(4)).strip() or "?"
        dur = n / fps if fps else 0
        rows.append(f"| {f.name} | {w}x{h} | {fps:.2f} | {n} | {int(dur // 3600)}:{int(dur % 3600 // 60):02d}:{int(dur % 60):02d} | {codec} |")
        cap.release()
    report = "\n".join(rows)
    print(report)
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    (OUTPUTS / "video_ozellikleri.md").write_text("# Video özellikleri\n\n" + report + "\n", encoding="utf-8")
    print(f"\nKaydedildi: {OUTPUTS / 'video_ozellikleri.md'}")


# ---------------------------------------------------------------- lines


def cmd_lines(args) -> None:
    import cv2

    from .config import load_config
    from .pipeline import draw_overlay

    cfg = load_config(args.config)
    camera = cfg.camera(args.camera)
    src = _resolve(args.video or camera.source)
    cap = cv2.VideoCapture(src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(args.at * fps))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        sys.exit(f"Kare okunamadı: {src}")

    h, w = frame.shape[:2]
    print(f"Çözünürlük: {w}x{h}")

    if args.pick:
        points: list[tuple[int, int]] = []
        canvas = frame.copy()

        def on_click(event, x, y, *_):
            if event == cv2.EVENT_LBUTTONDOWN and len(points) < 4:
                points.append((x, y))
                cv2.circle(canvas, (x, y), 5, (0, 0, 255), -1)
                if len(points) in (2, 4):
                    cv2.line(canvas, points[-2], points[-1], (0, 200, 255) if len(points) == 2 else (255, 120, 0), 2)
                cv2.imshow("cizgi", canvas)

        print("Sırayla 4 noktaya tıklayın: A başlangıç, A bitiş, B başlangıç, B bitiş. Bitirince bir tuşa basın.")
        cv2.imshow("cizgi", canvas)
        cv2.setMouseCallback("cizgi", on_click)
        cv2.waitKey(0)
        cv2.destroyAllWindows()
        if len(points) == 4:
            a1, a2, b1, b2 = points
            print("\nconfigs/cameras.yaml için:")
            print(f"    line_a: [[{a1[0]}, {a1[1]}], [{a2[0]}, {a2[1]}]]")
            print(f"    line_b: [[{b1[0]}, {b1[1]}], [{b2[0]}, {b2[1]}]]")
        return

    OUTPUTS.mkdir(parents=True, exist_ok=True)
    out = OUTPUTS / f"{camera.id}_cizgiler.png"
    cv2.imwrite(str(out), draw_overlay(frame, camera))
    print(f"Kaydedildi: {out}")


# -------------------------------------------------------------- extract


def cmd_extract(args) -> None:
    import cv2

    src = Path(args.video)
    out_dir = ROOT / "data" / "frames" / src.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(src))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    step = max(1, round(fps * args.every))
    idx = saved = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if idx % step == 0:
            cv2.imwrite(str(out_dir / f"{src.stem}_{idx:07d}.jpg"), frame)
            saved += 1
        idx += 1
    cap.release()
    print(f"{saved} kare kaydedildi: {out_dir}")


# ------------------------------------------------------------------ run


def cmd_run(args) -> None:
    from .config import load_config
    from .pipeline import run

    cfg = load_config(args.config)
    camera = cfg.camera(args.camera)
    start = datetime.fromisoformat(args.start) if args.start else camera.recording_start
    sink = None
    # Çizgiler yönetim ekranından ayarlanır; tek doğru kaynak veritabanıdır. Veritabanına
    # ulaşılamazsa (ör. sunucusuz deneme) yapılandırma dosyasındaki çizgiler kullanılır.
    from dataclasses import replace as _replace

    try:
        from liman_api.pipeline_sink import camera_from_db

        camera = camera_from_db(camera)
        print(f"Çizgiler veritabanından: A={camera.line_a} B={camera.line_b} giriş={camera.entry_order}", flush=True)
        print(f"Kör bölgeler veritabanından: {len(camera.ignore_zones)} bölge", flush=True)
    except Exception as e:  # noqa: BLE001
        if args.db:
            raise
        print(f"UYARI: veritabanına ulaşılamadı ({e}); çizgiler cameras.yaml'dan alındı", flush=True)
    cfg = _replace(cfg, cameras=[camera if c.id == camera.id else c for c in cfg.cameras])
    if args.db:
        from liman_api.pipeline_sink import DatabaseSink

        sink = DatabaseSink(camera.id, args.source or camera.source, cfg.model.weights,
                            {"tracking": cfg.tracking, "process_fps": cfg.model.process_fps,
                             "line_a": camera.line_a, "line_b": camera.line_b, "entry_order": camera.entry_order})
    run(
        cfg,
        camera.id,
        out_dir=OUTPUTS,
        start_time=start,
        source=_resolve(args.source or camera.source),
        show=args.show,
        max_seconds=args.max_seconds,
        skip_seconds=args.skip,
        weights=_resolve(cfg.model.weights),
        sink=sink,
        save_images=not args.db,  # veritabanı modunda ham görüntü saklanmaz
    )


# --------------------------------------------------------------- export


def engine_imgsz(cfg) -> tuple[int, int]:
    """Tüm kameraların kırpma bölgelerini taşıyan sabit motor boyutu (yükseklik, genişlik)."""
    w = cfg.model.imgsz if isinstance(cfg.model.imgsz, int) else cfg.model.imgsz[1]
    h = 0
    for cam in cfg.cameras:
        rw, rh = (cam.roi[2] - cam.roi[0], cam.roi[3] - cam.roi[1]) if cam.roi else (1920, 1080)
        h = max(h, -(-round(rh * w / rw) // 32) * 32)
    return h, w


def cmd_export(args) -> None:
    import importlib.util
    import os

    missing = [m for m in ("tensorrt", "onnx") if importlib.util.find_spec(m) is None]
    if missing:
        sys.exit(
            "TensorRT dışa aktarımı için eksik paket: " + ", ".join(missing) + "\n"
            "Kurulum (yaklaşık 1-2 GB indirir):\n"
            "  .venv\\Scripts\\pip install tensorrt onnx onnxslim\n"
            "Ardından komutu yeniden çalıştırın."
        )
    os.environ["YOLO_AUTOINSTALL"] = "False"  # eksik paketleri kendiliğinden indirmesin
    from ultralytics import YOLO

    from .config import load_config

    cfg = load_config(args.config)
    h, w = (args.imgsz if args.imgsz else engine_imgsz(cfg))
    src = _resolve(cfg.model.weights)
    print(f"{src} -> TensorRT FP16, giriş {h}x{w} (yükseklik x genişlik)")
    out = YOLO(src).export(format="engine", half=True, imgsz=[h, w], device=cfg.model.device, batch=1)
    print(f"\nMotor: {out}\nconfigs/cameras.yaml içinde model bölümünü şöyle değiştirin:")
    print(f"  weights: {Path(out).relative_to(ROOT).as_posix() if Path(out).is_relative_to(ROOT) else out}")
    print(f"  imgsz: [{h}, {w}]\n  half: true")
    print("Not: motor bu ekran kartına ve TensorRT sürümüne özeldir; başka bilgisayarda yeniden üretin.")


# --------------------------------------------------------------- survey


def cmd_survey(args) -> None:
    from .config import load_config
    from .survey import collect, plot

    cfg = load_config(args.config)
    camera = cfg.camera(args.camera)
    src = _resolve(args.source or camera.source)
    out_csv = OUTPUTS / "survey" / f"{camera.id}_tracks.csv"
    if not args.plot_only:
        collect(src, out_csv, _resolve(cfg.model.weights), args.fps, cfg.model.imgsz, cfg.model.device,
                args.conf, max_seconds=args.max_seconds)
    png = OUTPUTS / "survey" / f"{camera.id}_rotalar.png"
    summary = plot(out_csv, src, png, min_travel_px=args.min_travel)
    for s in summary:
        print(s)
    print(f"\n{len(summary)} hareketli iz. Görsel: {png}")


# --------------------------------------------------------------- review


def _latest_run(camera_id: str) -> Path:
    """Kameranın tamamlanmış (summary.txt yazılmış) en son çalıştırma klasörü."""
    runs = sorted(d for d in OUTPUTS.glob(f"{camera_id}_*") if (d / "summary.txt").exists())
    if not runs:
        sys.exit(f"{camera_id} için tamamlanmış çalıştırma yok. Önce: liman run --camera {camera_id}")
    return runs[-1]


def cmd_review(args) -> None:
    from .config import load_config
    from .review import build_items, extract_frames, item_to_json, write_page

    cfg = load_config(args.config)
    cam_ids = args.camera or [c.id for c in cfg.cameras]
    if args.events and len(args.events) != len(cam_ids):
        sys.exit("--events, --camera ile aynı sayıda klasör almalı.")
    out_dir = ROOT / "data" / "review" / datetime.now().strftime("%Y%m%d-%H%M%S")
    items_json = []
    for i, cid in enumerate(cam_ids):
        camera = cfg.camera(cid)
        run_dir = Path(args.events[i]) if args.events else _latest_run(cid)
        tracks = OUTPUTS / "survey" / f"{cid}_tracks.csv"
        items = build_items(camera, run_dir / "events.csv", None if args.no_candidates else tracks)
        n_ev = sum(it.kind == "olay" for it in items)
        print(f"{cid}: {run_dir.name} -> {n_ev} sistem kaydı, {len(items) - n_ev} aday. Kareler çıkarılıyor...")
        extract_frames(camera, _resolve(camera.source), items, out_dir, step_s=args.step)
        items_json += [item_to_json(it, camera) for it in items]
    page = write_page(items_json, out_dir, title=args.title)
    print(f"\nİnceleme sayfası: {page}")
    print("Tarayıcıda açın; bitince 'Referans CSV indir' ile kaydedip data/ground_truth/ altına koyun.")


# ------------------------------------------------------------------ lab


def _video_seconds(camera, clock: str) -> float:
    """'11:38:00' ya da tam ISO saatini videonun başından saniyeye çevirir."""
    if camera.recording_start is None:
        sys.exit(f"{camera.id}: recording_start tanımlı değil")
    ts = datetime.fromisoformat(clock) if "T" in clock else datetime.combine(
        camera.recording_start.date(), datetime.strptime(clock, "%H:%M:%S").time())
    return (ts - camera.recording_start).total_seconds()


def cmd_lab_cache(args) -> None:
    from .config import load_config
    from .tracking_lab import cache_detections

    cfg = load_config(args.config)
    camera = cfg.camera(args.camera)
    a, b = _video_seconds(camera, args.from_time), _video_seconds(camera, args.to_time)
    out = OUTPUTS / "lab" / f"{camera.id}_{args.from_time.replace(':', '')}_{args.to_time.replace(':', '')}.npz"
    out.parent.mkdir(parents=True, exist_ok=True)
    cache = cache_detections(cfg, camera, _resolve(camera.source), _resolve(cfg.model.weights), a, b - a)
    cache.save(out)
    print(f"{len(cache.t)} kare, {len(cache.dets)} tespit: {out}")


def cmd_lab_score(args) -> None:
    from datetime import timedelta

    from .config import load_config
    from .evaluation import Passage, evaluate, format_report, load_passages
    from .tracking import TrackerSettings
    from .tracking_lab import DetectionCache, replay

    cfg = load_config(args.config)
    camera = cfg.camera(args.camera)
    cache = DetectionCache.load(Path(args.cache))
    tracking = dict(cfg.tracking)
    for key, val in (("tracker_type", args.tracker), ("lost_s", args.lost_s), ("det_conf", args.det_conf)):
        if val is not None:
            tracking[key] = val
    over = {k: v for k, v in (("stitch_window_s", args.stitch), ("handover_max_dist_px", args.handover_dist),
                              ("handover_window_s", args.handover_window)) if v is not None}
    events, counter = replay(cache, camera, cfg.class_map, TrackerSettings.from_dict(tracking),
                             process_fps=args.fps or cfg.model.process_fps or None, crossing_overrides=over)
    lo = camera.recording_start + timedelta(seconds=float(cache.t[0]))
    hi = camera.recording_start + timedelta(seconds=float(cache.t[-1]))
    pred = [Passage(camera.id, camera.recording_start + timedelta(seconds=e.t), e.direction, e.vessel_class)
            for e in events]
    gt = [g for f in args.ground_truth for g in load_passages(f)
          if g.camera_id == camera.id and lo <= g.timestamp <= hi]
    print(f"Ayar: {tracking} {over}")
    print(f"Aralık: {lo:%H:%M:%S} - {hi:%H:%M:%S}")
    print()
    print(format_report(evaluate(gt, pred, tolerance_s=args.tolerance), args.tolerance))
    print()
    print(f"Sayaç: {counter.stats}")


# ------------------------------------------------------------- evaluate


def cmd_evaluate(args) -> None:
    from .evaluation import evaluate, format_report, load_passages

    gt = [g for f in args.ground_truth for g in load_passages(f)]
    pred = [p for f in args.events for p in load_passages(f)]
    if args.from_time or args.to_time:
        lo = datetime.fromisoformat(args.from_time) if args.from_time else datetime.min
        hi = datetime.fromisoformat(args.to_time) if args.to_time else datetime.max
        gt = [g for g in gt if lo <= g.timestamp <= hi]
        pred = [p for p in pred if lo <= p.timestamp <= hi]
    result = evaluate(gt, pred, tolerance_s=args.tolerance)
    report = format_report(result, args.tolerance)
    print(report)
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"\nKaydedildi: {args.out}")


# ----------------------------------------------------------------- main


def main(argv=None) -> None:
    # Windows konsolunda Türkçe karakterler bozulmasın.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    ap =argparse.ArgumentParser(prog="liman", description="Yat limanı giriş-çıkış takibi")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe", help="Video teknik özellikleri")
    p.add_argument("files", nargs="*")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("lines", help="Çizgileri referans kare üzerinde göster / seç")
    p.add_argument("--camera", required=True)
    p.add_argument("--video", help="Varsayılan: yapılandırmadaki kaynak")
    p.add_argument("--at", type=float, default=5.0, help="Kare alınacak saniye")
    p.add_argument("--pick", action="store_true", help="Tıklayarak yeni çizgi belirle")
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.set_defaults(func=cmd_lines)

    p = sub.add_parser("extract", help="Etiketleme için kare çıkar")
    p.add_argument("video")
    p.add_argument("--every", type=float, default=1.0, help="Kaç saniyede bir kare")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("run", help="Pipeline'ı çalıştır")
    p.add_argument("--camera", required=True)
    p.add_argument("--start", help="Kayıt başlangıç saati, ISO: 2026-11-01T08:00:00")
    p.add_argument("--source", help="Yapılandırmadaki kaynağı geçersiz kılar")
    p.add_argument("--skip", type=float, default=0.0, help="Videonun başından atlanacak saniye")
    p.add_argument("--max-seconds", type=float, help="Yalnızca bu kadar saniye işle (kısa kesit testi)")
    p.add_argument("--show", action="store_true", help="Canlı önizleme penceresi (q ile çık)")
    p.add_argument("--db", action="store_true",
                   help="Çizgileri veritabanından al, geçişleri veritabanına yaz (backend/.env)")
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("export", help="TensorRT FP16 motoru üret")
    p.add_argument("--imgsz", nargs=2, type=int, metavar=("YUKSEKLIK", "GENISLIK"),
                   help="Varsayılan: kameraların kırpma bölgelerinden hesaplanır")
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("survey", help="Rota taraması: teknelerin geçtiği yerleri çıkar")
    p.add_argument("--camera", required=True)
    p.add_argument("--source")
    p.add_argument("--fps", type=float, default=3.0, help="İşlenecek kare hızı")
    p.add_argument("--conf", type=float, default=0.25)
    p.add_argument("--min-travel", type=float, default=150, help="Hareketli sayılmak için en az yol (px)")
    p.add_argument("--max-seconds", type=float)
    p.add_argument("--plot-only", action="store_true", help="Mevcut CSV'den yalnızca çizim yap")
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.set_defaults(func=cmd_survey)

    p = sub.add_parser("review", help="Referans liste için inceleme sayfası üret")
    p.add_argument("--camera", nargs="+", help="Varsayılan: tüm kameralar")
    p.add_argument("--events", nargs="+", help="Çalıştırma klasörleri (varsayılan: her kameranın en son tamamlanmışı)")
    p.add_argument("--step", type=float, default=1.0, help="Kareler arası saniye")
    p.add_argument("--no-candidates", action="store_true", help="Kaçırılmış olabilecek anları ekleme")
    p.add_argument("--title", default="Referans Liste")
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.set_defaults(func=cmd_review)

    lab = sub.add_parser("lab", help="Takip ayarı denemeleri").add_subparsers(dest="lab_cmd", required=True)
    p = lab.add_parser("cache", help="Bir zaman aralığının ham tespitlerini kaydet")
    p.add_argument("--camera", required=True)
    p.add_argument("--from", dest="from_time", required=True, help="Saat, örn. 11:38:00")
    p.add_argument("--to", dest="to_time", required=True)
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.set_defaults(func=cmd_lab_cache)
    p = lab.add_parser("score", help="Kayıtlı tespitlerde ayarı referans listeye göre puanla")
    p.add_argument("--camera", required=True)
    p.add_argument("--cache", required=True)
    p.add_argument("--ground-truth", nargs="+", required=True)
    p.add_argument("--tracker", choices=["bytetrack", "botsort"])
    p.add_argument("--lost-s", type=float)
    p.add_argument("--det-conf", type=float)
    p.add_argument("--stitch", type=float, help="İz birleştirme penceresi (sn)")
    p.add_argument("--handover-dist", type=float)
    p.add_argument("--handover-window", type=float)
    p.add_argument("--fps", type=float)
    p.add_argument("--tolerance", type=float, default=10.0)
    p.add_argument("--config", default=str(DEFAULT_CONFIG))
    p.set_defaults(func=cmd_lab_score)

    p = sub.add_parser("evaluate", help="Referans listesiyle karşılaştır")
    p.add_argument("--ground-truth", nargs="+", required=True)
    p.add_argument("--events", nargs="+", required=True)
    p.add_argument("--tolerance", type=float, default=10.0, help="Eşleştirme toleransı (sn)")
    p.add_argument("--from-time", help="Yalnızca bu saatten sonrası (kısa kesit testleri için)")
    p.add_argument("--to-time")
    p.add_argument("--out", help="Raporu Markdown olarak kaydet")
    p.set_defaults(func=cmd_evaluate)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
