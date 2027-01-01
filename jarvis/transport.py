"""Run the local engine and audio helpers over newline-delimited JSON."""

import json
import os
import signal
import subprocess
import threading
from contextlib import suppress


LEAVING = []  # Processes being ended on the side.


def see_out():
    """Before Jarvis itself ends: nothing it started may stay behind."""
    while LEAVING:
        LEAVING.pop().join(timeout=2)


class JsonProcess:
    def __init__(self, argv, cwd, emit, env=None):
        self.emit = emit
        self.child = subprocess.Popen(
            argv, cwd=cwd, env=env, encoding="utf-8", errors="replace",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=1, start_new_session=True,
        )
        self.closed = False
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._errors, daemon=True).start()

    def _read(self):
        for line in self.child.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                self.emit("message", message)
        self.emit("exit", self.child.wait())

    def _errors(self):
        for line in self.child.stderr:
            if line.strip():
                self.emit("stderr", line.strip())

    def send(self, message):
        if self.closed:
            raise BrokenPipeError("The subprocess is closed")
        self.child.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.child.stdin.flush()

    def close(self, wait=True):
        """End it. Without ``wait`` it is seen to on the side, so that nothing stands still for it."""
        if self.closed:
            return
        self.closed = True
        # The audio helper uses EOF to stop playback and remove its temporary files.
        with suppress(OSError):
            self.child.stdin.close()
        if wait:
            self._finish()
        else:
            leaving = threading.Thread(target=self._finish, daemon=True)
            LEAVING[:] = [thread for thread in LEAVING if thread.is_alive()]
            leaving.start()
            LEAVING.append(leaving)

    def _finish(self):
        try:
            try:
                self.child.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(self.child.pid, signal.SIGTERM)
                self.child.wait(timeout=0.35)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                os.killpg(self.child.pid, signal.SIGKILL)
            self.child.wait()
