# CLAUDE.md — DAV Web App (VideoPerfect)

Dahua güvenlik kamerası kayıtlarını (`.dav`, ayrıca mp4/avi/mkv/mov) tarayıcıdan yükleyip önizleme, **zaman aralığı kırpma**, **görüntü alanı kırpma (crop)**, iyileştirme (hqdn3d gürültü azaltma + unsharp + eq), büyütme (upscale) ve H.264'e dönüştürme yapan Flask + ffmpeg uygulaması. Yüklenen/üretilen videolar SQLite kütüphanesinde (`library.db`) listelenir; yeniden adlandırılır, silinir, izleme listelerine eklenir.

Ek özellikler: **metne dökme** (faster-whisper, gece kuyruğu), **kelime ve cümle çevirisi** (yerel CTranslate2 modeli, İngilizce→Türkçe), **ezber listeleri** (CSV içe/dışa aktarım, seslendirme), **Metinler** bölümü (.txt, .srt, .mp3), **yalnızca ses (MP3)** çıktı modu.

- **GitHub:** `SHapeloglu/dav` — **PUBLIC repo**. Son commit `de72d8b` (2026-11-19). 2026-11-24 itibarıyla commit edilmemiş büyük değişiklikler var (aşağıdaki listeye bak). Commit/push için kullanıcı onayı gerekir.
- **Canlı:** Docker `dav-web` (`/var/www/dav_web_app`, compose, `127.0.0.1:8001`, `mem_limit 1g`, `TZ=Europe/Istanbul`, `uploads/`, `outputs/`, `library.db`, `models/translate` salt okunur bağlı).
  - **AutoSleep** (`/opt/autosleep`): yalnızca `dav-web`'i yönetir. 5 dakika boşta kalınca `docker stop`, istek gelince 7999 üzerinden uyandırır. `Exited` görünmesi normaldir. `dav-transcribe` bu listede **değildir**.
  - **Gece işçisi** `dav-transcribe` (compose profili `transcribe`, `mem_limit 3g`): kuyruktaki metin işlerini işler. Zamanlayıcı `deploy/dav-transcribe.timer` her gece **01:00 Türkiye saati**'nde çalıştırır; işçi 07:00'de (TRANSCRIBE_END) yeni iş başlatmaz.
  - systemd `dav-web.service` **pasif**. Kullanılmıyor.
  - nginx `videoperfect.kelvinaydinlatma.com.tr` (certbot SSL, `client_max_body_size 2048M`, `auth_basic` = `/etc/nginx/htpasswd_dav`) → `127.0.0.1:8001`.
- Mimari: `architect.md` · Görevler: `task.md` · Fikirler: `backlog.md` · Günlük: `session.md`

## Komutlar

```bash
cd /var/www/dav_web_app
docker compose up -d --build dav-web                     # uygulamayı canlıya alma (templates/static imaja gömülü)
docker compose --profile transcribe build transcribe     # gece işçisi imajı (transcribe_worker.py / requirements-transcribe.txt değişince)
docker compose --profile transcribe run --rm -e TRANSCRIBE_END=23:59 transcribe   # işçiyi elle çalıştır (kuyruğu hemen işler)
systemctl list-timers dav-transcribe.timer               # gece zamanlayıcısının sonraki çalışması
docker logs -f dav-web                                   # log
python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt   # yerel: ffmpeg + ffprobe gerekli
python app.py                                            # yerel test
```

## Kurallar ve Tuzaklar

- **`deploy/` dosyaları canlıyla eşit (2026-11-19):** `dav-web.service` 8001 ve 1 worker kullanıyor; nginx örneğinde `auth_basic` var. `dav-transcribe.service/.timer` gece işçisi için. SSL/certbot blokları örneklerde yok. Canlı değişirse deploy dosyaları da güncellenmeli.
- Uzun ffmpeg işleri istek içinde senkron çalışıyor (gunicorn timeout 600 sn, tek worker) — büyük dosyada aynı anda ikinci istek bekler.
- İşleme isteği NDJSON akışı döner (`{"type":"progress"}`, `{"type":"done"}`, `{"type":"error"}`). İstemci bağlantıyı keserse ffmpeg öldürülür ve yarım çıktı silinir.
- ffmpeg her adımda önce akış kopyalama/hızlı yolu, hata olursa yeniden kodlamalı **fallback** komutunu dener; bu yapıyı koru (bazı DAV konteynerleri standart değil).
- `/api/process` parametreleri istemciden gelir ve liste argümanıyla `subprocess.run` (shell yok) çalışır. Doğrulanan sınırlar: `enhance` ve `preset` beyaz listede; `upscale` 0.1–4; `crf` 0–51 (boş ise 18); `audio_kbps` (video modu) 16–192, geçersizse 64. **Yalnızca ses** modunda (`audio_only: true`) görüntü ayarları yok sayılır, `audio_kbps` MP3 için 64/96/128/192 (varsayılan 128) kullanılır, çıktı `.mp3`dür.
- **Metne dökme:** İş yalnızca kuyruğa eklenir (`transcribe_jobs`); metin çıkarma gece işçisinde yapılır. Dil **İngilizce sabit** (`en`). Aynı video için bekleyen/çalışan iş ikinci kez açılmaz. Bekleyen işler "⬆ Öne al" ile öne alınabilir (`priority` sütunu). İşçi kuyruğu `priority DESC, created_at ASC` sırasıyla alır.
- **Çeviri:** Model `Helsinki-NLP/opus-mt-tc-big-en-tr`, CTranslate2 int8, `models/translate/opus-en-tr` (~230 MB, git'e eklenmez). `ctranslate2` ve `sentencepiece` dav-web imajında. Model uygulama açılırken arka planda yüklenir. Sonuçlar `translations` (kelime) ve `sentence_translations` (cümle) tablolarında önbelleğe alınır. Tek istekte en fazla 300 kelime, 400 karakter. **Telifli metnin tamamı toplu çevrilmez**; yalnızca kullanıcının seçtiği kelime/cümleler çevrilir. Argos Translate kullanılmadı (torch/CUDA bağımlılıkları GB boyutunda).
- **YouTube'dan indirme yok.** Üçüncü taraf indirme sitelerini entegre etmiyoruz.
- `uploads/`, `outputs/`, `library.db`, `models/` kullanıcı verisi — commit etme (sadece `.gitkeep`'ler izleniyor). `outputs/` içinde metin dosyaları (`<job_id>.txt/.srt`) ve MP3 önbelleği (`<job_id>_audio.mp3`) da bulunur; video silinince bunlar da silinir.
- Uygulamada kimlik doğrulama yok; koruma yalnız nginx basic auth. Doğrudan 8001'e erişilirse koruma yoktur. Şifre md dosyalarında yazmaz; yalnız `/root/.dav_web_giris` (600). Basic auth kullanıcı adı da md dosyalarında yazmaz.
- Çalışan kod `app.py` (eski `app.py_v1` 2026-11-27'de repodan kaldırıldı; geçmişte `git show <önceki commit>:app.py_v1` ile görülebilir). Klasör sahibi `www-data` (uid 33) — yeni dosyaların izinlerine dikkat. Konteyner içinde yazma yapılan yerler (`/models`, `/app`) uid 33'e ait olmalı.
- Saat dilimi: `dav-web` ve `dav-transcribe` konteynerleri `TZ=Europe/Istanbul`. Kayıt zamanları Türkiye saatiyle yazılır.
- Oturum sonunda `session.md`'ye kayıt düş, `task.md`'yi güncelle.

## 2026-11-24 itibarıyla commit edilmemiş değişiklikler

`app.py`, `transcribe_worker.py`, `templates/index.html`, `static/app.js`, `static/style.css`, `docker-compose.yml`, `requirements.txt`; yeni dosyalar `Dockerfile.transcribe`, `requirements-transcribe.txt`, `deploy/dav-transcribe.service`, `deploy/dav-transcribe.timer`.
