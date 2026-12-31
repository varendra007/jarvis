"""The website that shows everything Jarvis does: what runs now, every piece of work with its steps, and what it cost.

It is served on this Mac's own address only and shows nothing without its key, which is in the link /board opens.
It only shows: nothing on it can tell Jarvis to do anything. The one thing it takes is a call to an address of a
trigger you made (triggers.py), which starts what you set there and nothing else. /board share also offers it to your
own devices through Tailscale, as the phone page is."""

import hmac
import json
import os
import queue
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import doctor, mac, phone, skills

PORT = 47623
HTTPS_PORT = 8444  # Where Tailscale offers it to your own devices.
WEB = Path(__file__).resolve().parent.parent / "web"
FILES = {"/": ("board.html", "text/html"), "/board.js": ("board.js", "text/javascript"),
         "/board.css": ("board.css", "text/css"), "/style.css": ("style.css", "text/css"),
         "/orb.js": ("orb.js", "text/javascript"), "/icon.png": ("icon.png", "image/png"),
         "/board.webmanifest": ("board.webmanifest", "application/manifest+json")}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
          "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
BODY = 64 * 1024  # Bytes a trigger's call may carry.


def key_of(home):
    """The key that opens the page. Made once; only you can read the file."""
    path = Path(home) / "board.key"
    try:
        kept = path.read_text(encoding="ascii").strip()
        if len(kept) >= 32:
            return kept
    except (OSError, ValueError):
        pass
    fresh = secrets.token_urlsafe(32)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(".new")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="ascii") as file:
        file.write(fresh)
    os.replace(temporary, path)
    return fresh


def number(values, name, default=0.0, most=1e12):
    try:
        return max(0.0, min(most, float(values.get(name, default))))
    except ValueError:
        return default


class Board:
    def __init__(self, session):
        self.session = session
        self.server = None
        self.key = ""
        self.names = {"127.0.0.1", "localhost"}  # What the page may be asked for as: nothing else gets an answer.
        self.address = ""

    # Serving ---------------------------------------------------------------------

    def start(self, home, port=PORT):
        if self.session.config.read("config.json", {}).get("board", True) is False:
            return
        try:
            self.key = key_of(home)
            board = self

            class Handler(Page):
                pass

            Handler.board = board
            self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError as error:
            self.session.log("System", f"The website is unavailable: {error}")
            return
        self.server.daemon_threads = True
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        shared = self.session.config.read("config.json", {}).get("board_name", "")
        if shared:
            self.names.add(shared)

    def close(self):
        server, self.server = self.server, None
        if server:
            threading.Thread(target=server.shutdown, daemon=True).start()
            server.server_close()

    def link(self, address=""):
        return f"{address or self.address}/#{self.key}"

    def command(self, argument, *, open_page):
        """/board, /board link, /board share and /board private."""
        session = self.session
        if not self.server:
            session.log("System", "The website is not running here.")
        elif argument == "link":
            session.log("Jarvis", f"{self.link()}\nWhoever has this link on this Mac can read everything on it.")
        elif argument == "share":
            session.log("System", "Offering the website to your own devices…")
            session.in_background(self.share)
        elif argument == "private":
            session.in_background(lambda: phone.unpublish(self.server.server_port, HTTPS_PORT))
            self.names = {"127.0.0.1", "localhost"}
            self.remember_name("")
            session.log("System", "The website is on this Mac only.")
        elif argument:
            session.log("System", "Use /board, /board link, /board share or /board private.")
        else:
            open_page(self.link())
            session.log("System", f"Opened {self.address}. It shows everything I do, and only here on this Mac.")

    def remember_name(self, name):
        config = self.session.config.read("config.json", {})
        self.session.config.write("config.json", {**config, "board_name": name})

    def share(self):
        later = lambda run: self.session.events.put(("later", None, "call", run))
        try:
            origin = phone.publish(self.server.server_port, HTTPS_PORT, again="/board share")
        except (OSError, mac.MacError) as error:
            later(lambda error=error: self.session.log("System", f"Could not share it: {error}"))
            return
        name = urlsplit(origin).hostname

        def done():
            self.names.add(name)
            self.remember_name(name)
            self.session.log("Jarvis", f"On any of your devices with Tailscale on, open:\n{self.link(origin)}\n"
                                       "Keep that link to yourself. /board private takes it down.")

        later(done)

    # What it shows -----------------------------------------------------------------

    def ask(self, look, timeout=6):
        """Run ``look`` where Jarvis itself runs, and wait for what it finds."""
        answer = queue.Queue(1)

        def run():
            try:
                answer.put((look(), None))
            except Exception as error:  # Shown on the page. It must never reach Jarvis's own loop.
                answer.put((None, error))

        self.session.events.put(("later", None, "call", run))
        found, error = answer.get(timeout=timeout)
        if error:
            raise error
        return found

    def now(self):
        session, now = self.session, time.time()
        waiting = [{"who": session.asker_name(request), "what": getattr(request, "title", "") or "A question"}
                   for request in session.requests]
        running = []
        for agent in session.fleet:
            key = session.trail.open.get(agent.id)
            if not key or not (agent.busy or session.pairs.of(agent)):
                continue
            deeds = session.deeds.running(agent) if agent.role == "worker" else []
            running.append({
                "id": key, "who": agent.label, "role": agent.role, "engine": agent.engine_key, "workspace": agent.workspace or "",
                "state": session.conductor.state(agent), "doing": self.doing(agent),
                "steps": [{"what": deed.what[:300], "since": now - deed.began, "background": deed.background} for deed in deeds[-4:]],
                "context": agent.context})
        idle = [{"who": agent.label, "role": agent.role, "engine": agent.engine_key, "workspace": agent.workspace or "",
                 "state": session.conductor.state(agent)}
                for agent in session.fleet if agent.role in {"brain", "solo", "worker"} and agent.id not in session.trail.open]
        return {"changed": session.trail.changed, "mode": session.mode, "at": now, "waiting": waiting, "running": running,
                "idle": idle, "queued": sum(len(agent.pending_prompts) for agent in session.fleet),
                "links": {"browser": session.browser.connected(), "phone": session.phone.connected,
                          "microphone": bool(session.mic), "voice": bool(session.voice)},
                "plan": [{"engine": engine, "window": window["window"], "used": 100 if window.get("reached") else window.get("used"),
                          "resets": window.get("resets")}
                         for engine in session.ledger.limits for window in session.ledger.windows(engine, now)]}

    def doing(self, agent):
        if agent.role in {"secretary", "services", "browser"}:
            return ""  # Its steps can hold other people's words.
        job = self.session.progress.jobs.get(agent.id)
        return self.session.progress.doing(job) if job else ""

    def plans(self):
        """What will happen, or goes on over days: goals, schedules, triggers, workflows and your tasks."""
        session = self.session
        return {
            "goals": [{**goal, "notes": goal["notes"][-6:], "working": session.goals.working(goal["number"])}
                      for goal in reversed(session.goals.all())][:40],
            "schedule": [{"what": item["what"], "action": item["action"], "due": item["due"], "repeat": item["repeat"],
                          "after": item["after"]} for item in sorted(session.schedule.items(), key=lambda item: item["due"] or 0)],
            "triggers": [{"what": item["what"], "when": session.triggers.when(item), "action": item["action"], "once": item["once"]}
                         for item in session.triggers.items()],
            "workflows": session.workflows.shown(),
            "tasks": session.memory.tasks()[-60:]}

    def known(self):
        session = self.session
        return {"skills": [{"name": skill["name"], "when": skill["when"], "used": (skill["learned"] or {}).get("used", 0),
                            "why": (skill["learned"] or {}).get("why", "")} for skill in skills.every(session)],
                "learning": session.learning.on(), "entries": session.vault.size() if session.vault else 0,
                "workspaces": sorted(session.workspaces.all())}

    def remembered(self, words):
        found, _used = self.session.recollect(words, 6000, limit=14)
        return {"found": found}

    def answer(self, path, values):
        trail = self.session.trail
        words = values.get("words", "")[:200]
        if path == "/api/now":
            return self.ask(self.now)
        if path == "/api/works":
            return {"works": trail.works(state=values.get("state", ""), kind=values.get("kind", ""), words=words,
                                         workspace=values.get("workspace", ""), before=number(values, "before"),
                                         since=number(values, "since"), limit=int(number(values, "limit", 50))),
                    "workspaces": trail.workspaces()}
        if path.startswith("/api/work/"):
            return trail.work(path[len("/api/work/"):])
        if path == "/api/events":
            return {"events": trail.events(kind=values.get("kind", ""), state=values.get("state", ""), words=words,
                                           workspace=values.get("workspace", ""), before=int(number(values, "before")),
                                           since=number(values, "since"), limit=int(number(values, "limit", 80))),
                    "workspaces": trail.workspaces()}
        if path == "/api/days":
            return trail.days(int(number(values, "days", 30, 3660)) or 30)
        if path == "/api/plans":
            return self.ask(self.plans)
        if path == "/api/known":
            return self.ask(self.known)
        if path == "/api/doctor":
            return {"found": self.ask(lambda: doctor.inside(self.session)) + doctor.outside(self.session.saved_to)}
        if path == "/api/memory":
            return self.ask(lambda: self.remembered(words)) if words.strip() else {"found": ""}
        return None


class Page(BaseHTTPRequestHandler):
    board = None
    server_version, sys_version = "Jarvis", ""
    timeout = 20

    def log_message(self, *_arguments):
        pass

    def reply(self, status, body=b"", kind="application/json", *, head=False):
        self.send_response(status)
        for name, value in (("Content-Type", kind + ("; charset=utf-8" if not kind.startswith("image/") else "")),
                            ("Content-Length", str(len(body))), ("Content-Security-Policy", POLICY),
                            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                            ("Cache-Control", "no-cache" if not kind.endswith("json") else "no-store")):
            self.send_header(name, value)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def ours(self):
        """Another site can point its own name at this Mac's address. Such a page gets nothing."""
        return (self.headers.get("Host") or "").rsplit(":", 1)[0].lower() in self.board.names

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        address = urlsplit(self.path)
        if not self.ours():
            return self.reply(403, b'{"error": "Not here."}', head=head)
        if address.path in FILES:
            name, kind = FILES[address.path]
            try:
                return self.reply(200, (WEB / name).read_bytes(), kind, head=head)
            except OSError:
                return self.reply(404, head=head)
        given = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        if not hmac.compare_digest(given.encode("utf-8", "replace"), self.board.key.encode()):
            return self.reply(401, b'{"error": "The key is missing or wrong. Open the page with /board."}', head=head)
        try:
            found = self.board.answer(address.path, {name: values[-1] for name, values in parse_qs(address.query).items()})
        except queue.Empty:
            return self.reply(503, b'{"error": "Jarvis is busy. Trying again."}', head=head)
        except Exception as error:
            return self.reply(500, json.dumps({"error": str(error)}).encode(), head=head)
        if found is None:
            return self.reply(404, b'{"error": "There is no such thing."}', head=head)
        return self.reply(200, json.dumps(found, ensure_ascii=False).encode("utf-8", "replace"), head=head)

    def do_POST(self):
        """Only the address of a trigger takes anything. A browser on another site cannot know one."""
        path = urlsplit(self.path).path
        length = self.headers.get("Content-Length") or "0"
        length = int(length) if length.isdigit() else BODY + 1
        if length > BODY:
            self.close_connection = True
            return self.reply(413)
        body = self.rfile.read(length)
        if not self.ours() or not path.startswith("/hook/"):
            return self.reply(404)
        secret = path[len("/hook/"):]
        try:
            taken = self.board.ask(lambda: self.board.session.triggers.called(secret, body.decode("utf-8", "replace")))
        except queue.Empty:
            return self.reply(503)
        return self.reply(202 if taken else 404, b"{}")
