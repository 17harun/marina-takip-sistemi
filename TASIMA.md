# Sistemi yeni bilgisayara taşıma

Yeni bilgisayar sunucu olur: sayım ve görüntü işleme orada çalışır, diğer cihazlar paneli tarayıcıdan açar.

## Yeni bilgisayarda önceden kurulacaklar

1. **Python 3.11** (python.org). Kurulumda "Add python.exe to PATH" işaretlenmeli.
2. **PostgreSQL 18** ya da daha yenisi (postgresql.org). Kurulumda belirlenen `postgres` parolası kurulum sırasında sorulur.
3. **NVIDIA ekran kartı sürücüsü.** Kart varsa en güncel sürücü kurulmalı. Kurulum betiği kartı kendisi bulur ve sistemi karta geçirir.
4. Bilgisayarın kayıt cihazına (Luxriot) ağdan erişebildiği kontrol edilmeli.
5. **İnternet bağlantısı:** Kurulum Python paketlerini (~2–3 GB) internetten indirir. Şirket ağındaki HTTPS denetimi bunu engelleyebilir. Kurulum sırasında doğrudan internete bağlanın (ör. mobil hat), sonra şirket ağına dönün.

## Taşıma günü

**Eski bilgisayarda:**
```powershell
cd C:\liman-sistem
powershell -ExecutionPolicy Bypass -File tasima_paketle.ps1 -GorevleriDurdur
```
- Masaüstünde `liman-paket-<tarih>` klasörü oluşur (~1,3 GB).
- `-GorevleriDurdur` paneli ve sayımı durdurur, böylece paketten sonra burada yeni kayıt oluşmaz.
- Bağlantı ayarları (Luxriot, Telegram, veritabanı parolası) `tasima\baglanti.env` dosyasıyla pakete girer;
  yeni bilgisayarda yeniden girilmez.
- **Paket parolalar içerir.** Şifreli USB bellekle taşıyın, kurulum bitince `tasima` klasörünü silin.

Sonra eski bilgisayardaki görevleri kapatın. İki bilgisayar aynı anda sayarsa her geçiş iki kez yazılır.
```powershell
Get-ScheduledTask -TaskPath "\Liman\" | Disable-ScheduledTask
```

**Yeni bilgisayarda:**
1. Paketteki `liman-sistem` klasörünü kalıcı bir yere kopyalayın (ör. `C:\liman-sistem`).
2. O klasörde PowerShell açıp çalıştırın:
   ```powershell
   powershell -ExecutionPolicy Bypass -File tasima_kur.ps1
   ```
3. Kurulum sırasında yalnızca PostgreSQL `postgres` (yönetici) parolası sorulur. Luxriot, Telegram ve
   veritabanı bağlantı ayarları paketten `backend\.env` olarak yerleşir; `liman` veritabanı kullanıcısı
   eski bilgisayardaki parolayla oluşturulur.

Kurulum şunları yapar:
- Python ortamını kurar. Ekran kartı varsa CUDA'lı PyTorch kurulur.
- Veritabanlarını geri yükler: geçişler, kullanıcılar, denetim kaydı ve eğitim etiketleri.
- Testleri çalıştırır.
- Görev Zamanlayıcı görevlerini kurar, paneli ve canlı sayımı başlatır.
- Masaüstüne "Marina Takip Sistemi" kısayolunu koyar.

Tekrar çalıştırmak güvenlidir; yapılmış adımları atlar.

## Kurulumdan sonra

- Panel adresi http://127.0.0.1:8780. Kullanıcılar ve parolalar eski bilgisayardakiyle aynıdır.
- Görevlerin bilgisayar açılınca oturum açılmadan başlaması için `gorevleri_kur.ps1` betiğini yönetici olarak çalıştırın.
- Arşiv işleme ve eğitim verisi toplama 14.12.2026'da kaldırıldı; kayıtlar 30 gün saklanır.
- Geçişler doğruysa eski bilgisayardaki paketi silin. Eski bilgisayardaki kurulum yedek olarak kalabilir.

## Windows Server + IIS (marina.example.com)

IIS yalnızca kapı görevi görür: istekleri aynı sunucuda `127.0.0.1:8780`'de çalışan panele iletir
(`web.config`). Panel IIS uygulama havuzunda değil, Görev Zamanlayıcı'daki `\Liman\Panel` görevinde çalışır.
Bu yüzden çalışan klasörü (`C:\liman-sistem`) olduğu gibi kopyalamak yetmez: `.venv` bu bilgisayara bağlıdır
ve veritabanı klasörde değil PostgreSQL'dedir. Sıra şöyledir:

**Bu bilgisayarda**
1. `tasima_paketle.ps1 -GorevleriDurdur` çalıştırın. Masaüstünde `liman-paket-<tarih>\liman-sistem` oluşur
   (kod, model, veritabanı yedekleri, bağlantı ayarları).

**Sunucuda**
2. Python 3.11 ("Add to PATH" işaretli) ve PostgreSQL kurun.
3. Paketteki `liman-sistem` klasörünü `C:\liman-sistem`'e kopyalayın (kullanıcı profili altına değil).
4. `C:\liman-sistem\SUNUCU_KUR.cmd` dosyasına çift tıklayın (yönetici izni ister). Sırayla:
   - `tasima_kur.ps1`: Python ortamı, veritabanlarının geri yüklenmesi, testler, açılışta başlayan görevler.
     PostgreSQL `postgres` parolası bir kez sorulabilir.
   - `iis_kur.ps1`: IIS, URL Rewrite 2.1 ve ARR 3.0'ı yoksa kurar (internetsiz sunucuda MSI dosyalarını
     `kurulum\` klasörüne koyun), vekil ayarlarını yapar, `backend\.env`'e site adını ve güvenli çerez ayarını
     yazar, 8780'i dışarıya kapalı tutar, 80/443'ü açar, paneli yeniden başlatır.
5. `marina.example.com` sertifikasını sunucuya yükleyin (Sertifikalar > Kişisel).
6. IIS Yöneticisi > Siteler > Web Sitesi Ekle:
   - Site adı: `marina.example.com`
   - Fiziksel yol: `C:\liman-sistem`
   - Bağlama: https, 443, ana bilgisayar adı `marina.example.com`, SNI gerekli, sertifika `marina.example.com`
7. `SUNUCU_KUR.cmd`'yi bir kez daha çalıştırın: siteyi ve `https://marina.example.com/` yanıtını denetler.
8. Panelde yönetici parolasını değiştirin; paketteki `tasima` klasörünü silin (parola ve yedek içerir).

HTTP ile gelen istek HTTPS'e yönlenir. Klasördeki dosyalar (`backend\.env`, `tasima\`, `data\` …) IIS'ten
hiçbir zaman sunulmaz. DNS'te `marina.example.com` bu sunucuyu göstermelidir. Taşıma bitince eski
bilgisayardaki görevleri durdurun; iki yerde birden sayım yapılmasın.
