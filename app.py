"""Muhib Clips link resolver.

Paste a YouTube / Instagram / Facebook / TikTok link, get the video file
back so the Muhib Clips web app can cut it into clips on the phone.
Only public videos from allowlisted platforms; the user is responsible
for clipping only videos they own or have permission to use.
"""
import json
import os
import re
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import yt_dlp

ALLOWED_HOSTS = (
    "youtube.com", "youtu.be", "youtube-nocookie.com",
    "instagram.com", "facebook.com", "fb.watch", "fb.com",
    "tiktok.com", "x.com", "twitter.com",
    "vimeo.com", "dailymotion.com", "dai.ly",
)
MAX_DURATION = 2 * 60 * 60          # 2 hours
MAX_FILESIZE = 400 * 1024 * 1024    # 400 MB
download_lock = threading.Semaphore(2)


def host_allowed(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def base_opts(url=""):
    opts = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 3,
        "extractor_retries": 2,
        "js_runtimes": {"node": {}},
        # Local test VMs behind a TLS proxy only; never set in production.
        "nocheckcertificate": os.environ.get("MUHIB_NO_CHECK_CERT") == "1",
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36"
        },
    }
    # Browser impersonation helps Instagram/Facebook; it hurts YouTube.
    if "youtube" not in url and "youtu.be" not in url:
        try:
            from yt_dlp.networking.impersonate import ImpersonateTarget
            opts["impersonate"] = ImpersonateTarget.from_str("chrome")
        except Exception:
            pass
    return opts


# Cloud IPs often get a bot check from YouTube on the default client.
# Trying the other official player clients usually gets through.
CLIENT_VARIANTS = [
    {"youtube": {"player_client": ["mweb"]}},   # works with the PO-token provider
    None,
    {"youtube": {"player_client": ["android_vr"]}},
    {"youtube": {"player_client": ["ios"]}},
    {"youtube": {"player_client": ["tv"]}},
    {"youtube": {"player_client": ["web_safari"]}},
    {"youtube": {"player_client": ["web_embedded"]}},
    {"youtube": {"player_client": ["android"]}},
    {"youtube": {"player_client": ["tv_downgraded"]}},
]


def extract_with_fallbacks(url, extra_opts, download):
    last_err = None
    for variant in CLIENT_VARIANTS:
        opts = {**base_opts(url), **extra_opts}
        if variant:
            opts["extractor_args"] = variant
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(url, download=download)
        except Exception as e:
            last_err = e
            msg = str(e).lower()
            # Only keep trying other clients for bot/login style blocks.
            if not any(k in msg for k in ("bot", "sign in", "login", "403", "forbidden", "unable to download")):
                raise
    raise last_err


def friendly_error(err):
    msg = str(err).lower()
    if "private" in msg:
        return "This video is private."
    if "login" in msg or "sign in" in msg or "cookies" in msg or "authentication" in msg:
        return "This platform is asking for login for this video. Download it in its app and upload the file here instead."
    if "not a bot" in msg or "bot" in msg:
        return "The platform blocked the server check for this video. Try again in a few minutes, or upload the file."
    if "unavailable" in msg or "not available" in msg or "removed" in msg:
        return "This video is unavailable or removed."
    if "age-restricted" in msg or "confirm your age" in msg or "age restricted" in msg:
        return "This video is age-restricted and cannot be fetched."
    return "This link could not be downloaded. Check the link, or upload the video file instead."


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Disposition, X-Video-Title, X-Video-Duration")

    def send_json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path in ("/", "/health"):
            pot = False
            try:
                import urllib.request
                with urllib.request.urlopen("http://127.0.0.1:4416/ping", timeout=3) as r:
                    pot = r.status == 200
            except Exception:
                pot = False
            self.send_json(200, {"ok": True, "service": "Muhib Clips link resolver",
                                 "yt_dlp": yt_dlp.version.__version__, "pot_provider": pot})
        else:
            self.send_json(404, {"ok": False, "error": "Not found"})

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 64 * 1024:
            return {}
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return {}

    def do_POST(self):
        data = self.read_body()
        url = (data.get("url") or "").strip()
        if not url or not host_allowed(url):
            self.send_json(400, {"ok": False, "error": "Paste a YouTube, Instagram, Facebook or TikTok video link."})
            return
        if self.path == "/info":
            self.handle_info(url)
        elif self.path == "/download":
            quality = int(data.get("quality") or 720)
            quality = quality if quality in (360, 480, 720, 1080) else 720
            self.handle_download(url, quality)
        else:
            self.send_json(404, {"ok": False, "error": "Not found"})

    def handle_info(self, url):
        try:
            info = extract_with_fallbacks(url, {"skip_download": True}, download=False)
            if info.get("_type") == "playlist" and info.get("entries"):
                info = next((e for e in info["entries"] if e), info)
            duration = info.get("duration") or 0
            self.send_json(200, {
                "ok": True,
                "title": info.get("title") or "Video",
                "duration": duration,
                "thumbnail": info.get("thumbnail") or "",
                "uploader": info.get("uploader") or info.get("channel") or "",
                "platform": info.get("extractor_key") or "",
                "tooLong": duration > MAX_DURATION,
            })
        except Exception as e:
            self.send_json(422, {"ok": False, "error": friendly_error(e), "detail": str(e)[:400]})

    def handle_download(self, url, quality):
        if not download_lock.acquire(timeout=120):
            self.send_json(429, {"ok": False, "error": "Server is busy with other videos. Try again in a minute."})
            return
        tmp = tempfile.mkdtemp(prefix="muhib-clips-")
        try:
            opts = {
                "format": (
                    f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/"
                    f"best[height<={quality}][ext=mp4]/best[height<={quality}]/best"
                ),
                "merge_output_format": "mp4",
                "outtmpl": os.path.join(tmp, "video.%(ext)s"),
                "max_filesize": MAX_FILESIZE,
                "concurrent_fragment_downloads": 4,
            }
            info = extract_with_fallbacks(url, opts, download=True)
            duration = info.get("duration") or 0
            if duration > MAX_DURATION:
                self.send_json(422, {"ok": False, "error": "Video is longer than 2 hours. Upload a shorter part instead."})
                return
            files = [os.path.join(tmp, f) for f in os.listdir(tmp)
                     if os.path.isfile(os.path.join(tmp, f)) and not f.endswith((".part", ".ytdl"))]
            if not files:
                self.send_json(422, {"ok": False, "error": "Download finished but no video file was produced."})
                return
            path = max(files, key=os.path.getsize)
            size = os.path.getsize(path)
            title = re.sub(r"[^A-Za-z0-9 _.-]+", "", info.get("title") or "video")[:70].strip() or "video"
            self.send_response(200)
            self.cors()
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'attachment; filename="{title}.mp4"')
            self.send_header("X-Video-Title", title)
            self.send_header("X-Video-Duration", str(int(duration)))
            self.end_headers()
            with open(path, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile, length=256 * 1024)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                self.send_json(422, {"ok": False, "error": friendly_error(e), "detail": str(e)[:400]})
            except Exception:
                pass
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            download_lock.release()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    print(f"Muhib Clips resolver on port {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
