# app.py
from flask import Flask, request, jsonify, send_from_directory, render_template
import threading, uuid, os, time
from yt_dlp import YoutubeDL
from mutagen.easyid3 import EasyID3
from mutagen.id3 import ID3, APIC, error
import requests

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

app = Flask(__name__, template_folder="templates", static_folder="static")

# job store: job_id -> {status:'queued/downloading/done/error', file:filename, error:msg}
JOBS = {}

# cleanup thread: remove files older than 3600 seconds (1h)
def cleanup_worker():
    while True:
        now = time.time()
        for f in os.listdir(DOWNLOAD_DIR):
            p = os.path.join(DOWNLOAD_DIR, f)
            try:
                if os.path.isfile(p) and now - os.path.getmtime(p) > 3600:
                    os.remove(p)
            except Exception:
                pass
        time.sleep(300)

threading.Thread(target=cleanup_worker, daemon=True).start()

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/download", methods=["POST"])
def api_download():
    data = request.get_json() or {}
    url = data.get("url")
    if not url:
        return jsonify({"error":"missing url"}), 400

    job_id = str(uuid.uuid4())
    JOBS[job_id] = {"status":"queued", "file":None, "error":None}
    threading.Thread(target=worker_download, args=(job_id, url), daemon=True).start()
    return jsonify({"job_id": job_id}), 202

@app.route("/api/status/<job_id>")
def api_status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error":"not found"}), 404
    return jsonify(job)

@app.route("/download/<path:filename>")
def download_file(filename):
    return send_from_directory(DOWNLOAD_DIR, filename, as_attachment=True)

def worker_download(job_id, url):
    JOBS[job_id]["status"] = "starting"
    try:
        JOBS[job_id]["status"] = "downloading"
        # yt-dlp options: write thumbnail, embed thumbnail and metadata, extract audio as mp3 320kbps
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": os.path.join(DOWNLOAD_DIR, "%(title)s.%(ext)s"),
            "noplaylist": True,
            "writethumbnail": True,
            "embedthumbnail": True,
            "addmetadata": True,
            "postprocessors": [
                {"key":"FFmpegExtractAudio", "preferredcodec":"mp3", "preferredquality":"320"},
                {"key":"EmbedThumbnail"},
                {"key":"FFmpegMetadata"}
            ],
            "quiet": True,
        }

        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

        title = info.get("title") or "track"
        artist = info.get("uploader") or info.get("artist") or "Unknown"
        filename = f"{title}.mp3"
        path = os.path.join(DOWNLOAD_DIR, filename)

        # ensure file exists then set only artist & title, remove album/genre/date/track
        if os.path.exists(path):
            try:
                # load/add ID3 tags
                try:
                    audio = EasyID3(path)
                except Exception:
                    from mutagen.mp3 import MP3
                    a = MP3(path)
                    a.add_tags()
                    audio = EasyID3(path)
                # remove unwanted fields
                for k in ["album","genre","date","tracknumber"]:
                    if k in audio:
                        del audio[k]
                audio["title"] = title
                audio["artist"] = artist
                audio.save()
            except Exception as e:
                # non-fatal: keep going, but record in logs
                print("mutagen error:", e)

        JOBS[job_id].update({"status":"done","file":filename})
    except Exception as e:
        JOBS[job_id].update({"status":"error","error": str(e)})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
