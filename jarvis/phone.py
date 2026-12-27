"""The paired iPhone: pairing, what it is shown, and what it says.

Jarvis Wake holds the encrypted connection (native/wake/PhoneServer.swift) and passes messages here over a
socket in the Jarvis home folder. What the phone says goes the way speech does, never the way typing does:
it runs no slash command and allows nothing that has to be approved at the Mac.
"""

import base64
import itertools
import json
import os
import queue
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from collections import deque
from contextlib import suppress
from pathlib import Path

from . import commands, consent, mac
from .audio import ROOT, whisper_config
from .engines import Approval, Questions
from .speech import plain
from .usage import Count

PORT = 47620
CODE_SOURCE = ROOT / "native" / "phone" / "PairCode.swift"
WAKE_APP = "/Applications/Jarvis Wake.app/Contents/MacOS/JarvisWake"
REFRESH = 0.7  # Seconds between snapshots.
SAMPLE = 3.0  # Seconds between readings of what the agents' processes use.
SPOKEN = 900  # Characters of one reply read out on the phone.
NOT_HERE = "That one has to be answered at the Mac."
SURE = 0.72  # Below this, what was heard is shown on the phone to be checked before anything is done.
LONGEST = 6_000_000  # Bytes of one recording, about three minutes.


def pairing_file(home):
    return home / "phone.json"


def tailscale_address():
    program = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    try:
        found = mac.run([program, "ip", "-4"], timeout=5).split()
    except (mac.MacError, OSError):
        return ""
    return found[0] if found else ""


def local_name():
    try:
        return mac.run(["/usr/sbin/scutil", "--get", "LocalHostName"], timeout=5).strip()
    except (mac.MacError, OSError):
        return ""


def pair(home, hosts, name, *, local=False):
    """Make a new key, which cuts off any phone paired before. Returns what the phone needs.

    ``local`` lets this Mac connect, which only the iPhone Simulator needs.
    """
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = pairing_file(home)
    staging = path.with_suffix(".new")
    with suppress(FileNotFoundError):
        staging.unlink()
    with os.fdopen(os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        json.dump({"key": key, "port": PORT, **({"local": True} if local else {})}, file)
    staging.replace(path)
    return {"hosts": hosts, "port": PORT, "key": key, "name": name}


def forget(home):
    """True when there was a phone to forget."""
    try:
        pairing_file(home).unlink()
    except FileNotFoundError:
        return False
    return True


def is_wake(connection):
    """Whether the other end of the socket is the installed Jarvis Wake.

    Other programs running as you, the agents among them, must not be able to answer for the phone.
    """
    try:
        # LOCAL_PEERPID at level SOL_LOCAL.
        pid = struct.unpack("i", connection.getsockopt(0, 0x002, 4))[0]
        return mac.run(["/bin/ps", "-o", "comm=", "-p", str(pid)], timeout=5).strip() == WAKE_APP
    except (OSError, mac.MacError, struct.error):
        return False


def mac_only(request):
    """Requests the phone may turn down but never allow: what destroys work, and your keyboard and mouse."""
    if not isinstance(request, Approval):
        return False
    hands = isinstance(request.key, tuple) and request.key[:1] == ("hands",)
    return request.destructive or hands or not request.can_allow


def clip(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def usage_of(table, root):
    """CPU percent and resident megabytes of a process and everything it started.

    ``table`` maps a process id to (parent, cpu, kilobytes).
    """
    children = {}
    for pid, (parent, _cpu, _size) in table.items():
        children.setdefault(parent, []).append(pid)
    waiting, cpu, size = [root], 0.0, 0
    while waiting:
        pid = waiting.pop()
        if pid in table:
            cpu += table[pid][1]
            size += table[pid][2]
            waiting.extend(children.get(pid, []))
    return round(cpu), round(size / 1024)


def processes():
    table = {}
    with suppress(mac.MacError, OSError):
        for line in mac.run(["/bin/ps", "-axo", "pid=,ppid=,%cpu=,rss="], timeout=5).splitlines():
            fields = line.split()
            with suppress(ValueError, IndexError):
                table[int(fields[0])] = (int(fields[1]), float(fields[2]), int(fields[3]))
    return table


def transcribe(sound, names, config):
    """(words, confidence) for a WAV recording, with the Mac's own Whisper."""
    with tempfile.TemporaryDirectory() as directory:
        audio, result = Path(directory) / "speech.wav", Path(directory) / "result"
        audio.write_bytes(sound)
        subprocess.run([config["binary"], "-m", config["model"], "-f", str(audio), "-l", "en", "-ojf",
                        "-of", str(result), "-np", "-t", "4", "--prompt", names],
                       capture_output=True, timeout=120, check=True)
        heard = json.loads(result.with_suffix(".json").read_text(encoding="utf-8", errors="replace"))
    words, scores = [], []
    for segment in heard.get("transcription", []):
        text = str(segment.get("text", "")).strip()
        if not text or text[0] in "[(":  # Noises, such as [BLANK_AUDIO].
            continue
        words.append(text)
        for token in segment.get("tokens", []):
            content = str(token.get("text", ""))
            if not content.startswith("[") and any(map(str.isalnum, content)) and "p" in token:
                scores.append(float(token["p"]))
    return " ".join(words), sum(scores) / len(scores) if scores else 0.0


def process_of(agent):
    child = getattr(getattr(agent.engine, "transport", None), "child", None)
    return getattr(child, "pid", None)


class Voice:
    """Turns what Jarvis says into audio for the phone, one sentence at a time and in order."""

    def __init__(self, voice, deliver):
        self.voice = voice  # A function, because a mode can change it.
        self.deliver = deliver
        self.waiting = queue.Queue()
        self.generation = 0
        self.thread = None
        self.installed = None

    def say(self, text):
        if not self.thread:
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()
        self.waiting.put((self.generation, text))

    def hush(self):
        self.generation += 1

    def name(self):
        wanted = self.voice()
        if wanted and wanted != "auto":
            return wanted
        if self.installed is None:
            try:
                listing = mac.run(["/usr/bin/say", "-v", "?"], timeout=15)
            except (mac.MacError, OSError):
                listing = ""
            self.installed = "Lee (Premium)" if "Lee (Premium)" in listing else "Daniel"
        return self.installed

    def render(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reply.m4a"
            # The words go in on standard input, so that they are not visible in the process list.
            subprocess.run(["/usr/bin/say", "-v", self.name(), "-f", "-", "-o", str(path), "--data-format=aac"],
                           input=text, text=True, capture_output=True, timeout=60, check=True)
            return path.read_bytes()

    def run(self):
        while True:
            generation, text = self.waiting.get()
            if generation != self.generation:
                continue
            try:
                sound = self.render(text)
            except (OSError, subprocess.SubprocessError):
                sound = b""  # The phone still shows the words.
            if generation == self.generation:
                self.deliver(text, sound)


class Phone:
    def __init__(self, session):
        self.session = session
        self.home = None
        self.listener = None
        self.connection = None
        self.outbox = None
        self.connected = False  # A phone is there, as told by Jarvis Wake.
        self.away = False  # Your last request came from the phone, so the Mac stays quiet.
        self.watching = None  # The agent whose screen is open on the phone.
        self.sent_at = float("-inf")  # The monotonic clock can start near zero.
        self.sent = ""
        self.sampled_at = float("-inf")
        self.used = {}  # Agent id to (cpu, megabytes).
        self.held = deque(maxlen=6)  # Remarks that wait until nothing is waiting on you.
        self.answering = False  # A reply to what you just asked is never held back.
        self.numbers = itertools.count(1)
        self.voice = Voice(lambda: session.args.voice, self.deliver_speech)
        self.trusted = is_wake
        self.code = None  # The window showing the pairing code.

    # The socket ---------------------------------------------------------------

    def start(self, home):
        """Listen for Jarvis Wake. Only the one running Jarvis does this."""
        self.home = Path(home)
        path = self.home / "phone.sock"
        try:
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            with suppress(FileNotFoundError):
                path.unlink()
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(path))
            os.chmod(path, 0o600)
            listener.listen(2)
        except OSError as error:
            self.session.log("System", f"The iPhone link is unavailable: {error}")
            return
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
            self.later(lambda connection=connection: self.attach(connection))

    def later(self, function):
        self.session.events.put(("later", None, "call", function))

    def attach(self, connection):
        self.drop()
        self.connection = connection
        outbox = self.outbox = queue.Queue(maxsize=64)
        threading.Thread(target=self.write, args=(connection, outbox), daemon=True).start()
        threading.Thread(target=self.read, args=(connection,), daemon=True).start()

    def read(self, connection):
        with suppress(OSError, ValueError):
            with connection.makefile("r", encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(message, dict):
                        self.later(lambda message=message: self.from_connection(connection, message))
        self.later(lambda: self.from_connection(connection, None))

    def from_connection(self, connection, message):
        if connection is not self.connection:
            return
        if message is None:
            self.drop()
        else:
            self.receive(message)

    def write(self, connection, outbox):
        while True:
            line = outbox.get()
            if line is None:
                return
            try:
                connection.sendall(line)
            except OSError:
                return

    def send(self, message):
        if not self.outbox:
            return
        line = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8", "replace")
        with suppress(queue.Full):  # A phone that has stopped reading misses snapshots, and nothing waits for it.
            self.outbox.put_nowait(line)

    def drop(self):
        connection, self.connection = self.connection, None
        outbox, self.outbox = self.outbox, None
        if outbox:
            with suppress(queue.Full):
                outbox.put_nowait(None)
        if connection:
            with suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
            connection.close()
        self.connected = self.away = False
        self.watching = None
        self.sent = ""
        self.held.clear()
        self.voice.hush()

    def close(self):
        self.drop()
        if self.listener:
            listener, self.listener = self.listener, None
            listener.close()
            with suppress(OSError):
                (self.home / "phone.sock").unlink()
        self.close_code()

    # What the phone says -------------------------------------------------------

    def receive(self, message):
        kind = message.get("type")
        if kind == "phone":
            was, self.connected = self.connected, bool(message.get("connected"))
            self.refresh()
            if self.connected and not was:
                self.close_code()
                self.session.log("System", "Your iPhone is connected.")
            return
        if not self.connected:
            return
        if kind == "say":
            self.say(str(message.get("text", "")), message.get("agent"))
        elif kind == "audio":
            self.hear(message.get("data"), message.get("agent"))
        elif kind == "answer":
            self.answer(message.get("request"), message.get("allow"), message.get("text"))
        elif kind == "watch":
            agent = message.get("agent")
            self.watching = agent if isinstance(agent, int) else None
            self.refresh()
        elif kind == "hush":
            self.voice.hush()

    def refresh(self):
        """Send the next snapshot at once, changed or not."""
        self.sent, self.sent_at = "", float("-inf")

    def tell(self, text):
        self.send({"type": "notice", "text": text})

    def hear(self, data, agent=None):
        """A recording from the phone. It is turned into words here and then taken like anything said."""
        config = whisper_config()
        if not config:
            self.tell("Run ./setup-whisper on the Mac, so that it can understand the phone.")
            return
        try:
            sound = base64.b64decode(data, validate=True)
        except (TypeError, ValueError):
            sound = b""
        if not sound.startswith(b"RIFF") or len(sound) > LONGEST:
            self.tell("That recording could not be read.")
            return
        connection = self.connection
        self.away = True
        self.voice.hush()
        self.session.stop_speech(clear=True)
        names = "Jarvis. " + " ".join(agent.label for agent in self.session.fleet.visible())

        def work():
            try:
                text, confidence = transcribe(sound, names, config)
            except (OSError, ValueError, subprocess.SubprocessError):
                text, confidence = "", 0.0

            def done():
                if connection is not self.connection:  # The phone went while this was being read.
                    return
                sure = confidence >= SURE
                self.send({"type": "heard", "text": text, "sure": sure, "agent": agent})
                if text and sure:
                    self.say(text, agent)

            self.later(done)

        self.session.in_background(work)

    def say(self, text, agent=None):
        """What was said on the phone. Tapping to talk there is as good as saying Jarvis's name."""
        from .session import CANCEL, ENGINE_PREFIX, HALT, STOP, WAKE, approval_reply, as_jarvis, engine_choice, words
        session = self.session
        text = as_jarvis(text.strip())
        wake = WAKE.match(text)
        if wake:
            text = text[wake.end():].strip() or text
        if not text:
            return
        if text.startswith("/"):
            self.tell("Commands that start with / are typed at the Mac.")
            return
        self.away = True
        session.screensaver.engaged()
        session.stop_speech(clear=True)
        self.voice.hush()
        normalized = words(text)
        bare = ENGINE_PREFIX.sub("", normalized) if normalized.startswith("jarvis ") else normalized
        if normalized in commands.STOP_ALL:
            session.hands.release()
            session.conductor.interrupt_all()
            return
        if normalized in STOP | CANCEL or bare in {"stop", "cancel", "quiet"}:
            session.hands.release()
            session.announcements.clear()
            session.silence_reply()
            if bare == "cancel" and session.busy and not session.requests:
                session.conductor.interrupt(session.fleet.focused)
            return
        if session.hands.granted and not session.requests and HALT.search(normalized):
            session.hands.release()
        if session.selected is None:
            choice = engine_choice(text)
            if choice:
                session.select(choice)
            else:
                self.tell("Say Codex or Claude Code.")
            return
        target = session.fleet.get(agent) if isinstance(agent, int) else None
        if session.requests:
            request = session.requests[0]
            yes_or_no = approval_reply(text)
            if yes_or_no is None:
                yes_or_no = consent.plain_reply(text)
            question = isinstance(request, Questions)
            # A new request for Jarvis or an agent is not an answer to the one that waits.
            if yes_or_no is None and not question and session.is_fleet and self.route(text):
                return
            if target and target.id != request.owner and yes_or_no is None and not question:
                session.dispatch(target, text, voice=True)
            elif question:
                session.answer(text)
            elif mac_only(request):
                if yes_or_no is False:
                    session.decide(False)
                else:
                    self.tell(NOT_HERE)
                    self.voice.say(NOT_HERE)
            else:
                session.hear_approval(f"Jarvis, {text}")
            return
        if target and target is not session.fleet.primary:
            session.dispatch(target, text, voice=True)
        elif session.is_fleet and self.route(text):
            return
        elif session.mind.proposal and approval_reply(text) is not None:
            session.mind.answer(approval_reply(text))
        else:
            session.dispatch(session.fleet.primary, text, voice=True)

    def route(self, text):
        self.answering = True
        try:
            return commands.route(self.session, text, voice=True)
        finally:
            self.answering = False

    def answer(self, number, allow, text=None):
        """A tap on a waiting request. It names the request, so that a newer one is never answered by mistake."""
        session = self.session
        request = session.requests[0] if session.requests else None
        if not request or getattr(request, "phone_id", None) != number:
            self.tell("That is no longer waiting.")
            return
        self.away = True
        if isinstance(request, Questions):
            if isinstance(text, str) and text.strip():
                session.answer(text.strip())
            elif allow is False:
                session.decide(False)
        elif allow is False:
            session.decide(False)
        elif allow is True:
            if mac_only(request):
                self.tell(NOT_HERE)
                return
            session.decide(True)
            if session.requests and session.requests[0] is request:
                self.tell(session.approval_feedback or "Check it, then approve.")
        self.refresh()

    # What the phone hears and sees ----------------------------------------------

    def speaks(self, text, prompt=False):
        """Send what Jarvis is saying to the phone. True when the Mac should not say it as well."""
        if not self.connected or not text:
            return False
        line = clip(plain(text) or text, SPOKEN)
        if self.session.requests and not prompt and not self.answering:
            self.held.append(line)  # One thing at a time: the request first.
        else:
            self.voice.say(line)
        return self.away

    def hush(self):
        """Stop the phone part way through a question that has just been answered."""
        if self.connected:
            self.voice.hush()
            self.send({"type": "hush"})

    def deliver_speech(self, text, sound):
        self.later(lambda: self.send({"type": "speech", "text": text,
                                      "audio": base64.b64encode(sound).decode()}))

    def update(self):
        if not self.connected:
            return
        while self.held and not self.session.requests:
            self.voice.say(self.held.popleft())
        now = time.monotonic()
        if now - self.sampled_at >= SAMPLE:
            self.sampled_at = now
            running = {agent.id: process_of(agent) for agent in self.session.fleet.visible()}

            def sample():
                table = processes()
                self.used = {key: usage_of(table, pid) for key, pid in running.items() if pid}

            self.session.in_background(sample)
        if now - self.sent_at < REFRESH:
            return
        self.sent_at = now
        state = self.snapshot()
        encoded = json.dumps(state, ensure_ascii=False, sort_keys=True)
        if encoded != self.sent:
            self.sent = encoded
            self.send(state)

    def state_of(self, agent):
        if any(request.owner == agent.id for request in self.session.requests):
            return "waiting"
        if agent.busy:
            return "working"
        if agent.failed:
            return "offline"
        return "ready" if agent.ready else "starting"

    def agent_view(self, agent, *, detail):
        session = self.session
        primary = agent.id == session.fleet.primary_id
        count = session.ledger.counts.get(agent.id) or Count(agent.label, agent.engine_key)
        job = session.progress.jobs.get(agent.id)
        cpu, memory = self.used.get(agent.id, (0, 0))
        view = {
            "id": agent.id, "name": agent.label, "primary": primary, "engine": agent.engine_key or "",
            "state": self.state_of(agent), "workspace": agent.workspace or agent.cwd.name,
            "folder": str(agent.cwd).replace(str(Path.home()), "~"), "task": clip(agent.task, 600),
            "context": agent.context, "limit": session.compact_at(agent.role),
            "fresh": count.fresh, "cached": count.cached, "output": count.output, "compactions": count.compactions,
            "cpu": cpu, "memory": memory,
        }
        if job:
            view["doing"] = session.progress.doing(job)
            view["elapsed"] = int(time.monotonic() - job.started)
            usual = session.progress.usual(job.workspace, job.kind)
            if usual:
                view["usual"] = int(usual)
        if detail:
            view["activity"] = [clip(item, 200) for item in agent.activity]
            notes = [[role, clip(text, 1500)] for role, text in list(agent.notes)[-24:]]
            if agent.partial:
                notes.append([agent.label, clip(agent.partial[-1500:], 1500)])
            view["notes"] = notes
        return view

    def request_view(self, request):
        if not getattr(request, "phone_id", None):
            request.phone_id = next(self.numbers)
        owner = self.session.fleet.get(request.owner)
        view = {"id": request.phone_id, "agent": owner.label if owner else "Jarvis",
                "mac_only": mac_only(request)}
        if isinstance(request, Questions):
            question = request.current
            view.update(kind="question", title=clip(question.get("question", ""), 600), details="",
                        options=[str(option.get("label", "")) for option in question.get("options") or []])
        else:
            view.update(kind="approval", title=clip(request.title, 300), details=clip(request.details, 2000),
                        options=[])
        return view

    def snapshot(self):
        session = self.session
        agents = [self.agent_view(agent, detail=agent.id in {session.fleet.primary_id, self.watching})
                  for agent in session.fleet.visible()]
        waiting = list(session.requests)
        return {"type": "state", "mode": session.mode, "agents": agents,
                # One at a time, as on the Mac. The rest are only named.
                "requests": [self.request_view(request) for request in waiting[:1]],
                "later": [session.asker_name(request) for request in waiting[1:]],
                "feedback": session.approval_feedback}

    # Pairing -------------------------------------------------------------------

    def close_code(self):
        process, self.code = self.code, None
        if process and process.poll() is None:
            process.terminate()

    def show_code(self, payload):
        """A window with the code, which is never written to disk or into the conversation."""
        binary = mac.helper(CODE_SOURCE, "JarvisPairCode")
        self.close_code()
        self.code = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, text=True)
        self.code.stdin.write(json.dumps(payload))
        self.code.stdin.close()

    def command(self, argument):
        """/phone, /phone pair and /phone forget."""
        session = self.session
        home = Path(session.saved_to) if session.saved_to else None
        if not home:
            session.log("System", "The iPhone link is not available in the demo.")
        elif argument == "pair":
            session.log("System", "Making a pairing code…")

            def work():
                address, name = tailscale_address(), local_name()
                hosts = [host for host in (f"{name}.local" if name else "", address) if host]  # Nearest first.
                if not hosts:
                    self.later(lambda: session.log("System", "I couldn't find an address for this Mac."))
                    return
                try:
                    payload = pair(home, hosts, name or "Mac")
                    self.show_code(payload)
                except (OSError, mac.MacError) as error:
                    self.later(lambda error=error: session.log("System", f"Could not pair: {error}"))
                    return
                away = "" if address else (" Tailscale is not running, so the phone will only reach this Mac "
                                           "on the same Wi-Fi.")
                self.later(lambda: session.log(
                    "System", "Scan the code in the window with the Jarvis app. It gives whoever scans it "
                              "control of Jarvis, so close it afterwards." + away))

            session.in_background(work)
        elif argument == "forget":
            self.close_code()
            session.log("System", "Your iPhone is forgotten and cut off." if forget(home)
                        else "No iPhone is paired.")
        elif not argument:
            if not pairing_file(home).is_file():
                session.log("Jarvis", "No iPhone is paired. Use /phone pair.")
            else:
                session.log("Jarvis", "Your iPhone is connected." if self.connected
                            else "An iPhone is paired and not connected. /phone forget removes it.")
        else:
            session.log("System", "Use /phone, /phone pair or /phone forget.")
