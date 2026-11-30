# session.md — DAV Web App Oturum Günlüğü

---

## 2026-11-28
**Yapılanlar:** `cbd1829` (ölü kod ve `app.py_v1` temizliği) ve `d5fefb6` (dav-web log sınırı) push edildi. Tek kelime çevirisi açgözlü çözümlemeye alındı (`729998f`), sunucuda `app.py` yedeklenip güncellendi, `dav-web` imajı yeniden derlendi ve konteyner yeniden başlatıldı; `http://127.0.0.1:8001/` 200. Canlı test: `lantern` → `fener` (yeni), önbellekteki `house`, `run`, `leave` eski değerleri koruyor.
**Kararlar / neden:** Tek kelimede ışın araması yerine açgözlü çözümleme (tek karşılık, tekrar yok). Kaynak kelime aynen dönerse (`run`) ışın araması ile en fazla 3 alternatif. Önbellek temizlendi (kullanıcı onayıyla; `translations` 1516 satır, yedek `/root/dav_backup/translations.20261128-100654.sql`). `sentence_translations` (28 satır) dokunulmadı. Canlı kontrol: `house`→`ev`, `run`→`koşmak / koşu / koş`, `leave`→`izne`, `book`→`kitap`.
**Açık sorunlar:** Cümle çevirisinde tekrar ("..."). `leave` → `izne` zayıf. Tarayıcı doğrulaması (kullanıcıda). `venv/` ve log kararı tamamlanmadı. `3cf5465` push'landı; `task.md`/`session.md` bu günkü değişiklikler yerelde.
**Sıradaki adım:** Önbellek temizliği onayı; cümle çevirisinde tekrar düzeltmesi.

**Ek (2026-11-30):** Cümle çevirisi tekrar düzeltmesi yerelde yapıldı (`translate_many`, `_clean_sentence_output`): decode uzunluğu 2×kaynak, çıktı kaynak cümle sayısıyla kırpılıyor, aynen tekrar eden cümleler atılıyor. Yerel gerçek model testinde "The weather is nice today." → "Bugün hava güzel, bugün hava çok güzel..." Sunucuya alındı: `app.py` yedeği `/root/dav_backup/app.py.20261130-102530`, imaj yeniden derlendi, `dav-web` başlatıldı, `127.0.0.1:8001` 200. Canlı test: "The weather is nice today." → "Bugün hava güzel, bugün hava çok güzel...". 2026-11-30: ezber çalışma modu (Leitner kutuları, `vocab_review`) `e15bd27` ile yapıldı ve kullanıcı onayıyla canlıya alındı (yedek `/root/dav_backup/ui-20261130-162653/`, `dav-web` 200). Tarayıcıda tıklama akışı henüz doğrulanmadı. 2026-11-30: gerçek model MP3 testi yerelde yapıldı (3 cümle doğru). Kelime sözlüğü (`WORD_OVERRIDES`, `7e338a2`) kullanıcı onayıyla canlıya alındı (yedek `/root/dav_backup/app.py.20261130-111127`), `dav-web` 200, `leave`/`place`/`make` canlıda doğru. Kullanıcı onayıyla eski döngülü 28 `sentence_translations` satırı silindi (yedek: `/root/dav_backup/sentence_translations.20261130-082711.sql`); tabloda 3 yeni satır kaldı.


## 2026-11-27
**Yapılanlar:** Sunucu incelemesi (salt okunur): DAV klasöründe 500 MB üstü dosya yok (en büyük 34 MB). Ölçüm: `uploads/` 23 MB, `outputs/` 258 MB, `models/` 695 MB, `venv/` 23 MB. Etiketsiz `0b0fe474be67` imajının `bist-tahmin` projesine ait olduğu belirlendi (DAV değil, silinmedi). Gece işçisi kontrolü: 25 Kasım gecesi 13 iş tamamlandı, sonraki geceler kuyruk boş. Repo temizliği: `app.py_v1` kaldırıldı; kullanılmayan `goBack`, `loadAccState`, `saveAccState` ve `dav_acc_open` kaydı, beş ölü CSS kuralı silindi. TODO(kontrol) maddeleri kodda doğrulandı.
**Kararlar / neden:** Ölü kod ve eski yedek silindi (git geçmişinde kalır). Etiketsiz imaj DAV'a ait olmadığı için dokunulmadı. Sunucuda silme ve log sınırı için onay beklenir.
**Açık sorunlar:** Tarayıcı doğrulaması yapılmadı (kullanıcıda). Çeviri kalitesi. Gerçek model MP3 testi. `uploads/` ve `outputs/` temizliği. Docker log sınırı. `venv/` kaldırma kararı.
**Sıradaki adım:** Tarayıcı doğrulamasının sonucunu al; log sınırı ve `venv/` için onay.

## 2026-11-24
**Yapılanlar:** Öncelik (bekleyen metin işini öne alma), Metinler bölümü (.txt, .srt, .mp3), yalnızca ses (MP3) çıktı modu, İşlenmiş videolarda Tümü/Video/Ses filtresi, ezber listeleri (kelime ekleme, düzenleme, CSV içe/dışa aktarım, seslendirme ve ses/hız seçimi, liste adı önerisi), yerel çeviri (kelime ve cümle, önbellekli, açılışta ön yüklemeli), ⋯ menüsünün ekran kenarında kesilmemesi, "Metne dök" durum etiketleri. Tüm md dosyaları bugünkü duruma göre güncellendi (commit edilmedi).
**Kararlar / neden:** Çeviri için Argos Translate kullanılmadı (torch/CUDA bağımlılıkları GB boyutunda); CTranslate2 ile `opus-mt-tc-big-en-tr` seçildi. Telifli metnin tamamının toplu çevirisi yapılmıyor; yalnızca kullanıcının seçtiği kelimeler ve kısa cümleler çevriliyor. YouTube indirme yok. Ezber listesindeki kelimeler için kaynak zaman ve örnek cümle (tek cümle) kaydediliyor. Gece işçisi ayrı konteyner (compose profili) olarak çalışıyor; AutoSleep listesine dokunulmadı.
**Açık sorunlar:** Commit ve push onayı bekleniyor. Tarayıcıda uçtan uca doğrulama yapılmadı (metne dök, Metinler, MP3, ezber, seslendirme, filtre, öncelik). Çeviri kalitesi tek kelimede bazen birden çok karşılık veriyor. Gerçek model MP3 girdisiyle henüz test edilmedi. Kuyrukta 13 bekleyen iş var.
**Sıradaki adım:** Commit/push onayı al; tarayıcı doğrulamasını yap; ilk gece çalışmasının sonucunu kontrol et.

## 2026-11-23
**Yapılanlar:** Metne dökme hattı kuruldu: iş kuyruğu (`transcribe_jobs`), "Metin işleri" paneli (durum, sonraki gece çalışması, iptal), gece işçisi (`transcribe_worker.py`, faster-whisper `small`, int8, CPU), `dav-transcribe` imajı (compose profili `transcribe`, 3 GB), gece zamanlayıcısı `deploy/dav-transcribe.timer` (01:00 Türkiye saati) sunucuda etkinleştirildi. Kelime listesi (Kelimeler sekmesi) ve metin kutusunda zaman damgalı satırlar, cümle başına satır ve cümle çevirisi düğmesi eklendi. `dav-web` saat dilimi Europe/Istanbul yapıldı.
**Kararlar / neden:** Model önbelleği `/models/hf` (yazılabilir). İngilizce videolar için dil İngilizce sabitlendi; Türkçe zorlandığında çıktı bozuluyor ve işlem çok yavaşlıyordu (28 dk → İngilizce ile 8,5 dk). CPU thread ayarı 6 yapıldı. İptal: bekleyen iş hemen iptal edilir, çalışan iş işçinin bir sonraki kontrolünde durur.
**Açık sorunlar:** Gece işçisi tüm kuyruğu bir gecede bitirmeyebilir. Bu yüzden öncelik özelliği eklendi.
**Sıradaki adım:** Öncelik ve Metinler gibi arayüz özelliklerini sürdür.

## 2026-11-19
**Yapılanlar:** Canlıdan alınan kod, md ve Docker dosyaları `c90ec80` commit'i ile GitHub `main`'e push edildi. Basic auth kullanıcı adı md dosyalarından çıkarıldı (`f6caa28`, `5b59f01`). Basic auth şifresi değiştirildi. `deploy/dav-web.service` (8001, 1 worker) ve `deploy/nginx_dav_web.conf` (`auth_basic`) canlıyla eşitlendi (`84af4b8`). CLAUDE.md son commit bilgisi `de72d8b` ile düzeltildi.
**Kararlar / neden:** Kullanıcı onayıyla push yapıldı. Basic auth kullanıcı adı geçmiş commit'lerde kalıyor; geçmişi yeniden yazmak için force-push gerekir, yapılmadı.
**Açık sorunlar:** Tarayıcı doğrulaması (yeniden işleme, listeler, akordiyon) yapılmadı.
**Sıradaki adım:** Tarayıcı doğrulamasını yap.

## 2026-11-18
**Yapılanlar:** Canlı sunucuya erişim sağlandı; canlıdaki kod ve md dosyaları yerel repoya alındı. Kontroller: `docker ps -a`, `docker logs dav-web`, `systemctl is-enabled dav-web`, `ss -ltn`, `/opt/autosleep/autosleep.py` (`TIMEOUT = 300`), `ek_projeler.py`. Canlı kodda `upscale` (0.1–4), `crf` (0–51), `preset` ve `enhance` (beyaz liste) sınırları doğrulandı.
**Kararlar / neden:** `dav-web` konteynerinin `Exited` durumu bir arıza değil: AutoSleep 5 dakika boşta kalan konteyneri durduruyor, istek gelince uyandırıyor. Canlı yol Docker olarak kabul edildi; systemd birimi pasif.

## 2026-11-06 → 2026-11-07 (dosya tarihlerine göre)
**Yapılanlar:** Ses bitrate seçimi (16–192 kbps; varsayılan 64 kbps stereo; 32 ve altında mono). CRF seçimi (Yüksek 18, Dengeli 23, Küçük dosya 24). İşlem ilerlemesi NDJSON akışıyla. Zaman çizelgesi ve klavye kısayolları. Akordiyon (kapalı başlar). Birden fazla adlandırılmış izleme listesi (eski liste "Ana liste" olarak taşındı, `playlist` → `playlist_legacy`). "Yeniden İşle" kaynak silinmişse çıktı üzerinden çalışıyor.
**Kararlar / neden:** Dosya boyutunun büyük kısmı ses akışından geldiği için ses bitrate'i düşürülebilir hale getirildi. H.264 korundu; H.265 ve AV1 avantaj sağlamadı.
**Açık sorunlar:** Yeniden işleme ve çoklu liste tarayıcıda gerçek kullanımla doğrulanmadı. Kaynak yokken kırpma geri yüklenmiyor.

## 2026-10-25
**Yapılanlar:** Proje md denetimi. `CLAUDE.md`, `architect.md` ve `task.md` gerçeklikle eşitlendi. Kontroller: `git log`/`git status`, `systemctl`, `docker ps -a`, nginx sitesi, `app.py` route ve parametre kodu.
**Kararlar / neden:** Kod, compose, deploy dosyaları, nginx ve servisler değiştirilmedi; yalnız md dosyaları yazıldı.

## 2026-10-18
**Yapılanlar:** `videoperfect.kelvinaydinlatma.com.tr` için nginx basic auth eklendi. Şifresiz/yanlış şifre 401, doğru şifre 200.
**Kararlar / neden:** Basic auth uygulama koduna dokunmadan, tek satırla geri alınabilir şekilde eklendi. Şifre md dosyasına yazılmadı.

## 2026-10-05

- Şablondan üretilmiş çalışma dosyaları kod ve canlı servis incelenerek yeniden yazıldı.
- Tespitler: deploy dosyaları 8000 portunu gösteriyor, canlı 8001; kimlik doğrulama yok.

---

## 2026-07-04 → 2026-07-20

- 07-04: nginx sitesi etkinleştirildi (videoperfect alan adı, certbot).
- 07-20: İlk commit — DAV Web App, Dahua kamera kaydı önizleme/kırpma aracı.

---

### Kayıt Şablonu

```markdown
## YYYY-AA-GG
**Yapılanlar:** ...
**Kararlar / neden:** ...
**Açık sorunlar:** ...
**Sıradaki adım:** ...
```
