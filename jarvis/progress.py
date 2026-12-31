"""What you hear while work is going on: what stage it is at, how long it has taken and, going by earlier
work, how long it takes. In plain words and as one assistant: who does which part stays behind the scenes.

Each finished job is also measured: time and tokens per step, what a second look found and whether you
came back to correct it. The last of these is a guess from your wording, or from an undo."""

import re
import statistics
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from .deeds import lasted

FIRST_WORD = 600  # Quiet seconds before the first spoken "still on it": the screen shows the rest.
LONGEST_WAIT = 1800  # And between later ones.
BELIEVABLE = 4 * 3600  # Older records counted the hours spent waiting for you; those are left out.
MEASURED = 3  # Finished pieces of work needed before a time is mentioned.
KEPT = 100
MEASURES = "measures.json"
TOKENS = ("fresh", "cached", "output")
# How a next request usually starts, or what it says, when the last piece of work missed.
CORRECTION = re.compile(
    r"^\W*(?:no\b|nope\b|wrong\b|actually\b|that.?s not\b|not what\b)|\b(?:still (?:broken|failing|wrong|not)|"
    r"does(?:n.t| not) work|is(?:n.t| not) working|you (?:missed|forgot|broke)|that.?s wrong|redo)\b", re.I)

STAGES = {  # What is said on entering a stage. A stage without a line passes quietly.
    "think": "I'm working out the approach first.",
    "build": "I've settled on an approach. Building it now.",
    "review": "The work is in. Giving it a second look before I call it done.",
    "fix": "That turned up something to tighten. Fixing it now.",
}
DOING = {"research": "looking into it", "think": "working out the approach", "revise": "working out the approach", "review": "checking it over",
         "fix": "fixing what the check turned up"}


def activity(item):
    """A tool or command in plain words. A whole command is never read out."""
    item = str(item)
    if item in {"Read", "Grep", "Glob", "LS", "NotebookRead"} or item.startswith("Reading without asking"):
        return "reading through the code"
    if item in {"Edit", "Write", "MultiEdit", "NotebookEdit"} or item.startswith(("Edit ", "Writing without asking")):
        return "making changes"
    if item in {"WebSearch", "WebFetch"}:
        return "looking something up"
    if item == "Bash" or item.startswith("$ ") or " " in item:
        return "running commands"
    return "working through it"


def lasting(seconds):
    if seconds < 50:  # A small job must not sound like a long one.
        return "a few seconds" if seconds < 8 else f"about {max(10, round(seconds / 10) * 10)} seconds"
    minutes = round(seconds / 60)
    return "about a minute" if minutes <= 1 else f"about {minutes} minutes"


@dataclass
class Job:
    agent: object
    kind: str  # "solo" or "pair".
    workspace: str
    started: float
    said_at: float
    waited: float = 0.0  # Seconds held up by a request for you, which are not work.
    seen: float = 0.0
    stage: str = "work"
    steps: list = field(default_factory=list)  # Those already over.
    since: float = 0.0  # When the current step began.
    tokens: dict = field(default_factory=dict)  # Used in the current step.

    def elapsed(self, now):
        return now - self.started - self.waited

    def close(self, now):
        """File the current step, unless nothing happened in it."""
        seconds = round(now - (self.since or self.started))
        if seconds or any(self.tokens.values()):
            self.steps.append({"stage": self.stage, "seconds": seconds,
                               **{name: self.tokens.get(name, 0) for name in TOKENS}})
        self.since, self.tokens = now, {}


class Progress:
    def __init__(self, session):
        self.session = session
        self.jobs = {}  # By the id of the agent doing the work.
        self.line = ""  # The update waiting to be spoken; a newer one replaces it.
        self.wait = FIRST_WORD
        self.done = {}  # By agent id: (memory, measure) of the last job, until your next request to it.

    def start(self, agent, kind="solo"):
        if agent.id not in self.jobs:
            now = time.monotonic()
            if not self.jobs:
                self.wait = FIRST_WORD
            self.jobs[agent.id] = Job(agent, kind, agent.workspace, now, now, seen=now)

    def drop(self, agent):
        if self.jobs.pop(agent.id, None) and not self.jobs:
            self.unsay()

    def finish(self, agent, review=""):
        """The work is done: remember how long it took."""
        job = self.jobs.get(agent.id)
        if not job:
            return
        memory = self.session.memory_for(agent.mode)
        memory.write("durations.json", [*memory.read("durations.json", []), {
            "workspace": job.workspace, "kind": job.kind, "seconds": round(job.elapsed(time.monotonic()))}][-KEPT:])
        now = time.monotonic()
        job.close(now)
        measure = {"id": uuid.uuid4().hex, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "agent": agent.label,
                   "workspace": job.workspace, "kind": job.kind, "seconds": round(job.elapsed(now)),
                   "steps": job.steps, "review": review or "none", "corrected": False}
        memory.write(MEASURES, [*memory.read(MEASURES, []), measure][-KEPT:])
        self.done[agent.id] = (memory, measure["id"])
        self.drop(agent)

    def spent(self, agent, used):
        """Count tokens towards the step under way, including a second model's."""
        pair = self.session.pairs.of(agent)
        deep = self.session.research.deep
        if pair:
            agent = pair.lead
        elif deep and agent.id in deep["drafts"]:
            agent = deep["lead"]
        job = self.jobs.get(agent.id)
        if job:
            for name in TOKENS:
                job.tokens[name] = job.tokens.get(name, 0) + used.get(name, 0)

    def followed(self, agent, text=None):
        """Your next request to an agent, or an undo (no text): was its last work being put right?"""
        if agent.id not in self.done:
            return
        memory, wanted = self.done.pop(agent.id)
        if text is None or CORRECTION.search(text):
            memory.write(MEASURES, [{**item, "corrected": True} if item["id"] == wanted else item
                                    for item in memory.read(MEASURES, [])])

    def measured(self, limit=5):
        """The last few jobs, for the screen."""
        lines = []
        for item in self.session.memory.read(MEASURES, [])[-limit:]:
            tokens = sum(step[name] for step in item["steps"] for name in ("fresh", "output"))
            steps = ", ".join(f"{step['stage']} {step['seconds']}s/{step['fresh'] + step['output']}"
                              for step in item["steps"])
            corrected = ", you corrected it" if item["corrected"] else ""
            lines.append(f"{item['at']} {item['agent']} {item['workspace']}: {item['seconds']}s, {tokens} new "
                         f"tokens, review {item['review']}{corrected} ({steps})")
        return "\n".join(lines) or "No finished jobs have been measured yet."

    def usual(self, workspace, kind):
        """How long this kind of work has taken, in seconds, or None with too little to go by."""
        past = [item for item in self.session.memory.read("durations.json", []) if item["seconds"] < BELIEVABLE]
        same = [item["seconds"] for item in past if item["kind"] == kind]
        here = [item["seconds"] for item in past if item["kind"] == kind and item["workspace"] == workspace]
        found = here if len(here) >= MEASURED else same
        return statistics.median(found[-10:]) if len(found) >= MEASURED else None

    def forecast(self, agent):
        job = self.jobs.get(agent.id)
        usual = self.usual(agent.workspace, job.kind if job else "solo")
        return f"Work like this has usually taken {lasting(usual)}." if usual else ""

    def stage(self, agent, stage):
        job = self.jobs.get(agent.id)
        if not job or job.stage == stage:
            return
        job.close(time.monotonic())
        job.stage = stage
        line = STAGES.get(stage)
        if line and stage == "think":
            if self.session.fleet.primary.busy:
                return  # Jarvis is answering you, and says what happens next itself.
            line = " ".join(filter(None, [line, self.forecast(agent)]))
        if line:
            self.tell([job], self.place(job) + line)

    def doing(self, job):
        if job.stage in DOING:
            return DOING[job.stage]
        recent = list(job.agent.activity)
        return activity(recent[-1]) if recent else "working through it"

    def place(self, job):
        """Which piece of work, when there is more than one to mix up."""
        return f"On {job.workspace}: " if len(self.jobs) > 1 and job.workspace else ""

    def tell(self, jobs, line):
        for job in jobs:
            job.said_at = time.monotonic()
        session = self.session
        session.fleet.primary.log("Jarvis", line)
        if session.mind.hushed() or session.screensaver.playing:  # Shown, without talking over your music.
            return
        self.unsay()
        self.line = line
        session.announce(line)

    def unsay(self):
        if self.line in self.session.announcements:
            self.session.announcements.remove(self.line)
        self.line = ""

    def update(self):
        """One line for everything under way, and only after a long quiet."""
        session = self.session
        now = time.monotonic()
        asking = {request.owner for request in session.requests}
        for job in self.jobs.values():
            if job.agent.id in asking:
                job.waited += now - job.seen
            job.seen = now
        if not self.jobs or session.requests or session.fleet.primary.busy or session.talking:
            return
        jobs = [job for job in self.jobs.values()  # One whose own words are being read out needs no line.
                if not (job.agent is session.fleet.focused and job.agent.turn_voice_replies == "verbose")]
        if not jobs or now - max(job.said_at for job in jobs) < self.wait:
            return
        lines = []
        for job in jobs:
            line = f"Still {self.doing(job)}, {lasting(job.elapsed(now))} in."
            usual = self.usual(job.workspace, job.kind)
            if usual and job.elapsed(now) > usual * 1.5:
                line += " That's longer than usual."
            lines.append(self.place(job) + line)
        self.wait = LONGEST_WAIT
        self.tell(jobs, " ".join(lines))

    def report(self):
        """The answer to "how's it going?", or "" when nothing is being worked on."""
        now = time.monotonic()
        lines = []
        for job in self.jobs.values():
            usual = self.usual(job.workspace, job.kind)
            line = f"{self.place(job)}I'm {self.doing(job)}, {lasting(job.elapsed(now))} in."
            if any(request.owner == job.agent.id for request in self.session.requests):
                line = f"{self.place(job)}I'm waiting for your answer before I can go on."
            elif usual:
                line += f" Work like this has usually taken {lasting(usual)}."
            running = self.session.deeds.running(job.agent)
            if running and job.agent.id not in {request.owner for request in self.session.requests}:
                line += f" Right now that's {running[-1].spoken()}, {lasted(running[-1].seconds())} so far."
            lines.append(" ".join(filter(None, (line, self.session.worklog.so_far(job.agent)))))
        return " ".join(lines)
