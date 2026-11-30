#!/usr/bin/env python3
"""
DAV -> MP4 Web Arayüzü (Kütüphane sürümü)
- DAV dosyası yükleme + tarayıcıda oynatılabilir önizleme üretme
- Başlangıç/bitiş (trim) seçme (hızlı, yeniden kodlamadan)
- Fare ile kırpma/zoom alanı seçme + kalite iyileştirme (none/light/strong) + upscale
- Sonucu MP4 olarak kaydetme/indirme
- KALICI KÜTÜPHANE: tüm kaynaklar ve çıktılar SQLite'ta saklanır, özel isim
  verilebilir, "yeniden işle" ile eski ayarlar hatırlanarak yeni bir varyasyon
  üretilebilir, silinebilir.

Gereksinimler: ffmpeg + ffprobe PATH'te olmalı, pip install flask
Çalıştırma:   python app.py
Varsayılan adres: http://0.0.0.0:8000
"""

import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime, timedelta

from flask import Flask, Response, jsonify, render_template, request, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
DB_PATH = os.path.join(BASE_DIR, "library.db")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Kabul edilen uzantılar. .dav: kamera ve kayıt cihazlarının ürettiği özel video formatı. Diğerleri yaygın video formatlarıdır.
ALLOWED_UPLOAD_EXT = {".dav", ".mp4", ".avi", ".mkv", ".mov"}
MAX_CONTENT_LENGTH = 2 * 1024 * 1024 * 1024  # 2 GB - sunucunuza göre değiştirin

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH


# ==================== Veritabanı (kalıcı kütüphane) ====================
# SQLite dosyası diskte tutulur; böylece birden fazla gunicorn worker'ı
# olsa bile (hafızada tutulan bir sözlüğün aksine) tüm işlemler her worker
# için görünür olur, ve uygulama yeniden başlasa bile geçmiş korunur.

def db_conn():
    # timeout=10: veritabanı başka bir işlem tarafından kilitliyse en fazla 10 saniye bekler, sonra hata verir.
    """SQLite veritabanına (library.db) bağlantı açar. Dönen bağlantıyı çağıran fonksiyon conn.close() ile kapatmalıdır."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    # Satırlara sütun adıyla erişebilmek için (row['id'] gibi). Bu olmazsa satır düz bir demet olur.
    conn.row_factory = sqlite3.Row
    return conn


def db_init():
    """Uygulama açılırken çalışır: videos tablosu yoksa oluşturur, varsa dokunmaz. Kaynak, kırpılmış ve çıktı kayıtlarının tamamı bu tabloda tutulur."""
    conn = db_conn()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS videos (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,             -- 'source' | 'trimmed' | 'output'
                name TEXT NOT NULL,
                orig_filename TEXT,
                file_path TEXT NOT NULL,
                preview_path TEXT,
                width INTEGER,
                height INTEGER,
                duration REAL,
                parent_id TEXT,
                settings_json TEXT,
                created_at TEXT NOT NULL
            )
        """)
        # İzleme listeleri: birden fazla isimli liste. Bir video birden fazla listede olabilir; aynı listede bir kez bulunur.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS playlists (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        # Sıra 'position' ile tutulur; küçük değer önce oynar.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS playlist_items (
                playlist_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                added_at TEXT NOT NULL,
                PRIMARY KEY (playlist_id, video_id)
            )
        """)
        # Çeviri önbelleği: aynı kelime bir kez çevrilir, sonra veritabanından okunur.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS translations (
                src TEXT PRIMARY KEY,
                tr TEXT NOT NULL
            )
        """)
        # Cümle çevirisi önbelleği: yalnızca kullanıcının "çevir" dediği cümleler kaydedilir. Anahtar: cümle metninin SHA-1 özeti.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sentence_translations (
                key TEXT PRIMARY KEY,
                src TEXT NOT NULL,
                tr TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        # Ezber listeleri: kelime listeleri (izleme listelerinden ayrı). Kelime, Türkçe karşılık, tür, kısa örnek cümle ve çevirisi, kaynak video ve zaman.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vocab_lists (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vocab_items (
                list_id TEXT NOT NULL,
                word TEXT NOT NULL,
                tr TEXT,
                pos TEXT,
                example_en TEXT,
                example_tr TEXT,
                video_id TEXT,
                time_sec REAL,
                added_at TEXT NOT NULL,
                PRIMARY KEY (list_id, word)
            )
        """)
        # Ezber çalışma ilerlemesi: kelime başına kutu (0-4) ve bir sonraki tekrar zamanı (yerel saat, ISO).
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vocab_review (
                list_id TEXT NOT NULL,
                word TEXT NOT NULL,
                box INTEGER NOT NULL DEFAULT 0,
                next_due TEXT NOT NULL,
                PRIMARY KEY (list_id, word)
            )
        """)
        # Metne dökme kuyruğu. Uygulama iş ekler; gece işçisi (transcribe_worker.py) 'queued' işleri sırayla alır ve sonucu yazar.
        # status: queued | running | done | error. txt_path/srt_path yalnızca dosya adıdır (outputs klasöründe).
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
        # Öncelik sütunu (eski veritabanlarına sonradan eklenir): yüksek değerli bekleyen iş gece işçisi tarafından önce alınır.
        if "priority" not in [r["name"] for r in conn.execute("PRAGMA table_info(transcribe_jobs)").fetchall()]:
            conn.execute("ALTER TABLE transcribe_jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
        # Geçiş: henüz liste yoksa tek listeden kalan 'playlist' tablosu "Ana liste" olarak taşınır, eski tablo 'playlist_legacy' adıyla saklanır.
        if conn.execute("SELECT COUNT(*) FROM playlists").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO playlists (id, name, created_at) VALUES ('main', 'Ana liste', ?)",
                (datetime.now().isoformat(timespec="seconds"),),
            )
            legacy = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='playlist'").fetchone()
            if legacy:
                conn.execute(
                    """INSERT OR IGNORE INTO playlist_items (playlist_id, video_id, position, added_at)
                       SELECT 'main', video_id, position, added_at FROM playlist"""
                )
                conn.execute("ALTER TABLE playlist RENAME TO playlist_legacy")
        conn.commit()
    finally:
        conn.close()


# ==================== Küçük resimler (thumbnail) ====================
# Her kayıt için tek bir JPEG kare: uploads/<id>_thumb.jpg. Kayıt eklenirken üretilir.
# Üretilemezse kayıt yine eklenir; arayüz bu durumda yer tutucu gösterir.

def thumb_path_for(id_):
    """Kaydın küçük resim dosyasının yolu."""
    return os.path.join(UPLOAD_DIR, f"{id_}_thumb.jpg")


def _extract_frame(src, seconds, out_path):
    """src dosyasından belirtilen saniyede tek bir kareyi 320 px genişlikte JPEG olarak yazar. Başarıda True döner."""
    cmd = ["ffmpeg", "-y"]
    if seconds:
        cmd += ["-ss", str(seconds)]
    cmd += ["-i", src, "-frames:v", "1", "-vf", "scale='min(320,iw)':-2", "-q:v", "5", out_path]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return False
    return os.path.isfile(out_path)


def make_thumb(id_, file_path, preview_path, duration):
    """Kayıt için küçük resim üretir. Sırayla dener: önizleme (hızlı), ana dosya (1. saniye), ana dosya (başı).
    Önizleme yalnızca anahtar karelerden üretildiği için kısa ya da seyrek anahtar kareli videolarda 1. saniyede kare bulunmayabilir; bu yüzden yedekler var.
    Başarıda True, hiçbiri olmazsa False döner."""
    # 3 saniyeden uzun videolarda 1. saniyeden kare alınır (ilk kare çoğu zaman siyah olur); kısa videolarda başından alınır.
    ss = 1.0 if (duration or 0) >= 3 else 0.0
    out = thumb_path_for(id_)
    candidates = []
    if preview_path and os.path.isfile(preview_path):
        candidates.append((preview_path, ss))
    if file_path and os.path.isfile(file_path):
        candidates.append((file_path, ss))
        if ss:
            candidates.append((file_path, 0.0))
    for src, seconds in candidates:
        if _extract_frame(src, seconds, out):
            return True
    return False


# ==================== Yetim dosya temizliği ====================
ORPHAN_MAX_AGE = 30 * 60  # saniye: bu süreden eski ve kayda bağlı olmayan çıktılar yetim sayılır


def discard_file(path):
    """Dosyayı siler; yoksa ya da silinemezse sessizce geçer."""
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def sweep_orphan_outputs():
    """outputs klasöründe hiçbir kayda bağlı olmayan ve ORPHAN_MAX_AGE'den eski .mp4 dosyalarını siler.
    Zaman aşımına uğrayan ya da iptal edilen işlemler yarım çıktı bırakır; bunlar kayda dönüşmediği için buradan temizlenir.
    Yeni dosyalar (işlem hâlâ yazıyor olabilir) silinmez."""
    conn = db_conn()
    try:
        rows = conn.execute("SELECT file_path, preview_path FROM videos").fetchall()
    finally:
        conn.close()
    known = set()
    for r in rows:
        for p in (r["file_path"], r["preview_path"]):
            if p:
                known.add(os.path.basename(p))
    now = datetime.now().timestamp()
    for name in os.listdir(OUTPUT_DIR):
        if not name.endswith(".mp4") or name in known:
            continue
        path = os.path.join(OUTPUT_DIR, name)
        if os.path.isfile(path) and now - os.path.getmtime(path) > ORPHAN_MAX_AGE:
            discard_file(path)


def db_add(id_, kind, name, orig_filename, file_path, preview_path,
           width, height, duration, parent_id=None, settings=None):
    """Veritabanına yeni bir video kaydı ekler. kind: 'source' (yüklenen), 'trimmed' (kırpılmış) ya da 'output' (işlenmiş). settings sözlüğü JSON metni olarak saklanır; created_at otomatik yazılır."""
    conn = db_conn()
    try:
        conn.execute(
            """INSERT INTO videos
               (id, kind, name, orig_filename, file_path, preview_path,
                width, height, duration, parent_id, settings_json, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (id_, kind, name, orig_filename, file_path, preview_path,
             width, height, duration, parent_id,
             json.dumps(settings) if settings is not None else None,
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()
    # Küçük resim kayıttan sonra üretilir; başarısız olursa kayıt zaten eklenmiştir ve arayüz yer tutucu gösterir.
    make_thumb(id_, file_path, preview_path, duration)


def db_get(id_):
    """id ile tek bir video kaydını sözlük olarak döndürür. Kayıt yoksa None döner."""
    conn = db_conn()
    try:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (id_,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def db_list(kinds):
    """Verilen türdeki kayıtları (örnek: ['source', 'trimmed']) en yeniden en eskiye sıralı liste olarak döndürür. Kayıt yoksa boş liste döner."""
    conn = db_conn()
    # Tür sayısı kadar '?' yer tutucusu üretilir (örnek: 2 tür için '?,?'). Değerler SQL metnine yazılmaz, parametre olarak verilir; bu SQL enjeksiyonunu önler.
    q = f"SELECT * FROM videos WHERE kind IN ({','.join('?' * len(kinds))}) ORDER BY created_at DESC"
    try:
        rows = conn.execute(q, kinds).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def db_rename(id_, new_name):
    """Bir kaydın yalnızca görünen adını (name) günceller. Diskteki dosyaya dokunmaz."""
    conn = db_conn()
    try:
        conn.execute("UPDATE videos SET name = ? WHERE id = ?", (new_name, id_))
        conn.commit()
    finally:
        conn.close()


def db_delete(id_):
    """Kaydı ve bağlı dosyaları (ana dosya ve önizleme) siler. Kayıt yoksa False, silindiyse True döner. Dosya silinemese bile kayıt silinmeye devam eder. Bu kayda bağlı (parent_id) diğer kayıtlar silinmez."""
    row = db_get(id_)
    if not row:
        return False
    for key in ("file_path", "preview_path"):
        p = row.get(key)
        # Dosya elle silinmiş olabilir; önce var mı diye bakılır ki hata verilmesin.
        if p and os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
    thumb = thumb_path_for(id_)
    if os.path.isfile(thumb):
        try:
            os.remove(thumb)
        except OSError:
            pass
    conn = db_conn()
    try:
        # Metin dökme işleri ve üretilen metin dosyaları da silinir; yoksa sahipsiz dosyalar kalır.
        jobs = conn.execute("SELECT id, txt_path, srt_path FROM transcribe_jobs WHERE video_id = ?", (id_,)).fetchall()
        for j in jobs:
            for name in (j["txt_path"], j["srt_path"], f"{j['id']}_audio.mp3"):
                if name:
                    discard_file(os.path.join(OUTPUT_DIR, name))
        conn.execute("DELETE FROM transcribe_jobs WHERE video_id = ?", (id_,))
        # Kayıt silinince listedeki karşılığı da kalkar; yoksa listede sahipsiz bir satır kalır.
        conn.execute("DELETE FROM playlist_items WHERE video_id = ?", (id_,))
        conn.execute("DELETE FROM videos WHERE id = ?", (id_,))
        conn.commit()
    finally:
        conn.close()
    return True


# Modül yüklenirken tabloyu hazırlar; böylece ilk istekte tablo eksik olmaz.
db_init()


# ==================== ffmpeg yardımcıları ====================

def check_ffmpeg():
    """ffmpeg ve ffprobe sunucuda kurulu mu kontrol eder. Kurulu değilse RuntimeError fırlatır. Video işleyen her endpoint başında çağrılır."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise RuntimeError("ffmpeg/ffprobe bulunamadı. Sunucuya ffmpeg kurulmalı (apt install ffmpeg).")


def ffprobe_info(path):
    """Video genişlik, yükseklik ve süresini döndürür."""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-show_entries", "format=duration",
        "-of", "json",
        path,
    ]
    out = subprocess.check_output(cmd)
    data = json.loads(out)
    # Video akışı yoksa ffprobe "streams" değerini boş liste döndürür; [0] IndexError verirdi.
    streams = data.get("streams") or [{}]
    stream = streams[0]
    fmt = data.get("format", {})
    width = int(stream.get("width", 0))
    height = int(stream.get("height", 0))
    if width <= 0 or height <= 0:
        raise ValueError("video akışı yok")
    duration = float(fmt.get("duration", 0) or 0)
    return width, height, duration


def build_enhance_filters(enhance: str):
    """Seçilen iyileştirme seviyesine göre ffmpeg filtre metinlerinin listesini döndürür. 'none' ya da tanınmayan değer için boş liste döner."""
    filters = []
    if enhance == "light":
        # hqdn3d: gürültü (karıncalanma) azaltır. Sayılar gücü belirler; büyük sayı = daha güçlü temizlik ama detay kaybı riski artar.
        filters.append("hqdn3d=2:1:2:1")
        # unsharp: kenarları keskinleştirir. Gürültü azaltmadan SONRA uygulanır ki gürültü de keskinleşmesin.
        filters.append("unsharp=5:5:0.8:5:5:0.0")
    elif enhance == "strong":
        filters.append("hqdn3d=4:3:6:4.5")
        filters.append("unsharp=7:7:1.5:7:7:0.0")
        # eq: kontrast, parlaklık ve doygunluk ayarı. 1.0 ve 0 değerleri 'değişiklik yok' demektir; burada çok küçük ayarlar yapılır.
        filters.append("eq=contrast=1.08:brightness=0.02:saturation=1.05")
    return filters


def even(n):
    """libx264 çift sayı genişlik/yükseklik ister."""
    n = int(n)
    return n if n % 2 == 0 else n - 1


def safe_filename(name: str) -> str:
    """Kullanıcının verdiği adı indirme dosyası için güvenli hale getirir: özel karakterleri siler, en fazla 120 karakter bırakır, sonuç boşsa 'video' döner."""
    name = re.sub(r"[^\w\sÇĞİÖŞÜçğıöşü.-]", "", name, flags=re.UNICODE).strip()
    return name[:120] or "video"


def file_size_bytes(path):
    """Dosyanın boyutunu bayt olarak döndürür. Dosya yoksa (ör. eski kayıtta sunucu yolu kalmışsa) None döner."""
    try:
        return os.path.getsize(path)
    except (OSError, TypeError):
        return None


def job_to_dict(job):
    """Bir metne dökme işini arayüz için sözlüğe çevirir. Metin hazırsa indirme adresleri de eklenir. İş yoksa None."""
    if not job:
        return None
    d = {
        "job_id": job["id"],
        "status": job["status"],
        "error": job.get("error"),
        "created_at": job.get("created_at"),
        "finished_at": job.get("finished_at"),
    }
    if job["status"] == "done":
        d["txt_url"] = f"/api/transcript/{job['id']}/txt"
        d["srt_url"] = f"/api/transcript/{job['id']}/srt"
    return d


def latest_jobs_by_video():
    """Her videonun en son metne dökme işini {video_id: iş} sözlüğü olarak döndürür. Tek sorguda alınır."""
    conn = db_conn()
    try:
        rows = conn.execute(
            """SELECT j.* FROM transcribe_jobs j
               JOIN (SELECT video_id, MAX(created_at) AS m FROM transcribe_jobs GROUP BY video_id) x
                 ON j.video_id = x.video_id AND j.created_at = x.m"""
        ).fetchall()
    finally:
        conn.close()
    return {r["video_id"]: dict(r) for r in rows}


def video_to_dict(row, job=None):
    """DB satırını API yanıtı için serileştirir. file_size: ana dosyanın boyutu (bayt); dosya yoksa None. job: videonun en son metne dökme işi (varsa)."""
    settings = json.loads(row["settings_json"]) if row.get("settings_json") else None
    return {
        "transcript": job_to_dict(job),
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "width": row["width"],
        "height": row["height"],
        "duration": row["duration"],
        "parent_id": row["parent_id"],
        "settings": settings,
        "created_at": row["created_at"],
        "file_size": file_size_bytes(row["file_path"]),
        "preview_url": f"/media/file/{row['id']}",
        "thumb_url": f"/media/thumb/{row['id']}",
        "download_url": f"/api/download/{row['id']}" if row["kind"] == "output" else None,
    }


# ==================== Sayfa ====================

@app.route("/")
def index():
    """Ana sayfayı (templates/index.html) gösterir."""
    return render_template("index.html")


# ==================== Yükleme ====================

@app.route("/api/upload", methods=["POST"])
def upload():
    """DAV ya da video dosyasını kabul eder, uploads klasörüne kaydeder, tarayıcıda oynatılabilir küçük bir önizleme üretir ve kaydı veritabanına ekler. Başarıda kaynak kaydını JSON olarak döndürür. Uzantı yanlışsa 400, ffmpeg önizleme üretemezse 500 döner."""
    check_ffmpeg()

    if "file" not in request.files:
        return jsonify({"error": "Dosya bulunamadı"}), 400

    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "Dosya adı boş"}), 400

    ext = os.path.splitext(f.filename)[1].lower()
    # GÜVENLİK: yalnızca izinli uzantılar kabul edilir. Kayıt yolunda kullanıcının dosya adı değil, rastgele üretilen uuid kullanılır.
    if ext not in ALLOWED_UPLOAD_EXT:
        return jsonify({"error": f"Desteklenmeyen dosya türü: {ext}"}), 400

    file_id = uuid.uuid4().hex
    orig_path = os.path.join(UPLOAD_DIR, file_id + ext)
    f.save(orig_path)

    # Tarayıcıda oynatılabilmesi için ÇOK HIZLI bir kaba önizleme üret.
    # KRİTİK HIZ NOKTASI: -skip_frame nokey ile SADECE anahtar kareler (I-frame)
    # decode edilir, aradaki tüm kareler tamamen atlanır. Bu, önizleme süresini
    # videonun toplam uzunluğundan neredeyse bağımsız hale getirir (örn. 500MB'lık
    # 10 dakikalık bir kayıt saniyeler içinde işlenir). Bu önizleme SADECE
    # başlangıç/bitiş (trim) seçimi için kullanıldığından ve kırpma zaten en yakın
    # anahtar kareye hizalandığından, bu bir tutarsızlık yaratmaz.
    # Önizleme düşük kalitede tutulur (crf 30, 320 px genişlik): dosya küçük kalır, üretimi hızlı olur, tarayıcıda akıcı oynar. crf: 0-51 arası kalite ayarı; büyük sayı = düşük kalite. Asıl kalite orijinal dosyadadır.
    preview_path = os.path.join(UPLOAD_DIR, file_id + "_preview.mp4")
    cmd = [
        "ffmpeg", "-y",
        "-skip_frame", "nokey",
        "-i", orig_path,
        # Kare zamanlarını olduğu gibi korur; ffmpeg kare ekleyip çıkarmaz.
        "-fps_mode", "passthrough",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
        # Genişlik en fazla 320 px. min(320,iw): video zaten 320'den küçükse büyütülmez. -2: yükseklik oranı korunur ve çift sayı olur (libx264 çift sayı ister).
        "-vf", "scale='min(320,iw)':-2",
        "-an",
        "-threads", "0",
        "-movflags", "+faststart",
        preview_path,
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True)
    except subprocess.CalledProcessError:
        # Bazı DAV/konteyner tiplerinde anahtar-kare-atlama modu çalışmayabilir.
        # Bu durumda daha yavaş ama daha uyumlu tam decode yöntemine geri dön.
        cmd_fallback = [
            "ffmpeg", "-y",
            "-i", orig_path,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
            # Yedek yöntemde tüm kareler çözülür ve yavaş olur; saniyedeki kare sayısı 15'e indirilerek iş hafifletilir.
            "-vf", "scale='min(320,iw)':-2,fps=15",
            "-an",
            "-threads", "0",
            "-movflags", "+faststart",
            preview_path,
        ]
        try:
            subprocess.run(cmd_fallback, check=True, capture_output=True)
        except subprocess.CalledProcessError as e:
            return jsonify({
                "error": "ffmpeg önizleme oluşturamadı. Dosya bozuk olabilir ya da özel bir DAV konteyneri kullanıyor olabilir.",
                "detail": e.stderr.decode(errors="ignore")[-2000:],
            }), 500

    try:
        # Asıl dosyadan boyut ve süre okunur. Özel formatta ffprobe başarısız olursa önizlemeden okumayı dener.
        width, height, duration = ffprobe_info(orig_path)
    except Exception:
        try:
            width, height, duration = ffprobe_info(preview_path)
        except ValueError as e:
            # Video akışı yoksa (yalnız ses vb.) istemciye 400 dön.
            return jsonify({"error": str(e)}), 400

    default_name = os.path.splitext(f.filename)[0][:120] or "İsimsiz video"

    db_add(
        file_id, "source", default_name, f.filename,
        orig_path, preview_path, width, height, duration,
        parent_id=None, settings=None,
    )

    return jsonify(video_to_dict(db_get(file_id)))


# ==================== Medya servis etme ====================

@app.route("/media/thumb/<video_id>")
def media_thumb(video_id):
    """Kaydın küçük resmini (JPEG) döndürür. Kayıt ya da küçük resim yoksa 404 döner; arayüz bu durumda yer tutucu gösterir."""
    if not db_get(video_id):
        return "", 404
    path = thumb_path_for(video_id)
    if not os.path.isfile(path):
        return "", 404
    resp = send_from_directory(UPLOAD_DIR, os.path.basename(path), mimetype="image/jpeg")
    resp.cache_control.max_age = 86400
    return resp


@app.route("/media/file/<video_id>")
def media_file(video_id):
    """Önizleme (yoksa ana) video dosyasını tarayıcıya gönderir. Bu adres video etiketinin kaynağıdır (video_to_dict içindeki preview_url). Kayıt yoksa 404 döner."""
    row = db_get(video_id)
    if not row:
        return "Bulunamadı", 404
    path = row["preview_path"] or row["file_path"]
    directory, name = os.path.split(path)
    return send_from_directory(directory, name)


# ==================== Kırpma (trim) ====================

@app.route("/api/trim", methods=["POST"])
def trim():
    """Seçilen başlangıç/bitiş aralığını, YENİDEN KODLAMADAN (stream copy)
    orijinal kaliteden keser; video uzunluğundan bağımsız olarak saniyeler
    içinde biter. Ardından bu kısa segment için daha kaliteli bir önizleme
    üretir.
    """
    check_ffmpeg()
    data = request.get_json(force=True)

    file_id = data.get("file_id")
    job = db_get(file_id)
    if not job:
        return jsonify({"error": "Geçersiz file_id. Önce dosya yükleyin."}), 400

    start = float(data.get("start", 0) or 0)
    end = data.get("end")
    end = float(end) if end not in (None, "",) else None

    # Aralık seçilmemişse (baştan sona) kesme ve yeniden önizleme gerekmez; kaynak kaydı olduğu gibi döner.
    if start <= 0 and end is None:
        return jsonify(video_to_dict(job)), 200

    trim_id = uuid.uuid4().hex
    trimmed_path = os.path.join(UPLOAD_DIR, trim_id + "_trimmed.mp4")

    # -ss, -i'DEN ÖNCE yazıldığı için hızlı 'girişte arama' yapılır; uzun videoda bile saniyeler sürer.
    cmd = ["ffmpeg", "-y"]
    if start > 0:
        cmd += ["-ss", str(start)]
    cmd += ["-i", job["file_path"]]
    if end is not None and end > start:
        duration = end - start
        cmd += ["-t", str(duration)]
    cmd += [
        # DİKKAT: Yeniden kodlamadan kopyalar; çok hızlı ve kalite kaybı yoktur. Ama kesim anahtar kare (keyframe) noktasından yapılır, başlangıç birkaç kare kayabilir.
        "-c", "copy",
        # Kesimden sonra zaman damgaları 0'dan başlar. Aksi halde bazı oynatıcılar ilk saniyeleri atlayabilir.
        "-avoid_negative_ts", "make_zero",
        trimmed_path,
    ]

    try:
        subprocess.run(cmd, check=True, capture_output=True)
    except subprocess.CalledProcessError:
        # Bazı DAV/konteyner tiplerinde stream-copy kesim başarısız olabilir.
        # Bu durumda yeniden kodlayarak kesmeyi dene (daha yavaş, daha uyumlu).
        cmd_fallback = ["ffmpeg", "-y"]
        if start > 0:
            cmd_fallback += ["-ss", str(start)]
        cmd_fallback += ["-i", job["file_path"]]
        if end is not None and end > start:
            cmd_fallback += ["-t", str(end - start)]
        cmd_fallback += [
            # Yedek (yeniden kodlama) yöntemi. crf 18 kalite odaklıdır (düşük = daha iyi kalite, daha büyük dosya). veryfast: hız ile sıkıştırma dengesi.
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            # Ses: AAC codec, 192 kbit/s. Bitrate saniyede kullanılan veri miktarıdır; yüksek = daha iyi ses, daha büyük dosya.
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            trimmed_path,
        ]
        try:
            subprocess.run(cmd_fallback, check=True, capture_output=True)
        except subprocess.CalledProcessError as e2:
            return jsonify({
                "error": "Kırpma işlemi başarısız oldu.",
                "detail": e2.stderr.decode(errors="ignore")[-2000:],
            }), 500

    preview_path = os.path.join(UPLOAD_DIR, trim_id + "_preview.mp4")
    cmd2 = [
        "ffmpeg", "-y",
        "-i", trimmed_path,
        # Önizleme için crf 24: asıl kayıttan daha düşük kalite, daha küçük ve hızlı.
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
        # Önizleme genişliği en fazla 960 px. Kırpılmış kayıt tam çözünürlükte kalır; bu sadece ekranda izleme içindir.
        "-vf", "scale='min(960,iw)':-2",
        # Önizleme sesi 128 kbit/s; izleme için yeterlidir.
        "-c:a", "aac", "-b:a", "128k",
        "-threads", "0",
        "-movflags", "+faststart",
        preview_path,
    ]
    try:
        subprocess.run(cmd2, check=True, capture_output=True)
    except subprocess.CalledProcessError as e:
        return jsonify({
            "error": "Kırpma sonrası önizleme oluşturulamadı.",
            "detail": e.stderr.decode(errors="ignore")[-2000:],
        }), 500

    try:
        width, height, duration = ffprobe_info(trimmed_path)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    db_add(
        trim_id, "trimmed", job["name"], job["orig_filename"],
        trimmed_path, preview_path, width, height, duration,
        parent_id=file_id, settings=None,
    )

    return jsonify(video_to_dict(db_get(trim_id)))


# ==================== İşleme (crop + enhance + kaydet) ====================

# Ses bit hızı seçenekleri (kbps). Varsayılan 64 stereo: kamera sesi için yeterli; 192 kbps'lik eski değerin üçte biri.
AUDIO_KBPS_CHOICES = (16, 24, 32, 48, 64, 96, 128, 192)
AUDIO_KBPS_DEFAULT = 64

# Yalnızca ses modu (MP3): kbps seçenekleri ve varsayılanı.
MP3_KBPS_CHOICES = (64, 96, 128, 192)
MP3_KBPS_DEFAULT = 128


def ffprobe_duration(path):
    """Dosyanın süresini saniye olarak döndürür. Video akışı olması gerekmez (MP3 için kullanılır)."""
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path]
    )
    return float((json.loads(out).get("format") or {}).get("duration") or 0)


def process_audio_only(file_id, job, start, end, v_kbps):
    """Yalnızca ses: kaynağın ses akışını (görüntü olmadan) MP3'e çevirir. Aynı NDJSON ilerleme akışını kullanır.
    Çıktı bir 'output' kaydıdır; settings.audio_only = True. Ses akışı yoksa hata döner."""
    try:
        kbps = MP3_KBPS_DEFAULT if v_kbps in (None, "") else int(v_kbps)
    except (TypeError, ValueError):
        kbps = MP3_KBPS_DEFAULT
    if kbps not in MP3_KBPS_CHOICES:
        kbps = MP3_KBPS_DEFAULT
    out_id = uuid.uuid4().hex
    out_path = os.path.join(OUTPUT_DIR, f"{out_id}.mp3")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-i", job["file_path"]]
    if start > 0:
        cmd += ["-ss", str(start)]
    if end is not None and end > start:
        cmd += ["-to", str(end)]
    # -vn: görüntüyü atla; libmp3lame: MP3 kodlayıcı.
    cmd += ["-vn", "-c:a", "libmp3lame", "-b:a", f"{kbps}k", out_path]
    src_duration = float(job["duration"] or 0)
    total_s = (end - start) if (end is not None and end > start) else max(0.0, src_duration - start)
    settings = {"audio_only": True, "audio_kbps": kbps, "start": start, "end": end}
    default_name = f"{job['name']} - ses"

    def generate():
        """İlerleme satırları ve sonunda done/error. İstemci koparsa ffmpeg öldürülür, yarım dosya silinir."""
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        finished = False
        try:
            last_pct = -1
            for line in proc.stdout:
                line = line.strip()
                if not line.startswith("out_time_us="):
                    continue
                try:
                    t = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                pct = min(99, int(t * 100 / total_s)) if total_s > 0 else 0
                if pct != last_pct:
                    last_pct = pct
                    yield json.dumps({"type": "progress", "percent": pct}) + "\n"
            rc = proc.wait()
            err_text = proc.stderr.read() or ""
            finished = True
        finally:
            if not finished:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                discard_file(out_path)

        if rc != 0:
            discard_file(out_path)
            app.logger.error("ffmpeg ses işlemi hatası: %s", err_text[-2000:])
            yield json.dumps({"type": "error", "error": "Ses dosyası oluşturulamadı. Kaynakta ses akışı olmayabilir."}) + "\n"
            return
        try:
            duration = ffprobe_duration(out_path)
        except Exception:
            discard_file(out_path)
            yield json.dumps({"type": "error", "error": "Ses dosyası okunamadı."}) + "\n"
            return
        db_add(
            out_id, "output", default_name, job["orig_filename"],
            out_path, None, None, None, duration, parent_id=file_id, settings=settings,
        )
        yield json.dumps({"type": "done", "video": video_to_dict(db_get(out_id))}) + "\n"

    return Response(
        generate(),
        mimetype="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@app.route("/api/process", methods=["POST"])
def process():
    """Kırpma (crop), iyileştirme (enhance), büyütme (upscale) ve zaman aralığını (start/end) uygulayıp MP4 çıktı üretir. Çıktı outputs klasörüne yazılır ve 'output' kaydı olarak eklenir. Hata olursa ffmpeg mesajıyla birlikte 500 döner."""
    check_ffmpeg()
    sweep_orphan_outputs()
    data = request.get_json(force=True)

    file_id = data.get("file_id")
    job = db_get(file_id)
    if not job:
        return jsonify({"error": "Geçersiz file_id. Önce dosya yükleyin."}), 400

    src_width, src_height = job["width"], job["height"]

    crop = data.get("crop")  # {"x":0-1, "y":0-1, "w":0-1, "h":0-1} ya da None
    start = float(data.get("start", 0) or 0)
    end = data.get("end")
    end = float(end) if end not in (None, "",) else None
    enhance = data.get("enhance", "light")
    if enhance not in ("none", "light", "strong"):
        enhance = "light"
    try:
        upscale = float(data.get("upscale", 1.0) or 1.0)
    except (TypeError, ValueError):
        return jsonify({"error": "upscale sayı olmalı."}), 400
    # Büyütme çarpanı 0.1 ile 4 arasında olmalı; sonsuz/NaN da reddedilir.
    if not math.isfinite(upscale) or not (0.1 <= upscale <= 4):
        return jsonify({"error": "upscale 0.1 ile 4 arasında olmalı."}), 400
    # crf: x264 kalite ayarı (varsayılan 18, kayıpsıza yakın). 0 gönderilirse kayıpsız kayıt alınır; geçerli aralık 0-51.
    try:
        v_crf = data.get("crf")
        crf = 18 if v_crf in (None, "") else int(v_crf)
    except (TypeError, ValueError):
        return jsonify({"error": "crf sayı olmalı."}), 400
    crf = max(0, min(51, crf))
    # preset: x264 hız ile sıkıştırma dengesi. Varsayılan 'veryfast': uzun kayıtlarda gunicorn zaman aşımına (600 sn) takılmamak için hızlıdır.
    # 'slower' daha küçük dosya verir ama işlem süresi uzar; kullanıcı isterse bunları seçebilir.
    preset = data.get("preset", "veryfast")
    if preset not in ("ultrafast", "veryfast", "fast", "medium", "slow", "slower"):
        preset = "veryfast"

    # Yalnızca ses modu: görüntü ayarları (kırpma, iyileştirme, büyütme, kalite, preset) bu modda kullanılmaz; çıktı MP3'tür.
    if bool(data.get("audio_only")):
        return process_audio_only(file_id, job, start, end, data.get("audio_kbps"))

    # ses (AAC) bit hızı: kbps. Yalnızca izinli değerler kabul edilir; diğer değerlerde varsayılan kullanılır.
    # 32 kbps ve altında ses mono kaydedilir: AAC stereo bu düzeylerde kalitesiz olur ve ffmpeg'in en düşük hızını yukarı çeker.
    try:
        v_ab = data.get("audio_kbps")
        audio_kbps = AUDIO_KBPS_DEFAULT if v_ab in (None, "") else int(v_ab)
    except (TypeError, ValueError):
        audio_kbps = AUDIO_KBPS_DEFAULT
    if audio_kbps not in AUDIO_KBPS_CHOICES:
        audio_kbps = AUDIO_KBPS_DEFAULT
    audio_args = ["-c:a", "aac", "-b:a", f"{audio_kbps}k"]
    if audio_kbps <= 32:
        audio_args += ["-ac", "1"]

    filters = []

    # crop tarayıcıdan 0-1 arası oran olarak gelir (örnek: x=0.1 soldan %10). Dört alanın hepsi yoksa kırpma yapılmaz.
    if crop and all(k in crop for k in ("x", "y", "w", "h")):
        # Değerler 0-1 aralığına sıkıştırılır; ekran dışına taşan kırpma ffmpeg'in hata vermesine yol açar.
        cx = max(0.0, min(1.0, float(crop["x"])))
        cy = max(0.0, min(1.0, float(crop["y"])))
        cw = max(0.01, min(1.0 - cx, float(crop["w"])))
        ch = max(0.01, min(1.0 - cy, float(crop["h"])))

        # Oranlar gerçek piksel değerine çevrilir, çünkü ffmpeg crop için piksel ister.
        crop_w = even(cw * src_width)
        crop_h = even(ch * src_height)
        crop_x = even(cx * src_width)
        crop_y = even(cy * src_height)

        if crop_w > 0 and crop_h > 0:
            filters.append(f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y}")

    filters.extend(build_enhance_filters(enhance))

    if upscale and upscale != 1.0:
        # Büyütme: çarpan 1.0'dan farklıysa uygulanır. lanczos: büyütmede keskinliği koruyan yöntem; yavaş ama kaliteli. DİKKAT: çarpan kullanıcıdan gelir ve üst sınırı yoktur.
        filters.append(f"scale=iw*{upscale}:ih*{upscale}:flags=lanczos")

    out_id = uuid.uuid4().hex
    out_path = os.path.join(OUTPUT_DIR, f"{out_id}.mp4")

    # -ss ve -to -i'DEN SONRA yazıldığı için kesim kare kare hassas yapılır (daha yavaş ama doğru). Önizleme kesimiyle fark budur.
    # -progress pipe:1: ffmpeg ilerlemeyi stdout'a satır satır yazar (out_time_us=...). Bu sayede yüzde gösterilebilir.
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-i", job["file_path"]]
    if start > 0:
        cmd += ["-ss", str(start)]
    if end is not None and end > start:
        # -to: bitiş noktası, videonun başından itibaren saniye cinsinden.
        cmd += ["-to", str(end)]

    if filters:
        cmd += ["-vf", ",".join(filters)]

    cmd += [
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        # Ses: AAC (ayar: audio_kbps); MP4 içinde en yaygın uyumlu ses formatı.
        *audio_args,
        "-movflags", "+faststart",
        out_path,
    ]

    # Toplam süre (yüzde hesabı için): kesilmiş aralık ya da kaynağın kalanı.
    src_duration = float(job["duration"] or 0)
    if end is not None and end > start:
        total_s = max(0.0, end - start)
    else:
        total_s = max(0.0, src_duration - start)

    settings = {"crop": crop, "enhance": enhance, "upscale": upscale, "crf": crf, "preset": preset, "audio_kbps": audio_kbps}
    default_name = f"{job['name']} - işlenmiş"

    def generate():
        """İşlemi NDJSON satırları olarak akıtır: {"type":"progress","percent":N}, sonra {"type":"done",...} ya da {"type":"error",...}.
        İstemci bağlantıyı keserse ffmpeg öldürülür ve yarım çıktı silinir."""
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        finished = False
        try:
            last_pct = -1
            for line in proc.stdout:
                line = line.strip()
                if not line.startswith("out_time_us="):
                    continue
                try:
                    t = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                pct = min(99, int(t * 100 / total_s)) if total_s > 0 else 0
                if pct != last_pct:
                    last_pct = pct
                    yield json.dumps({"type": "progress", "percent": pct}) + "\n"
            rc = proc.wait()
            err_text = proc.stderr.read() or ""
            finished = True
        finally:
            if not finished:
                # İstemci koptu ya da hata: ffmpeg'i durdur, yarım çıktıyı sil.
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                discard_file(out_path)

        if rc != 0:
            discard_file(out_path)
            # ffmpeg ayrıntısı yalnız sunucu logunda; istemciye genel mesaj döner (yol/komut sızmaz).
            app.logger.error("ffmpeg işlem hatası: %s", err_text[-2000:])
            yield json.dumps({"type": "error", "error": "ffmpeg işlemi başarısız oldu."}) + "\n"
            return

        try:
            out_width, out_height, out_duration = ffprobe_info(out_path)
        except Exception:
            discard_file(out_path)
            app.logger.exception("çıktı okunamadı")
            yield json.dumps({"type": "error", "error": "Çıktı dosyası okunamadı."}) + "\n"
            return

        db_add(
            out_id, "output", default_name, job["orig_filename"],
            out_path, None, out_width, out_height, out_duration,
            parent_id=file_id, settings=settings,
        )
        yield json.dumps({"type": "done", "video": video_to_dict(db_get(out_id))}) + "\n"

    return Response(
        generate(),
        mimetype="application/x-ndjson",
        # nginx'in yanıtı tamamlanana kadar tutmasını engeller; ilerleme satırları anında gider.
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@app.route("/api/download/<output_id>")
def download(output_id):
    """Bir çıktı dosyasını indirme olarak sunar. Dosya adı kayıt adından üretilir (safe_filename). Çıktı kaydı yoksa 404 döner."""
    row = db_get(output_id)
    if not row or row["kind"] != "output":
        return "Bulunamadı", 404
    directory, name = os.path.split(row["file_path"])
    ext = os.path.splitext(name)[1] or ".mp4"  # video için .mp4, yalnızca ses için .mp3
    download_name = safe_filename(row["name"]) + ext
    return send_from_directory(directory, name, as_attachment=True, download_name=download_name)


# ==================== Kütüphane (liste / yeniden adlandırma / silme) ====================

@app.route("/api/library")
def library():
    """Kütüphane ekranı için kaynak, kırpılmış ve çıktı kayıtlarının tamamını JSON olarak döndürür."""
    jobs = latest_jobs_by_video()
    sources = [video_to_dict(r, jobs.get(r["id"])) for r in db_list(["source", "trimmed"])]
    outputs = [video_to_dict(r, jobs.get(r["id"])) for r in db_list(["output"])]
    return jsonify({"sources": sources, "outputs": outputs})


@app.route("/api/video/<video_id>")
def get_video(video_id):
    """Tek bir video kaydını JSON olarak döndürür. Kayıt yoksa 404 döner."""
    row = db_get(video_id)
    if not row:
        return jsonify({"error": "Bulunamadı"}), 404
    return jsonify(video_to_dict(row))


@app.route("/api/rename", methods=["POST"])
def rename():
    """Videonun adını değiştirir. İsim boşsa ya da yalnızca boşluksa 400 döner. İsim en fazla 150 karaktere kırpılır. Kayıt yoksa 404 döner."""
    data = request.get_json(force=True)
    video_id = data.get("id")
    new_name = (data.get("name") or "").strip()[:150]
    row = db_get(video_id)
    if not row:
        return jsonify({"error": "Bulunamadı"}), 404
    if not new_name:
        return jsonify({"error": "İsim boş olamaz."}), 400
    db_rename(video_id, new_name)
    return jsonify({"id": video_id, "name": new_name})


@app.route("/api/delete", methods=["POST"])
def delete():
    """Videoyu veritabanından ve diskten siler. Kayıt yoksa 404 döner. Bu kayıttan üretilmiş kayıtlar silinmez; ayrıntılı davranış için db_delete'e bakın."""
    data = request.get_json(force=True)
    video_id = data.get("id")
    if not db_get(video_id):
        return jsonify({"error": "Bulunamadı"}), 404
    db_delete(video_id)
    return jsonify({"id": video_id, "deleted": True})


# ==================== Metne dökme (transkript) ====================
# İş yalnızca kuyruğa eklenir; metin çıkarma gece işçisinde yapılır (transcribe_worker.py).

@app.route("/api/transcribe", methods=["POST"])
def transcribe_start():
    """Bir videoyu metne dökme kuyruğuna ekler. Aynı video için bekleyen ya da çalışan bir iş varsa yenisini açmaz, mevcut işi döndürür. Video yoksa 404, dosya diskte yoksa 400 döner."""
    data = request.get_json(force=True) or {}
    video_id = data.get("video_id")
    row = db_get(video_id) if video_id else None
    if not row:
        return jsonify({"error": "Video bulunamadı."}), 404
    if not os.path.isfile(row["file_path"]):
        return jsonify({"error": "Video dosyası diskte yok."}), 400
    conn = db_conn()
    try:
        existing = conn.execute(
            "SELECT * FROM transcribe_jobs WHERE video_id = ? AND status IN ('queued', 'running') ORDER BY created_at DESC LIMIT 1",
            (video_id,),
        ).fetchone()
        if existing:
            return jsonify(job_to_dict(dict(existing)))
        job_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO transcribe_jobs (id, video_id, status, language, created_at) VALUES (?, ?, 'queued', 'en', ?)",
            (job_id, video_id, datetime.now().isoformat()),
        )
        conn.commit()
        job = conn.execute("SELECT * FROM transcribe_jobs WHERE id = ?", (job_id,)).fetchone()
    finally:
        conn.close()
    return jsonify(job_to_dict(dict(job)))


@app.route("/api/transcript/<job_id>/<fmt>")
def transcript_download(job_id, fmt):
    """Tamamlanmış bir metin işinin çıktısını (fmt: txt ya da srt) indirme olarak sunar. İş yoksa, tamamlanmamışsa ya da dosya yoksa 404 döner."""
    if fmt not in ("txt", "srt"):
        return "Bulunamadı", 404
    conn = db_conn()
    try:
        job = conn.execute("SELECT * FROM transcribe_jobs WHERE id = ?", (job_id,)).fetchone()
    finally:
        conn.close()
    if not job or job["status"] != "done":
        return "Bulunamadı", 404
    name = job["txt_path"] if fmt == "txt" else job["srt_path"]
    if not name or not os.path.isfile(os.path.join(OUTPUT_DIR, name)):
        return "Bulunamadı", 404
    video = db_get(job["video_id"])
    base = safe_filename(video["name"]) if video else "metin"
    # ?inline=1: metin doğrudan tarayıcıda gösterilir (oynatıcının altındaki kutu için); normal istek dosya olarak indirir.
    if request.args.get("inline") == "1":
        return send_from_directory(OUTPUT_DIR, name, mimetype="text/plain; charset=utf-8")
    return send_from_directory(OUTPUT_DIR, name, as_attachment=True, download_name=f"{base}.{fmt}")


# ==================== İzleme listeleri ====================
# Birden fazla isimli liste. Listeler yalnızca işlenmiş çıktıları (kind='output') kabul eder ve sunucuda tutulur (her cihazda aynı görünür).
# playlist_id gönderilmezse ilk liste ('Ana liste') kullanılır; eski istemciler de çalışmaya devam eder.

LIST_NAME_MAX = 60


def _clean_list_name(value):
    """Liste adını temizler: metne çevirir, kırpar, en çok LIST_NAME_MAX karakter tutar. Boşsa boş metin döner."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:LIST_NAME_MAX]


def _resolve_playlist(conn, pid):
    """Verilen liste kimliğini doğrular; boşsa ilk listenin kimliğini döndürür. Liste yoksa None."""
    if pid:
        row = conn.execute("SELECT id FROM playlists WHERE id = ?", (pid,)).fetchone()
    else:
        row = conn.execute("SELECT id FROM playlists ORDER BY created_at ASC, rowid ASC LIMIT 1").fetchone()
    return row["id"] if row else None


def playlist_items(pid):
    """Bir listenin öğelerini sıra numarasına göre döndürür. Kaydı silinmiş ya da çıktı olmayan satırlar atlanır."""
    conn = db_conn()
    try:
        rows = conn.execute(
            """SELECT v.* FROM playlist_items pi JOIN videos v ON v.id = pi.video_id
               WHERE pi.playlist_id = ? AND v.kind = 'output' ORDER BY pi.position ASC""",
            (pid,),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


@app.route("/api/playlists")
def playlists_list():
    """Tüm listeleri döndürür: ad, öğe sayısı ve öğelerin video kimlikleri (arayüzde 'bu listede mi' durumu için)."""
    conn = db_conn()
    try:
        out = []
        for pl in conn.execute("SELECT id, name FROM playlists ORDER BY created_at ASC, rowid ASC").fetchall():
            ids = [
                r["video_id"]
                for r in conn.execute(
                    """SELECT pi.video_id FROM playlist_items pi JOIN videos v ON v.id = pi.video_id
                       WHERE pi.playlist_id = ? AND v.kind = 'output' ORDER BY pi.position ASC""",
                    (pl["id"],),
                ).fetchall()
            ]
            out.append({"id": pl["id"], "name": pl["name"], "count": len(ids), "video_ids": ids})
    finally:
        conn.close()
    return jsonify({"playlists": out})


@app.route("/api/playlists", methods=["POST"])
def playlists_create():
    """Yeni boş bir liste oluşturur. Ad boşsa 400 döner."""
    name = _clean_list_name((request.get_json(force=True) or {}).get("name"))
    if not name:
        return jsonify({"error": "Liste adı boş olamaz."}), 400
    pid = uuid.uuid4().hex
    conn = db_conn()
    try:
        conn.execute(
            "INSERT INTO playlists (id, name, created_at) VALUES (?, ?, ?)",
            (pid, name, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"id": pid, "name": name})


@app.route("/api/playlists/rename", methods=["POST"])
def playlists_rename():
    """Listenin adını değiştirir. Liste yoksa 404, ad boşsa 400 döner."""
    data = request.get_json(force=True) or {}
    name = _clean_list_name(data.get("name"))
    if not name:
        return jsonify({"error": "Liste adı boş olamaz."}), 400
    conn = db_conn()
    try:
        pid = _resolve_playlist(conn, data.get("id"))
        if not pid:
            return jsonify({"error": "Liste bulunamadı."}), 404
        conn.execute("UPDATE playlists SET name = ? WHERE id = ?", (name, pid))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"id": pid, "name": name})


@app.route("/api/playlists/delete", methods=["POST"])
def playlists_delete():
    """Listeyi siler. Listedeki videolar silinmez. Son kalan liste silinemez (400)."""
    data = request.get_json(force=True) or {}
    conn = db_conn()
    try:
        pid = _resolve_playlist(conn, data.get("id"))
        if not pid:
            return jsonify({"error": "Liste bulunamadı."}), 404
        if conn.execute("SELECT COUNT(*) FROM playlists").fetchone()[0] <= 1:
            return jsonify({"error": "En az bir liste kalmalı."}), 400
        conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (pid,))
        conn.execute("DELETE FROM playlists WHERE id = ?", (pid,))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"id": pid, "deleted": True})


@app.route("/api/playlist")
def playlist_get():
    """Bir listenin öğelerini sıralı döndürür (?id=...; yoksa ilk liste). Her öğede video bilgisi ve 1'den başlayan sıra numarası bulunur."""
    conn = db_conn()
    try:
        pid = _resolve_playlist(conn, request.args.get("id"))
    finally:
        conn.close()
    if not pid:
        return jsonify({"error": "Liste bulunamadı."}), 404
    jobs = latest_jobs_by_video()  # her öğenin metin durumu (oynatıcının altındaki metin kutusu için)
    items = [{"position": i + 1, "video": video_to_dict(r, jobs.get(r["id"]))} for i, r in enumerate(playlist_items(pid))]
    return jsonify({"playlist_id": pid, "items": items})


@app.route("/api/playlist/add", methods=["POST"])
def playlist_add():
    """Bir işlenmiş çıktıyı listenin sonuna ekler. Zaten listedeyse değişiklik yapmaz. Kayıt yoksa 404, kayıt çıktı değilse 400, liste yoksa 404 döner."""
    data = request.get_json(force=True) or {}
    video_id = data.get("id")
    row = db_get(video_id)
    if not row:
        return jsonify({"error": "Bulunamadı"}), 404
    if row["kind"] != "output":
        return jsonify({"error": "Yalnızca işlenmiş videolar listeye eklenebilir."}), 400
    conn = db_conn()
    try:
        pid = _resolve_playlist(conn, data.get("playlist_id"))
        if not pid:
            return jsonify({"error": "Liste bulunamadı."}), 404
        exists = conn.execute(
            "SELECT 1 FROM playlist_items WHERE playlist_id = ? AND video_id = ?", (pid, video_id)
        ).fetchone()
        if not exists:
            pos = conn.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 FROM playlist_items WHERE playlist_id = ?", (pid,)
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO playlist_items (playlist_id, video_id, position, added_at) VALUES (?, ?, ?, ?)",
                (pid, video_id, pos, datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
    finally:
        conn.close()
    return jsonify({"id": video_id, "playlist_id": pid, "in_playlist": True})


@app.route("/api/playlist/remove", methods=["POST"])
def playlist_remove():
    """Bir videoyu listeden çıkarır. Videonun kendisi silinmez. Listede değilse de hata vermez. Liste yoksa 404."""
    data = request.get_json(force=True) or {}
    video_id = data.get("id")
    conn = db_conn()
    try:
        pid = _resolve_playlist(conn, data.get("playlist_id"))
        if not pid:
            return jsonify({"error": "Liste bulunamadı."}), 404
        conn.execute("DELETE FROM playlist_items WHERE playlist_id = ? AND video_id = ?", (pid, video_id))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"id": video_id, "playlist_id": pid, "in_playlist": False})


@app.route("/api/playlist/move", methods=["POST"])
def playlist_move():
    """Listedeki bir öğeyi bir basamak yukarı ('up') ya da aşağı ('down') taşır: komşusuyla sıra numarasını değiştirir. Başta ya da sonda ise değişmez."""
    data = request.get_json(force=True) or {}
    video_id = data.get("id")
    direction = data.get("direction")
    if direction not in ("up", "down"):
        return jsonify({"error": "direction 'up' veya 'down' olmalı."}), 400
    conn = db_conn()
    try:
        pid = _resolve_playlist(conn, data.get("playlist_id"))
        if not pid:
            return jsonify({"error": "Liste bulunamadı."}), 404
        rows = conn.execute(
            "SELECT video_id, position FROM playlist_items WHERE playlist_id = ? ORDER BY position ASC", (pid,)
        ).fetchall()
        ids = [r["video_id"] for r in rows]
        if video_id in ids:
            i = ids.index(video_id)
            j = i - 1 if direction == "up" else i + 1
            if 0 <= j < len(ids):
                a, b = rows[i], rows[j]
                conn.execute(
                    "UPDATE playlist_items SET position = ? WHERE playlist_id = ? AND video_id = ?",
                    (b["position"], pid, a["video_id"]),
                )
                conn.execute(
                    "UPDATE playlist_items SET position = ? WHERE playlist_id = ? AND video_id = ?",
                    (a["position"], pid, b["video_id"]),
                )
                conn.commit()
    finally:
        conn.close()
    return jsonify({"id": video_id, "playlist_id": pid})


# ==================== Ezber listeleri (kelime) ====================
VOCAB_COLUMNS = ["İngilizce", "Türkçe", "Tür", "Örnek Cümle", "Ö.C.Çevirisi"]


def _vocab_list_exists(conn, list_id):
    return conn.execute("SELECT 1 FROM vocab_lists WHERE id = ?", (list_id,)).fetchone() is not None


def translate_sentences_cached(texts):
    """Cümleleri çevirir; önbellekte olanlar tekrar çevrilmez, yeniler sentence_translations tablosuna yazılır. RuntimeError: model yok."""
    import hashlib

    out = {}
    conn = db_conn()
    try:
        missing = []
        for t in texts:
            key = hashlib.sha1(t.encode("utf-8")).hexdigest()
            row = conn.execute("SELECT tr FROM sentence_translations WHERE key = ?", (key,)).fetchone()
            if row:
                out[t] = row["tr"]
            elif t not in missing:
                missing.append(t)
        if missing:
            for t, tr in zip(missing, translate_many(missing, sentence=True)):
                out[t] = tr
                key = hashlib.sha1(t.encode("utf-8")).hexdigest()
                conn.execute(
                    "INSERT OR REPLACE INTO sentence_translations (key, src, tr, created_at) VALUES (?, ?, ?, ?)",
                    (key, t, tr, datetime.now().isoformat(timespec="seconds")),
                )
            conn.commit()
    finally:
        conn.close()
    return out


@app.route("/api/vocab/lists")
def vocab_lists():
    """Ezber listelerini ve her listedeki kelime sayısını döndürür."""
    conn = db_conn()
    try:
        rows = conn.execute(
            """SELECT l.id, l.name, COUNT(i.word) AS count
               FROM vocab_lists l LEFT JOIN vocab_items i ON i.list_id = l.id
               GROUP BY l.id ORDER BY l.created_at, l.rowid"""
        ).fetchall()
    finally:
        conn.close()
    return jsonify({"lists": [dict(r) for r in rows]})


@app.route("/api/vocab/lists", methods=["POST"])
def vocab_list_create():
    """Yeni boş bir ezber listesi oluşturur. Ad boşsa 400 döner."""
    name = _clean_list_name((request.get_json(force=True) or {}).get("name"))
    if not name:
        return jsonify({"error": "Liste adı boş olamaz."}), 400
    list_id = uuid.uuid4().hex
    conn = db_conn()
    try:
        conn.execute(
            "INSERT INTO vocab_lists (id, name, created_at) VALUES (?, ?, ?)",
            (list_id, name, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"id": list_id, "name": name})


@app.route("/api/vocab/lists/delete", methods=["POST"])
def vocab_list_delete():
    """Ezber listesini ve içindeki kelimeleri siler. Liste yoksa 404 döner."""
    list_id = (request.get_json(force=True) or {}).get("id")
    conn = db_conn()
    try:
        if not _vocab_list_exists(conn, list_id):
            return jsonify({"error": "Liste bulunamadı."}), 404
        conn.execute("DELETE FROM vocab_items WHERE list_id = ?", (list_id,))
        conn.execute("DELETE FROM vocab_review WHERE list_id = ?", (list_id,))
        conn.execute("DELETE FROM vocab_lists WHERE id = ?", (list_id,))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"id": list_id, "deleted": True})


@app.route("/api/vocab/items")
def vocab_items():
    """Bir listenin kelimelerini eklenme sırasına göre döndürür. Liste yoksa 404 döner."""
    list_id = request.args.get("list_id")
    conn = db_conn()
    try:
        if not _vocab_list_exists(conn, list_id):
            return jsonify({"error": "Liste bulunamadı."}), 404
        rows = conn.execute(
            """SELECT word, tr, pos, example_en, example_tr, video_id, time_sec, added_at
               FROM vocab_items WHERE list_id = ? ORDER BY added_at, word""",
            (list_id,),
        ).fetchall()
    finally:
        conn.close()
    return jsonify({"items": [dict(r) for r in rows]})


@app.route("/api/vocab/add", methods=["POST"])
def vocab_add():
    """Seçilen kelimeleri listeye ekler. Her kelime için kaynak video, zaman ve örnek cümle gelir; örnek cümlenin çevirisi önbellekten ya da modelden alınır.
    Aynı kelime listede zaten varsa atlanır. En fazla 300 kelime. Liste yoksa 404 döner."""
    data = request.get_json(force=True) or {}
    list_id = data.get("list_id")
    clean = []
    for it in (data.get("items") or [])[:300]:
        if not isinstance(it, dict):
            continue
        word = (it.get("word") or "").strip().lower()
        if not TR_WORD_RE.fullmatch(word):
            continue
        clean.append({
            "word": word,
            "tr": (it.get("tr") or "").strip()[:120],
            "example_en": (it.get("example_en") or "").strip()[:400] or None,
            "video_id": it.get("video_id") or None,
            "time_sec": it.get("time_sec"),
        })
    conn = db_conn()
    try:
        if not _vocab_list_exists(conn, list_id):
            return jsonify({"error": "Liste bulunamadı."}), 404
    finally:
        conn.close()
    examples = list({c["example_en"] for c in clean if c["example_en"]})
    try:
        example_tr = translate_sentences_cached(examples) if examples else {}
    except Exception:  # noqa: BLE001 - çeviri (model yok, paket yok vb.) kelimelerin eklenmesini engellemez
        app.logger.warning("örnek cümle çevirisi yapılamadı; kelimeler çevirisiz eklenir")
        example_tr = {}
    added = skipped = 0
    now = datetime.now().isoformat(timespec="seconds")
    conn = db_conn()
    try:
        for c in clean:
            cur = conn.execute(
                """INSERT OR IGNORE INTO vocab_items
                   (list_id, word, tr, pos, example_en, example_tr, video_id, time_sec, added_at)
                   VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?)""",
                (list_id, c["word"], c["tr"], c["example_en"], example_tr.get(c["example_en"]),
                 c["video_id"], c["time_sec"], now),
            )
            if cur.rowcount:
                added += 1
            else:
                skipped += 1
        conn.commit()
    finally:
        conn.close()
    return jsonify({"added": added, "skipped": skipped})


@app.route("/api/vocab/items/remove", methods=["POST"])
def vocab_item_remove():
    """Bir kelimeyi listeden çıkarır. Kelime listede değilse de hata vermez."""
    data = request.get_json(force=True) or {}
    conn = db_conn()
    try:
        conn.execute("DELETE FROM vocab_items WHERE list_id = ? AND word = ?", (data.get("list_id"), data.get("word")))
        conn.execute("DELETE FROM vocab_review WHERE list_id = ? AND word = ?", (data.get("list_id"), data.get("word")))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"removed": True})


@app.route("/api/vocab/items/update", methods=["POST"])
def vocab_item_update():
    """Bir kelimenin Türkçe karşılığını düzenler (en fazla 120 karakter)."""
    data = request.get_json(force=True) or {}
    tr = (data.get("tr") or "").strip()[:120]
    conn = db_conn()
    try:
        cur = conn.execute(
            "UPDATE vocab_items SET tr = ? WHERE list_id = ? AND word = ?",
            (tr, data.get("list_id"), data.get("word")),
        )
        conn.commit()
    finally:
        conn.close()
    if not cur.rowcount:
        return jsonify({"error": "Kelime bulunamadı."}), 404
    return jsonify({"word": data.get("word"), "tr": tr})


# Ezber çalışma modu (Leitner kutuları): kutu n'deki kelime REVIEW_INTERVAL_DAYS[n] gün sonra yeniden sorulur.
REVIEW_INTERVAL_DAYS = [0, 1, 3, 7, 14]
REVIEW_SESSION_MAX = 30


@app.route("/api/vocab/review")
def vocab_review():
    """Çalışılacak kelimeleri döndürür: hiç çalışılmamış ya da tekrar zamanı gelmiş olanlar. Düşük kutudakiler önce gelir (en fazla 30)."""
    list_id = request.args.get("list_id")
    conn = db_conn()
    try:
        if not _vocab_list_exists(conn, list_id):
            return jsonify({"error": "Liste bulunamadı."}), 404
        now = datetime.now().isoformat(timespec="seconds")
        due_where = """FROM vocab_items i LEFT JOIN vocab_review r ON r.list_id = i.list_id AND r.word = i.word
                       WHERE i.list_id = ? AND (r.word IS NULL OR r.next_due <= ?)"""
        rows = conn.execute(
            f"""SELECT i.word, i.tr, i.example_en, i.example_tr, COALESCE(r.box, 0) AS box {due_where}
                ORDER BY COALESCE(r.box, 0), i.added_at, i.word LIMIT ?""",
            (list_id, now, REVIEW_SESSION_MAX),
        ).fetchall()
        due_total = conn.execute(f"SELECT COUNT(*) {due_where}", (list_id, now)).fetchone()[0]
    finally:
        conn.close()
    return jsonify({"items": [dict(r) for r in rows], "due_total": due_total})


@app.route("/api/vocab/review/answer", methods=["POST"])
def vocab_review_answer():
    """Bir kelimenin cevabını kaydeder. Bildiyse kutusu bir artar (en yüksek kutuda kalır); bilmediyse kutu 0'a döner ve hemen tekrar sorulur."""
    data = request.get_json(force=True) or {}
    list_id, word = data.get("list_id"), data.get("word")
    conn = db_conn()
    try:
        if not _vocab_list_exists(conn, list_id):
            return jsonify({"error": "Liste bulunamadı."}), 404
        if not conn.execute("SELECT 1 FROM vocab_items WHERE list_id = ? AND word = ?", (list_id, word)).fetchone():
            return jsonify({"error": "Kelime bulunamadı."}), 404
        row = conn.execute("SELECT box FROM vocab_review WHERE list_id = ? AND word = ?", (list_id, word)).fetchone()
        box = (row["box"] if row else 0)
        box = min(box + 1, len(REVIEW_INTERVAL_DAYS) - 1) if data.get("known") else 0
        due = datetime.now() + timedelta(days=REVIEW_INTERVAL_DAYS[box])
        conn.execute(
            "INSERT OR REPLACE INTO vocab_review (list_id, word, box, next_due) VALUES (?, ?, ?, ?)",
            (list_id, word, box, due.isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"word": word, "box": box})


@app.route("/api/vocab/review/reset", methods=["POST"])
def vocab_review_reset():
    """Listenin çalışma ilerlemesini sıfırlar; tüm kelimeler yeniden 'yeni' sayılır."""
    list_id = (request.get_json(force=True) or {}).get("list_id")
    conn = db_conn()
    try:
        if not _vocab_list_exists(conn, list_id):
            return jsonify({"error": "Liste bulunamadı."}), 404
        conn.execute("DELETE FROM vocab_review WHERE list_id = ?", (list_id,))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"list_id": list_id, "reset": True})


@app.route("/api/vocab/export")
def vocab_export():
    """Listeyi CSV olarak indirir: İngilizce, Türkçe, Tür, Örnek Cümle, Ö.C.Çevirisi. UTF-8 BOM'lu (Excel'de Türkçe karakterler bozulmaz)."""
    import csv
    import io
    from urllib.parse import quote

    list_id = request.args.get("list_id")
    conn = db_conn()
    try:
        lst = conn.execute("SELECT name FROM vocab_lists WHERE id = ?", (list_id,)).fetchone()
        if not lst:
            return jsonify({"error": "Liste bulunamadı."}), 404
        rows = conn.execute(
            "SELECT word, tr, pos, example_en, example_tr FROM vocab_items WHERE list_id = ? ORDER BY added_at, word",
            (list_id,),
        ).fetchall()
    finally:
        conn.close()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(VOCAB_COLUMNS)
    for r in rows:
        writer.writerow([r["word"], r["tr"] or "", r["pos"] or "", r["example_en"] or "", r["example_tr"] or ""])
    body = "﻿" + buf.getvalue()
    filename = safe_filename(lst["name"]) + ".csv"
    return Response(
        body.encode("utf-8"),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@app.route("/api/vocab/import", methods=["POST"])
def vocab_import():
    """CSV dosyasını yeni bir ezber listesi olarak içe aktarır. Başlık satırında 'İngilizce' ve 'Türkçe' sütunları zorunludur. En fazla 5 MB."""
    import csv
    import io

    f = request.files.get("file")
    if not f:
        return jsonify({"error": "Dosya seçilmedi."}), 400
    raw = f.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        return jsonify({"error": "Dosya 5 MB'tan büyük."}), 400
    text = raw.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return jsonify({"error": "Dosya boş."}), 400
    header = [h.strip() for h in rows[0]]
    if "İngilizce" not in header or "Türkçe" not in header:
        return jsonify({"error": "Başlık satırında 'İngilizce' ve 'Türkçe' sütunları olmalı."}), 400
    idx = {h: header.index(h) for h in header}
    name = _clean_list_name(request.form.get("name") or f.filename.rsplit(".", 1)[0]) or "İçe aktarılan liste"
    list_id = uuid.uuid4().hex
    now = datetime.now().isoformat(timespec="seconds")
    added = skipped = 0
    conn = db_conn()
    try:
        conn.execute("INSERT INTO vocab_lists (id, name, created_at) VALUES (?, ?, ?)", (list_id, name, now))
        for row in rows[1:]:
            def cell(col):
                i = idx.get(col)
                return row[i].strip() if i is not None and i < len(row) else ""
            word = cell("İngilizce").lower()
            if not word or len(word) > 80:
                skipped += 1
                continue
            cur = conn.execute(
                """INSERT OR IGNORE INTO vocab_items
                   (list_id, word, tr, pos, example_en, example_tr, video_id, time_sec, added_at)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?)""",
                (list_id, word, cell("Türkçe")[:120], cell("Tür")[:30] or None,
                 cell("Örnek Cümle")[:400] or None, cell("Ö.C.Çevirisi")[:400] or None, now),
            )
            added += cur.rowcount
            skipped += 1 - cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return jsonify({"id": list_id, "name": name, "added": added, "skipped": skipped})


# ==================== Metinler (tamamlanmış metin işleri) ====================

@app.route("/api/transcripts")
def transcripts_list():
    """Tamamlanmış metin işlerini (en yeni önce) video adı ve indirme adresleriyle listeler."""
    conn = db_conn()
    try:
        rows = conn.execute(
            """SELECT j.id, j.video_id, j.finished_at, v.name AS video_name
               FROM transcribe_jobs j JOIN videos v ON v.id = j.video_id
               WHERE j.status = 'done' ORDER BY j.finished_at DESC LIMIT 300"""
        ).fetchall()
    finally:
        conn.close()
    items = [
        {
            "job_id": r["id"],
            "video_id": r["video_id"],
            "name": r["video_name"],
            "finished_at": r["finished_at"],
            "txt_url": f"/api/transcript/{r['id']}/txt",
            "srt_url": f"/api/transcript/{r['id']}/srt",
            "mp3_url": f"/api/transcript/{r['id']}/mp3",
        }
        for r in rows
    ]
    return jsonify({"transcripts": items})


@app.route("/api/transcript/<job_id>/mp3")
def transcript_mp3(job_id):
    """Metnin kaynak videosunun sesini MP3 (128 kbps) olarak verir. İlk istekte üretilir ve outputs klasöründe saklanır.
    Metin işi yoksa ya da tamamlanmamışsa 404; ses üretilemezse 500 döner."""
    conn = db_conn()
    try:
        row = conn.execute(
            """SELECT j.status, v.name, v.file_path FROM transcribe_jobs j
               JOIN videos v ON v.id = j.video_id WHERE j.id = ?""",
            (job_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row or row["status"] != "done" or not os.path.isfile(row["file_path"]):
        return "Bulunamadı", 404
    name = f"{job_id}_audio.mp3"
    out_path = os.path.join(OUTPUT_DIR, name)
    if not os.path.isfile(out_path):
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", row["file_path"],
                 "-vn", "-c:a", "libmp3lame", "-b:a", "128k", out_path],
                check=True, capture_output=True, timeout=900,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            discard_file(out_path)
            return jsonify({"error": "MP3 oluşturulamadı (kaynakta ses akışı olmayabilir)."}), 500
    return send_from_directory(OUTPUT_DIR, name, as_attachment=True,
                               download_name=f"{safe_filename(row['name'])}.mp3")


# ==================== Metne dökme: iş listesi ve iptal ====================

TRANSCRIBE_NIGHT_HOUR = 1  # zamanlayıcı her gece 01:00'de (Türkiye saati) çalıştırır (deploy/dav-transcribe.timer)


def next_transcribe_run():
    """Bir sonraki gece çalışmasının zamanı (Türkiye saati, ISO metni, dakika hassasiyetinde)."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("Europe/Istanbul"))
    run = now.replace(hour=TRANSCRIBE_NIGHT_HOUR, minute=0, second=0, microsecond=0)
    if run <= now:
        run += timedelta(days=1)
    return run.isoformat(timespec="minutes")


@app.route("/api/transcribe/jobs")
def transcribe_jobs():
    """Metne dökme işlerini (en yeni önce, en fazla 100) durum, zaman ve video adıyla listeler. Bir sonraki gece çalışma zamanını da döner."""
    conn = db_conn()
    try:
        rows = conn.execute(
            """SELECT j.id, j.video_id, j.status, j.error, j.created_at, j.started_at, j.finished_at,
                      v.name AS video_name
               FROM transcribe_jobs j LEFT JOIN videos v ON v.id = j.video_id
               ORDER BY j.created_at DESC LIMIT 100"""
        ).fetchall()
    finally:
        conn.close()
    return jsonify({"jobs": [dict(r) for r in rows], "next_run": next_transcribe_run()})


@app.route("/api/transcribe/prioritize", methods=["POST"])
def transcribe_prioritize():
    """Bekleyen bir metin işini sıranın başına alır (en yüksek öncelik). Yalnızca 'queued' işler öne alınabilir; diğerleri 400, iş yoksa 404 döner."""
    job_id = (request.get_json(force=True) or {}).get("job_id")
    conn = db_conn()
    try:
        row = conn.execute("SELECT status FROM transcribe_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return jsonify({"error": "İş bulunamadı."}), 404
        if row["status"] != "queued":
            return jsonify({"error": "Yalnızca bekleyen işler öne alınabilir."}), 400
        top = conn.execute("SELECT COALESCE(MAX(priority), 0) + 1 FROM transcribe_jobs WHERE status = 'queued'").fetchone()[0]
        conn.execute("UPDATE transcribe_jobs SET priority = ? WHERE id = ?", (top, job_id))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"job_id": job_id, "priority": top})


@app.route("/api/transcribe/cancel", methods=["POST"])
def transcribe_cancel():
    """İşi iptal eder. Bekleyen iş hemen 'cancelled' olur; çalışan iş 'cancel_requested' olur ve işçi bir sonraki kontrolde durdurur.
    Bitmiş ya da iptal edilmiş iş için 400, iş yoksa 404 döner."""
    job_id = (request.get_json(force=True) or {}).get("job_id")
    conn = db_conn()
    try:
        row = conn.execute("SELECT status FROM transcribe_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return jsonify({"error": "İş bulunamadı."}), 404
        if row["status"] == "queued":
            new_status = "cancelled"
            conn.execute(
                "UPDATE transcribe_jobs SET status = 'cancelled', finished_at = ? WHERE id = ? AND status = 'queued'",
                (datetime.now().isoformat(), job_id),
            )
        elif row["status"] == "running":
            new_status = "cancel_requested"
            conn.execute(
                "UPDATE transcribe_jobs SET status = 'cancel_requested' WHERE id = ? AND status = 'running'",
                (job_id,),
            )
        else:
            return jsonify({"error": "Bu iş zaten tamamlandı ya da iptal edildi."}), 400
        conn.commit()
    finally:
        conn.close()
    return jsonify({"job_id": job_id, "status": new_status})


# ==================== Çeviri (İngilizce → Türkçe, yerel model) ====================
# Model: Helsinki-NLP/opus-mt-tc-big-en-tr, CTranslate2 int8 biçiminde (models/translate/opus-en-tr).
# Yalnızca kelime listesi ve kısa ifadeler çevrilir; tam döküm bu uç noktalardan çevrilmez.
TR_MODEL_DIR = os.environ.get("TR_MODEL_DIR", "/models/translate/opus-en-tr")
TR_MAX_CHARS = 400   # tek istekte en fazla bu kadar karakter (kısa ifade)
TR_MAX_WORDS = 300   # tek istekte en fazla bu kadar kelime
TR_WORD_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*")
_tr = {}


def _translator():
    """Modeli ilk istekte yükler ve bellekte tutar. Model dosyaları yoksa RuntimeError fırlatır."""
    if not _tr:
        import ctranslate2
        import sentencepiece as spm

        if not os.path.isfile(os.path.join(TR_MODEL_DIR, "model.bin")):
            raise RuntimeError("Çeviri modeli bulunamadı.")
        _tr["t"] = ctranslate2.Translator(TR_MODEL_DIR, device="cpu")
        _tr["src"] = spm.SentencePieceProcessor(model_file=os.path.join(TR_MODEL_DIR, "source.spm"))
        _tr["tgt"] = spm.SentencePieceProcessor(model_file=os.path.join(TR_MODEL_DIR, "target.spm"))
    return _tr


def _tr_lower(s):
    """Türkçe harflere uygun küçük harf dönüşümü ('I' -> 'ı', 'İ' -> 'i')."""
    return s.replace("I", "ı").replace("İ", "i").lower()


def _first_word(text):
    """Model çıktısındaki ilk kelimeyi döndürür (noktalama temizlenir, küçük harfe çevrilir)."""
    for w in text.split():
        w = w.strip(".,!?\"'")
        if w:
            return _tr_lower(w)
    return ""


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _sentence_parts(text):
    return [p.strip() for p in _SENT_SPLIT.split(text.strip()) if p.strip()]


def _sentence_key(s):
    return re.sub(r"[\W_]+", "", s.lower())


def _clean_sentence_output(text, keep):
    """Model kaynak cümleden fazla cümle üretip döngüye girebiliyor. Çıktıdan yalnızca kaynak cümle sayısı kadar
    cümle alınır ve aynen tekrarlanan cümleler atılır."""
    out = []
    seen = set()
    for part in _sentence_parts(text.lstrip("- ")):
        key = _sentence_key(part)
        if key and key not in seen:
            seen.add(key)
            out.append(part)
    return " ".join(out[:max(1, keep)])


def translate_many(texts, sentence):
    """Metin listesini Türkçeye çevirir.
    sentence=True: cümle. Işın araması ve tekrar cezası kullanılır; çıktı uzunluğu kaynak uzunluğuna göre sınırlanır
    ve fazla (döngüye giren) cümleler kaynak cümle sayısına göre kırpılır.
    sentence=False: tek kelime. Açgözlü çözümleme tek karşılık verir ve tekrar üretmez. Model kaynak kelimeyi
    olduğu gibi bırakırsa (ör. 'run') ışın araması ile alternatifler (en fazla 3) aranır."""
    st = _translator()
    toks = [st["src"].encode(t, out_type=str) for t in texts]
    if sentence:
        results = st["t"].translate_batch(
            toks,
            beam_size=4,
            repetition_penalty=1.3,
            no_repeat_ngram_size=3,
            max_decoding_length=max(12, 2 * max((len(x) for x in toks), default=1)),
        )
        return [
            _clean_sentence_output(st["tgt"].decode(r.hypotheses[0]), len(_sentence_parts(t)))
            for r, t in zip(results, texts)
        ]

    greedy = st["t"].translate_batch(toks, beam_size=1, max_decoding_length=4)
    picks = [_first_word(st["tgt"].decode(r.hypotheses[0])) for r in greedy]
    retry = [i for i, (src_word, p) in enumerate(zip(texts, picks)) if not p or p == _tr_lower(src_word)]
    if retry:
        beams = st["t"].translate_batch(
            [toks[i] for i in retry],
            beam_size=4,
            repetition_penalty=1.3,
            no_repeat_ngram_size=3,
            max_decoding_length=6,
        )
        for i, r in zip(retry, beams):
            alts = []
            for w in st["tgt"].decode(r.hypotheses[0]).split():
                w = _tr_lower(w.strip(".,!?\"'"))
                if w and w != _tr_lower(texts[i]) and w not in alts:
                    alts.append(w)
            picks[i] = " / ".join(alts[:3])
    return [p[:80] for p in picks]


# Sık kullanılan kelimeler için elle düzeltilmiş karşılıklar. Model bağlamsız tek kelimede yanlış anlamı
# (ör. leave → izne), boş ya da bozuk çıktıyı (ör. place → placeplace) seçebiliyor. Bunlar önbellekten önce uygulanır.
WORD_OVERRIDES = {
    "bat": "yarasa / sopa", "bear": "ayı / taşımak / dayanmak", "bow": "yay / eğil", "change": "değişiklik / değiştir / bozuk para",
    "close": "yakın / kapat", "case": "dava / durum / kutu", "court": "mahkeme / saha", "count": "say / sayım",
    "draw": "çiz / beraberlik", "drop": "damla / düşür", "fall": "düş / sonbahar", "feel": "hisset / dokun",
    "fine": "iyi / ceza / ince", "fire": "ateş / yangın / kov", "fly": "uç / sinek", "form": "form / biçim",
    "free": "ücretsiz / özgür / boş", "game": "oyun", "get": "al / getir", "grade": "not / sınıf",
    "hard": "sert / zor", "hold": "tut", "kind": "tür / nazik", "land": "kara / iniş",
    "last": "son / sürmek", "lay": "koy / yat", "lead": "önder / kurşun", "leave": "ayrıl / bırak / izin",
    "left": "sol / ayrıldı", "lend": "ödünç ver", "lie": "yalan / yat", "light": "ışık / hafif",
    "lock": "kilit / kilitle", "make": "yap", "mark": "işaret / not / leke", "match": "maç / eşleşmek / kibrit",
    "mean": "demek / ortalama", "miss": "özle / kaçır", "model": "model", "net": "ağ / net",
    "order": "sipariş / düzen / emir", "park": "park", "pass": "geç / pas", "pick": "seç / topla",
    "pitch": "saha / perde", "place": "yer", "point": "nokta / puan / işaret", "pound": "sterlin / libre / dövmek",
    "present": "şimdiki / hediye / sunmak", "press": "bas / basın", "rate": "oran / hız", "record": "kayıt / rekor",
    "right": "doğru / sağ / hak", "ring": "yüzük / zil", "rest": "dinlen / kalan", "roll": "rulo / yuvarla",
    "row": "sıra / kürek", "scale": "ölçek / terazi", "score": "skor / puan / gol", "sense": "duyu / anlam",
    "set": "koy / ayarla", "shed": "kulübe / dök", "shot": "atış / çekim / fotoğraf", "sign": "işaret / imza",
    "skin": "cilt / deri", "sound": "ses / sağlam", "spot": "yer / leke / nokta", "stand": "dur / ayağa kalk",
    "state": "devlet / durum", "stick": "sopa / yapıştır", "stock": "stok / hisse", "strike": "grev / vur",
    "suit": "takım / dava / uygun", "tear": "yırt / gözyaşı", "tie": "kravat / bağla / beraberlik", "train": "tren / eğit",
    "trial": "deneme / duruşma", "tune": "melodi / ayarla", "wage": "ücret", "watch": "izle / saat",
    "wave": "dalga / el sallamak", "well": "iyi / kuyu", "wind": "rüzgar / sar", "content": "içerik / memnun",
    "date": "tarih / randevu", "live": "canlı / yaşa", "object": "nesne / itiraz et",
}


@app.route("/api/translate/words", methods=["POST"])
def translate_words():
    """Kelime listesini Türkçeye çevirir. Önbellekte olanlar tekrar çevrilmez. Geçersiz ya da çok fazla kelime kabul edilmez (en fazla TR_MAX_WORDS).
    WORD_OVERRIDES'taki kelimeler önce elle düzeltilmiş karşılıkla eşleşir ve önbellek buna göre güncellenir."""
    raw = (request.get_json(force=True) or {}).get("words") or []
    words = []
    for w in raw:
        if isinstance(w, str) and TR_WORD_RE.fullmatch(w):
            words.append(w.lower())
    words = list(dict.fromkeys(words))[:TR_MAX_WORDS]
    if not words:
        return jsonify({"translations": {}})
    conn = db_conn()
    try:
        marks = ",".join("?" * len(words))
        cached = {r["src"]: r["tr"] for r in conn.execute(f"SELECT src, tr FROM translations WHERE src IN ({marks})", words).fetchall()}
        for w in words:
            if w in WORD_OVERRIDES and cached.get(w) != WORD_OVERRIDES[w]:
                cached[w] = WORD_OVERRIDES[w]
                conn.execute("INSERT OR REPLACE INTO translations (src, tr) VALUES (?, ?)", (w, cached[w]))
        conn.commit()
        missing = [w for w in words if w not in cached]
        if missing:
            try:
                fresh = translate_many(missing, sentence=False)
            except RuntimeError as e:
                return jsonify({"error": str(e)}), 503
            for w, t in zip(missing, fresh):
                cached[w] = t
                conn.execute("INSERT OR REPLACE INTO translations (src, tr) VALUES (?, ?)", (w, t))
            conn.commit()
    finally:
        conn.close()
    return jsonify({"translations": cached})


@app.route("/api/translate/text", methods=["POST"])
def translate_text():
    """Kısa bir İngilizce ifadeyi (en fazla TR_MAX_CHARS karakter) Türkçeye çevirir."""
    text = ((request.get_json(force=True) or {}).get("text") or "").strip()
    if not text or len(text) > TR_MAX_CHARS:
        return jsonify({"error": f"Metin 1 ile {TR_MAX_CHARS} karakter arasında olmalı."}), 400
    import hashlib

    key = hashlib.sha1(text.encode("utf-8")).hexdigest()
    conn = db_conn()
    try:
        row = conn.execute("SELECT tr FROM sentence_translations WHERE key = ?", (key,)).fetchone()
        if row:
            return jsonify({"tr": row["tr"], "cached": True})
        try:
            tr = translate_many([text], sentence=True)[0]
        except RuntimeError as e:
            return jsonify({"error": str(e)}), 503
        conn.execute(
            "INSERT OR REPLACE INTO sentence_translations (key, src, tr, created_at) VALUES (?, ?, ?, ?)",
            (key, text, tr, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"tr": tr, "cached": False})


def _preload_translator():
    """Çeviri modelini uygulama açılırken arka planda yükler; ilk "çevir" isteği beklemez. Model yoksa yalnızca günlük yazılır."""
    try:
        _translator()
        app.logger.info("çeviri modeli yüklendi")
    except Exception as e:  # noqa: BLE001 - model yoksa çeviri istekte hata döner, uygulama çalışmaya devam eder
        app.logger.warning("çeviri modeli yüklenemedi: %s", e)


import threading  # noqa: E402
threading.Thread(target=_preload_translator, daemon=True).start()


if __name__ == "__main__":
    check_ffmpeg()
    # 0.0.0.0: ağdaki tüm adreslerden erişime açar; port 8000. DİKKAT: uygulamada giriş (kimlik doğrulama) yoktur; dışarıya açıksa erişim güvenlik duvarıyla sınırlanmalıdır. debug=False: hata ayıklama sayfası kapalı kalır.
    app.run(host="0.0.0.0", port=8000, debug=False)
