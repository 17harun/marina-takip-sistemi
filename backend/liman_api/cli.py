"""Yönetim komutları: `liman-api <komut>`

  liman-api veritabani-kur   PostgreSQL'de liman kullanıcısı ve iki veritabanı oluşturur, backend/.env yazar
  liman-api kur              Tabloları oluşturur, kameraları configs/cameras.yaml'dan alır
  liman-api kullanici-ekle   Kullanıcı ekler (parola gizli sorulur)
  liman-api ice-aktar        Eski pipeline çıktılarını veritabanına aktarır
  liman-api disa-aktar       Eğitim veri setini YOLO biçiminde dışa aktarır
  liman-api arsiv-tara       Kayıt cihazı (Luxriot) arşivinden etiketlenecek tekne izleri toplar
  liman-api sinif-aktar      Tür sınıflandırıcı veri setini (kırpılmış tekneler) dışa aktarır
  liman-api kare-temizle     Etiketlenmemiş geçişlerin saklanan görüntülerini siler (ham görüntü saklanmaz)
  liman-api calistir         Sunucuyu başlatır
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .settings import ENV_FILE, get_settings


def _mask(url: str) -> str:
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        cred, host = rest.split("@", 1)
        return f"{scheme}://{cred.split(':')[0]}:***@{host}"
    return url


def cmd_db_setup(args) -> None:
    psql = shutil.which("psql") or next(
        (str(p) for p in sorted(Path("C:/Program Files/PostgreSQL").glob("*/bin/psql.exe"), reverse=True)), None)
    if not psql:
        sys.exit("psql bulunamadı. PostgreSQL kurulu mu?")
    env_text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    if "LIMAN_DB_URL" in env_text and not (args.yeniden or args.mevcut_parola):
        sys.exit(f"{ENV_FILE} zaten veritabanı adresi içeriyor. Yeniden kurmak için --yeniden ekleyin.")
    password = secrets.token_urlsafe(24)  # yalnızca .env dosyasına yazılır, ekrana basılmaz
    if args.mevcut_parola:
        # Taşıma: .env eski bilgisayardan geldi; liman kullanıcısı bu bilgisayarda aynı parolayla oluşturulur
        # (bağlantı ayarı değişmez, yeniden girilmez).
        m = re.search(r"^LIMAN_DB_URL=postgresql\+?\w*://liman:([^@\s]+)@", env_text, re.M)
        if not m:
            sys.exit(f"{ENV_FILE} içinde liman kullanıcısının parolası bulunamadı.")
        password = m.group(1)
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", password):   # SQL içine yazılacak: yalnızca güvenli karakterler
            sys.exit("Mevcut veritabanı parolası beklenmeyen karakterler içeriyor; --yeniden ile yeni parola üretin.")
    sql = f"""
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'liman') THEN
    CREATE ROLE liman LOGIN PASSWORD '{password}';
  ELSE
    ALTER ROLE liman WITH LOGIN PASSWORD '{password}';
  END IF;
END $$;
-- template0 + C yerel ayarı: sunucu SQL_ASCII ya da farklı bir yerel ayarla kurulmuş olsa da
-- UTF-8 veritabanı oluşturulabilir (Türkçe karakterler için UTF-8 şart).
SELECT 'CREATE DATABASE liman OWNER liman TEMPLATE template0 ENCODING ''UTF8'' LC_COLLATE ''C'' LC_CTYPE ''C'''
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'liman')\\gexec
SELECT 'CREATE DATABASE liman_egitim OWNER liman TEMPLATE template0 ENCODING ''UTF8'' LC_COLLATE ''C'' LC_CTYPE ''C'''
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'liman_egitim')\\gexec
"""
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as f:
        f.write(sql)
        tmp = f.name
    print(f"PostgreSQL yönetici ({args.yonetici}) parolası sorulacak; bu parola hiçbir yere kaydedilmez.")
    try:
        r = subprocess.run([psql, "-U", args.yonetici, "-h", args.host, "-p", str(args.port), "-d", "postgres",
                            "-v", "ON_ERROR_STOP=1", "-q", "-f", tmp])
    finally:
        Path(tmp).unlink(missing_ok=True)
    if r.returncode:
        sys.exit("Veritabanı kurulumu başarısız oldu.")
    base = f"postgresql+psycopg://liman:{password}@{args.host}:{args.port}"
    lines = [ln for ln in (ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else [])
             if not ln.startswith(("LIMAN_DB_URL=", "LIMAN_EGITIM_DB_URL="))]
    lines += [f"LIMAN_DB_URL={base}/liman", f"LIMAN_EGITIM_DB_URL={base}/liman_egitim"]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Hazır: liman ve liman_egitim veritabanları. Bağlantı bilgisi {ENV_FILE} dosyasına yazıldı.")
    print("Sıradaki adım: liman-api kur")


def cmd_setup(args) -> None:
    from .db import get_databases

    s = get_settings()
    print(f"İşletim veritabanı: {_mask(s.db_url)}\nEğitim veritabanı:  {_mask(s.train_db_url)}")
    db = get_databases()
    db.create_all()
    n = db.seed_cameras_from_config()
    print(f"Tablolar hazır. {n} kamera yapılandırmadan eklendi." if n else "Tablolar hazır. Kameralar zaten kayıtlı.")


def cmd_add_user(args) -> None:
    from sqlalchemy import select

    from .db import get_databases
    from .models import User
    from .security import hash_password

    db = get_databases()
    db.create_all()
    p1 = getpass.getpass("Parola (en az 10 karakter): ")
    if p1 != getpass.getpass("Parola tekrar: "):
        sys.exit("Parolalar aynı değil.")
    with db.ops() as s:
        if s.scalar(select(User.id).where(User.username == args.kullanici)):
            sys.exit("Bu kullanıcı adı var.")
        try:
            s.add(User(username=args.kullanici, full_name=args.ad, role=args.rol,
                       password_hash=hash_password(p1, args.kullanici, temporary=args.gecici),
                       must_change_password=args.gecici))
        except ValueError as e:
            sys.exit(str(e))
        s.commit()
    print(f"{args.kullanici} ({args.rol}) eklendi.")


def cmd_import(args) -> None:
    from .db import get_databases
    from .importer import import_run

    db = get_databases()
    db.create_all()
    db.seed_cameras_from_config()
    if args.yenile:
        from .importer import replace_with_run
        for d in args.klasor:
            print(Path(d).name, replace_with_run(db, Path(d), args.kamera))
        return
    for d in args.klasor:
        import_run(db, Path(d), args.kamera)


def cmd_purge(args) -> None:
    from .db import get_databases
    from .importer import purge_unlabeled_media

    print(purge_unlabeled_media(get_databases()))


def _env() -> dict:
    import os

    from dotenv import dotenv_values

    return {**dotenv_values(ENV_FILE), **{k: v for k, v in os.environ.items() if k.startswith("LUXRIOT_")}}


def cmd_live_count(args) -> None:
    from .sayim import run_live

    run_live(args.kamera, process_fps=args.fps, imgsz=args.imgsz, threads=args.is_parcacigi)


def cmd_box_align(args) -> None:
    from .hizala import Aligner, undo
    from .pipeline_sink import ensure_ready

    db = ensure_ready()
    if args.geri_al:
        print(f"{undo(db)} geçiş eski haline getirildi.")
        return
    from liman_vision.config import load_config

    if args.is_parcacigi:
        import torch
        torch.set_num_threads(args.is_parcacigi)
    al = Aligner(db, load_config(get_settings().config_path), _env(), window_s=args.pencere, min_iou=args.esik)
    print("Kutular kayıt cihazındaki görüntüye oturtuluyor" + ("" if args.uygula else " (DENEME: hiçbir şey yazılmaz)") + "...")
    print("Bitti:", al.run(args.gecis or None, apply=args.uygula))


def cmd_retention(args) -> None:
    import json

    from .pipeline_sink import ensure_ready
    from .saklama import run

    print(json.dumps(run(ensure_ready(), dry=args.deneme), ensure_ascii=False, indent=2))


def cmd_run(args) -> None:
    import uvicorn

    from .ebeveyn import watch_parent

    def parent_gone() -> None:   # görev durduruldu: 8780 portunu bırak (yeni görev açabilsin)
        print("Çalıştırıcı betik kapandı (görev durduruldu); panel kapanıyor.", flush=True)
        os._exit(0)

    watch_parent(parent_gone)
    s = get_settings()
    uvicorn.run("liman_api.app:app", host=args.host or s.host, port=args.port or s.port,
                workers=1, server_header=False, log_level="info",
                # IIS ters vekil (web.config) istemci IP'sini X-Forwarded-For ile, şemayı X-Forwarded-Proto ile iletir.
                # Yalnızca aynı bilgisayardan (IIS) gelen başlıklara güvenilir; dışarıdan gelen bağlantı panele
                # doğrudan ulaşamaz (LIMAN_HOST=127.0.0.1). Oturum açma denemesi sınırı ve denetim kaydı gerçek IP'yi görür.
                proxy_headers=True, forwarded_allow_ips="127.0.0.1,::1",
                access_log=False)   # istek satırları günlüğü büyütüyordu; hatalar yine yazılır


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="liman-api")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("veritabani-kur")
    p.add_argument("--yonetici", default="postgres", help="PostgreSQL yönetici kullanıcısı")
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=5432)
    p.add_argument("--yeniden", action="store_true", help="liman kullanıcısının parolasını yeniler")
    p.add_argument("--mevcut-parola", action="store_true",
                   help="taşımada: backend/.env içindeki parolayla liman kullanıcısını ve veritabanlarını oluşturur")
    p.set_defaults(func=cmd_db_setup)
    sub.add_parser("kur").set_defaults(func=cmd_setup)
    p = sub.add_parser("kullanici-ekle")
    p.add_argument("--kullanici", required=True)
    p.add_argument("--rol", choices=["yonetici", "veri_sorumlusu", "operator", "gozetmen", "izleyici"], required=True)
    p.add_argument("--ad", default="")
    p.add_argument("--gecici", action="store_true",
                   help="Geçici parola: kural denetimi yapılmaz, ilk girişte değiştirilmesi zorunludur")
    p.set_defaults(func=cmd_add_user)
    p = sub.add_parser("ice-aktar")
    p.add_argument("klasor", nargs="+")
    p.add_argument("--kamera")
    p.add_argument("--yenile", action="store_true",
                   help="Kameranın önceki kayıtlarının yerine koy; kullanıcı cevaplarını yeni kayıtlara aktar")
    p.set_defaults(func=cmd_import)
    sub.add_parser("kare-temizle", help="Etiketlenmemiş geçişlerin saklanan görüntülerini siler").set_defaults(func=cmd_purge)
    p = sub.add_parser("canli-sayim", help="Canlı sayım servisi (panelde anahtarı açık kameraları sayar)")
    p.add_argument("--kamera", nargs="+", default=None,
                   help="Yalnızca bu kameralar (verilmezse paneldeki tüm etkin kameralar; yeni eklenen de alınır)")
    p.add_argument("--fps", type=float, default=3.0, help="Kamera başına saniyede işlenen kare")
    p.add_argument("--imgsz", type=int, default=960, help="Model görüntü boyutu (işlemcide 960 önerilir)")
    p.add_argument("--is-parcacigi", type=int, default=None, help="PyTorch iş parçacığı sayısı")
    p.set_defaults(func=cmd_live_count)
    p = sub.add_parser("kutu-hizala", help="Kayıtlı geçişlerin saatini ve kutusunu arşiv görüntüsüne oturtur")
    p.add_argument("--gecis", type=int, nargs="*", help="Yalnızca bu geçişler (varsayılan: kutulu tüm geçişler)")
    p.add_argument("--uygula", action="store_true", help="Değişiklikleri yaz (verilmezse yalnızca rapor)")
    p.add_argument("--pencere", type=float, default=6.0, help="Geçiş saatinin çevresinde aranan süre (± sn)")
    p.add_argument("--esik", type=float, default=0.5, help="Kabul için en düşük örtüşme (IoU)")
    p.add_argument("--is-parcacigi", type=int, default=None)
    p.add_argument("--geri-al", action="store_true", help="Yapılan tüm hizalamaları eski haline getir")
    p.set_defaults(func=cmd_box_align)
    p = sub.add_parser("saklama", help="Saklama süresinden (30 gün) eski kayıt ve dosyaları siler; günlük toplamlar kalır")
    p.add_argument("--deneme", action="store_true", help="Hiçbir şey silmeden yalnızca sayıları yazar")
    p.set_defaults(func=cmd_retention)
    p = sub.add_parser("calistir")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.set_defaults(func=cmd_run)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
