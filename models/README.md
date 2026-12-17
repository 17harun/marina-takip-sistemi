# models/

Model ağırlıkları git dışında tutulur (`*.pt`, `*.onnx`).

- Faz 1: hazır `yolo11s.pt` (ilk çalıştırmada Ultralytics otomatik indirir; yalnızca tek "boat" sınıfı)
- Faz 2: limana özel ince ayarlı model, örn. `liman-v1.pt`. `configs/cameras.yaml` içindeki `model.weights` buna çevrilir.

Lisans notu: Ultralytics YOLO AGPL-3.0 lisanslıdır. Ticari teslimde kurumsal lisans ya da
Apache lisanslı bir alternatif değerlendirilmeli (analiz raporu, Teknik mimari bölümü).
