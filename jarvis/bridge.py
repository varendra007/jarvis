"""A private local socket that carries the brain's tool calls into Jarvis."""

import json
import os
import secrets
import shutil
import socket
import sys
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

SERVER = Path(__file__).resolve().parent / "mcp_server.py"


class Call:
    """One tool call. The socket thread waits until ``reply`` is used."""

    def __init__(self, tool, arguments):
        self.tool = tool
        self.arguments = arguments
        self.done = threading.Event()
        self.content = []
        self.is_error = False

    def reply(self, content, *, error=False):
        """``content`` is text, or a list of MCP content blocks."""
        self.content = [{"type": "text", "text": content}] if isinstance(content, str) else content
        self.is_error = error
        self.done.set()


class Bridge:
    def __init__(self, emit, tools):
        self.emit = emit
        self.tools = tools
        self.token = secrets.token_hex(24)
        # A short path: macOS limits socket names to about 100 characters. mkdtemp is private to this user.
        self.folder = Path(tempfile.mkdtemp(prefix="jarvis-", dir="/tmp"))
        self.path = str(self.folder / "bridge.sock")
        self.closed = False
        self.waiting = set()
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        os.chmod(self.path, 0o600)
        self.server.listen(8)
        self.accepting = threading.Thread(target=self._accept, daemon=True)
        self.accepting.start()

    def config(self):
        """Write the MCP configuration for the brain. The token stays out of the process list."""
        path = self.folder / "mcp.json"
        value = {"mcpServers": {"jarvis": {
            "command": sys.executable, "args": [str(SERVER)],
            "env": {"JARVIS_SOCKET": self.path, "JARVIS_TOKEN": self.token},
            "alwaysLoad": True,  # Never by name only, to be looked up first: that takes a second.
        }}}
        descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle)
        return str(path)

    def _accept(self):
        while not self.closed:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            if self.closed:
                connection.close()
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection):
        with connection, connection.makefile("rw", encoding="utf-8") as stream:
            try:
                request = json.loads(stream.readline())
                reply = self.answer(request)
                stream.write(json.dumps(reply, ensure_ascii=False) + "\n")
                stream.flush()
            except (OSError, ValueError):
                return

    def answer(self, request):
        if not isinstance(request, dict) or not secrets.compare_digest(
                str(request.get("token", "")).encode(), self.token.encode()):
            return {"content": [{"type": "text", "text": "Not authorized."}], "isError": True}
        if request.get("method") == "list":
            return {"tools": self.tools}
        arguments = request.get("arguments")
        call = Call(str(request.get("name", "")), arguments if isinstance(arguments, dict) else {})
        self.waiting.add(call)
        try:
            self.emit(call)
            while not call.done.wait(0.5):
                if self.closed:
                    call.reply("Jarvis is shutting down.", error=True)
        finally:
            self.waiting.discard(call)
        return {"content": call.content, "isError": call.is_error}

    def close(self):
        if self.closed:
            return
        self.closed = True
        for call in list(self.waiting):
            call.reply("Jarvis is shutting down.", error=True)
        # Let the thread leave accept() first: a socket closed under it can have its number taken by the next one.
        with suppress(OSError), socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as wake:
            wake.settimeout(1)
            wake.connect(self.path)
        self.accepting.join(timeout=1)
        with suppress(OSError):
            self.server.close()
        shutil.rmtree(str(self.folder), ignore_errors=True)
