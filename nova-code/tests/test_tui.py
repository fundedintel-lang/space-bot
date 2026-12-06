"""TUI: transcript logic (pure) + adapter confirm + real pty smoke test."""
import fcntl
import os
import select
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.tui import TUIAdapter, Transcript, tui_available


class TranscriptTests(unittest.TestCase):
    def test_streaming_text_materialises_lines(self):
        t = Transcript()
        t.add_line("before")
        t.begin_stream()
        t.stream_text("hello ")
        t.stream_text("world\nsecond line")
        t.end_stream()
        texts = [x for x, _ in t.lines]
        self.assertIn("before", texts)
        self.assertIn("hello world", texts)
        self.assertIn("second line", texts)

    def test_wrapping(self):
        t = Transcript()
        t.add_line("x" * 100)
        wrapped = t.wrapped(22)
        self.assertTrue(all(len(x) <= 20 for x, _ in wrapped))
        self.assertGreater(len(wrapped), 1)


class AdapterTests(unittest.TestCase):
    def test_confirm_blocks_until_resolved(self):
        adapter = TUIAdapter()
        result = {}

        def worker():
            result["v"] = adapter.confirm("bash", "ls")

        th = threading.Thread(target=worker, daemon=True)
        th.start()
        time.sleep(0.2)
        self.assertTrue(th.is_alive())  # still waiting for a keypress
        ev = adapter.events.get(timeout=2)
        self.assertEqual(ev[0], "confirm")
        adapter.resolve_confirm(True)
        th.join(timeout=2)
        self.assertEqual(result["v"], True)


@unittest.skipUnless(tui_available() and hasattr(os, "openpty"),
                     "curses/pty not available on this platform")
class TuiPtyTests(unittest.TestCase):
    def test_tui_starts_shows_header_and_exits(self):
        import pty
        root = Path(__file__).resolve().parents[1]
        tmp = Path(tempfile.mkdtemp())
        env = {**os.environ,
               "PYTHONPATH": str(root),
               "TERM": "xterm-256color",
               "HOME": str(tmp),
               "XDG_CONFIG_HOME": str(tmp / ".config")}
        master, slave = pty.openpty()
        # Give the pty a real size — curses on a 0x0 pty can't render.
        fcntl.ioctl(slave, 0x5413, struct.pack("HHHH", 24, 80, 0, 0))  # TIOCSWINSZ
        proc = subprocess.Popen(
            [sys.executable, "-m", "nova", "--tui", "--provider", "ollama",
             "--cwd", str(tmp)],
            stdin=slave, stdout=slave, stderr=slave, env=env,
            cwd=str(tmp), close_fds=True)
        os.close(slave)
        buf = b""
        deadline = time.time() + 20
        try:
            while time.time() < deadline and b"Nova Code" not in buf:
                r, _, _ = select.select([master], [], [], 0.5)
                if r:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf += chunk
            self.assertIn(b"Nova Code", buf)
            os.write(master, b"/exit\r")
            proc.wait(timeout=15)
            self.assertEqual(proc.returncode, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
            os.close(master)


if __name__ == "__main__":
    unittest.main()
