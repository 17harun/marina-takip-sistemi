# frontend/

Marina Takip Sistemi web paneli. Derleme adımı yoktur: sade HTML, CSS ve JavaScript. Dosyaları
sunucu (`backend/`) `/static` altından verir; sayfa `http://127.0.0.1:8780` adresinde açılır.

```
app/
  index.html   sayfa iskeleti, yan menü
  theme.js     açık / koyu tema seçimi (sayfa çizilmeden önce yüklenir)
  app.js       ekranlar, API çağrıları, grafikler, video üzerindeki çizgi ve kutular
  app.css      tasarım: renkler ve ölçüler en baştaki değişkenlerdedir
  img/         giriş fotoğrafı ve sekme simgesi
```

Ekranlar (adres çubuğundaki `#/...`):

| Ekran | Kimler | Ne yapılır |
|---|---|---|
| Giriş `#/giris`, Parola `#/parola` | herkes | oturum açma, parola değiştirme |
| Ana sayfa `#/` | herkes | giriş/çıkış sayıları, türe göre tablo, saatlik grafik, son geçişler, doğruluk |
| Kamera `#/kamera/<kimlik>` | herkes | kayıt cihazından video, çizgiler, takip kutuları, zaman şeridi, geçiş listesi |
| Sorular `#/sorular` | operatör, yönetici | sistemin emin olmadığı geçişleri doğrulama |
| Etiketler `#/etiketler` | operatör, yönetici | verilen etiketleri gözden geçirme ve düzeltme |
| Yönetim `#/yonetim`, Çizgiler `#/cizgiler/<kimlik>` | yönetici | kamera adı, çizgi ve saat farkı, kullanıcılar, denetim kaydı, veri seti |

Notlar:
- Güvenlik başlığı (CSP) dışarıdan betik, yazı tipi ya da stil yüklemeye izin vermez; her şey bu klasördedir.
- Tema seçimi tarayıcıda saklanır; seçim yoksa işletim sisteminin açık/koyu ayarı izlenir.
- Dosya değişince tarayıcının eskisini kullanmaması için `index.html` içindeki `?v=` sayısı artırılır.
- Klavye: 1–8 tür, Q W E R araç değil, Y yön yanlış, K çerçeve yanlış, Boşluk atla, Z geri al,
  P oynat/durdur, [ ] önceki/sonraki geçiş, B takip kutuları, ← → Etiketler'de önceki/sonraki.

## Görseller

Giriş ekranındaki fotoğraf (`img/giris*.webp`): Wikimedia Commons, "Aerial view of a marina (Unsplash).jpg", CC0 (kamu malı). 16:9 kırpılıp küçültüldü.
