"""Build and talk to the native macOS audio process."""

import os
import queue
import shutil
import subprocess
import sys
from pathlib import Path

from .transport import JsonProcess


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VOICE = "auto"
VOICE_TEST_LINE = "Hi, I'm here. Give me a second. Before I make that change, is it okay if I go ahead?"


def whisper_config():
    root = ROOT / ".build" / "whisper"
    local = root / "build" / "bin" / "whisper-cli"
    binary = local if os.access(local, os.X_OK) else shutil.which("whisper-cli")
    # Prefer the more accurate model; keep working with the one an earlier setup downloaded.
    models = (root / name for name in ("ggml-small.en-q5_1.bin", "ggml-base.en-q5_1.bin"))
    model = next((path for path in models if path.is_file()), None)
    if binary and model:
        return {"binary": str(Path(binary).resolve()), "model": str(model)}
    return {}


def build():
    if sys.platform != "darwin":
        raise OSError("Voice currently requires macOS.")
    sources = sorted((ROOT / "native").glob("*.swift"))
    info = ROOT / "native" / "Info.plist"
    build_dir = ROOT / ".build"
    binary = build_dir / "JarvisAudio"
    if binary.is_file() and binary.stat().st_mtime >= max(path.stat().st_mtime for path in [*sources, info]):
        return binary

    build_dir.mkdir(exist_ok=True)
    staging = binary.with_suffix(f".{os.getpid()}")
    try:
        result = subprocess.run([
            "/usr/bin/swiftc", "-O", "-module-cache-path", str(build_dir / "modules"),
            "-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", "__info_plist",
            "-Xlinker", str(info), *map(str, sources), "-o", str(staging),
        ], capture_output=True, text=True, timeout=120, check=False)
        if result.returncode:
            raise OSError(result.stderr.strip() or "The Swift audio helper could not be built.")
        staging.replace(binary)
    finally:
        staging.unlink(missing_ok=True)
    return binary


def start(binary, emit):
    return JsonProcess([str(binary)], str(ROOT), emit)


def voice_test(binary, voice, profile):
    messages = queue.Queue()
    process = start(binary, lambda event, data: messages.put((event, data)))
    try:
        process.send({"action": "speak", "text": VOICE_TEST_LINE, "voice": voice, "profile": profile})
        while True:
            kind, data = messages.get(timeout=35)
            if kind == "exit":
                raise OSError(f"The audio helper exited ({data}).")
            if kind != "message":
                continue
            if data["event"] == "error":
                raise OSError(data["message"])
            if data["event"] == "voice_note":
                print(data["message"], file=sys.stderr)
            if data["event"] == "speaking" and not data["active"]:
                return
    except queue.Empty as error:
        raise OSError("Timed out waiting for voice playback.") from error
    finally:
        process.close()
