# Sunucu ve veritabanları (`liman_api`)

FastAPI sunucusu, iki PostgreSQL veritabanı ve arayüz (`frontend/app`).

| Veritabanı | İçerik |
| --- | --- |
| `liman` (işletim) | Geçişler (zaman, yön, tür, kutu, durum, doğrulayan), kameralar ve çizgi ayarları + değişiklik geçmişi, işleme çalıştırmaları, kamera durum kaydı, kullanıcılar, oturumlar, denetim kaydı |
| `liman_egitim` (eğitim) | Çizimsiz görüntüler (tekrarsız, SHA-256), kutular ve etiketler (model önerisi / kullanıcı kararı), her kullanıcı cevabı, etiket sınıfları, dışa aktarılan veri seti sürümleri |

İki veritabanı arasında yabancı anahtar yoktur; eğitim verisi ayrı yedeklenip başka makineye taşınabilir.

## İlk kurulum

```bash
.venv\Scripts\pip install -e backend
.venv\Scripts\liman-api veritabani-kur      # PostgreSQL yönetici parolası sorulur; backend/.env yazılır
.venv\Scripts\liman-api kur                 # tablolar + kameralar (configs/cameras.yaml'dan)
.venv\Scripts\liman-api kullanici-ekle --kullanici ADINIZ --rol yonetici --ad "Ad Soyad"
.venv\Scripts\liman-api calistir            # http://127.0.0.1:8780
```

`backend/.env` yoksa geliştirme için SQLite kullanılır (`data/liman_dev.db`, `data/liman_egitim_dev.db`).

## Günlük kullanım

```bash
.venv\Scripts\liman run --camera kamera1 --db     # çizgileri veritabanından al, geçişleri veritabanına yaz
.venv\Scripts\liman-api ice-aktar data\outputs\kamera1_...   # eski çalıştırmaları aktar
.venv\Scripts\liman-api disa-aktar                # eğitim setini YOLO biçiminde çıkar (data/datasets/)
```

Çizgiler arayüzden (yönetici: kamera ekranı → "Çizgileri düzenle") değiştirilir ve
veritabanında tutulur; `liman run --db` her başlangıçta oradan okur. `configs/cameras.yaml`
yalnızca ilk kurulumda kullanılır.

## Görüntü saklama

Ham video saklanmaz; görüntü kayıt cihazında (ya da kamerada) kalır. Veritabanında yalnızca etiketler
tutulur: kamera, saat (saniye altı), yön, tür, çerçeve, kimin doğruladığı. Görüntü gerektiğinde
`liman_api/sources.py` üzerinden kaynaktan saatle çekilir ve yalnızca bellekte tutulur.

| Kaynak (`cameras.source`) | Durum |
| --- | --- |
| dosya yolu | Kayıtlı video (geliştirme). Oynatma ve kare çekme çalışır. |
| `luxriot://<kanal>` | Luxriot EVO kayıt cihazı (`LUXRIOT_*` ayarları). Canlı sayım, arşivden kare ve oynatma. |
| `kayit://<cihaz>/<kanal>` | `.env`'de `KAYIT_<CIHAZ>_*` ile tanımlı cihaz: Luxriot, Hikvision, Dahua, ONVIF, RTSP (`liman_api/kayit/`). |
| `rtsp://...` | Kimliksiz doğrudan akış (eski biçim). Canlı sayım; arşiv yok, geçiş karesi saklanır. |

Arşivi olmayan kaynaklarda (ONVIF, RTSP) geçiş anının karesi `data/media/gecis/` altına yazılır ve 30 gün
sonra silinir; ayrıntı kök README'deki "Desteklenen kayıt sistemleri" bölümünde.

- Bir geçiş **etiketlendiğinde** o anın tek karesi eğitim için saklanır (`data/media/egitim/`), çünkü
  kayıt cihazı eski görüntüyü birkaç hafta sonra siler. Etiket geri alınırsa kare de silinir.
  Kayıt cihazı kareyi veremezse etiket yine kaydedilir, arayüz uyarır.
- **Saat farkı:** kayıt cihazı saati ile bizim saat farklıysa çizgi ayarı sayfasından girilir
  (`cameras.clock_offset_s`); görüntü bu kadar kaydırılarak alınır. İki cihazda da NTP önerilir.
- `liman run --db` diske görüntü yazmaz. `liman-api kare-temizle` eski sürümden kalan etiketsiz
  görüntüleri siler.

## Roller

| Rol | Yapabilir |
| --- | --- |
| izleyici | Ana sayfa, kameralar, geçiş listesi, zaman şeridi |
| operator | + soruları cevaplar, kayıt düzeltir, elle geçiş ekler |
| yonetici | + çizgileri düzenler, kullanıcıları yönetir, eğitim seti dışa aktarır, denetim kaydını görür |

## Güvenlik

- **Zayıf / varsayılan parola:** `admin` / `admin` gibi kurala uymayan bir parolayla girilebilir, ancak panelin üstünde parolanın değiştirilmesini isteyen bir uyarı şeridi görünür. Yöneticinin yeni kullanıcıya verdiği parola ise geçicidir: o kullanıcı ilk girişte kendi parolasını belirlemeden ilerleyemez (`liman-api kullanici-ekle ... --gecici` de aynı şekilde çalışır).
- **Parola kuralı:** En az 10 karakter, en az 5 farklı karakter; kullanıcı adını ya da yaygın parolaları ("admin", "123456", "liman"...) içeremez. Parolalar argon2id ile özetlenir, düz metin saklanmaz.
- **Oturum:** rastgele anahtar, HttpOnly + SameSite=Strict çerez; veritabanında yalnızca özeti. En uzun 12 saat (`LIMAN_SESSION_HOURS`), 30 dakika işlem yapılmazsa kapanır (`LIMAN_IDLE_MINUTES`). Parola değişince diğer oturumlar düşer; kapatılan kullanıcının oturumları hemen geçersiz olur.
- **Kaba kuvvet:** kullanıcı + IP başına 5 hatalı denemede 5 dakika; aynı IP'den 15 dakikada 20 hatalı denemede 15 dakika kilit. Kullanıcı olsun olmasın aynı sürede cevap verilir (kullanıcı adı tahmini zorlaşır).
- **CSRF:** durum değiştiren her istek `X-Liman: 1` başlığı ister; SameSite=Strict ikinci savunma.
- **DNS rebinding:** yalnızca `LIMAN_ALLOWED_HOSTS` (varsayılan `localhost,127.0.0.1`) adres adlarıyla gelen isteklere cevap verilir. Ağdan erişimde sunucunun adı buraya eklenmeli.
- **Tarayıcı:** içerik güvenlik politikası (CSP) yalnızca kendi kaynaklara izin verir, satır içi betik yoktur; sunucudan gelen metinler kaçışlanır. API cevapları önbelleğe alınmaz (`no-store`); HTTPS'te HSTS gönderilir.
- **Medya ve video** yalnızca oturum açmış kullanıcıya; yol geçişi (`../`) engellenir.
- **Denetim kaydı:** giriş, hatalı giriş, parola değişimi, kullanıcı ve çizgi değişiklikleri, elle eklenen geçişler, dışa aktarımlar (kim, ne zaman, IP).
- **Ağ:** sunucu varsayılan olarak yalnızca bu bilgisayardan erişilir (`127.0.0.1`). Ağdan erişim gerekirse önüne HTTPS ters vekil (Caddy/nginx) konmalı, `LIMAN_SECURE_COOKIE=true` ve `LIMAN_ALLOWED_HOSTS` ayarlanmalı.
- `backend/.env` (veritabanı parolası) git dışındadır. API belge sayfaları kapalıdır.

## Performans

- Geçişler `(kamera, zaman)`, `(durum, zaman)` ve `zaman` üzerinden indeksli; liste, zaman şeridi ve soru kuyruğu bu indeksleri kullanır.
- Görüntüler geçiş anında bir kez kırpılır; tarayıcı önbelleğinde değişmez olarak tutulur.
- Video Range istekleriyle sunulur (ileri-geri atlama tüm dosyayı indirmez).
- PostgreSQL bağlantı havuzu (10 + 10); SQLite geliştirme modunda WAL.

## Testler

```bash
.venv\Scripts\python -m pytest backend\tests
```
