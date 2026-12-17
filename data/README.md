# data/

Bu klasördeki büyük dosyalar git'e girmez (`.gitignore`).

| Klasör | İçerik |
| --- | --- |
| `videos/` | Kayıtlı kamera görüntüleri: `kamera1.mp4`, `kamera2.mp4` |
| `frames/` | Etiketleme için videolardan çıkarılan kareler |
| `snapshots/` | Geçiş anında kaydedilen kareler |
| `outputs/` | Pipeline çıktıları (olay CSV dosyaları, raporlar) |
| `ground_truth/` | Elle hazırlanan referans geçiş listeleri (git'e girer) |

## Referans listesi (ground truth) nasıl hazırlanır?

1. `ground_truth/kamera1.csv` dosyasını oluşturun; ilk satır başlık: `camera_id,timestamp,direction,vessel_class,note`.
2. Videoyu izleyip her gerçek geçişi bir satır olarak yazın:
   - `camera_id`: `kamera1` veya `kamera2`
   - `timestamp`: Geçişin gerçek saati, ISO formatında (`2026-11-01T08:14:32`). Araç ikinci çizgiyi geçtiği an.
   - `direction`: `entry` (giriş) veya `exit` (çıkış)
   - `vessel_class`: `yat`, `tekne`, `bot`, `kano`, `jetski`, `diger`
   - `note`: İsteğe bağlı (geri manevra, iki araç aynı anda, gece vb.)

Videonun başlangıç saatini bilmek önemlidir: pipeline ve referans listesi aynı saat düzlemini kullanmalıdır.
