"""What you hear while work is going on: what stage it is at, how long it has taken and, going by earlier
work, how long it takes. In plain words and as one assistant: who does which part stays behind the scenes."""

import statistics
import time
from collections import deque
from dataclasses import dataclass

FIRST_WORD = 60  # Quiet seconds before the first "still on it".
LONGEST_WAIT = 240  # The pause doubles each time, up to this.
MEASURED = 3  # Finished pieces of work needed before a time is mentioned.
KEPT = 100

STAGES = {  # What is said on entering a stage. A stage without a line passes quietly.
    "think": "I'm working out the approach first.",
    "build": "I've settled on an approach. Building it now.",
    "review": "The work is in. Giving it a second look before I call it done.",
    "fix": "That turned up something to tighten. Fixing it now.",
}
DOING = {"research": "looking into it", "think": "working out the approach", "revise": "working out the approach", "review": "checking it over",
         "fix": "fixing what the check turned up"}


def activity(item):
    """A tool or command in plain words. Commands are never read out."""
    item = str(item)
    if item in {"Read", "Grep", "Glob", "LS", "NotebookRead"} or item.startswith("Reading without asking"):
        return "reading through the code"
    if item in {"Edit", "Write", "MultiEdit", "NotebookEdit"} or item.startswith(("Edit ", "Writing without asking")):
        return "making changes"
    if item in {"WebSearch", "WebFetch"}:
        return "looking something up"
    if item == "Bash" or " " in item:
        return "running commands"
    return "working through it"


def lasting(seconds):
    minutes = round(seconds / 60)
    return "about a minute" if minutes <= 1 else f"about {minutes} minutes"


@dataclass
class Job:
    agent: object
    kind: str  # "solo" or "pair".
    workspace: str
    started: float
    said_at: float
    stage: str = "work"
    wait: float = FIRST_WORD


class Progress:
    def __init__(self, session):
        self.session = session
        self.jobs = {}  # By the id of the agent doing the work.
        self.line = ""  # The update waiting to be spoken; a newer one replaces it.

    def start(self, agent, kind="solo"):
        if agent.id not in self.jobs:
            now = time.monotonic()
            self.jobs[agent.id] = Job(agent, kind, agent.workspace, now, now)

    def drop(self, agent):
        if self.jobs.pop(agent.id, None) and not self.jobs:
            self.unsay()

    def finish(self, agent):
        """The work is done: remember how long it took."""
        job = self.jobs.get(agent.id)
        if not job:
            return
        memory = self.session.memory_for(agent.mode)
        memory.write("durations.json", [*memory.read("durations.json", []), {
            "workspace": job.workspace, "kind": job.kind, "seconds": round(time.monotonic() - job.started)}][-KEPT:])
        self.drop(agent)

    def usual(self, workspace, kind):
        """How long this kind of work has taken, in seconds, or None with too little to go by."""
        past = self.session.memory.read("durations.json", [])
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
        job.stage, job.wait = stage, FIRST_WORD
        line = STAGES.get(stage)
        if line and stage == "think":
            if self.session.fleet.primary.busy:
                return  # Jarvis is answering you, and says what happens next itself.
            line = " ".join(filter(None, [line, self.forecast(agent)]))
        if line:
            self.tell(job, line)

    def doing(self, job):
        if job.stage in DOING:
            return DOING[job.stage]
        recent = list(job.agent.activity)
        return activity(recent[-1]) if recent else "working through it"

    def place(self, job):
        """Which piece of work, when there is more than one to mix up."""
        return f"On {job.workspace}: " if len(self.jobs) > 1 and job.workspace else ""

    def tell(self, job, line):
        line = self.place(job) + line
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
        session = self.session
        if not self.jobs or session.requests or session.fleet.primary.busy or session.talking:
            return
        now = time.monotonic()
        for job in list(self.jobs.values()):
            if job.agent is session.fleet.focused and job.agent.turn_voice_replies == "verbose":
                continue  # Its own words are being read out.
            if now - job.said_at < job.wait:
                continue
            line = f"Still {self.doing(job)}, {lasting(now - job.started)} in."
            usual = self.usual(job.workspace, job.kind)
            if usual and now - job.started > usual * 1.5:
                line += " That's longer than usual."
            job.wait = min(job.wait * 2, LONGEST_WAIT)
            self.tell(job, line)

    def report(self):
        """The answer to "how's it going?", or "" when nothing is being worked on."""
        now = time.monotonic()
        lines = []
        for job in self.jobs.values():
            usual = self.usual(job.workspace, job.kind)
            line = f"{self.place(job)}I'm {self.doing(job)}, {lasting(now - job.started)} in."
            if any(request.owner == job.agent.id for request in self.session.requests):
                line = f"{self.place(job)}I'm waiting for your answer before I can go on."
            elif usual:
                line += f" Work like this has usually taken {lasting(usual)}."
            lines.append(line)
        return " ".join(lines)
