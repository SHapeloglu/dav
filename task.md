# task.md — DAV Web App Görevleri

## 🔜 Sıradaki

- [ ] 2026-11-24 Tarayıcıda doğrulama (gerçek kullanım): metne dök ve "⬆ Öne al", Metinler bölümünde .mp3 indirme, Ezber listeleri (ekleme, düzenleme, CSV içe/dışa aktarım, seslendirme), "Yalnızca ses (MP3)" modu, İşlenmiş videolarda "Ses" filtresi, ⋯ menüsünün sol kenarda açılması.
- [ ] Çeviri kalitesi (kısmen): tek kelime çevirisi açgözlü çözümlemeye geçirildi (2026-11-27; 40 kelimelik yerel denemede tek karşılık; 2026-11-28 canlıya alındı, `lantern` → `fener` doğrulandı). Kalan: (a) ✓ 2026-11-28 `translations` önbelleği temizlendi (yedek: `/root/dav_backup/translations.20261128-100654.sql`), kelimeler yeni yöntemle yeniden üretiliyor; (b) cümle çevirisinde tekrar sorunu: ✓ 2026-11-30 `e18a3e3` canlıya alındı (çıktı kaynak cümle sayısıyla kırpılıyor, tekrarlar atılıyor; canlı test temiz). Eski 28 `sentence_translations` satırı (döngülü çıktılar) 2026-11-30 onayıyla silindi (yedek `/root/dav_backup/sentence_translations.20261130-082711.sql`), (c) ✓ 2026-11-30 `WORD_OVERRIDES` (87 sık kelime, `app.py`): model çıktısı zayıf/boş olan kelimeler elle düzeltildi (`leave` → `ayrıl / bırak / izin`, `place` → `yer`, `make` → `yap`, `park` → `park`); önbellek, düzeltme varsa yeniden yazılıyor. Yerelde Flask test istemcisiyle doğrulandı. ✓ 2026-11-30 `7e338a2` canlıya alındı (yedek `/root/dav_backup/app.py.20261130-111127`), canlıda `leave` → `ayrıl / bırak / izin`. Ezber listesinde düzenleme mevcut.
- [x] 2026-11-30 Gerçek model MP3 girdisiyle uçtan uca test edildi: yerelde faster-whisper 1.2.1 + av 12.3.0 (sunucu sürümleriyle aynı), `small`, int8, CPU. Piper ile üretilen 6,8 sn İngilizce MP3 → worker'ın `extract_audio` ile WAV → 3 cümle birebir doğru yazıldı (9,4 sn). Sunucuda test edilmedi (kuyruk akışı değişmedi).
- [ ] Eski dosya temizliği: `uploads/` ve `outputs/` için yaş/kota bazlı temizlik (2026-11-27 ölçümü: `uploads/` 23 MB / 30 dosya, `outputs/` 258 MB / 80 dosya; temizlik kodu yok). Yetim dosya taraması (2026-11-27): kayıtsız dosya yok, DB'deki 28 video diskte mevcut. Yaş bazlı kural hâlâ gerekli. Metin ve MP3 önbellekleri de bu kapsama girsin.
- [x] `venv/` (sunucuda 23 MB) 2026-11-30 onayıyla sunucudan taşındı: `/root/dav_backup/venv.20261130`. Yalnız pasif `dav-web.service` kullanıyordu; imaj kendi ortamını kullanıyor, `dav-web` 200. Pasif birim artık çalışmaz (gerekirse yedekten geri alınır).
- [ ] `uploads/` ve `outputs/` yaş temizliği: 2026-11-30 ölçümü, 30 günden eski dosya yalnızca 1+1. `outputs/` kütüphanedeki 28 videonun çıktısı olduğu için toplu silme yapılmadı. Saklama süresi kararı kullanıcıdan beklenir.
- [ ] Sunucu: `deploy/dav-transcribe.*` dosyaları repoda; canlıda `/etc/systemd/system/` altına kopyalanıp etkinleştirildi (2026-11-23). Repodaki değişiklikler canlıdakiyle aynı tutulmalı.

## 🚧 Devam Eden

_(şu anda boş)_

## ✅ Tamamlanan

- [x] 2026-11-30 — Kare yakalama (yerel): önizlemedeki ham kare tarayıcıda JPEG olarak indirilir (`kare_SS-DD-SS.jpg`). Sunucu değişikliği yok, tarayıcı testinde doğrulandı (2. saniye karesi). ✓ 2026-11-30 kullanıcı onayıyla canlıya alındı (yedek `/root/dav_backup/frame-20261130-163552/`), `dav-web` 200.

- [x] 2026-11-30 — Ezber çalışma modu (yerel): "▶ Çalış" ile tekrar zamanı gelen kelimeler kart olarak sorulur ("Göster", "Bildim", "Bilmiyorum"). Leitner kutuları 0/1/3/7/14 gün (`vocab_review`). Liste/kelime silinince ilerleme de silinir. "İlerlemeyi sıfırla" düğmesi. Uç noktalar Flask test istemcisiyle doğrulandı; tarayıcıda tıklama henüz denenmedi. ✓ 2026-11-30 kullanıcı onayıyla canlıya alındı (yedek `/root/dav_backup/ui-20261130-162653/`); `dav-web` 200, yeni düğmeler sayfada, `vocab_review` tablosu oluştu.

- [x] 2026-11-27 — Repo temizliği: `app.py_v1` kaldırıldı (`.dockerignore` ve CLAUDE.md güncellendi); kullanılmayan `goBack`, `loadAccState`, `saveAccState` (ve `dav_acc_open` localStorage kaydı) ile `.lib-delete-btn`, `.pl-box`, `.sec-head`, `.sec-title`, `.step-tc` CSS kuralları silindi.
- [x] 2026-11-27 — `TODO(kontrol)` maddeleri kodda kontrol edildi: `formatDuration` önce yuvarlıyor (0:60 oluşmaz), CRF `Number.isNaN` ile doğru okunuyor (0 girilebilir), `deleteItem` ve `startInlineRename` `res.ok` kontrol ediyor. Kod incelemesiyle doğrulandı; tarayıcıda test edilmedi.
- [x] 2026-11-27 — `dav-web` log sınırı (10 MB x 3) `docker-compose.yml`'e eklendi (`d5fefb6`), sunucuda uygulandı; konteyner yeniden oluşturuldu, `http://127.0.0.1:8001/` 200 döndü. Eski compose yedeği `/root/dav_backup/` altında. `transcribe` servisi `run --rm` ile çalıştığı için eklenmedi.
- [x] 2026-11-27 — Gece çalışması doğrulandı: 25 Kasım gecesi kuyruktaki 13 iş 01:00–04:19 arasında tamamlandı; 26–27 Kasım geceleri kuyruk boş çıktı. Kuyrukta bekleyen iş yok.
- [x] 2026-11-24 — Commit ve push: `3bd6334` (`origin/main`).
- [x] 2026-11-24 — Öncelik: bekleyen metin işi "⬆ Öne al" ile sıranın başına alınır (`priority` sütunu, işçi `priority DESC` ile alır).
- [x] 2026-11-24 — Metinler bölümü: tamamlanmış metinler; .txt, .srt, .mp3 indirme; arama. MP3 ilk istekte üretilir ve saklanır; video silinince dosyalar da silinir.
- [x] 2026-11-24 — Yalnızca ses (MP3) çıktı modu: görüntü ayarları pasif, ses kbps 64/96/128/192 (varsayılan 128), kütüphanede "ses" etiketi, `.mp3` indirme.
- [x] 2026-11-24 — İşlenmiş videolarda Tümü / Video / Ses filtresi (sayılarla).
- [x] 2026-11-24 — Ezber listeleri: kelime ekleme (kaynak video, zaman, örnek cümle ve çevirisi), düzenleme, CSV içe/dışa aktarım (UTF-8 BOM), seslendirme (tarayıcı; hız ve ses seçimi), liste adı önerisi (video adı).
- [x] 2026-11-24 — Çeviri: yerel model (`opus-mt-tc-big-en-tr`, CTranslate2 int8), kelime ve cümle çevirisi, önbellek, açılışta ön yükleme. Telifli metnin tamamı çevrilmez.
- [x] 2026-11-24 — ⋯ menüsü ekran kenarında kesilmiyor (sola yakın kartlarda sağa açılıyor). "Metne dök" kuyrukta/işlenirken "✓ Kuyruğa eklendi" ya da "✓ Metin işleniyor" gösterir.
- [x] 2026-11-23 — Metne dökme: iş kuyruğu, "Metin işleri" paneli (durum, sonraki gece çalışması, iptal), gece işçisi (faster-whisper, İngilizce sabit), gece zamanlayıcısı (01:00 TR). AutoSleep değiştirilmedi.
- [x] 2026-11-23 — `dav-web` saat dilimi Europe/Istanbul (kayıt zamanları Türkiye saatiyle).
- [x] 2026-11-19 — Basic auth şifresi değiştirildi (kullanıcı adı aynı; şifre yalnız `/root/.dav_web_giris`, 600). Yanlış şifre 401.
- [x] 2026-11-19 — `deploy/dav-web.service` (8001, 1 worker) ve `deploy/nginx_dav_web.conf` (`auth_basic`, proxy 8001) canlıyla eşitlendi.
- [x] 2026-11-19 — Canlı kod, md dosyaları ve Docker dosyaları commit edildi ve push edildi (`c90ec80`, sonra `de72d8b`, public repo `main`).
- [x] 2026-11-18 — Canlı çalıştırma yolu netleşti: Docker `dav-web`. `Exited` durumu AutoSleep'in 5 dk boşta kalınca durdurmasından kaynaklanıyor. systemd `dav-web.service` pasif.
- [x] 2026-11-18 — `upscale` (0.1–4) ve `crf` (0–51) sınırları sunucu tarafında var; `enhance` ve `preset` beyaz listede.
- [x] 2026-11-06 → 11-07 — Ses bitrate seçimi, CRF seçimi, NDJSON ilerleme, zaman çizelgesi, klavye kısayolları, akordiyon, çoklu izleme listesi (migrasyon: eski liste "Ana liste"), "Yeniden İşle" çıktıdan devam.
- [x] 2026-10-18 — Erişim koruması: nginx basic auth.
- [x] 2026-10-05 — Çalışma dosyaları kod ve canlı servis incelenerek yeniden yazıldı.
- [x] 2026-07-20 — İlk commit (önizleme, kırpma, iyileştirme, kütüphane).
