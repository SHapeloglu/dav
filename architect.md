# architect.md — DAV Web App Mimarisi

```
Tarayıcı (templates/index.html + static/app.js + style.css)
   Bölümler: Metinler · Ezber listeleri · Metin işleri · İzleme listesi · Kaynaklar · İşlenmiş videolar
   │ HTTPS videoperfect.kelvinaydinlatma.com.tr (nginx, certbot, basic auth, 2 GB yükleme)
   ▼
Docker dav-web (compose, 127.0.0.1:8001, gunicorn 1 worker, 600 sn, TZ=Europe/Istanbul)   ← AutoSleep: 5 dk boşta durdurur
   │   + çeviri modeli (models/translate/opus-en-tr, salt okunur, açılışta arka planda yüklenir)
   │
   ├─ GET  /                              → templates/index.html
   ├─ POST /api/upload                    → uploads/<id>.<ext> → ffprobe → ffmpeg önizleme MP4 (fallback: yeniden kodla) → library.db (kind=source)
   ├─ GET  /media/file/<id>, /media/thumb/<id>
   ├─ POST /api/trim                      → zaman aralığı kesimi (stream copy → fallback yeniden kodlama) → kind=trimmed
   ├─ POST /api/process                   → NDJSON akış. İstek: {file_id, crop, start, end, enhance, upscale, crf, preset,
   │                                         audio_kbps, audio_only}
   │                                         audio_only=false → MP4 (filtreler, crop, CRF, preset)
   │                                         audio_only=true  → MP3 (-vn, libmp3lame; audio_kbps 64/96/128/192, varsayılan 128)
   │                                         Satırlar: {"type":"progress"} … {"type":"done","video"} | {"type":"error"}
   ├─ GET  /api/download/<output_id>      → kayıt adı + uzantı (.mp4 / .mp3)
   ├─ GET  /api/library, GET /api/video/<id>, POST /api/rename, POST /api/delete (dosya + kayıt + metin/MP3 dosyaları)
   │
   ├─ İzleme listeleri:    GET/POST /api/playlists, POST /api/playlists/rename|delete,
   │                       GET /api/playlist?id=, POST /api/playlist/add|remove|move
   │
   ├─ Metne dökme (kuyruk): POST /api/transcribe            → iş ekle (aynı video için bekleyen/çalışan iş varsa onu döndürür)
   │                       GET  /api/transcribe/jobs         → iş listesi + sonraki gece çalışması
   │                       POST /api/transcribe/cancel        → queued: cancelled; running: cancel_requested
   │                       POST /api/transcribe/prioritize    → bekleyen işi öne al (priority)
   │                       GET  /api/transcripts              → tamamlanmış metinler (Metinler bölümü)
   │                       GET  /api/transcript/<job>/txt|srt  (?inline=1 düz metin)
   │                       GET  /api/transcript/<job>/mp3      → kaynak videonun sesi (128 kbps), ilk istekte üretilir
   │
   ├─ Çeviri (yerel model): POST /api/translate/words      → kelime listesi (önbellekli, en fazla 300)
   │                       POST /api/translate/text       → kısa cümle (en fazla 400 karakter, önbellekli)
   │
   └─ Ezber listeleri:     GET/POST /api/vocab/lists, POST /api/vocab/lists/delete
                           GET /api/vocab/items?list_id=, POST /api/vocab/add|items/remove|items/update
                           GET /api/vocab/export?list_id=  (CSV, UTF-8 BOM, CRLF)
                           POST /api/vocab/import          (CSV; başlıkta İngilizce ve Türkçe zorunlu)

Gece işçisi (ayrı konteyner, compose profili 'transcribe', mem 3g):
   dav-transcribe → transcribe_worker.py: kuyruktan iş alır (priority DESC, created_at ASC),
   ffmpeg ile 16 kHz mono WAV çıkarır, faster-whisper (small, int8, CPU, dil=en) ile metne çevirir,
   outputs/<job>.txt ve .srt yazar. Bitiş saati (TRANSCRIBE_END, 07:00) ve iptal bayrağı kontrol edilir.
   Zamanlayıcı: deploy/dav-transcribe.timer → her gece 01:00 Europe/Istanbul.
```

## Veri

SQLite `library.db` (`db_init`):

- `videos` — id, kind (source / trimmed / output), name, orig_filename, file_path, preview_path, width, height, duration, parent_id, settings_json (crop, enhance, upscale, crf, preset, audio_kbps; ses çıktısında `audio_only`), created_at.
- `playlists`, `playlist_items` — izleme listeleri. `playlist_legacy`: eski tek liste tablosu (silinmedi).
- `transcribe_jobs` — id, video_id, status (queued | running | cancel_requested | cancelled | done | error), language (`en`), txt_path, srt_path (yalnızca dosya adı), error, created_at, started_at, finished_at, **priority** (eski tabloya sonradan eklendi).
- `translations` — src (kelime, küçük harf), tr. Kelime çeviri önbelleği.
- `sentence_translations` — key (SHA-1), src, tr, created_at. Cümle çeviri önbelleği.
- `vocab_lists` — id, name, created_at.
- `vocab_items` — list_id, word, tr, pos, example_en, example_tr, video_id, time_sec, added_at (PK: list_id + word).

Yardımcılar: `db_conn`, `db_add`, `db_get`, `db_list`, `db_rename`, `db_delete` (metin ve MP3 dosyalarını da temizler), `video_to_dict` (transcript durumu dahil), `latest_jobs_by_video`, `job_to_dict`, `translate_many`, `translate_sentences_cached`, `_clean_list_name` (60 karakter).

## İyileştirme Profilleri (`build_enhance_filters`)

| Profil | Filtreler |
|---|---|
| `light` | `hqdn3d=2:1:2:1`, `unsharp=5:5:0.8` |
| `strong` | `hqdn3d=4:3:6:4.5`, `unsharp=7:7:1.5`, `eq=contrast=1.08:brightness=0.02:saturation=1.05` |

## Kalite ve Ses Ayarları (istemci)

| Düğme | CRF | Not |
|---|---|---|
| Yüksek | 18 | önerilen |
| Dengeli | 23 | |
| Küçük dosya | 24 | |

Video modu ses: AAC, varsayılan 64 kbps (≤32 mono). Yalnızca ses modu: MP3, varsayılan 128 kbps. H.265 ve AV1 denendi, avantaj sağlamadı; H.264 korundu.

## Dağıtım

- nginx → `127.0.0.1:8001` (proxy_pass), basic auth host nginx'te.
- Canlı çalıştırma: Docker (`docker-compose.yml`, `Dockerfile`, `Dockerfile.transcribe`). systemd `dav-web.service` pasif; `dav-transcribe.timer` aktif.
- `deploy/` altındaki unit ve nginx örnekleri canlıyla eşit (2026-11-19): 8001, 1 worker, basic auth. Gece zamanlayıcısı dosyaları (`dav-transcribe.service/.timer`) eklendi.
- Model dosyaları git'te değil: `models/translate/opus-en-tr` (CTranslate2 dönüşümü, bir kez yapıldı), `models/hf` (Whisper önbelleği).

## Mimari Kararlar

- **ffmpeg CLI + subprocess** (Python binding yok): kurulum kolaylığı ve DAV desteği.
- **Önizleme ayrı dosya**: tarayıcıda oynatılamayan DAV için H.264 önizleme.
- **SQLite kütüphane**: tek sunucu, düşük eşzamanlılık. Gece işçisi ile uygulama aynı dosyayı paylaşır; kısa işlemler ve 30 sn kilit beklemesi kullanılır.
- **Senkron işler, akış yanıtı**: ffmpeg istek içinde çalışır (NDJSON ilerleme). Metin işi gibi uzun işler gece işçisine ayrıldı.
- **Metin çıkarma ayrı konteyner ve gece penceresi**: AutoSleep'i değiştirmeden, gündüz `dav-web`'in kaynaklarını etkilemeden. Kuyruk ve öncelik veritabanında.
- **Yerel çeviri (CTranslate2)**: ücretsiz ve veri sunucuda kalır. Argos Translate reddedildi (torch/CUDA bağımlılıkları). Yalnızca kelime ve kısa cümle çevrilir; telifli metnin tam çevirisi üretilmez.
- **Seslendirme tarayıcıda** (`speechSynthesis`): sunucu yükü yok; ses ve hız seçimi tarayıcıda saklanır.
- **AutoSleep**: yalnızca `dav-web`'i yönetir. Konteyner çoğu zaman `Exited` görünür.
