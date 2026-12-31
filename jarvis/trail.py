"""Everything Jarvis did, kept for good: each piece of work with its steps, decisions, time and tokens.

It is one SQLite file in Jarvis's own folder on this Mac, written as things happen, with what looks like a key or a
password hidden. What the calendar, mail, services and browser sessions answered is left out: only that they were
asked, how long it took and how it ended. board.py shows it. Writing costs no tokens and never holds anything up."""

import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from .memory import redact
from .pair import Step

FILE = "trail.db"
PRIVATE = {"secretary", "services", "browser"}
KINDS = {"brain": "talk", "solo": "work", "worker": "work", "research": "research", "secretary": "secretary",
         "services": "services", "browser": "browser"}
LONG, SHORT = 20000, 2000
SCHEMA = """
CREATE TABLE IF NOT EXISTS work (id TEXT PRIMARY KEY, mode TEXT, kind TEXT, who TEXT, engine TEXT, workspace TEXT,
    asked TEXT, answer TEXT DEFAULT '', state TEXT DEFAULT 'running', began REAL, ended REAL DEFAULT 0,
    steps INTEGER DEFAULT 0, failed INTEGER DEFAULT 0,
    fresh INTEGER DEFAULT 0, cached INTEGER DEFAULT 0, output INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS work_began ON work (began);
CREATE TABLE IF NOT EXISTS event (id INTEGER PRIMARY KEY, at REAL, mode TEXT, work TEXT, who TEXT, workspace TEXT,
    kind TEXT, title TEXT, detail TEXT DEFAULT '', state TEXT DEFAULT '', seconds REAL);
CREATE INDEX IF NOT EXISTS event_work ON event (work);
CREATE INDEX IF NOT EXISTS event_at ON event (at);
"""


def clean(text, limit=SHORT):
    text = redact(str(text or "").strip())
    return text if len(text) <= limit else text[:limit] + "\n… (cut short)"


def like(words):
    """Each word anywhere, whatever the case."""
    return ["%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for word in words.split()[:8]]


class Trail:
    def __init__(self, session, folder):
        self.session = session
        self.path = Path(folder) / FILE if folder else None
        self.lock = threading.Lock()
        self.open = {}  # agent id → the id of the work it is on
        self.steps = {}  # (agent id, step key) → event id
        self.changed = 0  # Goes up with every entry, so that a page knows when to look again.
        self.dirty = False
        self.database = None
        if not self.path:
            return
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.database = sqlite3.connect(self.path, check_same_thread=False, timeout=5)
            os.chmod(self.path, 0o600)
            self.database.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;" + SCHEMA)
            # What was under way when Jarvis last ended did not go on without it.
            self.database.execute("UPDATE work SET state = 'stopped', ended = max(began, coalesce((SELECT max(at) FROM "
                                  "event WHERE work = work.id), began)) WHERE state = 'running'")
            self.database.execute("UPDATE event SET state = 'stopped' WHERE state = 'running'")
            self.database.commit()
        except (OSError, sqlite3.Error) as error:
            self.give_up(error)

    def give_up(self, error):
        database, self.database = self.database, None
        if database:
            database.close()
        self.session.events.put(("window", None, "", f"The record of what I do can't be kept: {error}"))

    def write(self, statement, *values):
        if not self.database:
            return None
        with self.lock:
            try:
                done = self.database.execute(statement, values)
            except sqlite3.Error as error:
                self.give_up(error)
                return None
            self.dirty = True
            self.changed += 1
            return done.lastrowid

    def touch(self):
        """Something a page shows has changed that is not kept here."""
        self.changed += 1

    def some(self, keys, most=200):
        """These pieces of work, oldest first."""
        keys = list(keys)[-most:]
        return self.read(f"SELECT * FROM work WHERE id IN ({', '.join('?' * len(keys))}) ORDER BY began", *keys) if keys else []

    def update(self):
        for key in [key for key in self.open if not self.session.fleet.get(key)]:  # It was closed.
            for step in [step for step in self.steps if step[0] == key]:
                self.write("UPDATE event SET state = 'stopped' WHERE id = ?", self.steps.pop(step))
            self.write("UPDATE work SET state = 'stopped', ended = ? WHERE id = ?", time.time(), self.open.pop(key))
        if self.dirty and self.database:
            with self.lock:
                try:
                    self.database.commit()
                    self.dirty = False
                except sqlite3.Error as error:
                    self.give_up(error)

    def close(self):
        self.update()
        with self.lock:
            database, self.database = self.database, None
            if database:
                database.close()

    # As it happens --------------------------------------------------------------------

    def began(self, agent, text):
        """An agent was given something. Steps between two models belong to the work they are part of."""
        if self.session.args.demo or agent.role == "partner" or agent.id in self.open:
            return
        internal = isinstance(text, Step)
        asked = (text.shown or agent.task or "On its own account") if internal else str(text)
        kind = KINDS.get(agent.role, "work")
        self.open[agent.id] = key = uuid4().hex
        self.write("INSERT INTO work (id, mode, kind, who, engine, workspace, asked, began) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   key, agent.mode, "auto" if internal and kind == "talk" else kind, agent.label, agent.engine_key,
                   agent.workspace or "", clean(asked, LONG), time.time())

    def ended(self, agent, state, answer=""):
        key = self.open.pop(agent.id, None)
        if not key:
            return
        for step in [step for step in self.steps if step[0] == agent.id]:
            self.write("UPDATE event SET state = 'stopped', seconds = ? - at WHERE id = ? AND state = 'running'",
                       time.time(), self.steps.pop(step))
        if agent.role in PRIVATE and answer:
            answer = "The answer was given to you and is not kept here."
        self.write("UPDATE work SET state = ?, answer = ?, ended = ? WHERE id = ?", state, clean(answer, LONG), time.time(), key)

    def follow(self, agent, fresh):
        if agent.id in self.open:
            self.open[fresh.id] = key = self.open.pop(agent.id)
            self.write("UPDATE work SET engine = ? WHERE id = ?", fresh.engine_key, key)
            self.add("system", f"{fresh.label} went on with {fresh.engine_key}", agent=fresh)

    def owner(self, agent):
        return self.session.deeds.owner(agent)

    def add(self, kind, title, detail="", state="", agent=None, seconds=None):
        """One thing that happened, on a piece of work when an agent is named."""
        if self.session.args.demo or not self.database:
            return None
        owner = self.owner(agent) if agent else None
        return self.write("INSERT INTO event (at, mode, work, who, workspace, kind, title, detail, state, seconds) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", time.time(),
                          (owner.mode if owner else "") or self.session.mode, self.open.get(owner.id, "") if owner else "",
                          owner.label if owner else "Jarvis", owner.workspace or "" if owner else "", kind,
                          clean(" ".join(str(title).split()), 1000), clean(detail, 6000), state, seconds)

    def step(self, agent, step):
        owner = self.owner(agent)
        if owner.id not in self.open or (owner.id, step["id"]) in self.steps:
            return
        number = self.add(step["kind"], step.get("what") or step["kind"], step.get("why"), "running", agent)
        if number:
            self.steps[owner.id, step["id"]] = number
            self.write("UPDATE work SET steps = steps + 1 WHERE id = ?", self.open[owner.id])

    def step_done(self, agent, step):
        owner = self.owner(agent)
        if step.get("background"):
            return
        number = self.steps.pop((owner.id, step["id"]), None)
        if not number:
            return
        ok = step.get("ok")
        state = "stopped" if ok is None else "done" if ok else "failed"
        output = "" if owner.role in PRIVATE else clean(str(step.get("output") or "")[-6000:], 6000)
        self.write("UPDATE event SET state = ?, seconds = ? - at, detail = CASE WHEN ? = '' THEN detail WHEN detail = '' "
                   "THEN ? ELSE detail || char(10) || ? END WHERE id = ?", state, time.time(), output, output, output, number)
        if state == "failed" and owner.id in self.open:
            self.write("UPDATE work SET failed = failed + 1 WHERE id = ?", self.open[owner.id])

    def note(self, agent, text):
        """What an agent wrote on the way. Its last words are the answer and are kept with the work."""
        if agent.role in {"worker", "solo", "research", "partner"} and text.strip():
            self.add("note", text.strip().splitlines()[0][:200], text, agent=agent)

    def spent(self, agent, used):
        key = self.open.get(self.owner(agent).id)
        if key:
            self.write("UPDATE work SET fresh = fresh + ?, cached = cached + ?, output = output + ? WHERE id = ?",
                       used.get("fresh", 0), used.get("cached", 0), used.get("output", 0), key)

    # Reading, on any thread --------------------------------------------------------------

    def read(self, statement, *values):
        if not self.path or not self.path.exists():
            return []
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, timeout=5)) as database:
            database.row_factory = sqlite3.Row
            return [dict(row) for row in database.execute(statement, values)]

    def works(self, *, state="", kind="", words="", workspace="", before=0.0, since=0.0, limit=50):
        where, values = ["began >= ?"], [since]
        for column, value in (("state", state), ("kind", kind), ("workspace", workspace)):
            if value:
                wanted = value.split(",")
                where.append(f"{column} IN ({', '.join('?' * len(wanted))})")
                values += wanted
        if before:
            where.append("began < ?")
            values.append(before)
        for word in like(words):
            where.append("(asked LIKE ? ESCAPE '\\' OR answer LIKE ? ESCAPE '\\' OR who LIKE ? ESCAPE '\\' OR workspace LIKE ? "
                         "ESCAPE '\\')")
            values += [word] * 4
        return self.read(f"SELECT * FROM work WHERE {' AND '.join(where)} ORDER BY began DESC LIMIT ?", *values,
                         max(1, min(200, limit)))

    def work(self, key):
        found = self.read("SELECT * FROM work WHERE id = ?", key)
        return {**found[0], "events": self.read("SELECT * FROM event WHERE work = ? ORDER BY id LIMIT 2000", key)} if found else None

    def events(self, *, kind="", state="", words="", workspace="", before=0, since=0.0, limit=80):
        where, values = ["at >= ?"], [since]
        for column, value in (("kind", kind), ("state", state), ("workspace", workspace)):
            if value:
                wanted = value.split(",")
                where.append(f"{column} IN ({', '.join('?' * len(wanted))})")
                values += wanted
        if before:
            where.append("id < ?")
            values.append(before)
        for word in like(words):
            where.append("(title LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\' OR who LIKE ? ESCAPE '\\' OR workspace LIKE ? "
                         "ESCAPE '\\')")
            values += [word] * 4
        return self.read(f"SELECT * FROM event WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", *values,
                         max(1, min(300, limit)))

    def days(self, days=30):
        """What each of the last days came to, by day, engine and kind of work."""
        since = time.time() - days * 86400
        return {
            "days": self.read("SELECT date(began, 'unixepoch', 'localtime') AS day, engine, count(*) AS works, "
                              "sum(state = 'done') AS done, sum(state = 'failed') AS failed, sum(state = 'running') AS running, "
                              "sum(steps) AS steps, "
                              "sum(fresh) AS fresh, sum(cached) AS cached, sum(output) AS output, "
                              "sum(CASE WHEN ended > 0 THEN ended - began ELSE 0 END) AS seconds "
                              "FROM work WHERE began >= ? GROUP BY day, engine ORDER BY day", since),
            "places": self.read("SELECT CASE WHEN workspace = '' THEN kind ELSE workspace END AS name, count(*) AS works, "
                                "sum(fresh) AS fresh, sum(cached) AS cached, sum(output) AS output FROM work WHERE began >= ? "
                                "GROUP BY name ORDER BY sum(fresh) + sum(output) DESC LIMIT 12", since),
            "commands": self.read("SELECT count(*) AS ran, coalesce(sum(state = 'failed'), 0) AS failed FROM event "
                                  "WHERE kind = 'command' AND at >= ?", since)[0] if self.path and self.path.exists() else {},
        }

    def workspaces(self):
        return [row["workspace"] for row in self.read(
            "SELECT DISTINCT workspace FROM work WHERE workspace != '' ORDER BY workspace")]
