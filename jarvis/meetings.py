"""A heads-up before a meeting, read from the Mac's own calendar: no tokens, and nothing is sent anywhere.

Off until you ask for it, because macOS has to be asked for your calendar. Titles come from invitations
other people write, so they are only ever said and shown, never handed to a model.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import vault

ROOT = Path(__file__).resolve().parent.parent
LOOK_EVERY = 60  # Seconds between readings of the calendar.
LEAD_MINUTES = 5
# Words of a title that say nothing about what the meeting is about.
PLAIN = set("meeting call sync standup catch chat weekly daily monthly review update quick team one check session your".split())


def build():
    """The calendar helper as an app bundle, compiled when it is missing or out of date."""
    source, info = ROOT / "native" / "calendar" / "Calendar.swift", ROOT / "native" / "calendar" / "Info.plist"
    app = ROOT / ".build" / "JarvisCalendar.app"
    binary = app / "Contents" / "MacOS" / "JarvisCalendar"
    if binary.is_file() and binary.stat().st_mtime >= max(source.stat().st_mtime, info.stat().st_mtime):
        return app
    binary.parent.mkdir(parents=True, exist_ok=True)
    staging = ROOT / ".build" / f"JarvisCalendar.{os.getpid()}"
    try:
        _run(["/usr/bin/swiftc", "-O", "-module-cache-path", str(ROOT / ".build" / "modules"),
              str(source), "-o", str(staging)], 120)
        shutil.copyfile(info, app / "Contents" / "Info.plist")
        staging.replace(binary)
        try:
            _run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], 60)
        except OSError:
            binary.unlink()  # Unsigned, it must be built again.
            raise
    finally:
        if staging.exists():
            staging.unlink()
    return app


def _run(command, timeout):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise OSError(f"{Path(command[0]).name} took too long.") from error
    if result.returncode:
        raise OSError(result.stderr.strip() or f"{Path(command[0]).name} failed.")


def read(ask=False):
    """{"access": ..., "events": [...]} from the helper. With `ask`, macOS may put up its question."""
    app = build()
    with tempfile.TemporaryDirectory(prefix="jarvis-calendar-") as folder:
        output = Path(folder) / "events.json"
        _run(["/usr/bin/open", "-W", "-n", "-g", str(app), "--args", str(output), *(["--ask"] if ask else [])],
             130 if ask else 40)
        try:
            return json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise OSError("The calendar helper returned nothing.") from error


def spoken_title(title):
    """A title as it is safe to say: one short line that does not call Jarvis by name."""
    title = re.sub(r"\bjarvis\b", "", str(title), flags=re.I)
    title = " ".join("".join(mark if mark.isprintable() else " " for mark in title).split())
    return title[:80].rstrip(" .,:;-") or "Your meeting"


class Meetings:
    def __init__(self, session, reader=read):
        self.session = session
        self.read = reader
        self.events = []
        self.looked = float("-inf")
        self.looking = False
        self.warned = set()  # (title, start) of meetings already dealt with.
        self.due = []  # Heads-ups waiting for a moment to be said.
        self.complained = False

    def settings(self):
        return self.session.config.read("config.json", {})

    def wanted(self):
        return self.settings().get("meeting_warnings") is True and not self.session.args.demo

    def lead(self):
        value = self.settings().get("meeting_warning_minutes")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 1 <= value <= 60:
            return value
        return LEAD_MINUTES

    def turn(self, on, *, say):
        """Turn warnings on or off. `say` shows and speaks the answer."""
        self.session.config.write("config.json", {**self.settings(), "meeting_warnings": on})
        self.complained = False
        if not on:
            self.events, self.due = [], []
            say("I'll stop warning you about meetings.")
            return
        say("Checking your calendar.")
        self.look(ask=True, say=say)

    def look(self, *, ask=False, say=None):
        self.looking, self.looked = True, time.monotonic()
        read = self.read

        def run():
            try:
                found, problem = read(ask), ""
            except OSError as error:
                found, problem = None, str(error)
            self.session.events.put(("later", None, "call", lambda: self.seen(found, problem, say)))

        self.session.in_background(run)

    def seen(self, found, problem, say):
        self.looking = False
        if not self.wanted():  # Turned off while it was looking.
            return
        if found and found.get("access") == "granted":
            self.events, self.complained = list(found.get("events") or []), False
            if say:
                minutes = f"{self.lead():g}"
                say(f"I'll warn you {minutes} minute{'' if minutes == '1' else 's'} before each meeting.")
            return
        if problem:
            why = f"I couldn't read your calendar: {problem}"
        else:
            why = ("I can't read your calendar. Allow Jarvis Calendar under Privacy and Security, Calendars, "
                   "in System Settings, then say “warn me before meetings” again.")
        if say:
            say(why)
        elif not self.complained:  # Once, not every minute.
            self.session.log("Jarvis", why)
            self.session.announce(why)
        self.complained = True

    def update(self):
        if not self.wanted():
            return
        if not self.looking and time.monotonic() - self.looked >= LOOK_EVERY:
            self.look()
        now, lead = time.time(), self.lead() * 60
        for event in self.events:
            start = event.get("start")
            if event.get("allDay") or event.get("off") or not isinstance(start, (int, float)):
                continue
            key = (str(event.get("title", "")).casefold(), int(start))
            if key not in self.warned and -60 < start - now <= lead:
                self.warned.add(key)
                self.due.append((spoken_title(event.get("title", "")), start))
        if self.due:
            self.deliver()

    def waiting(self):
        """Who is still waiting for your answer, as a sentence."""
        names = []
        for request in self.session.requests:
            agent = self.session.fleet.get(request.owner)
            name = agent.label if agent and agent.role == "worker" else "I"
            if name not in names:
                names.append(name)
        if not names:
            return ""
        if names == ["I"]:
            return " I'm still waiting on you."
        names.sort(key=lambda name: name == "I")  # “Atlas and I”
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f" {listed} {'is' if len(names) == 1 else 'are'} still waiting on you."

    def known(self, title):
        """What long-term memory has on what the meeting is about. It is looked up here and only shown, so the title
        still goes to no model."""
        about = " ".join(word for word in vault.terms(title) if word not in PLAIN and not word.isdigit())
        return self.session.recollect(about, 1300, limit=3)[0] if about else ""

    def deliver(self):
        session = self.session
        quiet = session.mind.hushed()
        if not quiet and not session.mic_in_use and session.busy_hearing():
            return  # In a moment.
        title, start = self.due.pop(0)
        minutes = round((start - time.time()) / 60)
        if minutes < -1:  # Held so long that it is old news.
            return
        when = "is starting now" if minutes <= 0 else f"starts in {minutes} minute{'' if minutes == 1 else 's'}"
        line = f"{title} {when}.{self.waiting()}"
        session.log("Jarvis", line)
        known = self.known(title)
        if known:
            session.log("Jarvis", f"From memory, for {title}:\n{known}")
        if quiet:
            return
        session.notice("A meeting starts soon.")  # No title: this can show on a locked screen.
        if not session.mic_in_use:  # In a call, nothing is said aloud.
            session.heads_up(line)
