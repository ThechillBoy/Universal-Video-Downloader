import argparse
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yt_dlp

ROOT = Path(__file__).resolve().parent
_temp = tempfile.TemporaryDirectory(prefix="uvd-", ignore_cleanup_errors=True)
WORKDIR = Path(_temp.name)
SESSION_TTL = int(os.environ.get("SESSION_TTL", "600"))
PORT = int(os.environ.get("PORT", "8321"))
HOST = os.environ.get("HOST", "0.0.0.0" if os.environ.get("RENDER") else "127.0.0.1")

PUBLIC_DOMAINS = (
    "youtube.com", "youtu.be", "vimeo.com", "tiktok.com", "instagram.com",
    "x.com", "twitter.com", "facebook.com", "fb.watch", "fb.com",
    "dailymotion.com", "dai.ly",
)
PLATFORM_LABELS = {
    "Youtube": "YouTube",
    "Vimeo": "Vimeo",
    "TikTok": "TikTok",
    "Instagram": "Instagram",
    "Twitter": "X / Twitter",
    "Facebook": "Facebook",
    "Dailymotion": "Dailymotion",
}
STATICS = {
    "/index.html": "text/html; charset=utf-8",
    "/style.css": "text/css; charset=utf-8",
    "/script.js": "application/javascript; charset=utf-8",
}
QUALITIES = ("360", "480", "720", "1080", "1440", "2160")
FORMATS = {"mp4": "video/mp4", "webm": "video/webm", "mp3": "audio/mpeg"}
sessions = {}
sessions_lock = threading.Lock()
workers = threading.BoundedSemaphore(3)


def resolve_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except (ImportError, RuntimeError, OSError):
        pass
    return None


FFMPEG = resolve_ffmpeg()


class Session:
    def __init__(self, url, quality, fmt):
        self.id = uuid.uuid4().hex
        self.url = url
        self.quality = quality
        self.format = fmt
        self.directory = WORKDIR / self.id
        self.path = None
        self.filename = None
        self.finished_at = None
        self.readers = 0
        # Keep a snapshot, so reconnects never miss a terminal event.
        self.changed = threading.Condition()
        self.latest = {"type": "progress", "phase": "Preparing"}

    def publish(self, kind, **fields):
        with self.changed:
            self.latest = {"type": kind, **fields}
            if kind in ("done", "failed"):
                self.finished_at = time.monotonic()
            self.changed.notify_all()


def normalize_url(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Paste a video link first.")
    url = raw.strip()
    if len(url) > 4096 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise ValueError("Paste a single video link.")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
    except ValueError:
        raise ValueError("Invalid video link.") from None
    if (parsed.netloc.lower() != host or not re.fullmatch(r"[a-z0-9.-]+", host)
            or not any(host == d or host.endswith("." + d) for d in PUBLIC_DOMAINS)):
        raise ValueError("Use a public video link from one of the supported platforms.")
    if not parsed.path.strip("/") or parsed.path.rstrip("/") in ("/playlist", "/watch_later"):
        raise ValueError("Paste a link to one video, not a homepage or playlist.")
    return parsed.geturl()


class MediaError(Exception):
    """A message safe to show in the browser."""


def friendly_error(exc):
    if isinstance(exc, MediaError):
        return str(exc)
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).lower()
    if "ffmpeg" in msg or "postprocessing" in msg:
        return "Could not prepare this format. Check FFmpeg or try another format."
    if "requested format" in msg or "no video formats" in msg:
        return "No compatible stream found. Try another quality or format."
    if "private" in msg or "age-restricted" in msg or "restricted" in msg:
        return "This video is private or restricted. Only public videos are supported."
    if any(word in msg for word in ("login", "log in", "sign in", "cookies", "403", "429")):
        return "The platform requires sign-in or blocked this request. Try another public video."
    if "geo" in msg or "region" in msg or "country" in msg:
        return "This video is unavailable in the server’s region."
    if any(word in msg for word in ("unavailable", "removed", "404", "not found", "unsupported url")):
        return "Video unavailable. Check that the link opens a public video."
    if any(word in msg for word in ("timed out", "connection", "network", "resolve")):
        return "Could not reach the platform. Check the connection and try again."
    return "Could not download this video. Check the link or update yt-dlp and retry."


def check_video(info, *, incomplete=False):
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise MediaError("Live streams are unsupported. Try a recorded video.")


def base_options():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "playlist_items": "1",
        "match_filter": check_video,
        "retries": 3,
        "socket_timeout": 30,
        "js_runtimes": {"deno": {}, "node": {}},
    }
    if FFMPEG:
        opts["ffmpeg_location"] = FFMPEG
    return opts


def single_video(info):
    # Some social posts are returned as a collection even with noplaylist.
    if info and info.get("_type") in ("playlist", "multi_video"):
        info = next((entry for entry in info.get("entries") or [] if entry), None)
    if not info:
        raise MediaError("No video found. Paste a link to one public video.")
    return info


def resolution(info):
    # Short edge works for portrait clips as well as landscape videos.
    return min((n for n in (info.get("width"), info.get("height")) if n), default=None)


def analyze(url):
    with yt_dlp.YoutubeDL({**base_options(), "skip_download": True}) as ydl:
        info = single_video(ydl.extract_info(url, download=False))
    heights = {resolution(f) for f in info.get("formats") or [] if f.get("vcodec") != "none"}
    extractor = info.get("extractor_key") or "Unknown"
    return {
        "title": info.get("title") or "Untitled video",
        "duration": int(info.get("duration") or 0),
        "platform": PLATFORM_LABELS.get(extractor, extractor),
        "heights": sorted(heights - {None}, reverse=True),
    }


def media_options(quality, fmt):
    if fmt == "mp3":
        if not FFMPEG:
            raise MediaError("MP3 requires FFmpeg. Install imageio-ffmpeg and restart the server.")
        return {
            "format": "ba/b",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"}],
        }
    codecs = ["vcodec:h264", "acodec:m4a"] if fmt == "mp4" else ["vcodec:vp9", "acodec:opus"]
    opts = {
        "format_sort": [f"res:{quality}", *codecs],
        "format_sort_force": True,
        "format": f"b[ext={fmt}]",
    }
    if FFMPEG:
        opts.update({
            "format": "bv*+ba/b/bv",
            # Incompatible pairs need an intermediate container before conversion.
            "merge_output_format": f"{fmt}/mkv",
            "postprocessors": [{"key": "FFmpegVideoConvertor", "preferedformat": fmt}],
        })
    return opts


def download_name(title, ext):
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]+', "_", title or "")
    name = name.encode("utf-8")[:180].decode("utf-8", "ignore").strip(" .") or "video"
    if re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name, re.I):
        name = "_" + name
    return f"{name}.{ext}"


def run_job(sess):
    streams = []

    def selected(info, *, incomplete=False):
        check_video(info)
        if not incomplete:
            streams[:] = [fmt["format_id"] for fmt in info.get("requested_formats") or []]

    def progress(data):
        if data.get("status") != "downloading":
            return
        total = data.get("total_bytes") or data.get("total_bytes_estimate")
        done = data.get("downloaded_bytes") or 0
        # yt-dlp reports each separate track starting at zero.
        track = data.get("info_dict", {})
        track_id = track.get("format_id")
        index = streams.index(track_id) if track_id in streams else 0
        fraction = (index + min(1, done / total)) / max(1, len(streams)) if total else None
        percent = min(99, int(100 * fraction)) if fraction is not None else None
        phase = "Downloading audio" if track.get("vcodec") == "none" else "Downloading video"
        sess.publish("progress", phase=phase, percent=percent, speed=data.get("speed"))

    def postprocessing(data):
        if data.get("status") == "started":
            sess.publish("progress", phase="Preparing file")

    try:
        sess.directory.mkdir()
        opts = {
            **base_options(),
            **media_options(sess.quality, sess.format),
            "outtmpl": str(sess.directory / "video.%(ext)s"),
            "match_filter": selected,
            "noprogress": True,
            "progress_hooks": [progress],
            "postprocessor_hooks": [postprocessing],
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = single_video(ydl.extract_info(sess.url, download=True))
        # Top-level metadata can still describe the pre-conversion stream.
        path = sess.directory / f"video.{sess.format}"
        if not path.is_file() or not path.stat().st_size:
            raise MediaError("The requested file could not be prepared. Try another format.")
        sess.filename = download_name(info.get("title"), sess.format)
        sess.path = path
        sess.publish("done", filename=sess.filename, height=resolution(info), ext=sess.format,
                     size=path.stat().st_size, expiresIn=SESSION_TTL)
    except Exception as exc:
        shutil.rmtree(sess.directory, ignore_errors=True)
        sess.publish("failed", message=friendly_error(exc))


def cleanup_sessions():
    now = time.monotonic()
    with sessions_lock:
        stale = [s for s in sessions.values() if not s.readers and s.finished_at is not None
                 and now - s.finished_at >= SESSION_TTL]
        for sess in stale:
            del sessions[sess.id]
    for sess in stale:
        shutil.rmtree(sess.directory, ignore_errors=True)


class Server(ThreadingHTTPServer):
    next_cleanup = 0

    def service_actions(self):
        if time.monotonic() >= self.next_cleanup:
            cleanup_sessions()
            self.next_cleanup = time.monotonic() + 30


def download_worker(sess):
    try:
        run_job(sess)
    finally:
        workers.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "UVD/0.2"
    timeout = 45

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Expected JSON.")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 16384:
                raise ValueError
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, RecursionError):
            raise ValueError("Invalid request.") from None

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/api/events", "/api/file"):
            sid = urllib.parse.parse_qs(parsed.query).get("session", [""])[0]
            with sessions_lock:
                sess = sessions.get(sid)
            if not sess:
                return self._json(404, {"error": "Session expired. Download again."})
            if parsed.path == "/api/events":
                return self.handle_events(sess)
            return self.handle_file(sess)

        path = "/index.html" if parsed.path == "/" else parsed.path
        if path not in STATICS:
            return self.send_error(404)
        body = (ROOT / path[1:]).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", STATICS[path])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path not in ("/api/analyze", "/api/download"):
            return self._json(404, {"error": "Not found."})
        try:
            data = self._read_json()
            url = normalize_url(data.get("url"))
            quality = str(data.get("quality", "1080"))
            fmt = data.get("format", "mp4")
            if quality not in QUALITIES:
                raise ValueError("Unsupported quality.")
            if not isinstance(fmt, str) or fmt not in FORMATS:
                raise ValueError("Unsupported format.")
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})

        if not workers.acquire(blocking=False):
            return self._json(429, {"error": "The server is busy. Please retry shortly."})
        if path == "/api/analyze":
            try:
                result = analyze(url)
            except Exception as exc:
                return self._json(502, {"error": friendly_error(exc)})
            finally:
                workers.release()
            return self._json(200, result)

        sess = Session(url, quality, fmt)
        with sessions_lock:
            sessions[sess.id] = sess
        try:
            threading.Thread(target=download_worker, args=(sess,), daemon=True).start()
        except RuntimeError:
            workers.release()
            with sessions_lock:
                sessions.pop(sess.id, None)
            return self._json(503, {"error": "Could not start download. Try again."})
        self._json(200, {"session": sess.id})

    def handle_events(self, sess):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        event = None
        try:
            self.wfile.write(b"retry: 2000\n\n")
            while True:
                with sess.changed:
                    changed = sess.changed.wait_for(lambda: sess.latest is not event, timeout=12)
                    event = sess.latest
                if changed:
                    payload = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                    self.wfile.write(payload.encode("utf-8"))
                else:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                if event["type"] in ("done", "failed"):
                    return
        except (ConnectionError, TimeoutError):
            return

    def handle_file(self, sess):
        # A browser may cancel the first request or ask for the file again.
        with sessions_lock:
            ready = sess.id in sessions and sess.latest["type"] == "done"
            if ready:
                sess.readers += 1
        if not ready:
            return self._json(404, {"error": "File not ready or expired."})
        try:
            filename = sess.filename
            ascii_name = re.sub(r"[^ -~]", "_", filename)
            encoded = urllib.parse.quote(filename, safe="")
            with sess.path.open("rb") as fh:
                self.send_response(200)
                self.send_header("Content-Type", FORMATS[sess.format])
                self.send_header("Content-Length", str(sess.path.stat().st_size))
                self.send_header("Content-Disposition",
                                 f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}")
                self.end_headers()
                shutil.copyfileobj(fh, self.wfile, 1024 * 1024)
        except FileNotFoundError:
            self._json(404, {"error": "File expired. Download again."})
        except (ConnectionError, TimeoutError):
            pass
        finally:
            with sessions_lock:
                sess.readers -= 1


def main():
    parser = argparse.ArgumentParser(description="Universal Video Downloader")
    parser.add_argument("--open", action="store_true", help="Open the local app in the browser")
    args = parser.parse_args()
    with Server((HOST, PORT), Handler) as server:
        url = f"http://{HOST}:{server.server_port}"
        print("Universal Video Downloader")
        print(f"Frontend: {url}", flush=True)
        if args.open:
            import webbrowser
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            _temp.cleanup()


if __name__ == "__main__":
    main()
