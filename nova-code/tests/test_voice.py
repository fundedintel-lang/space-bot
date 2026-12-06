"""Voice: multipart builder, transcription HTTP call, recorder detection."""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.config import Config
from nova.providers import Provider, build_multipart
from nova.voice import VoiceError, find_recorder, record_audio


class MultipartTests(unittest.TestCase):
    def test_build_multipart(self):
        body, ctype = build_multipart(
            {"model": "whisper-1"}, "file", "a.wav", b"RIFF....", "audio/wav")
        self.assertIn("multipart/form-data; boundary=", ctype)
        boundary = ctype.split("boundary=")[1]
        self.assertIn(b"--" + boundary.encode(), body)
        self.assertIn(b'name="model"', body)
        self.assertIn(b"whisper-1", body)
        self.assertIn(b'filename="a.wav"', body)
        self.assertIn(b"RIFF....", body)
        self.assertTrue(body.rstrip().endswith(b"--"))


class _AudioHandler(BaseHTTPRequestHandler):
    seen = {}

    def log_message(self, *a):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        _AudioHandler.seen["body"] = self.rfile.read(length)
        _AudioHandler.seen["ctype"] = self.headers.get("Content-Type", "")
        payload = json.dumps({"text": "namaste voice"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)


class TranscribeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _AudioHandler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_transcribe_audio_over_http(self):
        import tempfile
        wav = Path(tempfile.mkstemp(suffix=".wav")[1])
        wav.write_bytes(b"RIFFfakeaudio")
        cfg = Config(provider="custom", model="stub",
                     base_url=f"http://127.0.0.1:{self.port}/v1")
        text = Provider(cfg).transcribe_audio(wav)
        self.assertEqual(text, "namaste voice")
        self.assertIn(b"whisper-1", _AudioHandler.seen["body"])
        self.assertIn(b"RIFFfakeaudio", _AudioHandler.seen["body"])


class RecorderTests(unittest.TestCase):
    def test_no_recorder_gives_install_hint(self):
        with mock.patch("nova.voice.shutil.which", return_value=None):
            self.assertIsNone(find_recorder())
            with self.assertRaises(VoiceError) as cm:
                record_audio(3)
        self.assertIn("Install one", str(cm.exception))

    def test_ffmpeg_path_invoked_with_duration(self):
        calls = {}

        def fake_run(argv, **kw):
            calls["argv"] = argv
            Path(argv[-1]).write_bytes(b"RIFFfake")

        def fake_which(name):
            return "/usr/bin/ffmpeg" if name == "ffmpeg" else None

        with mock.patch("nova.voice.shutil.which", side_effect=fake_which), \
                mock.patch("nova.voice.subprocess.run", side_effect=fake_run):
            out = record_audio(5)
        self.assertTrue(out.exists())
        self.assertIn("5", calls["argv"])
        self.assertEqual(calls["argv"][0], "ffmpeg")


if __name__ == "__main__":
    unittest.main()
