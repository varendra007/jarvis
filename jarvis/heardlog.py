"""What Jarvis heard and what it did with it, so that "did you hear me?" has an answer.

Kept in ``heard.json`` under Jarvis's own folder, for two days at most. It holds what was said to Jarvis,
and anything it picked up while an approval or a question was waiting, since that is where words went
missing. Other talk in the room is not written down. ``"record_heard": false`` in config.json turns it off.
"""

import time
from contextlib import contextmanager

FILE = "heard.json"
KEPT = 200
DAYS = 2
NOTHING = "nothing was sent or answered"


class HeardLog:
    def __init__(self, session):
        self.session = session
        self.open = None  # The entry for what is being handled now.

    @contextmanager
    def taking(self, text, source, *, addressed):
        """Note what becomes of ``text`` while it is handled."""
        session = self.session
        if self.open is not None or session.config.read("config.json", {}).get("record_heard", True) is False:
            yield
            return
        waiting, feedback = bool(session.requests), session.approval_feedback
        entry = self.open = {"at": time.time(), "from": source, "heard": " ".join(text.split())[:400], "did": []}
        try:
            yield
        finally:
            self.open = None
            if not entry["did"] and session.approval_feedback not in ("", feedback):
                entry["did"].append(f"{NOTHING}: {session.approval_feedback}"[:200])
            if entry["did"] or waiting or addressed:
                self.save(entry)

    def did(self, what):
        if self.open is not None and what not in self.open["did"]:
            self.open["did"].append(what)

    def entries(self):
        since = time.time() - DAYS * 86400
        return [entry for entry in self.session.config.read(FILE, []) if entry["at"] >= since]

    def save(self, entry):
        self.session.config.write(FILE, [*self.entries(), entry][-KEPT:])

    def lines(self, limit):
        return [f"{time.strftime('%H:%M:%S', time.localtime(entry['at']))} · {entry['from']} · “{entry['heard']}” → "
                f"{', '.join(entry['did']) or NOTHING}" for entry in self.entries()[-limit:]]
