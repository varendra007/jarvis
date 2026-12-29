"""The private socket the browser relays connect to, and orders sent to the extension over it."""

import itertools
import json
import os
import socket
import struct
import threading
import time
from contextlib import suppress
from pathlib import Path

from . import mac

BROWSERS = ("Google Chrome", "Chromium")  # Whose relay is answered.
NOT_CONNECTED = ("The browser extension is not connected. Open Chrome, and if it still is not, run ./setup-browser "
                 "and reload the Jarvis extension in chrome://extensions.")


class BrowserError(Exception):
    pass


def from_chrome(connection):
    """Whether the other end is our relay, started by Chrome: no other program may pose as your browser."""
    try:
        pid = struct.unpack("i", connection.getsockopt(0, 0x002, 4))[0]  # LOCAL_PEERPID at level SOL_LOCAL.
        parent, command = mac.run(["/bin/ps", "-o", "ppid=,command=", "-p", str(pid)], timeout=5).split(None, 1)
        if "browser_host.py" not in command:
            return False
        starter = mac.run(["/bin/ps", "-o", "comm=", "-p", parent], timeout=5).strip()
        return starter.rsplit("/", 1)[-1].startswith(BROWSERS)
    except (OSError, ValueError, mac.MacError, struct.error):
        return False


class Relay:
    """One Chrome profile's connection."""

    def __init__(self, connection):
        self.connection = connection
        self.writing = threading.Lock()
        self.waiting = {}  # order id → [event, reply]
        self.focused = 0.0  # When this browser was last in front.
        self.version = ""

    def send(self, message):
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode()
        with self.writing:
            self.connection.sendall(data)


class Link:
    def __init__(self, joined=None, trusted=from_chrome):
        self.joined = joined or (lambda: None)  # Called, on a socket thread, when a browser says hello.
        self.trusted = trusted
        self.relays = []
        self.listener = None
        self.path = None
        self.numbers = itertools.count(1)
        self.lock = threading.Lock()

    def start(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with suppress(FileNotFoundError):
            self.path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.path))
        os.chmod(self.path, 0o600)
        listener.listen(8)
        self.listener = listener
        threading.Thread(target=self.accept, args=(listener,), daemon=True).start()

    def accept(self, listener):
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            if not self.trusted(connection):
                connection.close()
                continue
            threading.Thread(target=self.read, args=(Relay(connection),), daemon=True).start()

    def read(self, relay):
        try:
            with relay.connection.makefile("r", encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    try:
                        self.receive(relay, json.loads(line))
                    except (ValueError, AttributeError, TypeError):
                        continue
        except OSError:
            pass
        finally:
            with self.lock:
                if relay in self.relays:
                    self.relays.remove(relay)
            for slot in list(relay.waiting.values()):
                slot[0].set()  # No reply is coming.
            relay.connection.close()

    def receive(self, relay, message):
        kind = message.get("type")
        if kind == "hello":
            relay.version = str(message.get("version", ""))
            relay.focused = time.monotonic() if message.get("focused") else 0.0
            with self.lock:
                if relay not in self.relays:
                    self.relays.append(relay)
            self.joined()
        elif kind == "focused":
            relay.focused = time.monotonic()
        else:
            slot = relay.waiting.get(message.get("id"))
            if slot:
                slot[1] = message
                slot[0].set()

    def relay(self):
        """The browser last in front."""
        with self.lock:
            return max(self.relays, key=lambda item: item.focused) if self.relays else None

    def connected(self):
        return self.relay() is not None

    def request(self, op, args=None, timeout=20):
        """One order, and its answer. Blocks, so never on the thread that draws unless it is quick."""
        relay = self.relay()
        if not relay:
            raise BrowserError(NOT_CONNECTED)
        key = next(self.numbers)
        slot = relay.waiting[key] = [threading.Event(), None]
        try:
            relay.send({"id": key, "op": op, "args": args or {}})
            if not slot[0].wait(timeout):
                raise BrowserError("The browser did not answer in time.")
        except OSError as error:
            raise BrowserError(f"The browser could not be reached: {error}") from error
        finally:
            relay.waiting.pop(key, None)
        reply = slot[1]
        if reply is None:
            raise BrowserError("The browser closed the connection.")
        if not reply.get("ok"):
            raise BrowserError(str(reply.get("error") or "The browser could not do that.")[:400])
        return reply.get("result") or {}

    def tell(self, op):
        """An order nothing waits for."""
        relay = self.relay()
        if relay:
            with suppress(OSError):
                relay.send({"id": next(self.numbers), "op": op, "args": {}})

    def close(self):
        listener, self.listener = self.listener, None
        if not listener:
            return
        listener.close()
        with self.lock:
            relays, self.relays = self.relays, []
        for relay in relays:
            with suppress(OSError):
                relay.connection.shutdown(socket.SHUT_RDWR)
        with suppress(OSError):
            self.path.unlink()
