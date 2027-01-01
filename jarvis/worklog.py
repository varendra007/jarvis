"""What the work is doing to the project: its branch, the files and commits so far, and a summary at the end.

git is only read, and never on the thread that draws. The files are those that changed in the folder since the
request began, so an edit of yours made meanwhile is counted too; the wording says no more than that.
"""

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import snapshots
from .briefing import from_report, headline
from .deeds import lasted
from .memory import LABEL, handoff
from .progress import activity, lasting
from .workspaces import GitError, git

WORKING, RESTING = 4, 15  # Seconds between looks while something is being worked on, and otherwise.
COMMITS = 20
LISTED = 8  # Files named in a summary.
COUNTED = 1_000_000  # A new file larger than this is listed without its number of lines.
NOTHING = re.compile(r"\W*(?:none|nothing|no|n/?a)\W*$", re.I)


def plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def short(path, limit=40):
    """A long path by its end, cut between folders."""
    parts = path.split("/")
    while len(parts) > 1 and len("/".join(parts)) > limit:
        parts.pop(0)
    kept = "/".join(parts)
    return kept if kept == path else f"…/{kept}"


@dataclass
class Place:
    """Where a checkout stands."""
    branch: str = ""
    ahead: int = 0
    behind: int = 0
    uncommitted: int = 0

    def line(self):
        parts = [f"⎇ {self.branch}"]
        if self.ahead:
            parts.append(f"{self.ahead} to push")
        if self.behind:
            parts.append(f"{self.behind} to pull")
        parts.append(f"{self.uncommitted} uncommitted" if self.uncommitted else "clean")
        return " · ".join(parts)


@dataclass
class Change:
    status: str  # A, M, D or T, as git has it.
    path: str
    added: object = None  # None for a file without lines, such as a picture.
    removed: object = None

    def counts(self):
        return "" if self.added is None else f"+{self.added} −{self.removed}"


@dataclass
class Sight:
    """One look at a piece of work."""
    place: Place
    files: list = field(default_factory=list)  # The last one touched comes first.
    commits: list = field(default_factory=list)  # (short id, subject), newest first.
    target: str = ""  # The branch a separate copy goes back to.

    def totals(self):
        return (sum(change.added or 0 for change in self.files), sum(change.removed or 0 for change in self.files))

    def size(self):
        added, removed = self.totals()
        return f"{plural(len(self.files), 'file')} changed  +{added} −{removed}"

    def where(self):
        return f"a separate copy of {self.target}" if self.target else self.place.branch


def place(folder):
    """The Place of a checkout, or None outside git."""
    try:
        lines = git(folder, "status", "--porcelain=v2", "--branch").splitlines()
    except GitError:
        return None
    found, commit = Place(), ""
    for line in lines:
        if line.startswith("# branch.oid "):
            commit = line.split()[2][:7]
        elif line.startswith("# branch.head "):
            found.branch = line.split(" ", 2)[2]
        elif line.startswith("# branch.ab "):
            ahead, behind = line.split()[2:4]
            found.ahead, found.behind = int(ahead), -int(behind)
        elif not line.startswith("#"):
            found.uncommitted += 1
    if found.branch == "(detached)":
        found.branch = f"no branch, at {commit}"
    return found


def lines_in(path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > COUNTED:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data else len(data.splitlines())


def touched(path):
    try:
        return os.lstat(path).st_mtime
    except OSError:
        return 0.0


def changes(root, before, after=""):
    """What differs from the snapshot ``before``: in ``after`` or, without one, in the folder as it is now.
    The second writes nothing, so it can be asked again and again."""
    trees = [before, after] if after else [before]
    counts = {}
    for row in snapshots.names(root, "diff", "-z", "--numstat", *snapshots.QUIET, *trees):
        added, removed, path = row.split("\t", 2)
        counts[path] = (None, None) if added == "-" else (int(added), int(removed))
    found = []
    known = set()
    for status, path in snapshots.changes(root, *trees):
        known.add(path)
        # A file git doesn't track yet is in the snapshot but not in the index, which reads as deleted.
        if after or status != "D" or not os.path.lexists(os.path.join(root, path)):
            found.append(Change(status, path, *counts.get(path, (None, None))))
    if not after:
        for path in snapshots.names(root, "ls-files", "-z", "--others", "--exclude-standard"):
            if path not in known:
                lines = lines_in(Path(root) / path)
                found.append(Change("A", path, lines, None if lines is None else 0))
    return sorted(found, key=lambda change: (-touched(os.path.join(root, change.path)), change.path))


def commits(root, head, since):
    """Commits made since the work began. The time leaves out older ones that a pull or a switch brought in."""
    wanted = [f"{head}..HEAD"] if head else ["HEAD"]
    try:
        rows = git(root, "log", f"-{COMMITS}", f"--since=@{int(since)}", "--format=%h%x09%s", *wanted, "--").splitlines()
    except GitError:  # No commits yet.
        return []
    return [tuple(row.split("\t", 1)) for row in rows]


@dataclass
class Work:
    agent: object
    task: str
    workspace: str
    began: float  # By the clock, to compare with commits.
    root: object = None  # None outside git.
    before: str = ""
    head: str = ""
    repo: str = ""  # Where a separate copy came from.
    sight: object = None
    outcome: str = ""  # "" while it goes on, then "done" or "stopped".
    seconds: object = None
    checked: str = ""
    open: str = ""

    def look(self, after=""):
        if not self.root:
            return None
        try:
            now = place(self.root)
            if not now:
                return None
            target = git(self.repo, "rev-parse", "--abbrev-ref", "HEAD") if self.repo else ""
            return Sight(now, changes(self.root, self.before, after), commits(self.root, self.head, self.began), target)
        except (GitError, OSError, ValueError):
            return None


class Worklog:
    def __init__(self, session):
        self.session = session
        self.live = {}  # Work going on, by agent id.
        self.past = {}  # The last finished work of each agent still here.
        self.places = {}  # Place, or None outside git, by folder.
        self.wanted = {}  # Folders on screen, and when each was last asked for.
        self.looking = False
        self.due = 0.0

    # Beginning and ending ----------------------------------------------------

    def start(self, agent, task):
        """A request of yours is about to be worked on. Its undo mark has just been made."""
        work = Work(agent, " ".join(str(task).split())[:300], agent.workspace or agent.cwd.name, time.time())
        if agent.worktree:
            work.repo = agent.worktree.repo
        self.past.pop(agent.id, None)
        self.live[agent.id] = work
        self.marked(agent)

    def marked(self, agent):
        """How its folder was before is known, at once or a little after it began."""
        work, mark = self.live.get(agent.id), self.session.undo.marks.get(agent.id)
        if work and mark:
            work.root, work.before, work.head = mark.root, mark.before, mark.head
        self.due = 0.0

    def finish(self, agent, outcome="done", report="", said="", told=False):
        """The work is over. Look once more, then sum it up in the conversation.
        ``told`` is for when its headline is there already."""
        work = self.live.pop(agent.id, None)
        if not work:
            return
        session = self.session
        job = session.progress.jobs.get(agent.id)
        work.seconds = job.elapsed(time.monotonic()) if job else None
        work.outcome = outcome
        parts = {name: text for name, text in handoff(report).items() if not NOTHING.match(text)}
        work.checked, work.open = parts.get("checked", ""), parts.get("open", "")
        self.past[agent.id] = work
        told_below = next((at for at, line in enumerate(report.splitlines()) if LABEL.match(line)), None)
        opening = headline(said) or headline(from_report("\n".join(report.splitlines()[:told_below])))
        mark = session.undo.marks.get(agent.id)

        def run():
            sight = work.look(mark.after if mark and mark.before == work.before else "")
            session.events.put(("later", None, "worklog", lambda: self.settle(work, sight, opening, told)))

        session.in_background(run)

    def settle(self, work, sight, opening, told):
        work.sight = sight or work.sight
        self.due = 0.0
        body = self.summary(work)
        if not body:
            return
        primary = self.session.fleet.primary
        if work.agent is not primary:
            work.agent.log("Summary", body)  # Its full reply is just above.
            if not told and opening:
                body = f"{opening}\n\n{body}"
        primary.log("Summary", body)

    def summary(self, work):
        """How the work left the project, or "" when there is nothing to tell."""
        sight = work.sight
        moved = sight and (sight.files or sight.commits)
        if not moved and (work.outcome != "done" or not (work.checked or work.open)):
            return ""
        lines = []
        if moved:
            done = []
            if sight.files:
                added, removed = sight.totals()
                done.append(f"{plural(len(sight.files), 'file')} changed (+{added} −{removed})")
            if sight.commits:
                more = "+" if len(sight.commits) == COMMITS else ""
                done.append(f"{len(sight.commits)}{more} commit{'' if len(sight.commits) == 1 else 's'} made")
            opening = "Stopped part way. So far, in" if work.outcome == "stopped" else "In"
            lines.append(f"{opening} {work.workspace}, on {sight.where()}: {' and '.join(done)}.")
        if work.seconds is not None and work.outcome == "done":
            lines.append(f"It took {lasting(work.seconds)}.")
        lines = [" ".join(lines)]
        if moved:
            lines += [" ".join(filter(None, ("·", short(change.path), self.verb(change), change.counts())))
                      for change in sight.files[:LISTED]]
            if len(sight.files) > LISTED:
                lines.append(f"· and {len(sight.files) - LISTED} more")
            lines += [f"Commit {commit}: {subject}" for commit, subject in sight.commits[:5]]
        if work.checked:
            lines.append(f"Checked: {work.checked}")
        if work.open:
            lines.append(f"Still open: {work.open}")
        if moved and sight.target:
            lines.append(f"Say “merge {work.agent.label}” to bring it into {sight.target}.")
        elif moved and sight.files and not sight.commits and sight.place.uncommitted:
            lines.append("Nothing is committed yet.")
        elif moved and sight.commits and sight.place.ahead:
            lines.append(f"{plural(sight.place.ahead, 'commit')} on {sight.place.branch} not pushed yet.")
        return "\n".join(filter(None, lines))

    @staticmethod
    def verb(change):
        return {"A": "(new)", "D": "(deleted)"}.get(change.status, "")

    # While it goes on --------------------------------------------------------

    def update(self):
        session = self.session
        for key, work in list(self.live.items()):
            if session.fleet.get(key) is not work.agent:
                del self.live[key]
            elif not work.agent.busy and not session.pairs.of(work.agent):
                self.finish(work.agent, "stopped")  # Interrupted, or its engine went away.
        for key in [key for key in self.past if not session.fleet.get(key)]:
            del self.past[key]
        if self.looking or time.monotonic() < self.due:
            return
        works = [work for work in self.live.values() if work.root]
        self.wanted = {folder: at for folder, at in self.wanted.items() if time.monotonic() - at < RESTING}
        folders = list(self.wanted)
        if not works and not folders:
            return
        self.looking = True

        def run():
            begun = time.monotonic()
            here, seen = {}, []
            try:
                here = {folder: place(folder) for folder in folders}
                seen = [(work, work.look()) for work in works]
            finally:
                cost = time.monotonic() - begun
                session.events.put(("later", None, "worklog", lambda: self.seen(here, seen, cost)))

        session.in_background(run)

    def seen(self, here, seen, cost):
        self.looking = False
        # A large repository is looked at less often, so that looking stays a small part of its load.
        self.due = time.monotonic() + max(WORKING if self.live else RESTING, 10 * cost)
        self.places = here
        for work, sight in seen:
            if sight and not work.outcome:
                work.sight = sight

    def place(self, folder):
        """Where a folder on screen stands, as last seen."""
        if folder not in self.wanted:
            self.due = 0.0
        self.wanted[folder] = time.monotonic()
        return self.places.get(folder)

    def branch(self, agent):
        """The branch an agent works on, "no git", or "" before the first look."""
        work = self.live.get(agent.id) or self.past.get(agent.id)
        found = self.place(agent.cwd)
        if agent.worktree:
            target = work.sight.target if work and work.sight else ""
            return f"copy of {target}" if target else "own copy"
        return found.branch if found else "no git" if agent.cwd in self.places else ""

    def on(self, agent):
        """" on main", for a sentence about an agent; "" when there is no branch to name."""
        found = self.places.get(agent.cwd)
        return f" on {self.branch(agent)}" if found else ""

    def shown(self):
        """The work to show: the focused agent's own or, beside Jarvis, the latest under way or finished."""
        fleet = self.session.fleet
        focused = fleet.focused
        if focused is not fleet.primary or focused.role == "solo" and len(fleet) == 1:
            return self.live.get(focused.id) or self.past.get(focused.id)
        for group in (self.live, self.past):
            works = [work for key, work in group.items() if fleet.get(key)]
            if works:
                return max(works, key=lambda work: work.began)
        return None

    def so_far(self, agent):
        """A sentence for "how's it going?", or ""."""
        work = self.live.get(agent.id)
        sight = work and work.sight
        if not sight or not (sight.files or sight.commits):
            return ""
        parts = [plural(len(sight.files), "changed file")] if sight.files else []
        if sight.commits:
            parts.append(plural(len(sight.commits), "commit"))
        return f"So far that's {' and '.join(parts)} on {sight.where()}."

    def brief(self, agent):
        """How many files an agent's work has changed, for its row, or ""."""
        work = self.live.get(agent.id)
        count = len(work.sight.files) if work and work.sight else 0
        return plural(count, "file") if count else ""

    def card(self, work, limit):
        """[(text, tone, right-hand text)] for the screen, in at most ``limit`` rows."""
        session, sight, now = self.session, work.sight, time.monotonic()
        rows = []
        if sight:
            rows.append((f"⎇ {sight.where()} · {plural(sight.place.uncommitted, 'uncommitted file')}"
                         if sight.target else sight.place.line(), "heading", ""))
        elif not work.root:
            rows.append(("Not a git project", "muted", ""))
        rows.append((work.task, "surface", ""))
        job = session.progress.jobs.get(work.agent.id)
        if work.outcome:
            took = f" in {lasting(work.seconds)}" if work.seconds is not None and work.outcome == "done" else ""
            rows.append(("✓ Done" + took if work.outcome == "done" else "✕ Stopped", "primary", ""))
        elif session.conductor.state(work.agent) == "waiting for you":
            rows.append(("▲ Needs your answer", "warm", ""))
        else:
            recent = list(work.agent.activity)
            doing = session.progress.doing(job) if job else activity(recent[-1]) if recent else "working through it"
            line = f"● {doing[0].upper()}{doing[1:]}"
            if job:
                line += f" · {max(1, round(job.elapsed(now) / 60))} min"
                usual = session.progress.usual(job.workspace, job.kind)
                line += f" (usually {max(1, round(usual / 60))})" if usual else ""
            rows.append((line, "primary", ""))
            rows += [("$ " + " ".join(deed.what.split()), "muted", lasted(deed.seconds()))
                     for deed in session.deeds.running(work.agent)[-2:]]
        if not sight:
            return rows[:limit]
        for commit, subject in sight.commits[:2]:
            rows.append((f"◆ {commit} {subject}", "user", ""))
        if sight.files:
            rows.append((sight.size(), "heading", ""))
            room = max(0, limit - len(rows))
            fits = len(sight.files) if len(sight.files) <= room else max(0, room - 1)
            rows += [(f"{change.status} {change.path}", "surface", change.counts()) for change in sight.files[:fits]]
            if fits < len(sight.files):
                rows.append((f"… {len(sight.files) - fits} more", "muted", ""))
        return rows[:limit]
