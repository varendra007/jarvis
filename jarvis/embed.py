"""Turning text into vectors, on this machine only, so that memory can be found by meaning.

In order of preference:
- an embedding model in a local Ollama, when one is running: the best results, and optional;
- Apple's sentence embedding, through a small Swift helper: nothing to install;
- letter patterns, in plain Python: no understanding of meaning, but it forgives spelling and misheard words.

Each has a ``floor``: a similarity below it says nothing. The vectors of one are never compared with another's.
"""

import json
import math
import os
import re
import select
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLLAMA = "http://127.0.0.1:11434"
PATIENCE = 0.6  # Seconds a search waits for its own vector before it goes by words alone.


def unit(vector):
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector] if length else []


class Letters:
    """Hashed letter patterns of each word."""

    name, floor, size = "letters", 0.45, 256

    def embed(self, texts, timeout=0):
        return [self.one(text) for text in texts]

    def one(self, text):
        found = [0.0] * self.size
        for word in re.findall(r"[^\W_]{3,}", text.lower()):
            padded = f" {word} "
            for start in range(len(padded) - 2):
                found[zlib.crc32(padded[start:start + 3].encode()) % self.size] += 1.0
        return unit(found)

    def close(self):
        pass


class Ollama:
    floor = 0.55

    def __init__(self, model):
        self.model, self.name = model, "ollama:" + model
        # Straight to this machine, whatever proxy is set.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @classmethod
    def found(cls, wanted=""):
        """The one to use, or None when Ollama is not running or holds no embedding model."""
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(OLLAMA + "/api/tags", timeout=1) as answer:
                names = [item["name"] for item in json.load(answer)["models"]]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        name = next((name for name in names if (name.startswith(wanted) if wanted else "embed" in name)), None)
        return cls(name) if name else None

    def embed(self, texts, timeout=60):
        request = urllib.request.Request(OLLAMA + "/api/embed", headers={"Content-Type": "application/json"},
                                         data=json.dumps({"model": self.model, "input": texts}).encode())
        try:
            with self.opener.open(request, timeout=timeout) as answer:
                vectors = json.load(answer)["embeddings"]
        except (ValueError, KeyError, TypeError) as error:
            raise OSError(f"Ollama's answer could not be read: {error}") from error
        return [unit(vector) for vector in vectors]

    def close(self):
        pass


class Apple:
    name, floor = "apple", 0.6

    def __init__(self, binary):
        self.lock = threading.Lock()
        self.process = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)
        self.held = b""
        try:
            if not self.embed(["hello there"], timeout=20)[0]:
                raise OSError("Apple's embedding gave nothing.")
        except (OSError, IndexError):
            self.close()
            raise

    @staticmethod
    def build():
        if sys.platform != "darwin":
            raise OSError("Apple's embedding needs macOS.")
        source, binary = ROOT / "native" / "embed" / "Embed.swift", ROOT / ".build" / "JarvisEmbed"
        if binary.is_file() and binary.stat().st_mtime >= source.stat().st_mtime:
            return binary
        binary.parent.mkdir(exist_ok=True)
        staging = binary.with_suffix(f".{os.getpid()}")
        try:
            result = subprocess.run(["/usr/bin/swiftc", "-O", "-module-cache-path", str(binary.parent / "modules"),
                                     str(source), "-o", str(staging)],
                                    capture_output=True, text=True, timeout=120, check=False)
            if result.returncode:
                raise OSError(result.stderr.strip() or "The embedding helper could not be built.")
            staging.replace(binary)
        except subprocess.TimeoutExpired as error:
            raise OSError("The embedding helper took too long to build.") from error
        finally:
            staging.unlink(missing_ok=True)
        return binary

    def embed(self, texts, timeout=60):
        until = time.monotonic() + timeout
        if not self.lock.acquire(timeout=timeout):
            raise OSError("The embedding helper is busy.")
        try:
            self.process.stdin.write((json.dumps({"texts": texts}) + "\n").encode())
            self.process.stdin.flush()
            while b"\n" not in self.held:
                left = until - time.monotonic()
                if left <= 0 or not select.select([self.process.stdout], [], [], left)[0]:
                    self.close()  # A late answer would be taken for the next one's.
                    raise OSError("The embedding helper did not answer.")
                part = os.read(self.process.stdout.fileno(), 1 << 16)
                if not part:
                    raise OSError("The embedding helper stopped.")
                self.held += part
            line, self.held = self.held.split(b"\n", 1)
            vectors = json.loads(line)["vectors"]
        except (ValueError, KeyError) as error:
            raise OSError(f"The embedding helper's answer could not be read: {error}") from error
        finally:
            self.lock.release()
        if len(vectors) != len(texts):
            raise OSError("The embedding helper left something out.")
        return [unit(vector) for vector in vectors]

    def close(self):
        self.process.kill()
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except OSError:
                pass


def best(choice="auto"):
    """The best one available. ``choice`` is auto, letters, apple, ollama or ollama:MODEL. Slow the first time."""
    choice = choice if isinstance(choice, str) else "auto"
    if choice == "auto" or choice.startswith("ollama"):
        found = Ollama.found(choice.partition(":")[2])
        if found:
            return found
    if choice in ("auto", "apple"):
        try:
            return Apple(Apple.build())
        except (OSError, subprocess.SubprocessError):
            pass
    return Letters()
