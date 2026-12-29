"""Tell the Jarvis extension (extension/jarvis) what YouTube Music should be doing.

A small server on this Mac only. The extension asks it, and waits for the answer to change, so Jarvis needs no
permission to control anything, and only that extension is answered. Nothing about the music is kept.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 47615  # Also in the extension's features/youtube-music/background.js.
EXTENSION = "chrome-extension://gngflcjofnhfbbimbgpggelngjejbpdi"  # Fixed by the key in its manifest.json.
HOLD = 20  # Seconds a question is held open. The extension's worker gives up at 30.


class Player:
    def __init__(self, port=PORT):
        self.order = {"seq": 0, "mode": "idle", "volume": None, "start": None, "stop": 0, "skip": 0}
        self.report = {}
        self.seen = float("-inf")
        self.changed = threading.Condition()
        self.closed = False
        player = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                player.answer(self)

            def log_message(self, *_):
                pass  # Nothing may be written over the terminal interface.

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, request):
        # A web page cannot forge its Origin, and the Host check stops a renamed address from reaching here.
        if (request.path != "/music" or request.headers.get("Origin") != EXTENSION
                or request.headers.get("Host") != f"127.0.0.1:{self.port}"):
            request.send_error(403)
            return
        try:
            length = int(request.headers.get("Content-Length", 0))
            report = json.loads(request.rfile.read(length)) if 0 < length <= 4096 else None
            seq, wait = report.get("seq"), report.get("wait") is True
        except (ValueError, AttributeError):
            request.send_error(400)
            return
        with self.changed:
            self.report, self.seen = report, time.monotonic()
            if wait:
                self.changed.wait_for(lambda: self.closed or self.order["seq"] != seq, timeout=HOLD)
                self.seen = time.monotonic()
            body = json.dumps(self.order).encode()
        try:
            request.send_response(200)
            request.send_header("Content-Type", "application/json")
            request.send_header("Content-Length", str(len(body)))
            request.end_headers()
            request.wfile.write(body)
        except OSError:
            pass  # The browser went away while it waited.

    def publish(self, mode, *, volume=None, start=None, stop=0, skip=0):
        """``start`` is {"id", "query"}, ``stop`` and ``skip`` (the next song) ids: things you asked for, stamped with the time in
        milliseconds so that the page knows a new one, even after Jarvis restarts, and drops an old one."""
        with self.changed:
            new = dict(self.order, mode=mode, volume=volume, start=start, stop=stop, skip=skip)
            if new != self.order:
                new["seq"] += 1
                self.order = new
                self.changed.notify_all()

    def connected(self):
        return time.monotonic() - self.seen < HOLD + 10

    def playing(self):
        return self.connected() and self.report.get("playing") is True

    def close(self):
        """Stop what Jarvis started and give back what it paused, then stop answering."""
        self.publish("idle")
        with self.changed:
            self.closed = True
            self.changed.notify_all()
        self.server.shutdown()
        self.server.server_close()
