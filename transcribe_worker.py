#!/usr/bin/env python3
"""
Gece metin çıkarma işçisi (transkript).

Uygulama (dav-web) "Metne dök" isteğini transcribe_jobs tablosuna 'queued' olarak yazar.
Bu betik, bitiş saatine kadar kuyruğu sırayla işler:
  1. Videonun sesini ffmpeg ile 16 kHz mono WAV olarak çıkarır (geçici dosya, iş bitince silinir).
  2. faster-whisper ile metne çevirir (VAD ile sessizlikler atlanır).
  3. outputs/<job_id>.txt ve outputs/<job_id>.srt yazar; işi 'done' yapar.
Hata olursa işi 'error' yapar, nedenini kaydeder ve sonraki işe geçer.

Model yüklenemezse işler 'queued' kalır ve betik hata koduyla çıkar; bir sonraki çalıştırmada yeniden denenir.

Ortam değişkenleri:
  DB_PATH           SQLite dosyası (varsayılan: bu dosyanın yanındaki library.db)
  OUTPUT_DIR        Çıktı klasörü (varsayılan: yanındaki outputs)
  WHISPER_MODEL     Model adı: tiny, base, small, medium... (varsayılan: small)
  WHISPER_MODEL_DIR Model önbellek klasörü (varsayılan: yanındaki models)
  TRANSCRIBE_END    Bu saatten sonra yeni iş başlatılmaz, HH:MM, Europe/Istanbul saatiyle (varsayılan: 07:00)
  TRANSCRIBE_FAKE   '1' ise gerçek model yerine sabit metin üretir (yalnızca testler için)
  WHISPER_CPU_THREADS CPU thread sayısı (varsayılan: 6)
"""

import os
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "library.db"))
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", os.path.join(BASE_DIR, "outputs"))
MODEL_NAME = os.environ.get("WHISPER_MODEL", "small")
MODEL_DIR = os.environ.get("WHISPER_MODEL_DIR", os.path.join(BASE_DIR, "models"))
END_TIME = os.environ.get("TRANSCRIBE_END", "07:00")
FAKE = os.environ.get("TRANSCRIBE_FAKE") == "1"
# CPU thread sayısı: varsayılan 6 (sunucudaki çekirdek sayısı). Düşük değer işi yavaşlatır.
CPU_THREADS = int(os.environ.get("WHISPER_CPU_THREADS", "6"))
TZ = ZoneInfo("Europe/Istanbul")


def log(msg):
    """Zaman damgalı günlük satırı (stdout; konteyner logunda görünür)."""
    print(f"[{datetime.now(TZ).isoformat(timespec='seconds')}] {msg}", flush=True)


def now_iso():
    return datetime.now().isoformat()


def connect():
    """SQLite bağlantısı. Uygulama aynı dosyaya yazdığı için kilit beklemesi uzun tutulur."""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_table(conn):
    """Uygulama henüz hiç açılmadıysa tablo yoktur; aynı şemayla oluşturulur (app.py ile birebir aynı)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS transcribe_jobs (
            id TEXT PRIMARY KEY,
            video_id TEXT NOT NULL,
            status TEXT NOT NULL,
            language TEXT NOT NULL DEFAULT 'en',
            txt_path TEXT,
            srt_path TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        )
    """)
    # Öncelik sütunu: eski tabloda yoksa eklenir (app.py ile aynı).
    if "priority" not in [r["name"] for r in conn.execute("PRAGMA table_info(transcribe_jobs)").fetchall()]:
        conn.execute("ALTER TABLE transcribe_jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
    conn.commit()


def requeue_running(conn):
    """Önceki çalıştırma yarıda kesildiyse 'running' kalan işleri yeniden kuyruğa alır. İptal istenmiş ama bitmemiş işler iptal edilmiş sayılır."""
    conn.execute("UPDATE transcribe_jobs SET status = 'queued', started_at = NULL WHERE status = 'running'")
    conn.execute("UPDATE transcribe_jobs SET status = 'cancelled', finished_at = ? WHERE status = 'cancel_requested'", (now_iso(),))
    conn.commit()


class JobCancelled(Exception):
    """İş kullanıcı tarafından iptal edildi (uygulama 'cancel_requested' yazar, işçi bunu yakalar)."""


def cancel_requested(conn, job_id):
    """Bu iş için iptal istenip istenmediğini döndürür."""
    row = conn.execute("SELECT status FROM transcribe_jobs WHERE id = ?", (job_id,)).fetchone()
    return bool(row) and row["status"] == "cancel_requested"


def has_queued(conn):
    return conn.execute("SELECT 1 FROM transcribe_jobs WHERE status = 'queued' LIMIT 1").fetchone() is not None


def claim_next(conn):
    """Kuyruktaki en eski işi 'running' yapar ve döndürür. Kuyruk boşsa None döner."""
    row = conn.execute(
        "SELECT * FROM transcribe_jobs WHERE status = 'queued' ORDER BY priority DESC, created_at ASC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    cur = conn.execute(
        "UPDATE transcribe_jobs SET status = 'running', started_at = ? WHERE id = ? AND status = 'queued'",
        (now_iso(), row["id"]),
    )
    conn.commit()
    if cur.rowcount != 1:
        return claim_next(conn)
    return dict(row)


def before_deadline():
    """Bitiş saatinden önce miyiz? Yeni iş yalnızca bu durumda başlar."""
    h, m = (int(x) for x in END_TIME.split(":"))
    now = datetime.now(TZ)
    return (now.hour, now.minute) < (h, m)


def load_model():
    """faster-whisper modelini CPU üzerinde int8 olarak yükler. Model ilk seferde indirilir ve MODEL_DIR'de saklanır."""
    from faster_whisper import WhisperModel

    log(f"model yükleniyor: {MODEL_NAME}")
    return WhisperModel(MODEL_NAME, device="cpu", compute_type="int8", cpu_threads=CPU_THREADS, download_root=MODEL_DIR)


def extract_audio(src, wav_path):
    """Kaynağın ses akışını 16 kHz mono WAV olarak çıkarır. Ses akışı yoksa RuntimeError fırlatır."""
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", src,
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        wav_path,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(wav_path) or os.path.getsize(wav_path) < 1000:
        raise RuntimeError("Ses akışı çıkarılamadı (video sessiz ya da ses akışı yok).")


def transcribe_wav(wav_path, language, model, should_cancel=lambda: False):
    """WAV dosyasını (başlangıç, bitiş, metin) üçlüleri listesine çevirir. Boş metinli segmentler atılır.
    Her 20 segmentte bir should_cancel() çağrılır; True dönerse JobCancelled fırlatılır."""
    if should_cancel():
        raise JobCancelled()
    if FAKE:
        return [(0.0, 1.0, "deneme metni")]
    segments, _info = model.transcribe(wav_path, language=language, vad_filter=True, beam_size=5)
    out = []
    for i, s in enumerate(segments):
        if i % 20 == 0 and should_cancel():
            raise JobCancelled()
        if s.text.strip():
            out.append((s.start, s.end, s.text.strip()))
    return out


def srt_time(seconds):
    """SRT zaman damgası: HH:MM:SS,mmm"""
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_outputs(job_id, segments):
    """Metni .txt (satır başı = segment) ve .srt olarak yazar. Dosya adlarını (yalnız ad) döndürür."""
    txt_name = f"{job_id}.txt"
    srt_name = f"{job_id}.srt"
    text = "\n".join(t for _s, _e, t in segments)
    with open(os.path.join(OUTPUT_DIR, txt_name), "w", encoding="utf-8") as f:
        f.write(text + ("\n" if segments else ""))
    with open(os.path.join(OUTPUT_DIR, srt_name), "w", encoding="utf-8") as f:
        for i, (s, e, t) in enumerate(segments, 1):
            f.write(f"{i}\n{srt_time(s)} --> {srt_time(e)}\n{t}\n\n")
    return txt_name, srt_name


def process_job(conn, job, model):
    """Tek bir işi çalıştırır. Başarıda 'done', hatada 'error' yapar; hata yeniden fırlatılmaz."""
    job_id = job["id"]
    try:
        video = conn.execute("SELECT * FROM videos WHERE id = ?", (job["video_id"],)).fetchone()
        if video is None:
            raise RuntimeError("Video kaydı silinmiş.")
        if not os.path.isfile(video["file_path"]):
            raise RuntimeError("Video dosyası diskte yok.")
        wav_path = os.path.join(tempfile.gettempdir(), f"{job_id}.wav")
        try:
            extract_audio(video["file_path"], wav_path)
            segments = transcribe_wav(
                wav_path, job["language"] or "en", model,
                should_cancel=lambda: cancel_requested(conn, job_id),
            )
        finally:
            if os.path.isfile(wav_path):
                os.remove(wav_path)
        txt_name, srt_name = write_outputs(job_id, segments)
        conn.execute(
            "UPDATE transcribe_jobs SET status = 'done', txt_path = ?, srt_path = ?, error = NULL, finished_at = ? WHERE id = ?",
            (txt_name, srt_name, now_iso(), job_id),
        )
        log(f"tamamlandı: {job_id} ({len(segments)} segment)")
    except JobCancelled:
        conn.execute(
            "UPDATE transcribe_jobs SET status = 'cancelled', finished_at = ? WHERE id = ?",
            (now_iso(), job_id),
        )
        log(f"iptal edildi: {job_id}")
    except Exception as e:  # noqa: BLE001 - iş bazında hata, sonraki işe geçilir
        traceback.print_exc()
        conn.execute(
            "UPDATE transcribe_jobs SET status = 'error', error = ?, finished_at = ? WHERE id = ?",
            (str(e)[:300], now_iso(), job_id),
        )
        log(f"hata: {job_id}: {e}")
    conn.commit()


def main():
    log(f"başladı: model={MODEL_NAME} (fake={FAKE}), bitiş={END_TIME} Europe/Istanbul")
    conn = connect()
    ensure_table(conn)
    requeue_running(conn)
    if not has_queued(conn):
        log("kuyruk boş, çıkılıyor")
        return 0
    if not before_deadline():
        log("bitiş saati geçmiş, işler bekliyor")
        return 0

    model = None if FAKE else load_model()
    done_count = 0
    while before_deadline():
        job = claim_next(conn)
        if job is None:
            break
        process_job(conn, job, model)
        done_count += 1
    log(f"bitti: {done_count} iş işlendi")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - model yüklenemedi vb.: işler kuyrukta kalır
        log(f"çalışma durdu: {e}")
        sys.exit(1)
