"""Offline tests. All media is generated locally, including the audio test tone."""
import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import yt_dlp

import server


@contextmanager
def running(httpd):
    with httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}"
        finally:
            httpd.shutdown()
            thread.join()


class ValidationTests(unittest.TestCase):
    def test_share_links(self):
        for link in ("youtu.be/abc", "m.youtube.com/shorts/abc?si=x", "dai.ly/abc",
                     "vm.tiktok.com/abc/", "www.instagram.com/reel/abc/"):
            self.assertEqual(server.normalize_url(f"  {link}\n"), "https://" + link)

    def test_invalid_links(self):
        for link in ("", [], "localhost", "youtube.com.evil.example/x", "user@youtube.com/x",
                     "youtube.com:8000/x", "ftp://youtube.com/x", "youtube.com/", "x.com/a b",
                     "youtube.com/playlist?list=abc", "https://[oops", "https://example.com\\@x.com/a"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                server.normalize_url(link)

    def test_video_names(self):
        self.assertEqual(server.download_name("CON", "mp4"), "_CON.mp4")
        self.assertEqual(server.download_name('ना/म: "clip"\n', "webm"), "ना_म_ _clip_.webm")
        self.assertLess(len(server.download_name("💡" * 100, "mp4").encode()), 200)

    def test_no_ffmpeg(self):
        with patch.object(server, "FFMPEG", None):
            self.assertEqual(server.media_options("720", "mp4")["format"], "b[ext=mp4]")
            with self.assertRaises(server.MediaError):
                server.media_options("720", "mp3")

    def test_live_streams_are_rejected(self):
        for info in ({"is_live": True}, {"live_status": "is_upcoming"}):
            with self.assertRaises(server.MediaError):
                server.check_video(info)

    def test_quality_including_vertical(self):
        formats = [{"format_id": str(h), "width": h, "height": int(h * 16 / 9),
                    "url": f"https://example.org/{h}.mp4", "acodec": "mp4a", "vcodec": "avc1"}
                   for h in (360, 720, 1080)]
        for target, expected in (("1080", 1080), ("720", 720), ("480", 360), ("2160", 1080)):
            with yt_dlp.YoutubeDL({**server.base_options(), **server.media_options(target, "mp4")}) as ydl:
                info = ydl.process_ie_result({"title": "Test", "id": "1", "formats": formats}, download=False)
                self.assertEqual(server.resolution(info), expected)


class Files(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextmanager
def fixture_app():
    """Run the real server and downloader, replacing only the remote extractor."""
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(server, "WORKDIR", tmp))
        stack.enter_context(patch.object(server, "sessions", {}))
        files = stack.enter_context(running(ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(Files, directory=str(tmp)))))
        if server.FFMPEG:
            subprocess.run([
                server.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12",
                "-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.6", "-an", "-c:v", "libx264",
                str(tmp / "picture.mp4"), "-t", "0.6", "-vn", "-c:a", "aac", str(tmp / "tone.m4a"),
            ], check=True)

        def extract(ydl, url, download=True):
            if "private" in url:
                raise RuntimeError("Private video")
            return ydl.process_ie_result({
                "title": "टेस्ट / Sample", "id": "sample", "duration": 1, "extractor_key": "Youtube",
                "formats": [
                    {"format_id": "v", "url": files + "/picture.mp4", "height": 180, "width": 320,
                     "vcodec": "avc1", "acodec": "none"},
                    {"format_id": "a", "url": files + "/tone.m4a", "vcodec": "none", "acodec": "mp4a"},
                ],
            }, download=download)

        stack.enter_context(patch.object(yt_dlp.YoutubeDL, "extract_info", extract))
        yield stack.enter_context(running(server.Server(("127.0.0.1", 0), server.Handler)))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = cls.enterClassContext(fixture_app())

    def request(self, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        req = Request(self.base + "/api/" + path, body, {"Content-Type": "application/json"})
        with urlopen(req, timeout=25) as response:
            return response.headers, response.read()

    def start(self, **args):
        _, data = self.request("download", {"url": "https://youtu.be/LocalSample", **args})
        return json.loads(data)["session"]

    def test_bad_requests(self):
        for body in ([], None, {"url": []}, {"url": "youtube.com/a", "format": []},
                     {"url": "youtube.com/a", "quality": "9999"}):
            with self.assertRaises(HTTPError) as ctx:
                self.request("download", body if body is not None else "bad")
            self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(HTTPError) as ctx:
            self.request("events?session=missing")
        self.assertEqual(ctx.exception.code, 404)

    def test_failed_event_replayed(self):
        sid = self.start(url="youtu.be/private")
        for _ in range(2):
            _, response = self.request("events?session=" + sid)
            self.assertIn(b"event: failed", response)
            self.assertIn(b"private", response)

    def test_busy_server_can_be_retried(self):
        with patch.object(server, "workers", threading.Semaphore(0)):
            with self.assertRaises(HTTPError) as ctx:
                self.start()
            self.assertEqual(ctx.exception.code, 429)

    def test_preview(self):
        _, data = self.request("analyze", {"url": "youtu.be/LocalSample"})
        self.assertEqual(json.loads(data)["heights"], [180])

    @unittest.skipUnless(server.FFMPEG, "Requires FFmpeg")
    def test_download_merge_convert_save_and_expire(self):
        for fmt in ("mp4", "webm", "mp3"):
            with self.subTest(fmt=fmt):
                sid = self.start(**({} if fmt == "mp4" else {"format": fmt}))
                _, response = self.request("events?session=" + sid)
                self.assertIn(b"event: done", response)
                events = [json.loads(line[6:]) for line in response.splitlines() if line.startswith(b"data: ")]
                percentages = [d["percent"] for d in events if d.get("percent") is not None]
                self.assertEqual(percentages, sorted(percentages))
                self.assertNotIn(100, percentages)
                _, replay = self.request("events?session=" + sid)
                self.assertIn(b"event: done", replay)
                headers, media = self.request("file?session=" + sid)
                self.assertEqual(headers["Content-Type"], server.FORMATS[fmt])
                self.assertIn("filename*=UTF-8''%", headers["Content-Disposition"])
                self.assertTrue(headers["Content-Disposition"].endswith("." + fmt))
                self.assertEqual(self.request("file?session=" + sid)[1], media)
                sess = server.sessions[sid]
                self.assertEqual(sess.path.suffix, "." + fmt)
                if shutil.which("ffprobe"):
                    streams = subprocess.check_output([
                        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                        "-of", "csv=p=0", str(sess.path)], text=True)
                    self.assertIn("audio", streams)
                    self.assertEqual("video" in streams, fmt != "mp3")
                sess.finished_at = time.monotonic() - server.SESSION_TTL - 1
                server.cleanup_sessions()
                self.assertFalse(sess.directory.exists())
                with self.assertRaises(HTTPError) as ctx:
                    self.request("file?session=" + sid)
                self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
