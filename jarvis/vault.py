"""Everything Jarvis has been told or has done, kept for good in a folder of yours, and found again when it matters.

    <Projects>/Jarvis-Memory/<mode>/
        profile.md          who you are: short, yours to edit, always known
        notes/              anything you put here is learnt: .md, .txt, .csv, .json, and .docx, .rtf, .html on a Mac
        log/2026-12-31.jsonl  every exchange, fact, task and report, one per line. Only ever added to
        .index/             for searching. It can be deleted: it is made again from the files above

Nothing here is deleted or trimmed by Jarvis. Remembering everything is not the same as repeating everything: a
request gets only the few entries that match it, within a budget, and often none. Entries are found by their words
(SQLite's BM25) and by their vectors (see embed.py), and the two rankings are merged by reciprocal rank."""

import hashlib
import json
import math
import operator
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from array import array
from pathlib import Path

from . import embed
from .memory import redact

PLAIN = {".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".org", ".rst"}
CONVERTED = {".docx", ".doc", ".rtf", ".html", ".odt"}  # By macOS's own textutil.
FILE_LIMIT = 5_000_000
CHUNK = 900  # Characters of a note found and shown as one piece.
ENTRY = 4000  # The most of one entry that is indexed. The log keeps it whole.
COMPARED = 6000  # The newest entries whose vectors are compared. Words find older ones.
CANDIDATES = 40
PROFILE_LIMIT = 1500
SHOWN = 420  # The most of one entry that is put in front of a request.
WEIGHT = {"fact": 1.3, "note": 1.2, "report": 1.0, "research": 0.9, "exchange": 0.9, "said": 0.8, "task": 0.9, "event": 0.5}
RECALLED = tuple(kind for kind in WEIGHT if kind != "event")  # Brought along unasked. Events only when searched for.
FOR_AGENTS = ("fact", "note", "report", "research")  # Your conversations with Jarvis stay between the two of you.
STOP = set("""a about after again all also am an and any are as at be been before being but by can could did do does
doing done for from get give go going got had has have he her here him his how i if in into is it its just know let
like make me more my no not now of off ok okay on one or our out please put really right say see she should so some
something tell than thank thanks that the their them then there these they thing things this those to too up us use
very want was we well were what when where which who why will with would yes you your jarvis hey hi hello""".split())
# Said when something from before is meant, so that more is brought along.
BACK = re.compile(r"\b(?:remember|recall|last (?:time|week|month|night)|yesterday|earlier|before|previous\w*|again|we "
                  r"(?:talked|discussed|decided|agreed|did|were)|i (?:told|said|mentioned)|you (?:said|told)|my|"
                  r"did (?:i|we)|have (?:i|we)|usual|always)\b", re.I)


def terms(text):
    """The words of a request that say what it is about, without repeats."""
    return list(dict.fromkeys(word for word in re.findall(r"[^\W_]+", text.lower())
                              if word not in STOP and (len(word) > 2 or word.isdigit())))


def stem(word):
    """Enough of a word to match its plain variants: the index keeps words by their Porter stems as well."""
    for ending in ("ing", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[:-len(ending)]
    return word


def split(text):
    """A note in pieces that end at a paragraph where one does, each under the heading it came from."""
    pieces, held, heading = [], "", ""

    def keep():
        nonlocal held
        body = held.strip()
        if body and body != heading:
            pieces.append(body if not heading or body.startswith(heading) else f"{heading}\n{body}")
        held = ""

    for part in re.split(r"\n\s*\n", text):
        title = re.match(r"#{1,6}\s+.+", part.strip())
        if title or len(held) + len(part) > CHUNK:
            keep()
        if title:
            heading = title[0]
        while len(part) > CHUNK:
            cut = max(part.rfind("\n", 0, CHUNK), part.rfind(". ", 0, CHUNK) + 1)
            cut = cut if cut > CHUNK // 3 else CHUNK
            held = part[:cut]
            keep()
            part = part[cut:]
        held += "\n\n" + part
    keep()
    return pieces


def when(at):
    return time.strftime("%Y-%m-%d", time.localtime(at))


class Vault:
    def __init__(self, root, choice="auto", *, background=True):
        self.root = Path(root)
        for folder in (self.root, self.root / "notes", self.root / "log", self.root / ".index"):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        ignore = self.root / ".gitignore"
        if not ignore.exists():  # Should this folder ever sit inside a repository.
            ignore.write_text("*\n", encoding="utf-8")
        profile = self.root / "profile.md"
        if not profile.exists():
            profile.write_text("", encoding="utf-8")
            profile.chmod(0o600)
        self.lock = threading.RLock()
        self.choice = choice
        self.embedder = None  # Until the worker has found the best one.
        self.closed = threading.Event()
        self.news = threading.Event()
        self.problem = ""
        self.db = self.open()
        self.thread = None
        if background:
            self.thread = threading.Thread(target=self.work, daemon=True)
            self.thread.start()

    def open(self):
        path = self.root / ".index" / "memory.sqlite"
        try:
            return self.connect(path)
        except sqlite3.OperationalError:
            raise  # Busy, or an SQLite without full-text search: the file is not to blame.
        except sqlite3.DatabaseError:  # Damaged: it holds nothing that is not in the files.
            path.replace(path.with_name(f"damaged-{int(time.time())}.sqlite"))
            return self.connect(path)

    def connect(self, path):
        db = sqlite3.connect(str(path), check_same_thread=False, timeout=5)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS entries (number INTEGER PRIMARY KEY, id TEXT UNIQUE, source TEXT, kind TEXT,
                project TEXT, at REAL, text TEXT, model TEXT DEFAULT '', vector BLOB);
            CREATE INDEX IF NOT EXISTS by_time ON entries (at);
            CREATE INDEX IF NOT EXISTS by_source ON entries (source);
            CREATE INDEX IF NOT EXISTS by_model ON entries (model);
            CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, stamp TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(text, tokenize='porter unicode61');
        """)
        return db

    # Keeping ---------------------------------------------------------------------

    def add(self, kind, text, project="", at=None):
        """Keep one thing for good. Returns its id, or "" for nothing."""
        text = redact(str(text).strip())
        if not text:
            return ""
        at = at or time.time()
        entry = {"id": hashlib.sha256(f"{at}|{kind}|{text}".encode()).hexdigest()[:16], "at": round(at, 3),
                 "kind": kind, "project": project, "text": text}
        path = self.root / "log" / (when(at) + ".jsonl")
        with self.lock:
            descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self.index(entry, "log")
            self.db.commit()
        self.news.set()
        return entry["id"]

    def know(self, fact):
        """Something about you, to be known in every conversation."""
        line = "- " + redact(" ".join(str(fact).split()))
        path = self.root / "profile.md"
        with self.lock:
            held = path.read_text(encoding="utf-8")
            if line not in held.splitlines():
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(("" if not held or held.endswith("\n") else "\n") + line + "\n")
        self.add("fact", fact)

    def profile(self):
        """The newest of what is known about you, as much as is worth sending with a new conversation."""
        try:
            lines = (self.root / "profile.md").read_text(encoding="utf-8").strip().splitlines()
        except (OSError, UnicodeDecodeError):
            return ""
        kept, size = [], 0
        for line in reversed(lines):
            size += len(line) + 1
            if size > PROFILE_LIMIT:
                break
            kept.append(line)
        return "\n".join(reversed(kept))

    def bring(self, old):
        """Copy in what Jarvis remembered before there was a vault. The old files stay as they are."""
        dated = re.compile(r"\[?(\d{4}-\d\d-\d\d \d\d:\d\d)\]?")

        def take(kind, line, project=""):
            found = dated.search(line)
            at = time.mktime(time.strptime(found[1], "%Y-%m-%d %H:%M")) if found else None
            text = line.replace(found[0], "", 1) if found else line
            self.add(kind, re.sub(r"\s*\(\)\s*$", "", text).strip(" -"), project, at)

        def lines(path):
            try:
                return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            except (OSError, UnicodeDecodeError):
                return []

        def listed(path):
            try:
                found = json.loads(path.read_text(encoding="utf-8"))
                return found if isinstance(found, list) else []
            except (OSError, ValueError):
                return []

        for line in lines(old / "preferences.md"):
            take("fact", line)
        for path in sorted(old.glob("projects/*/*.md")):
            for line in lines(path):
                take("report" if path.name == "board.md" else "fact", line, path.parent.name)
        for task in listed(old / "tasks.json"):
            if isinstance(task, dict) and task.get("text"):
                take("task", f"{'Done: ' if task.get('done') else ''}{task['text']} [{task.get('created', '')}]",
                     str(task.get("workspace", "")))
        for entry in listed(old / "journal.json"):
            take("event", str(entry))

    def last_day(self, before):
        """The latest day before this one with anything in the log, or ""."""
        return max((path.stem for path in (self.root / "log").glob("*.jsonl") if path.stem < before), default="")

    def day(self, day):
        """What was kept on one day, in order."""
        found = []
        for line in (self.root / "log" / f"{day}.jsonl").read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
                found.append({"at": float(entry["at"]), "kind": str(entry["kind"]), "text": str(entry["text"])})
            except (ValueError, KeyError, TypeError):
                continue
        return found

    def since(self, at):
        """(when, text) of what the two of you said after then, in order."""
        with self.lock:
            return self.db.execute("SELECT at, text FROM entries WHERE kind IN ('exchange', 'said') AND at > ? ORDER BY at",
                                   (at,)).fetchall()

    def index(self, entry, source):
        done = self.db.execute(
            "INSERT OR IGNORE INTO entries (id, source, kind, project, at, text) VALUES (?, ?, ?, ?, ?, ?)",
            (entry["id"], source, entry["kind"], entry.get("project", ""), entry["at"], entry["text"][:ENTRY]))
        if done.rowcount == 1:
            self.db.execute("INSERT INTO words (rowid, text) VALUES (?, ?)", (done.lastrowid, entry["text"][:ENTRY]))

    # Learning what is in the files -------------------------------------------------

    def read(self, path):
        if path.suffix.lower() in CONVERTED:
            if sys.platform != "darwin":
                return ""
            result = subprocess.run(["/usr/bin/textutil", "-convert", "txt", "-stdout", str(path)],
                                    capture_output=True, timeout=30, check=False)
            return result.stdout.decode("utf-8", "replace")
        return path.read_text(encoding="utf-8", errors="replace")

    def scan(self):
        """Take in notes and logs that are new or were changed, by you or on another run."""
        with self.lock:
            known = dict(self.db.execute("SELECT path, stamp FROM files"))
        present = set()
        for path in sorted([*(self.root / "log").glob("*.jsonl"), *(self.root / "notes").rglob("*")]):
            name = str(path.relative_to(self.root))
            hidden = any(part.startswith(".") for part in Path(name).parts)
            if hidden or path.is_symlink() or not path.is_file():
                continue
            note = path.suffix != ".jsonl"
            if note and path.suffix.lower() not in PLAIN | CONVERTED:
                continue
            found = path.stat()
            if note and found.st_size > FILE_LIMIT:
                continue
            present.add(name)
            stamp = f"{found.st_mtime_ns}:{found.st_size}"
            if known.get(name) == stamp:
                continue
            try:
                text = self.read(path)
            except (OSError, subprocess.SubprocessError):
                continue
            with self.lock:
                if note:
                    self.forget_index(name)
                    for number, piece in enumerate(split(redact(text))):
                        self.index({"id": hashlib.sha256(f"{name}|{number}|{piece}".encode()).hexdigest()[:16],
                                    "at": found.st_mtime, "kind": "note", "text": f"({path.stem}) {piece}"}, name)
                else:
                    for line in text.splitlines():
                        try:
                            entry = json.loads(line)
                            self.index({"id": str(entry["id"]), "at": float(entry["at"]), "kind": str(entry["kind"]),
                                        "project": str(entry.get("project", "")), "text": str(entry["text"])}, "log")
                        except (ValueError, KeyError, TypeError):
                            continue  # A line half written, or edited by hand into something else.
                self.db.execute("INSERT OR REPLACE INTO files VALUES (?, ?)", (name, stamp))
                self.db.commit()
        with self.lock:
            for name in set(known) - present:  # You took a note away, so it is no longer known.
                if name.startswith("notes"):
                    self.forget_index(name)
                    self.db.execute("DELETE FROM files WHERE path = ?", (name,))
            self.db.commit()

    def forget_index(self, source):
        """Take a note out of the index before it is read again. The file itself is never touched."""
        self.db.execute("DELETE FROM words WHERE rowid IN (SELECT number FROM entries WHERE source = ?)", (source,))
        self.db.execute("DELETE FROM entries WHERE source = ?", (source,))

    def place(self):
        """Give vectors to entries that have none from the embedder in use. False when none were left."""
        with self.lock:
            rows = self.db.execute("SELECT number, text FROM entries WHERE model != ? ORDER BY at DESC LIMIT 32",
                                   (self.embedder.name,)).fetchall()
        if not rows:
            return False
        vectors = self.embedder.embed([text[:1500] for _, text in rows])
        with self.lock:
            self.db.executemany("UPDATE entries SET model = ?, vector = ? WHERE number = ?",
                                [(self.embedder.name, array("f", vector).tobytes(), number)
                                 for (number, _), vector in zip(rows, vectors)])
            self.db.commit()
        return True

    def catch_up(self):
        if self.embedder is None:
            self.embedder = embed.best(self.choice)
        self.scan()
        while not self.closed.is_set() and self.place():
            pass

    def work(self):
        while not self.closed.is_set():
            try:
                self.catch_up()
                self.problem = ""
            except (OSError, sqlite3.Error, ValueError) as error:
                self.problem = str(error)
                if self.embedder and not isinstance(error, sqlite3.Error):
                    self.embedder.close()
                    self.embedder = embed.Letters()  # Still useful, and it cannot fail.
            self.news.wait(60)
            self.news.clear()

    # Finding -----------------------------------------------------------------------

    def by_words(self, wanted, kinds):
        """Entries that hold enough of the request's words to be about the same thing, best first."""
        match = " OR ".join(f'"{word}"' for word in wanted)
        marks = ",".join("?" * len(kinds))
        rows = self.db.execute(
            f"SELECT entries.number, entries.text FROM words JOIN entries ON entries.number = words.rowid "
            f"WHERE words MATCH ? AND kind IN ({marks}) ORDER BY bm25(words) LIMIT ?",
            (match, *kinds, CANDIDATES)).fetchall()
        total = max(1, self.db.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
        rare = {}

        def telling(word):  # One shared word is enough only when few entries hold it.
            if word not in rare:
                count = self.db.execute("SELECT COUNT(*) FROM words WHERE words MATCH ?", (f'"{word}"',)).fetchone()[0]
                rare[word] = count <= max(3, total * 0.02)
            return rare[word]

        found = []
        for number, text in rows:
            low = text.lower()
            shared = [word for word in wanted if stem(word) in low]
            if len(shared) >= 2 or (shared and (len(wanted) == 1 or (len(shared[0]) > 3 and telling(shared[0])))):
                found.append(number)
        return found

    def by_meaning(self, query, kinds):
        embedder = self.embedder
        if embedder is None:
            return []
        try:
            vector = array("f", embedder.embed([query], timeout=embed.PATIENCE)[0])
        except (OSError, IndexError):
            return []
        if not vector:
            return []
        marks = ",".join("?" * len(kinds))
        rows = self.db.execute(f"SELECT number, vector FROM entries WHERE model = ? AND kind IN ({marks}) "
                               "ORDER BY at DESC LIMIT ?", (embedder.name, *kinds, COMPARED)).fetchall()
        near = []
        for number, blob in rows:
            other = array("f")
            other.frombytes(blob or b"")
            if len(other) == len(vector):
                likeness = sum(map(operator.mul, vector, other))
                if likeness >= embedder.floor:
                    near.append((likeness, number))
        near.sort(reverse=True)
        return [number for _, number in near[:CANDIDATES]]

    def search(self, query, *, limit=6, project="", kinds=None, skip=(), since=0.0, known=""):
        """The entries that match, best first. ``skip`` leaves out ids, and ``since`` leaves out
        exchanges from then on, which the conversation still holds. ``known`` is text that is sent anyway."""
        wanted = terms(query)[:24]
        if not wanted:
            return []
        kinds = tuple(kinds or WEIGHT)
        with self.lock:
            score = {}
            for ranking in (self.by_words(wanted, kinds), self.by_meaning(" ".join(wanted), kinds)):
                for rank, number in enumerate(ranking):
                    score[number] = score.get(number, 0) + 1 / (60 + rank)
            if not score:
                return []
            marks = ",".join("?" * len(score))
            rows = self.db.execute(f"SELECT number, id, kind, project, at, text FROM entries WHERE number IN ({marks})",
                                   tuple(score)).fetchall()
        now, hits = time.time(), []
        for number, key, kind, about, at, text in rows:
            if key in skip or (kind == "fact" and " ".join(text.split()) in known) or (since and at >= since and kind in ("exchange", "said")):
                continue
            weight = WEIGHT.get(kind, 0.8) * (1 + 0.3 * math.exp(-max(0, now - at) / (30 * 86400)))
            if project and about and about.lower() != project.lower():
                weight *= 0.5
            hits.append({"id": key, "kind": kind, "project": about, "at": at, "text": text,
                         "score": score[number] * weight})
        hits.sort(key=lambda hit: -hit["score"])
        kept, seen = [], set()
        for hit in hits:
            same = " ".join(terms(hit["text"])[:12])
            if same not in seen:
                seen.add(same)
                kept.append(hit)
        return kept[:limit]

    def about(self, query, budget, **options):
        """(lines to put in front of a request, their ids): only what matches, within ``budget`` characters."""
        lines, used = [], []
        for hit in self.search(query, **options):
            text = " ".join(hit["text"].split())
            text = text if len(text) <= SHOWN else text[:SHOWN] + "…"
            line = f"- [{', '.join(filter(None, (when(hit['at']), hit['kind'], hit['project'])))}] {text}"
            if budget - len(line) < 0:
                break
            budget -= len(line)
            lines.append(line)
            used.append(hit["id"])
        return "\n".join(lines), used

    def size(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]

    def close(self):
        self.closed.set()
        self.news.set()
        if self.thread:
            self.thread.join(timeout=2)
            if self.thread.is_alive():
                return  # Still busy with a file: it ends with Jarvis.
        if self.embedder:
            self.embedder.close()
        with self.lock:
            self.db.close()


def budget(request):
    """How much memory a request may bring along, in characters. Little, unless it points back."""
    count = len(terms(request))
    if not count:
        return 0
    return 2400 if BACK.search(request) else 900
