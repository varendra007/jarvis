"""What the agents are running and have run: each command, how it ended and the end of its output.

Both CLIs report it as it happens, so this costs no tokens and asks nobody. It is kept for this run of Jarvis, with
what looks like a key or password hidden; long-term memory gets a line of what each piece of work ran, without output.
Only your own agents are listed: what the secretary, the services and the browser do is not for the brain."""

import re
import shlex
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from .memory import redact
from .toolkit import clip

KEPT = 300
OUTPUT = 2000  # Characters of the end of an output that are kept.
SHELL = re.compile(r"(?:/usr)?(?:/bin/)?(?:ba|z)?sh$")
ROLES = ("worker",)


@dataclass
class Deed:
    key: str
    agent: int
    who: str
    workspace: str
    kind: str  # command, edit, web, helper or tool
    what: str
    why: str  # In plain words, when the agent said.
    began: float
    background: bool = False
    ended: float = 0.0
    ok: Optional[bool] = None  # None while it runs, and when nobody said how it ended.
    code: Optional[int] = None
    output: str = ""
    filed: bool = False  # Whether long-term memory has it.

    def seconds(self, now=None):
        return max(0, (self.ended or now or time.time()) - self.began)

    def outcome(self):
        if not self.ended:
            return "running in the background" if self.background else "running"
        if self.ok is None:
            return "stopped"
        if self.ok:
            return "succeeded"
        return f"failed with exit code {self.code}" if self.code else "failed"

    def spoken(self):
        """Short enough to say, without paths or symbols."""
        if self.why:
            return "“" + clip(self.why, 90).rstrip(".") + "”"
        return {"command": plain(self.what), "helper": "a helper", "web": "a web search"}.get(self.kind, "an edit")


def unwrap(command):
    """A command without the shell that Codex starts it in."""
    command = " ".join(map(shlex.quote, map(str, command))) if isinstance(command, list) else str(command or "")
    try:
        words = shlex.split(command)
    except ValueError:
        return command
    if len(words) == 3 and SHELL.match(words[0]) and words[1] in ("-c", "-lc"):
        return words[2]
    return command


def plain(command):
    """The program and what it was told to do, as in “npm test”."""
    words = [word for word in command.split() if "=" not in word.split("/")[0]] or ["a command"]
    if words[0] == "cd" and "&&" in words:
        words = words[words.index("&&") + 1:] or ["a command"]
    name = words[0].rsplit("/", 1)[-1]
    follow = words[1] if len(words) > 1 and re.fullmatch(r"[a-z][a-z:-]{1,20}", words[1]) else ""
    return f"{name} {follow}".strip()


def lasted(seconds):
    if seconds < 90:
        return f"{max(1, round(seconds))} second{'' if round(seconds) <= 1 else 's'}"
    minutes = round(seconds / 60)
    return f"{minutes} minutes" if minutes < 90 else f"{seconds / 3600:.1f} hours"


def listed(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


class Deeds:
    def __init__(self, session):
        self.session = session
        self.all = deque(maxlen=KEPT)

    # As the CLIs report it -----------------------------------------------------

    def owner(self, agent):
        pair = self.session.pairs.of(agent)
        return pair.lead if pair else agent  # A second model's checks are part of the same work.

    def start(self, agent, step):
        owner = self.owner(agent)
        if any(deed.key == step["id"] and deed.agent == owner.id for deed in self.all):
            return
        self.session.trail.step(agent, step)
        self.all.append(Deed(step["id"], owner.id, owner.label, owner.workspace, step["kind"],
                             redact(str(step.get("what") or ""))[:2000], redact(" ".join(str(step.get("why") or "").split())),
                             time.time(), bool(step.get("background"))))
        if step["kind"] == "command":
            agent.activity.append("$ " + clip(self.all[-1].what, 300))

    def finish(self, agent, step):
        """``step`` has the id and what is known: ok, code, output, or that it goes on in the background."""
        self.session.trail.step_done(agent, step)
        whose = {agent.id, self.owner(agent).id}
        deed = next((deed for deed in reversed(self.all) if deed.key == step["id"] and deed.agent in whose), None)
        if not deed or deed.ended:
            return
        if step.get("background"):
            deed.background = True
            return
        deed.ended, deed.ok, deed.code = time.time(), step.get("ok"), step.get("code")
        deed.output = redact(str(step.get("output") or "").strip())[-OUTPUT:]

    def over(self, agent, *, gone=False):
        """Its turn ended, so nothing runs in front any more; or it is gone, and all it ran with it."""
        for deed in self.all:
            if deed.agent == agent.id and not deed.ended and (gone or not deed.background):
                deed.ended = time.time()

    def file(self, agent):
        """A line for long-term memory on what this piece of work ran."""
        if agent.role not in ROLES or self.session.args.demo:
            return
        ran = [deed for deed in self.all if deed.agent == agent.id and deed.kind == "command" and deed.ended
               and not deed.filed]
        if ran:
            for deed in ran:
                deed.filed = True
            lines = "; ".join(f"{clip(deed.what, 160)} ({deed.outcome()})" for deed in ran[-20:])
            self.session.archive("event", f"{agent.label} ran in {agent.workspace}: {lines}", agent.workspace, mode=agent.mode)

    # Asking ----------------------------------------------------------------------

    def visible(self, agent=None):
        """The deeds of your agents, or of one, oldest first."""
        fleet = self.session.fleet
        for deed in self.all:  # An agent that was closed without a word took its commands with it.
            if not deed.ended and not fleet.get(deed.agent):
                deed.ended = time.time()
        hidden = {other.id for other in fleet if other.role not in ROLES}
        return [deed for deed in self.all if deed.agent not in hidden and (agent is None or deed.agent == agent.id)]

    def running(self, agent=None):
        return [deed for deed in self.visible(agent) if not deed.ended]

    def waits(self, deed):
        return any(request.owner == deed.agent for request in self.session.requests)

    def line(self, deed, output=0):
        said = f"{deed.what if deed.kind in ('command', 'edit') else deed.kind + ': ' + deed.what}"
        about = [clip(said, 400), "waiting for the user's approval" if not deed.ended and self.waits(deed) else deed.outcome(),
                 lasted(deed.seconds())]
        text = f"{time.strftime('%H:%M:%S', time.localtime(deed.began))} {deed.who} in {deed.workspace}: " + " · ".join(about)
        if deed.why:
            text += f" · {clip(deed.why, 120)}"
        return text + (f"\n  output ends: {deed.output[-output:]}" if output and deed.output else "")

    def now(self, agent):
        """For the state the brain is given: what this agent runs this moment, or ""."""
        found = self.running(agent)
        return "; ".join(f"`{clip(deed.what, 120)}` for {lasted(deed.seconds())}"
                         f"{' in the background' if deed.background else ''}" for deed in found[-3:])

    def history(self, agent=None, words="", limit=15):
        """What is running and what ran, as information for the brain or the screen."""
        found = self.visible(agent)
        wanted = words.lower().split()
        if wanted:
            found = [deed for deed in found if all(word in f"{deed.what} {deed.why}".lower() for word in wanted)]
        going = [deed for deed in found if not deed.ended]
        ran = [deed for deed in found if deed.ended][-limit:]
        parts = ["Running now:\n" + ("\n".join(map(self.line, going)) or "nothing")]
        if ran:  # The whole end of an output only for the few that were asked about, or that failed.
            asked = {id(deed) for deed in ran[-2:]} if wanted else {id(deed) for deed in ran[-1:]}
            parts.append("Ran lately, newest last:\n" + "\n".join(
                self.line(deed, 1500 if id(deed) in asked else 300 if deed.ok is False else 0) for deed in ran))
        return "\n".join(parts)

    def said(self, agent=None):
        """The answer to "what's running?", for speaking."""
        going, session = self.running(agent), self.session
        parts = []
        for worker in ([agent] if agent else session.fleet.workers()):
            own = [deed for deed in going if deed.agent == worker.id]
            if own:
                runs = listed([f"{deed.spoken()}, {lasted(deed.seconds())} so far"
                               f"{', in the background' if deed.background else ''}" for deed in own[-3:]])
                waiting = " It's waiting for your approval." if self.waits(own[-1]) else ""
                parts.append(f"{worker.label}, in {worker.workspace}, is running {runs}.{waiting}")
            elif worker.busy or session.pairs.of(worker):
                parts.append(f"{worker.label}, in {worker.workspace}, is working but has no command running this second."
                             + self.last(worker))
        if not parts:
            parts.append("Nothing is running right now." + self.last(agent))
        return " ".join(parts)

    def last(self, agent):
        ran = [deed for deed in self.visible(agent) if deed.ended and deed.kind == "command"]
        if not ran:
            return ""
        deed = ran[-1]
        whose = "" if agent else f"{deed.who}'s "
        return f" The last command was {whose}{deed.spoken()}, which {deed.outcome()}."
