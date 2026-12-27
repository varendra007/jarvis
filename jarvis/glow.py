"""The orb drawn as real pixels, for terminals that can show images (iTerm2).

A small Swift helper renders each frame; curses keeps drawing everything else.
Frames use the Kitty graphics protocol, so each old picture can be deleted: iTerm2
held on to every inline (OSC 1337) image while its tab was hidden.
"""

import fcntl
import json
import os
import struct
import subprocess
import termios
import threading
import time

from .audio import ROOT

SOURCE = ROOT / "native" / "orb" / "Orb.swift"
# Enough detail to look sharp, small enough for the terminal to keep up with.
MAX_WIDTH, MAX_HEIGHT = 720, 560
IMAGE_IDS = (7301, 7302)  # Frames alternate, so one is on screen while the next arrives.


def supported(environment=os.environ):
    """iTerm2 shows inline images. Inside tmux they would not stay in place."""
    iterm = environment.get("TERM_PROGRAM") == "iTerm.app" or environment.get("LC_TERMINAL") == "iTerm2"
    return iterm and not environment.get("TMUX")


def build():
    """Compile the renderer when it is missing or out of date."""
    binary = ROOT / ".build" / "JarvisOrb"
    if binary.is_file() and binary.stat().st_mtime >= SOURCE.stat().st_mtime:
        return binary
    binary.parent.mkdir(exist_ok=True)
    staging = binary.with_suffix(f".{os.getpid()}")
    try:
        result = subprocess.run(
            ["/usr/bin/swiftc", "-O", "-module-cache-path", str(binary.parent / "modules"),
             str(SOURCE), "-o", str(staging)], capture_output=True, text=True, timeout=120, check=False)
        if result.returncode:
            raise OSError(result.stderr.strip() or "The orb renderer could not be built.")
        staging.replace(binary)
    finally:
        if staging.exists():
            staging.unlink()
    return binary


def cell_size():
    """Pixel size of one character cell, or a typical one if the terminal does not say."""
    try:
        rows, columns, width, height = struct.unpack("HHHH", fcntl.ioctl(1, termios.TIOCGWINSZ, bytes(8)))
    except OSError:
        return 8, 17
    return (width / columns, height / rows) if width and height and columns and rows else (8, 17)


def picture_size(columns, rows, cell):
    """Pixels to render for an area of the screen, keeping its shape."""
    width, height = columns * cell[0], rows * cell[1]
    scale = min(1.5, MAX_WIDTH / width, MAX_HEIGHT / height)
    return max(40, round(width * scale)), max(40, round(height * scale))


def erase(key):
    """Remove a picture and free its memory, without any reply from the terminal."""
    return f"\x1b_Ga=d,d=I,i={key},q=2;\x1b\\"


def sequence(frame, top, left, columns, rows, key, previous):
    """Place a PNG frame, delete the one before it and put the cursor back for curses."""
    chunks = [frame[start:start + 4096] for start in range(0, len(frame), 4096)]
    parts = [f"\x1b7\x1b[{top + 1};{left + 1}H"]
    for number, chunk in enumerate(chunks):
        head = f"a=T,f=100,i={key},p=1,c={columns},r={rows},C=1," if number == 0 else ""
        # Every piece must ask for silence: a reply would reach curses as typed keys.
        parts.append(f"\x1b_G{head}q=2,m={int(number < len(chunks) - 1)};{chunk}\x1b\\")
    return ("".join(parts) + erase(previous) + "\x1b8").encode("ascii")


def terminal_write(data, write=None):
    view = memoryview(data)
    while view:
        view = view[(write or (lambda chunk: os.write(1, chunk)))(view):]


class Glow:
    def __init__(self, binary):
        self.child = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, encoding="ascii", bufsize=1,
                                      start_new_session=True)
        self.failed = False
        self.asked_at = 0.0  # When the frame being drawn was requested; zero if none is.
        self.sent_at = 0.0
        self.asked_for = None
        self.latest = None  # (columns, rows, frame)
        self.shown = None
        self.painted = 0
        self.write_time = 0.0  # How long the terminal held up the last picture.
        self.cell = cell_size()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.child.stdout:
                frame = json.loads(line).get("frame")
                if frame:
                    self.latest = (*self.asked_for, frame)
                self.asked_at = 0.0
        except (OSError, ValueError):
            pass
        self.failed = True

    @property
    def alive(self):
        """False once the renderer exits or stops answering, so the text orb takes over."""
        stuck = self.asked_at and time.monotonic() - self.asked_at > 4
        return not (self.failed or stuck)

    def request(self, columns, rows, *, t, level, state, wave, reduced):
        """Ask for the next frame, unless one is still being drawn."""
        now = time.monotonic()
        lively = level > 0.05 or state in {"voice", "work"}
        pace = 1.0 if reduced else 0.05 if lively else 0.09
        # A terminal that is slow to take pictures gets fewer, so typing stays responsive.
        if self.asked_at or now - self.sent_at < max(pace, min(1.0, 6 * self.write_time)):
            return
        width, height = picture_size(columns, rows, self.cell)
        message = {"width": width, "height": height, "t": t, "level": level, "state": state,
                   "wave": list(wave), "reduced": bool(reduced)}
        self.asked_for = (columns, rows)
        self.asked_at = self.sent_at = now
        try:
            self.child.stdin.write(json.dumps(message) + "\n")
        except (OSError, ValueError):
            self.failed = True

    def paint(self, top, left, columns, rows, write=None):
        """Show the newest frame if it has not been shown and still fits."""
        latest = self.latest
        if not latest or latest[:2] != (columns, rows) or latest is self.shown:
            return
        self.shown = latest
        key, previous = IMAGE_IDS[self.painted % 2], IMAGE_IDS[(self.painted + 1) % 2]
        self.painted += 1
        started = time.monotonic()
        terminal_write(sequence(latest[2], top, left, columns, rows, key, previous), write)
        self.write_time = time.monotonic() - started

    def erase(self, write=None):
        terminal_write("".join(map(erase, IMAGE_IDS)).encode("ascii"), write)

    def redraw(self):
        """The screen was cleared or resized. Clearing text leaves pictures, so delete them."""
        self.erase()
        self.shown = None
        self.cell = cell_size()

    def close(self):
        try:
            self.erase()
        except OSError:
            pass
        try:
            self.child.stdin.close()
            self.child.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            self.child.kill()
            self.child.wait()
