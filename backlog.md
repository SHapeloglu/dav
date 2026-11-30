# backlog.md — DAV Web App Fikir Havuzu

- İşleri arka plan kuyruğuna taşı (RQ / thread + durum sorgulama) ve ilerleme yüzdesi (ffmpeg `-progress`). _Not (2026-11-24): metin işleri için kuyruk ve gece işçisi yapıldı; video işleme hâlâ senkron._
- Zaman damgası/tarih bindirme (kamera saati) ve kare yakalama (JPEG). _Not (2026-11-30): kare yakalama yapıldı (önizlemedeki ham kare tarayıcıda JPEG olarak iner); zaman damgası bindirme hâlâ açık._
- Çoklu kamera kanalı içeren DAV dosyalarında kanal seçimi.
- Daha iyi büyütme için AI süper çözünürlük (Real-ESRGAN) — GPU gerektirir.
- Kullanıcı bazlı kütüphane.
- Metin çıkarma hızı: GPU ya da daha hızlı bir model ile gece penceresini kısaltmak (2026-11-24, şu an CPU'da `small` ~8,5 dk / 5 dk video).
- Çeviri kalitesi: tek kelime karşılıkları için sözlük ya da bağlamlı çeviri (2026-11-24).
- Kuyruk sınırı: gece başına en fazla iş sayısı (2026-11-24; öncelik özelliği ile birlikte değerlendirilecek).
- Ezber listesi çalışma modu: kart görünümü, "bildim / bilmiyorum" ve aralıklı tekrar (2026-11-24). _Not (2026-11-30): Leitner kutuları (0,1,3,7,14 gün), `vocab_review` tablosu ve arayüz yapıldı; yerelde test edildi, canlıya alınmadı._

## Ekleme Şablonu

```markdown
### Başlık
- **Kategori:** yeni özellik / iyileştirme / teknik borç / araştırma
- **Neden:** kısa gerekçe
- **Notlar:** büyüklük, bağımlılıklar, riskler
```
