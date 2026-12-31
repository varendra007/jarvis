"""The paired iPhone: pairing, what it is shown, and what it says.

The phone is either the web app (web/), which Jarvis Wake serves and Tailscale puts in front of your own devices,
or the iPhone app (ios/). Either way Jarvis Wake holds the connection and passes messages here over a socket in
the Jarvis home folder. What the phone says goes the way speech does, never the way typing does:
it runs no slash command and allows nothing that has to be approved at the Mac.
"""

import base64
import hashlib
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

from . import commands, consent, mac, push
from .audio import ROOT, whisper_config
from .screensaver import ASK as MUSIC_QUESTION
from .engines import Approval, Questions
from .speech import plain
from .usage import Count

PORT = 47620  # The iPhone app's link.
WEB_PORT = 47621  # The web app's page, on this Mac's loopback address only.
HTTPS_PORT = 8443  # Where Tailscale offers that page to your own devices.
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # No 0, O, 1 or I, which are easily mistaken when typed.
CODE_TIME = 300  # Seconds a pairing code works for.
CERTIFICATES = "https://login.tailscale.com/admin/dns"
CODE_SOURCE = ROOT / "native" / "phone" / "PairCode.swift"
WAKE_APP = "/Applications/Jarvis Wake.app/Contents/MacOS/JarvisWake"
REFRESH = 0.7  # Seconds between snapshots.
SAMPLE = 3.0  # Seconds between readings of what the agents' processes use.
SPOKEN = 900  # Characters of one reply read out on the phone.
NEEDS_TAP = "That one needs a tap. Press Allow or Decline on your phone."
DECLINE_ONLY = "That one can only be declined."
SURE = 0.72  # Below this, what was heard is shown on the phone to be checked before anything is done.
LONGEST = 6_000_000  # Bytes of one recording, about three minutes.
RECORDING = 135.0  # Seconds to wait for a recording to arrive; the apps stop one at 120.


def pairing_file(home):
    return home / "phone.json"


def tailscale_program():
    return shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def tailscale(*arguments, timeout=10):
    return mac.run([tailscale_program(), *arguments], timeout=timeout)


def tailscale_address():
    try:
        found = tailscale("ip", "-4", timeout=5).split()
    except (mac.MacError, OSError):
        return ""
    return found[0] if found else ""


def tailscale_json(*arguments):
    try:
        value = json.loads(tailscale(*arguments, "--json") or "{}")
    except (mac.MacError, OSError, ValueError) as error:
        raise mac.MacError(f"Tailscale did not answer: {error}") from None
    return value if isinstance(value, dict) else {}


def served(https=HTTPS_PORT):
    """What Tailscale already offers on our port, as the addresses it passes on to, and whether that is public."""
    config = tailscale_json("serve", "status")
    targets = [handler.get("Proxy") or handler.get("Path") or "text"
               for address, site in (config.get("Web") or {}).items() if address.endswith(f":{https}")
               for handler in (site.get("Handlers") or {}).values()]
    if not targets and str(https) in (config.get("TCP") or {}):
        targets = ["something"]
    public = any(on for address, on in (config.get("AllowFunnel") or {}).items() if address.endswith(f":{https}"))
    return targets, public


def publish(port=WEB_PORT, https=HTTPS_PORT, again="/phone pair"):
    """Have Tailscale offer the page to your own devices, over HTTPS. Returns the address to open."""
    status = tailscale_json("status")
    name = str((status.get("Self") or {}).get("DNSName", "")).rstrip(".")
    if status.get("BackendState") != "Running" or not name:
        raise mac.MacError(f"Tailscale is not running on this Mac. Turn it on, then {again} again.")
    if not status.get("CertDomains"):
        raise mac.MacError(f"Turn on HTTPS certificates in Tailscale's admin console, {CERTIFICATES}, then "
                           f"{again} again. This Mac's Tailscale name, {name}, then appears in a public log, so rename "
                           "the Mac there first if you would rather it did not.")
    ours = f"http://127.0.0.1:{port}"
    targets, public = served(https)
    if public:
        raise mac.MacError(f"Tailscale Funnel is open on port {https}, which is the whole internet. "
                           f"Turn it off (tailscale funnel --https={https} off), then {again} again.")
    if any(target != ours for target in targets):
        raise mac.MacError(f"Tailscale is already serving something else on port {https}.")
    if not targets:
        tailscale("serve", "--bg", f"--https={https}", ours, timeout=30)
    return f"https://{name}:{https}"


def unpublish(port=WEB_PORT, https=HTTPS_PORT):
    """Take the page down, and nothing else that Tailscale serves."""
    with suppress(mac.MacError, OSError):
        targets, _public = served(https)
        if targets == [f"http://127.0.0.1:{port}"]:
            tailscale("serve", f"--https={https}", "off", timeout=30)


def local_name():
    try:
        return mac.run(["/usr/sbin/scutil", "--get", "LocalHostName"], timeout=5).strip()
    except (mac.MacError, OSError):
        return ""


def device_file(home):
    return home / "phone-device.json"  # The web app's public key, written by Jarvis Wake.


def save(home, value):
    """Replace the pairing, which cuts off any phone paired before."""
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with suppress(FileNotFoundError):
        device_file(home).unlink()
    push.unsubscribe(home)  # The phone paired before is told nothing more.
    path = pairing_file(home)
    staging = path.with_suffix(".new")
    with suppress(FileNotFoundError):
        staging.unlink()
    with os.fdopen(os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        json.dump(value, file)
    staging.replace(path)


def pair(home, hosts, name, *, local=False):
    """Make a new key for the iPhone app. Returns what the app needs.

    ``local`` lets this Mac connect, which only the iPhone Simulator needs.
    """
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    save(home, {"key": key, "port": PORT, **({"local": True} if local else {})})
    return {"hosts": hosts, "port": PORT, "key": key, "name": name}


def pair_web(home, origin, name):
    """Make a one-time code for the web app served at ``origin``. Returns the code, to be typed on the phone.

    Only a salted hash of it is kept. The phone answers with a public key, so nothing secret stays on the Mac.
    """
    code = "".join(secrets.choice(LETTERS) for _ in range(8))
    salt = secrets.token_bytes(16)
    save(home, {"kind": "web", "port": WEB_PORT, "origin": origin, "name": name,
                "salt": base64.b64encode(salt).decode(),
                "code": base64.b64encode(hashlib.sha256(salt + code.encode()).digest()).decode(),
                "expires": time.time() + CODE_TIME})
    return f"{code[:4]}-{code[4:]}"


def pairing_kind(home):
    """"web", "app" or "" when no phone is paired."""
    try:
        value = json.loads(pairing_file(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return "web" if isinstance(value, dict) and value.get("kind") == "web" else "app"


def forget(home):
    """True when there was a phone to forget."""
    kind = pairing_kind(home)
    push.unsubscribe(home)
    for path in (pairing_file(home), device_file(home)):
        with suppress(FileNotFoundError):
            path.unlink()
    if kind == "web":
        unpublish()
    return bool(kind)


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


def warning(request):
    """What allowing this puts at stake. On the phone such a request takes a tap: a word heard by mistake
    must not do it. "" when a spoken yes will do."""
    if not isinstance(request, Approval):
        return ""
    if isinstance(request.key, tuple) and request.key[:1] == ("hands",):
        return "This gives Jarvis your Mac's keyboard and mouse. Say “stop” to take them back."
    if request.destructive:
        return "This can destroy work, or do something that cannot be undone."
    return ""


def number_of(message):
    """The number a phone gave one of its recordings, if it gave one."""
    number = message.get("id")
    return number if isinstance(number, int) else None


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


def as_said(text):
    """``text`` as the phone reads it out."""
    return clip(plain(text) or text, SPOKEN)


def combined(question, choices, own):
    """The answer made of the choices tapped and what you wrote, or None when it cannot be one."""
    labels = [str(option.get("label", "")) for option in question.get("options") or []]
    several = bool(question.get("multiSelect"))
    if any(choice not in labels for choice in choices) or (len(choices) > 1 and not several):
        return None
    picked = [label for label in labels if label in choices]
    if own.strip():
        picked.append(own.strip())
    if several or len(picked) > 1:
        return picked
    return picked[0] if picked else ""


def includes(subjects, subject):
    return bool(subject) and any(kept[0] is subject[0] and kept[1] == subject[1] for kept in subjects)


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
        self.held = deque(maxlen=100)  # Remarks that wait until nothing is waiting on you.
        self.lines = deque(maxlen=100)  # (words, a question, a progress note) the phone has still to say.
        self.saying = None  # (number, words, a question, when to stop waiting) while it says one.
        self.said = itertools.count(1)
        self.asking_now = None  # What a yes to the line being said would agree to.
        self.played = deque(maxlen=20)  # What the phone has played to the end that asked for a yes.
        self.recordings = {}  # Number of one under way: (what had been played when it began, when to give up).
        self.reading = 0  # Recordings being turned into words.
        self.saying_note = False
        self.got = deque(maxlen=200)  # Keys of what has arrived: the phone sends again what it is not sure of.
        self.unsure = None  # (words, what had been played) while the phone asks whether it heard right.
        self.repeated = deque(maxlen=20)  # What has been read once more because a yes came too early.
        self.answering = False  # A reply to what you just asked is never held back.
        # Never the same after a restart, so a draft or a late tap on the phone cannot land on a new question.
        self.numbers = itertools.count(1 + secrets.randbits(48))
        self.voice = Voice(lambda: session.args.voice, self.deliver_speech)
        self.trusted = is_wake
        self.code = None  # The window showing the pairing code.
        self.push_key = ""  # What the web app subscribes to notifications with.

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

    def drop(self, *, ask_on_mac=True):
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
        self.forget_lines(ask_on_mac)

    def forget_lines(self, ask_on_mac=True):
        """The phone has gone. A question it had not finished asking is asked on the Mac, where you are."""
        session = self.session
        asking = any(line[1] for line in self.lines) or bool(self.saying and self.saying[2])
        self.missed([job[0] for job in self.lines] + ([self.saying[1]] if self.saying else []))
        if self.saying or self.hearing:
            session.breathe()  # It, or you, had only just been talking.
        self.held.clear()
        self.lines.clear()
        self.played.clear()
        self.saying = self.unsure = None
        self.recordings = {}
        self.reading = 0
        self.voice.hush()
        session.capture()
        if ask_on_mac and asking and session.requests:
            session.say_question(session.question_line)

    def close(self):
        self.drop(ask_on_mac=False)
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
                self.session.hand_to_phone()
                self.make_push_key()
            elif was and not self.connected:
                self.forget_lines()
            return
        if not self.connected:
            return
        key = message.get("key")
        if isinstance(key, str) and key:
            self.send({"type": "got", "key": key[:64]})
            if key in self.got:
                return
            self.got.append(key)
        if kind == "say":
            self.say(str(message.get("text", "")), message.get("agent"))
        elif kind == "recording":
            if number_of(message) is not None:  # An older app gives none, and no yes of its is taken.
                self.listen(number_of(message))
        elif kind in ("audio", "recorded"):  # "recorded": it came to nothing, so there is nothing to read.
            heard = self.listened(number_of(message))
            if kind == "audio":
                self.hear(message.get("data"), message.get("agent"), heard)
        elif kind == "answer":
            self.answer(message.get("request"), message.get("allow"), message.get("text"), message.get("choices"))
        elif kind == "watch":
            agent = message.get("agent")
            self.watching = agent if isinstance(agent, int) else None
            self.refresh()
        elif kind == "hush":
            self.barge_in()
        elif kind == "push":  # Where the web app's notifications go.
            if self.home and not push.subscribe(self.home, message.get("endpoint")):
                self.session.log("System", "Your phone's notification address was not one I will send to.")
        elif kind == "spoken":  # The phone has finished saying one.
            if self.saying and message.get("id") == self.saying[0]:
                _number, line, question, _deadline = self.saying
                ended = message.get("ended") is True  # Not said where it was skipped or could not be played.
                self.saying = None
                self.session.breathe()
                self.finished(line, ended)
                self.next_line()
                self.session.phone_said(line, question, ended)

    def make_push_key(self):
        home = self.home
        if not home or self.push_key or pairing_kind(home) != "web":
            return

        def make():
            try:
                key = push.public_key(home)
            except (push.PushError, OSError) as error:
                self.later(lambda error=error: self.session.log("System", f"No phone notifications: {error}"))
                return
            self.later(lambda: setattr(self, "push_key", key))

        self.session.in_background(make)

    def nudge(self):
        """Something waits for you. With the app closed on the phone, have it buzz."""
        home = self.home
        if not home or self.connected or not push.subscription(home):
            return

        def send():
            try:
                push.send(home)
            except (push.PushError, OSError) as error:
                self.later(lambda error=error: self.session.log("System", f"Your phone was not notified: {error}"))

        self.session.in_background(send)

    @property
    def hearing(self):
        """Whether you are talking into the phone, or what you said is still being made out."""
        now = time.monotonic()
        return bool(self.reading) or any(until > now for _heard, until in self.recordings.values())

    def listen(self, number):
        """You have begun to talk. A yes can only be to what you had heard by now, and what you have not
        heard waits until you have finished."""
        now = time.monotonic()
        self.recordings = {key: value for key, value in self.recordings.items() if value[1] > now}
        self.recordings[number] = (tuple(self.played), now + RECORDING)
        news = [line for line, question, note in self.lines if not question and not note]
        self.lines = deque((job for job in self.lines if job[1]), maxlen=self.lines.maxlen)
        if self.saying:  # Sent, but not started there.
            _number, line, question, _deadline = self.saying
            self.cut()
            if question:
                self.lines.appendleft((line, True, False))
            elif not self.saying_note:
                news.insert(0, line)
        self.held.extendleft(reversed(news))

    def listened(self, number):
        """You have finished. Returns what had been played when you began, if that is known."""
        recording = self.recordings.pop(number, None)
        self.session.breathe()
        return recording[0] if recording else ()

    def original(self, line):
        """The session's own words for a line that asks for a yes, or None."""
        session = self.session
        offer = (session.mind.proposal or {}).get("line")
        for text in (session.question_line, offer, MUSIC_QUESTION):
            if text and as_said(text) == line:
                return text
        return None

    def missed(self, lines):
        """These were not heard to the end, so nothing they asked can be agreed to by voice."""
        self.session.unheard.update(filter(None, map(self.original, lines)))

    def finished(self, line, ended):
        """Note whether ``line`` was played to the end."""
        if not ended:
            self.missed([line])
        else:
            self.session.unheard.discard(self.original(line))
            if self.asking_now:
                self.played.append(self.asking_now)
        self.asking_now = None

    def awaited(self):
        """What a yes would agree to now: a request (and which of its questions), or else an offer."""
        session = self.session
        if session.requests:
            request = session.requests[0]
            return request, len(request.answers) if isinstance(request, Questions) else 0
        return (session.mind.proposal, 0) if session.mind.proposal else None

    def ask_again(self, subject, line):
        """A spoken yes to something you may not have heard: say so, and read it once more."""
        self.tell("That question had not played to the end, so your answer was not taken.")
        if not includes(self.repeated, subject):
            self.repeated.append(subject)
            self.queue(as_said(line), question=bool(self.session.requests))

    def refresh(self):
        """Send the next snapshot at once, changed or not."""
        self.sent, self.sent_at = "", float("-inf")

    def tell(self, text):
        self.send({"type": "notice", "text": text})

    def alert(self, text):
        """Something you asked to be told: the page also posts it as a notification."""
        self.send({"type": "notice", "text": text, "alert": True})

    def hear(self, data, agent=None, heard=()):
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
        self.barge_in()
        self.session.stop_speech(clear=True)
        self.reading += 1
        names = "Jarvis, " + self.session.vocabulary()

        def work():
            text, confidence = "", 0.0

            def done():
                if connection is not self.connection:  # The phone went while this was being read.
                    return
                self.reading -= 1
                sure = confidence >= SURE
                self.unsure = None if sure else (text, heard)
                self.send({"type": "heard", "text": text, "sure": sure, "agent": agent})
                if text and sure:
                    self.say(text, agent, heard)

            try:
                text, confidence = transcribe(sound, names, config)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            finally:  # Whatever happened, Jarvis must not go on waiting for it.
                self.later(done)

        self.session.in_background(work)

    def say(self, text, agent=None, heard=None):
        with self.session.heardlog.taking(text, "iPhone", addressed=True):
            self.take(text, agent, heard)

    def take(self, text, agent=None, heard=None):
        """What was said on the phone. Tapping to talk there is as good as saying Jarvis's name, except to allow
        what leaves your Mac: that takes the name said aloud, or a tap."""
        from .session import CANCEL, ENGINE_PREFIX, HALT, STOP, WAKE, approval_reply, as_jarvis, engine_choice, for_a_question, words
        session = self.session
        if heard is None:  # Words you were asked to check go by what you had heard when you spoke them.
            checked, self.unsure = self.unsure, None
            heard = checked[1] if checked and checked[0] == text else tuple(self.played)
        text = as_jarvis(text.strip())
        own = session.dictated(text)  # “Jarvis, answer …”, noted before the name is taken off.
        wake = WAKE.match(text)
        named = bool(wake) or consent.addressed(text) is not None  # Said aloud, not implied by the tap.
        if wake:
            text = text[wake.end():].strip() or text
        text = consent.addressed(text) or text  # You tapped to talk to Jarvis, so naming it adds nothing.
        if not text:
            return
        if text.startswith("/"):
            self.tell("Commands that start with / are typed at the Mac.")
            return
        self.away = True
        # What has not been said yet cannot be what you are agreeing to.
        unasked = any(line[1] for line in self.lines)
        proposal = session.mind.proposal
        unoffered = bool(proposal) and any(line[0] == proposal.get("line") for line in self.lines)
        session.screensaver.engaged()
        session.stop_speech(clear=True)
        self.barge_in()
        normalized = words(text)
        bare = ENGINE_PREFIX.sub("", normalized) if normalized.startswith("jarvis ") else normalized
        if normalized in commands.STOP_ALL or f"jarvis {normalized}" in commands.STOP_ALL:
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
        if session.hands.granted and not session.requests and not session.chat.active and HALT.search(normalized):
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
            elif own is None and session.aside(text) and session.take_aside(text):
                return
            # What you had not heard cannot be what you were answering, so it is for Jarvis.
            elif own is None and yes_or_no is None and (unasked or not includes(heard, self.awaited())) \
                    and session.take_aside(text):
                return
            elif unasked and yes_or_no is not False:
                self.tell("Let me ask you this first.")
                return  # It is read to you next.
            elif not question and (warning(request) or not request.can_allow):
                if yes_or_no is False:
                    session.decide(False)
                else:
                    words_ = NEEDS_TAP if request.can_allow else DECLINE_ONLY
                    # More than a yes, about a question you have heard: it goes with your answer.
                    rest = for_a_question(text)
                    kept = (yes_or_no is None and includes(heard, self.awaited())
                            and (session.set_aside(request, text) if rest is None
                                 else session.set_aside_rest(request, rest)))
                    self.tell(f"{words_} I’ll pass on what you said." if kept else words_)
                    self.queue(words_, question=True)
            elif (question or yes_or_no is not False) and not includes(heard, self.awaited()):
                self.ask_again(self.awaited(), session.question_line)
            elif question:
                session.answer(own or text, literal=own is not None)
            else:
                session.hear_approval(f"Jarvis, {text}", by_name=named)
            return
        if target and target is not session.fleet.primary:
            session.dispatch(target, text, voice=True)
        elif session.is_fleet and self.route(text):
            return
        elif session.mind.proposal and not unoffered and approval_reply(text) is not None:
            if approval_reply(text) and not includes(heard, self.awaited()):
                self.ask_again(self.awaited(), session.mind.proposal["line"])
            else:
                session.mind.answer(approval_reply(text))
        else:
            session.dispatch(session.fleet.primary, text, voice=True)

    def route(self, text):
        self.answering = True
        try:
            return commands.route(self.session, text, voice=True)
        finally:
            self.answering = False

    def answer(self, number, allow, text=None, choices=None):
        """A tap on a waiting request. It names the request, so that a newer one is never answered by mistake."""
        session = self.session
        request = session.requests[0] if session.requests else None
        # Each question of a set has its own number, so a late tap never answers the one after it.
        shown = getattr(request, "phone_id", None)  # None until the phone has been shown it.
        if shown is None or shown != number or request.phone_step != self.awaited()[1]:
            self.tell("That is no longer waiting.")
            return
        self.away = True
        if isinstance(request, Questions):
            if isinstance(choices, list):  # Choices and your own words, sent apart and kept that way.
                value = combined(request.current, choices, text if isinstance(text, str) else "")
                if value is None:
                    self.tell("That is not one of the choices.")
                else:
                    session.answered(value)
            elif isinstance(text, str) and text.strip():
                session.answer(text.strip())
            elif allow is False:
                session.decide(False)
        elif allow is False:
            session.decide(False)
        elif allow is True:
            if not request.can_allow:
                self.tell(DECLINE_ONLY)
                return
            at_stake = warning(request)
            session.decide(True, written=True)  # A tap is as deliberate as a key press.
            if session.requests and session.requests[0] is request:
                self.tell(session.approval_feedback or "Check it, then approve.")
            elif at_stake:
                session.log("System", f"Allowed from your iPhone · {request.title}")
        self.refresh()

    # What the phone hears and sees ----------------------------------------------

    def speaks(self, text, prompt=False, note=False):
        """Send what Jarvis is saying to the phone. True while the app is open there: the Mac stays quiet."""
        if not self.connected:
            return False
        if not text:  # A sound of the Mac's own, such as the one that says it is listening.
            return True
        line = as_said(text)
        if not prompt and (self.session.requests and not self.answering or self.hearing and not note):
            self.held.append(line)  # One thing at a time: you, or the request, first.
        else:
            self.queue(line, question=prompt, note=note)
        return True

    @property
    def talking(self):
        return bool(self.saying or self.lines)

    def queue(self, line, *, question=False, note=False):
        """Say ``line`` on the phone after what it is saying now. Nothing Jarvis says cuts off anything
        else it is saying; a question goes to the head of the line."""
        if note:
            self.drop_notes()  # Only the newest progress note is worth hearing.
        if question:
            # News that has not started waits until you have decided. An older question is no longer the one.
            self.held.extend(words_ for words_, asked, progress in self.lines if not asked and not progress)
            self.lines = deque([(line, True, False)], maxlen=self.lines.maxlen)
            if self.saying and self.saying[2]:
                self.cut()
        else:
            self.lines.append((line, False, note))
        self.next_line()

    def next_line(self):
        speaking = self.session.playing and self.session.playing[1]  # The Mac, part way through a sentence.
        if self.saying or not self.lines or speaking or self.hearing or not self.session.my_turn():
            return
        line, question, self.saying_note = self.lines.popleft()
        session = self.session
        asks = session.question_line if session.requests else (session.mind.proposal or {}).get("line")
        self.asking_now = self.awaited() if asks and line == as_said(asks) else None
        # A lost "spoken" must not silence Jarvis for good, so this waits far longer than the words take.
        self.saying = (next(self.said), line, question, time.monotonic() + 15 + len(line) / 10)
        self.session.capture()  # The Mac can hear the phone, so meanwhile it listens only for its name.
        self.voice.say(line)

    def drop_notes(self):
        self.lines = deque((job for job in self.lines if not job[2]), maxlen=self.lines.maxlen)

    def cut(self):
        """Stop the phone part way through what it is saying."""
        self.missed([self.saying[1]])
        self.saying = None
        self.voice.hush()
        self.send({"type": "hush"})
        self.session.breathe()
        self.session.capture()

    def barge_in(self):
        """You spoke, so it stops. A question you have not heard yet is still asked."""
        kept = [job for job in self.lines if job[1] and self.session.requests]
        self.missed([job[0] for job in self.lines if job not in kept])
        self.lines = deque(kept, maxlen=self.lines.maxlen)
        if self.saying:
            self.cut()
        else:
            self.voice.hush()

    def hush(self):
        """A question has just been answered: stop asking it. Anything else carries on."""
        if not self.connected:
            return
        self.lines = deque((job for job in self.lines if not job[1]), maxlen=self.lines.maxlen)
        if self.saying and self.saying[2]:
            self.cut()

    def deliver_speech(self, text, sound):
        def send():
            if self.saying and self.saying[1] == text:  # Not cut off while it was being made.
                self.send({"type": "speech", "id": self.saying[0], "text": text,
                           "audio": base64.b64encode(sound).decode()})

        self.later(send)

    def update(self):
        if not self.connected:
            return
        now = time.monotonic()
        if self.saying and now > self.saying[3]:
            line = self.saying[1]
            self.saying = None
            self.finished(line, False)
            self.session.capture()
        self.next_line()
        if self.held and not self.session.requests and not self.talking and not self.hearing:
            self.queue(self.held.popleft())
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
            view["elapsed"] = int(job.elapsed(time.monotonic()))
            usual = session.progress.usual(job.workspace, job.kind)
            if usual:
                view["usual"] = int(usual)
        if detail:
            view["activity"] = [clip(item, 200) for item in agent.activity]
            kept = list(agent.notes)[-24:]
            # The newest answers come nearly whole; older ones are cut, to spare a mobile connection.
            notes = [[role, clip(text, 4000 if index >= len(kept) - 3 else 1000)]
                     for index, (role, text) in enumerate(kept)]
            if agent.partial:
                notes.append([agent.label, clip(agent.partial[-4000:], 4000)])
            view["notes"] = notes
        return view

    def request_view(self, request):
        step = len(request.answers) if isinstance(request, Questions) else 0
        if not getattr(request, "phone_id", None) or request.phone_step != step:
            request.phone_id, request.phone_step = next(self.numbers), step
        owner = self.session.fleet.get(request.owner)
        # "mac_only" is what older copies of the page and the app go by: they offer no Allow where it is true.
        note = warning(request)
        if not note and getattr(request, "leaving", False):
            note = "This sends something off your Mac. Say “Jarvis, yes” or tap Allow."
        view = {"id": request.phone_id, "agent": owner.label if owner else "Jarvis",
                "mac_only": isinstance(request, Approval) and not request.can_allow, "warning": note}
        if isinstance(request, Questions):
            question = request.current
            view.update(kind="question", title=clip(question.get("question", ""), 600), details="",
                        options=[str(option.get("label", "")) for option in question.get("options") or []],
                        multi=bool(question.get("multiSelect")), custom=True)  # "custom": takes your own words.
        else:
            view.update(kind="approval", title=clip(request.title, 300), details=clip(request.details, 20000),
                        options=[])
        return view

    def snapshot(self):
        session = self.session
        agents = [self.agent_view(agent, detail=agent.id in {session.fleet.primary_id, self.watching})
                  for agent in session.fleet.visible()]
        waiting = list(session.requests)
        if self.hearing and waiting and getattr(waiting[0], "phone_id", None) is None:
            waiting = []  # A new one is not put in front of you while you are talking.
        board = {"line": session.cards.summary(), "cards": session.cards.glance()}
        return {"type": "state", "mode": session.mode, "agents": agents, "board": board,
                # One at a time, as on the Mac. The rest are only named.
                "requests": [self.request_view(request) for request in waiting[:1]],
                "later": [session.asker_name(request) for request in waiting[1:]],
                "feedback": session.approval_feedback, "push_key": self.push_key, "receipts": True}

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
            session.log("System", "Setting up your phone…")
            session.in_background(lambda: self.pair_page(home))
        elif argument == "pair app":
            session.log("System", "Making a pairing code…")
            session.in_background(lambda: self.pair_app(home))
        elif argument == "forget":
            self.close_code()
            session.log("System", "Your iPhone is forgotten and cut off." if forget(home)
                        else "No iPhone is paired.")
        elif not argument:
            kind = pairing_kind(home)
            if not kind:
                session.log("Jarvis", "No iPhone is paired. Use /phone pair.")
            elif self.connected:
                session.log("Jarvis", "Your iPhone is connected.")
            elif kind == "web" and not device_file(home).is_file():
                session.log("Jarvis", "The code has not been typed on a phone yet. /phone pair makes a new one.")
            else:
                session.log("Jarvis", "An iPhone is paired and not connected. /phone forget removes it.")
        else:
            session.log("System", "Use /phone, /phone pair or /phone forget.")

    def pair_page(self, home):
        """Off the main thread: publish the web app and show how to open and pair it."""
        session = self.session
        try:
            origin = publish()
            code = pair_web(home, origin, local_name() or "Mac")
            self.show_code({"url": origin, "code": code})
        except (OSError, mac.MacError) as error:
            self.later(lambda error=error: session.log("System", f"Could not pair: {error}"))
            return
        self.later(lambda: session.log(
            "System", f"On your iPhone, with Tailscale on, scan the code in the window (or open {origin}). Add the "
                      "page to your Home Screen, open it from there and type the code shown in the window. It works "
                      f"once, for {CODE_TIME // 60} minutes."))

    def pair_app(self, home):
        session = self.session
        address, name = tailscale_address(), local_name()
        hosts = [host for host in (f"{name}.local" if name else "", address) if host]  # Nearest first.
        if not hosts:
            self.later(lambda: session.log("System", "I couldn't find an address for this Mac."))
            return
        try:
            self.show_code(pair(home, hosts, name or "Mac"))
        except (OSError, mac.MacError) as error:
            self.later(lambda error=error: session.log("System", f"Could not pair: {error}"))
            return
        away = "" if address else " Tailscale is not running, so the phone will only reach this Mac on the same Wi-Fi."
        self.later(lambda: session.log(
            "System", "Scan the code in the window with the Jarvis app. It gives whoever scans it control of "
                      "Jarvis, so close it afterwards." + away))
