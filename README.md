# Marina Takip Sistemi: Yat Limanı Deniz Aracı Giriş-Çıkış Takibi

Yat limanının iki geçiş noktasındaki kameralardan deniz araçlarını tespit eden,
türlerine göre sınıflandıran ve giriş-çıkış hareketlerini tarih-saatle kaydeden sistem.

Analiz raporu: https://claude.ai/artifact/LJkZp184jtZ28zYTf2sUek

## Klasör yapısı

| Klasör | İçerik | Faz |
| --- | --- | --- |
| `configs/` | Kamera, sanal çizgi ve model ayarları (`cameras.yaml`) | 0–1 |
| `data/` | Videolar, kareler, referans listeleri, çıktılar (büyük dosyalar git dışı) | 0–1 |
| `vision/` | Python görüntü işleme modülü: tespit, takip, çizgi durum makinesi, değerlendirme | 1–2 |
| `models/` | Eğitilmiş model ağırlıkları (git dışı) | 2 |
| `db/` | PostgreSQL şema taslağı | 3 |
| `backend/` | FastAPI arka uç (henüz başlanmadı) | 3 |
| `frontend/` | Next.js yönetim paneli (henüz başlanmadı) | 3 |

## Kurulum

Python 3.10 veya üstü gerekir.

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e "vision[dev]"            # çekirdek + testler (hafif)
pip install -e "vision[detect]"         # YOLO + OpenCV (PyTorch dahil, büyük)
```

GPU ile çalıştırmak için CUDA'lı PyTorch'u önce kurun:
https://pytorch.org/get-started/locally/

## Faz 0–1 iş akışı

1. Videoları `data/videos/kamera1.mp4` ve `data/videos/kamera2.mp4` olarak koyun.
2. Teknik özellikleri çıkarın:
   ```bash
   liman probe
   ```
3. Her kamera için A ve B çizgilerini belirleyin, `configs/cameras.yaml` dosyasına yazın:
   ```bash
   liman lines --camera kamera1 --pick
   liman lines --camera kamera1          # kontrol için data/outputs/kamera1_cizgiler.png
   ```
4. Önce kısa bir kesit, sonra videonun tamamı üzerinde çalıştırın (başlangıç saati yapılandırmadaki `recording_start`):
   ```bash
   liman run --camera kamera1 --max-seconds 600 --show
   liman run --camera kamera1
   ```
   Her kamera için `roi` ile yalnızca su bölgesi modele verilir. Hız için model TensorRT FP16'ya
   çevrilebilir (önce `pip install tensorrt onnx onnxslim`; motor ekran kartına özeldir):
   ```bash
   liman export          # çıktıdaki weights / imgsz / half satırlarını configs/cameras.yaml'a yazın
   ```
5. Referans listesini inceleme sayfasıyla hazırlayın. Sayfa, sistemin bulduğu her geçişi ve kaçırmış
   olabileceği anları (`liman survey` izlerinden) kısa kare dizileri olarak gösterir; her birini
   giriş / çıkış / geçiş değil diye işaretleyip "Referans CSV indir" ile `data/ground_truth/` altına kaydedin:
   ```bash
   liman review          # data/review/<zaman>/index.html
   ```
   Tam doğruluk için bir saatlik bölümü baştan sona izleyip listede olmayan geçişleri sayfadan elle ekleyin.
6. Sonucu referans listesiyle karşılaştırın:
   ```bash
   liman evaluate --ground-truth data/ground_truth/kamera1.csv --events data/outputs/kamera1_<zaman>/events.csv
   ```

## Arayüz ve veritabanları

Sunucu (FastAPI), iki PostgreSQL veritabanı (işletim + eğitim veri seti), oturum açma ve roller:
kurulum ve kullanım için [backend/README.md](backend/README.md). Arayüz `frontend/app/` altında;
açılışta ana sayfa, kamera ekranında video + zaman şeridi + doğrulama, yönetici için çizgi düzenleme.

## Testler

```bash
cd vision
pytest
```

Çift çizgi durum makinesinin testleri (`vision/tests/test_line_crossing.py`) şu senaryoları kapsar:
geri manevra, çizgiler arasında bekleme, zaman aşımı, çizgi üzerinde titreme, tek karede iki çizgi,
takip ID'sinin değişmesi, aynı anda geçen iki araç, kısa izler ve tür oylaması.

## Giriş-çıkış mantığı

Her kamerada birbirine yakın iki sanal çizgi (A, B) bulunur. Bir iz önce A'yı sonra B'yi geçerse
ve kameranın `entry_order` değeri `AB` ise giriş sayılır; ters sıra çıkıştır. Ayrıntılar
`vision/src/liman_vision/line_crossing.py` dosyasının başındaki açıklamadadır.

Kapsam dışı: tekne kimliği, isim, plaka veya RFID tanıma.
