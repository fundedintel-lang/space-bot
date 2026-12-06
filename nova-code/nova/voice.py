"""Voice input: record a few seconds from the mic, transcribe via the
provider's /audio/transcriptions endpoint, hand the text to the agent.

Recording needs an external tool (ffmpeg / sox / parecord) — Python stdlib
has no mic API, and that is deliberate: no heavy audio dependencies.
Detection is graceful: if nothing is installed, /voice explains what to
install instead of crashing.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path


class VoiceError(RuntimeError):
    pass


def find_recorder() -> tuple[str, list[str]] | None:
    """Return (kind, argv_template) or None. Template uses {out} and {secs}."""
    if shutil.which("ffmpeg"):
        return "ffmpeg", ["ffmpeg", "-y", "-i", "default",
                          "-t", "{secs}", "{out}"]
    if shutil.which("sox"):
        return "sox", ["sox", "-d", "-t", "{secs}", "{out}"]
    if shutil.which("rec"):
        return "rec", ["rec", "{out}"]  # killed by timeout below
    if shutil.which("parecord"):
        return "parecord", ["parecord", "{out}"]  # killed by timeout below
    return None


def record_audio(seconds: int = 8, dest: str | Path | None = None) -> Path:
    found = find_recorder()
    if found is None:
        raise VoiceError(
            "no microphone recorder found. Install one:\n"
            "  Linux:   sudo apt install ffmpeg   (or: sudo apt install sox)\n"
            "  macOS:   brew install ffmpeg\n"
            "  Windows: install ffmpeg and add it to PATH\n"
            "Then /voice works. (Transcription also needs a provider with "
            "/audio/transcriptions — see `nova doctor`.)")
    kind, template = found
    seconds = max(1, min(int(seconds), 120))
    out = Path(dest) if dest else Path(tempfile.mkstemp(suffix=".wav")[1])
    argv = [a.replace("{out}", str(out)).replace("{secs}", str(seconds))
            for a in template]
    # rec/parecord record until killed; ffmpeg/sox stop themselves at {secs}.
    timeout = seconds + 5 if kind in ("ffmpeg", "sox") else seconds
    try:
        subprocess.run(argv, timeout=timeout, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        pass  # expected for rec/parecord; file should exist now
    except (OSError, subprocess.SubprocessError) as exc:
        raise VoiceError(f"recording failed to start ({kind}): {exc}") from exc
    time.sleep(0.2)
    if not out.exists() or out.stat().st_size == 0:
        raise VoiceError(
            f"recorder '{kind}' produced no audio. Check your mic / default "
            "input device, then try /voice again.")
    return out


def record_and_transcribe(provider, seconds: int = 8) -> str:
    """Record, transcribe with provider.transcribe_audio, clean up, return text."""
    path = record_audio(seconds)
    try:
        return provider.transcribe_audio(path)
    finally:
        try:
            path.unlink()
        except OSError:
            pass
