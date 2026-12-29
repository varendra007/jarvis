"""The relay between the Jarvis extension and the running Jarvis.

Chrome starts this file itself (native messaging) and only for the extension named in the manifest that
setup-browser wrote, so there is no network port for a web page or another program to talk to. It carries
messages between Chrome's pipe and a private socket, and waits for Jarvis while it is not running. Standard
library only.
"""

import json
import os
import socket
import struct
import sys
import threading
import time

RETRY = 0.5  # Seconds between tries while Jarvis is not running.


class Relay:
    def __init__(self, path, read, write):
        self.path = path
        self.read = read  # The extension's end: binary files.
        self.write = write
        self.connection = None
        self.writing = threading.Lock()

    def tell(self, message):
        """To the extension, in Chrome's framing: the length, then the JSON."""
        body = json.dumps(message).encode()
        with self.writing:
            self.write.write(struct.pack("=I", len(body)) + body)
            self.write.flush()

    def heard(self):
        """The next message from the extension, or None when Chrome has let go."""
        head = self.read.read(4)
        if len(head) < 4:
            return None
        size = struct.unpack("=I", head)[0]
        body = self.read.read(size)
        return body if len(body) == size else None

    def from_jarvis(self):
        while True:
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                connection.connect(self.path)
            except OSError:
                connection.close()
                time.sleep(RETRY)
                continue
            self.connection = connection
            try:
                self.tell({"type": "connected"})
                with connection.makefile("r", encoding="utf-8") as lines:
                    for line in lines:
                        self.tell(json.loads(line))
            except (OSError, ValueError):
                pass
            self.connection = None
            connection.close()
            time.sleep(RETRY)

    def run(self):
        threading.Thread(target=self.from_jarvis, daemon=True).start()
        while True:
            body = self.heard()
            if body is None:
                return
            connection = self.connection
            if connection:  # With Jarvis closed, there is nobody to hear it.
                try:
                    connection.sendall(body + b"\n")  # Chrome sends JSON on one line.
                except OSError:
                    pass


if __name__ == "__main__":
    # Chrome adds the extension's origin as a further argument.
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.jarvis/browser.sock")
    Relay(path, sys.stdin.buffer, sys.stdout.buffer).run()
