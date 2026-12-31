"""Jarvis's own remarks: when to think, when to speak, and what "yes" refers to."""

import threading
import time
from collections import deque
from datetime import datetime

from .watch import Watcher, think

THINK_EVERY = 300  # Seconds between thoughts, however much happens.
ANSWER_WINDOW = 30  # Seconds after a proposal during which a bare yes or no answers it.


def in_hours(window, now):
    """Whether a time falls inside "22:00-08:00", which may cross midnight."""
    try:
        start, end = (datetime.strptime(part.strip(), "%H:%M").time() for part in window.split("-"))
    except (ValueError, AttributeError):
        return False
    return start <= now < end if start <= end else now >= start or now < end


class Mind:
    def __init__(self, session, thinker=think):
        self.session = session
        self.thinker = thinker
        self.watcher = None
        self.pending = deque(maxlen=20)
        self.thoughts = deque(maxlen=60)
        self.thinking = False
        self.generation = 0  # Raised when what a thought was based on stops being true.
        self.thought_at = float("-inf")
        self.held = None
        self.proposal = None
        self.proposal_until = 0.0
        self.quiet = False
        self.briefed = False

    def start(self):
        session = self.session
        if not session.saved_to or session.args.demo:
            return
        minutes = session.config.read("config.json", {}).get("watch_minutes", 5)
        if not minutes:
            return
        self.watcher = Watcher(lambda: session.workspaces.saved(),
                               lambda news: session.events.put(("watch", None, "news", news)),
                               interval=max(1, minutes) * 60)
        self.watcher.start()

    def close(self):
        if self.watcher:
            self.watcher.close()

    def observe(self, news):
        for item in news:
            self.thoughts.append((datetime.now().strftime("%H:%M"), "noticed: " + item))
            self.pending.append(item)

    def invalidate(self):
        """An approval changed things: drop thoughts and agent news formed before it."""
        self.generation += 1
        self.pending = deque((item for item in self.pending if not item.startswith("agent ")), maxlen=20)
        self.held = None
        self.proposal = None

    def hushed(self):
        window = self.session.config.read("config.json", {}).get("quiet_hours", "")
        return self.quiet or in_hours(window, datetime.now().time())

    def free(self):
        """Whether speaking up now would not talk over anything."""
        session = self.session
        return not (session.requests or session.awaiting() or session.transcribing or session.talking
                    or session.audio_queue or session.review or session.mic_test or session.fleet.primary.busy)

    def update(self):
        now = time.monotonic()
        session = self.session
        if self.proposal:
            if session.talking:
                self.proposal_until = now + ANSWER_WINDOW
            elif now > self.proposal_until:
                self.proposal = None
                session.capture()
        if (self.pending and not self.thinking and now - self.thought_at >= THINK_EVERY
                and session.fleet.primary.role == "brain" and not session.args.demo and not self.hushed()):
            self.think(list(self.pending))
            self.pending.clear()
        if self.held and self.free() and not self.hushed():
            self.deliver(*self.held)
            self.held = None

    def think(self, observations):
        self.thinking = True
        self.thought_at = time.monotonic()
        environment = self.session.engine_environment("claude")
        generation = self.generation

        def run():
            try:
                thought = self.thinker(observations, environment)
            except Exception:  # Whatever went wrong, the next thought must still be possible.
                thought = ("", "")
            self.session.events.put(("thought", None, "result", (generation, thought)))

        threading.Thread(target=run, daemon=True).start()

    def received(self, result):
        self.thinking = False
        generation, thought = result
        remark, action = thought
        if generation == self.generation and (remark or action):
            self.held = thought

    def deliver(self, remark, action):
        session = self.session
        line = remark
        if action:
            line = f"{remark} Should I {action[0].lower()}{action[1:]}?".strip()
            self.proposal = {"remark": remark, "action": action, "line": line}
            self.proposal_until = time.monotonic() + ANSWER_WINDOW
        self.thoughts.append((datetime.now().strftime("%H:%M"), "said: " + line))
        session.fleet.primary.log("Jarvis", line)
        session.speak(line)
        session.capture()

    def answer(self, accepted, said=""):
        """A yes or no to the last proposal. Yes becomes your own request to the brain."""
        proposal, self.proposal = self.proposal, None
        session = self.session
        if accepted:
            request = f"Yes, go ahead and {proposal['action']}."
            if said:  # Your own words, so that "but only the tests" is not lost.
                request = (f"About your offer to {proposal['action']}, I answered: “{said}”. Follow any condition or "
                           "change in that, and if it is not clearly a yes, ask before doing anything.")
            session.dispatch(session.fleet.primary,
                             f"{request} (You proposed this after noticing: {proposal['remark']})", voice=True)
        else:
            session.fleet.primary.log("System", "Left it.")
            if said:  # "No, check the tests instead" is still something to act on.
                session.dispatch(session.fleet.primary,
                                 f"I turned down your offer to {proposal['action']}, and said: “{said}”.", voice=True)
        session.capture()

    def briefing(self):
        session = self.session
        parts = []
        if session.fleet.workers():
            parts.append(session.conductor.status())
        if self.watcher:
            notes = self.watcher.current()
            parts += [note[0].upper() + note[1:] + "." for note in notes[:4]]
            if len(notes) > 4:
                parts.append(f"And {len(notes) - 4} more things.")
        tasks = session.memory.tasks()
        if tasks:
            parts.append(f"You have {len(tasks)} open task{'s' if len(tasks) > 1 else ''}. "
                         f"The latest is: {tasks[-1]['text']}.")
        parts += session.goals.summary() + session.reflection.mention() + session.learning.mention()
        return " ".join(parts) or "All quiet. Nothing needs you right now."

    def on_wake(self):
        """Offer a briefing the first time you wake Jarvis, if there is anything to say."""
        if self.briefed or self.hushed() or self.session.fleet.primary.role != "brain":
            return
        self.briefed = True
        if (self.watcher and self.watcher.current()) or self.session.memory.tasks() \
                or self.session.goals.summary() or self.session.reflection.waiting() \
                or self.session.learning.waiting():
            text = self.briefing()
            self.session.fleet.primary.log("Jarvis", text)
            self.session.speak(text)
