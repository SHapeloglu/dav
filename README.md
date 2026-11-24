# DAV Web App — Kamera Kaydı Önizleme, Kırpma ve Metin

> **Durum notu (2026-11-24):** Canlı kurulum **Docker**'dır (`docker-compose.yml`, konteyner `dav-web`, `127.0.0.1:8001`; nginx basic auth). AutoSleep 5 dakika boşta kalan `dav-web` konteynerini durdurur, istek gelince uyandırır; bu yüzden `Exited` görünmesi normaldir. Metin işleri gece çalışan ayrı bir konteynerde (`dav-transcribe`) yapılır ve gece 01:00'de (Türkiye saati) zamanlayıcıyla başlar. systemd birimi `dav-web.service` pasiftir.

Dahua güvenlik kameralarının `.dav` kayıtlarını (ayrıca MP4, AVI, MKV, MOV) tarayıcıdan yükleyip izlenebilir hale getiren, kesen, iyileştiren ve metne döken web uygulaması. Flask + FFmpeg + faster-whisper + CTranslate2.

## Özellikler

- **Yükleme ve önizleme:** DAV dosyasından tarayıcıda oynatılabilen H.264 önizleme üretir.
- **Zaman kırpma:** başlangıç–bitiş aralığını yeni bir video olarak kaydetme; zaman çizelgesi ve klavye kısayolları (Space, ←/→, I/O).
- **Alan kırpma (crop):** görüntünün yalnız ilgili bölgesini seçme.
- **İyileştirme:** `light` veya `strong`, büyütme (upscale 0.1–4×).
- **Kalite ve ses:** CRF seçimi (Yüksek 18, Dengeli 23, Küçük dosya 24) ve ses bitrate'i.
- **Yalnızca ses (MP3):** Düzenleyicide "Yalnızca ses" modu; görüntü ayarları pasif olur, 64–192 kbps MP3 çıktısı.
- **İşlem ilerlemesi:** dönüştürme sırasında yüzde gösterilir.
- **Kütüphane:** yüklenen ve üretilen videolar; arama, sıralama, Tümü/Video/Ses filtresi, yeniden adlandırma, silme, indirme ve yeniden işleme.
- **İzleme listeleri:** birden fazla adlandırılmış liste; işlenmiş videolar sırayla oynatılır.
- **Metne dökme:** bir videoyu kuyruğa al; gece işçisi İngilizce metni çıkarır (.txt, .srt). Bekleyen işler öne alınabilir veya iptal edilebilir.
- **Metinler:** tamamlanmış metinler; .txt, .srt ve kaynak videonun sesi (.mp3) indirilebilir.
- **Çeviri:** metindeki kelimeler ve seçilen kısa cümleler yerel model ile Türkçeye çevrilir (telifli metnin tamamı çevrilmez).
- **Ezber listeleri:** kelimeleri kaynak video ve zamanıyla kaydet, Türkçe karşılığını düzenle, seslendir (tarayıcının sesi, hız ve ses seçimi), CSV olarak dışa veya içe aktar.

## Gereksinimler

- Python 3.10+
- FFmpeg ve FFprobe (`sudo apt install ffmpeg`)
- Metne dökme ve çeviri için (isteğe bağlı): `requirements-transcribe.txt` ve `models/translate/` altında dönüştürülmüş çeviri modeli.

## Yerel çalıştırma

```bash
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
python app.py
```

## Sunucu kurulumu

Adım adım rehber (FileZilla + SSH, systemd + gunicorn, nginx, SSL): [KURULUM.md](KURULUM.md). Bu rehber systemd yolunu anlatır; canlıda kullanılan Docker yolu `docker-compose.yml` ve `Dockerfile` ile kurulur:

```bash
docker compose up -d --build dav-web                          # uygulama
docker compose --profile transcribe build transcribe          # gece metin işçisi
```

Gece zamanlayıcısı: `deploy/dav-transcribe.service` ve `deploy/dav-transcribe.timer` dosyalarını `/etc/systemd/system/` altına kopyalayıp `systemctl enable --now dav-transcribe.timer` çalıştırın.

Örnek yapılandırmalar `deploy/` klasöründe:

- `deploy/dav-web.service` — gunicorn (1 worker, 600 sn timeout, 127.0.0.1:8001).
- `deploy/nginx_dav_web.conf` — reverse proxy, `client_max_body_size 2048M`, basic auth.
- `deploy/dav-transcribe.service` ve `deploy/dav-transcribe.timer` — gece metin işçisi (01:00, Türkiye saati).

## Veri

- `uploads/` — yüklenen orijinal dosyalar
- `outputs/` — üretilen videolar, metin dosyaları ve MP3'ler
- `library.db` — SQLite (kütüphane, listeler, metin işleri, çeviri önbelleği, ezber listeleri)
- `models/translate/` — çeviri modeli (git'e eklenmez)

Bu klasörler kullanıcı verisi içerir, git'e eklenmez. Disk dolmaması için eski dosyaları düzenli temizleyin.

## Güvenlik

Uygulamada kullanıcı girişi yoktur. Canlıda koruma nginx **basic auth** ile sağlanır. Kurulumunuzda da en azından basic auth ya da IP kısıtı kullanın. YouTube veya üçüncü taraf indirme siteleri desteklenmez.
