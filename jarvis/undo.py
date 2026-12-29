"""Take back what an agent's last request changed in its folder.

Ignored files and folders outside git are not covered, and nothing that left the Mac can be taken back.
"""

from . import snapshots
from .conductor import Refusal
from .workspaces import GitError, git, repository


def head(root):
    try:
        return git(root, "rev-parse", "HEAD")
    except GitError:
        return ""


class Mark:
    def __init__(self, root, before):
        self.root, self.before = root, before
        self.head = head(root)
        self.after = ""  # The folder as the agent left it.


class Undo:
    def __init__(self, session):
        self.session = session
        self.marks = {}  # The last request of each agent, by agent id.

    def start(self, agent):
        """Called before an agent is given a request of yours."""
        self.marks.pop(agent.id, None)
        root = repository(agent.cwd)
        if not root:
            return
        try:
            self.mark(agent, root, snapshots.take(root))
        except (GitError, OSError) as error:
            agent.log("System", f"This request can't be undone later: {error}")

    def mark(self, agent, root, before):
        self.marks[agent.id] = Mark(root, before)

    def settle(self, agent):
        """The agent finished: remember how it left the folder, to notice what changes afterwards."""
        mark = self.marks.get(agent.id)
        if mark:
            try:
                mark.after = snapshots.take(mark.root)
            except (GitError, OSError):
                pass

    def target(self, name):
        session = self.session
        if name:
            return session.conductor.agent(name)
        focused = session.fleet.focused
        if focused.role != "brain" and focused.id in self.marks:
            return focused
        marked = [agent for agent in session.fleet if agent.role != "brain" and agent.id in self.marks]
        if len(marked) == 1:
            return marked[0]
        raise Refusal("Say whose work to undo, for example “undo what Atlas did”." if marked
                      else "There is nothing I can undo.")

    def busy(self, agent):
        return agent.busy or bool(self.session.pairs.of(agent))

    def ask(self, name=""):
        """Ask before putting files back. Approved in writing, because it overwrites work."""
        agent = self.target(name)
        if self.busy(agent):
            raise Refusal(f"Wait for {agent.label} to finish, or stop it, before undoing.")
        mark = self.marks.get(agent.id)
        if not mark:
            raise Refusal(f"I have no earlier copy of {agent.label}'s folder to go back to. Undo covers the last "
                          "request since Jarvis started, in a git repository.")
        try:
            now = snapshots.take(mark.root)
            after = mark.after or now
            changed = snapshots.changes(mark.root, mark.before, after)
            later = {path for _, path in snapshots.changes(mark.root, after, now)}
        except (GitError, OSError) as error:
            raise Refusal(f"I couldn't compare the folder: {error}") from error
        if not changed:
            raise Refusal(f"{agent.label}'s last request changed no files I can see.")
        verbs = {"A": "delete", "D": "bring back"}
        listed = [f"{verbs.get(status, 'put back')}  {path}" for status, path in changed[:100]]
        if len(changed) > 100:
            listed.append(f"… and {len(changed) - 100} more")
        details = [str(mark.root), "", *listed]
        overlapping = sorted(later & {path for _, path in changed})
        if overlapping:
            details += ["", "Changed again since it finished; those later edits are lost too:", *overlapping[:50]]
        if any(other is not agent and other.role in {"worker", "solo"} and repository(other.cwd) == mark.root
               for other in self.session.fleet):
            details += ["", "Another agent works in this folder too; what it changed in the meantime is included."]
        if head(mark.root) != mark.head:
            details += ["", "Commits made since stay in the history; only the files go back."]
        details += ["", "Ignored files, anything outside this folder and anything already sent stay as they are."]
        count = f"{len(changed)} file{'' if len(changed) == 1 else 's'}"

        def perform():
            if self.busy(agent):
                raise GitError(f"{agent.label} started working again.")
            kept = snapshots.take(mark.root)
            left = snapshots.restore(mark.root, mark.before, changed)
            self.marks.pop(agent.id, None)
            self.session.progress.followed(agent)  # Taking work back counts as correcting it.
            skipped = (f"Left {len(left)} alone, because a link or other files are there now: "
                       f"{', '.join(left[:5])}{', and more' if len(left) > 5 else ''}.\n") if left else ""
            return (f"Undid {agent.label}'s last change: {count}.\n{skipped}"
                    f"The files as they were just before are in git tree {kept[:12]}.")

        self.session.conductor.confirm(
            ("undo", agent.id), f"Undo {agent.label}'s last change", "\n".join(details),
            f"Can I undo {agent.label}'s last change to {count}?", perform, destructive=True)

    def check(self, name="", engine=""):
        """Have the other model, or the one named, read what an agent has done."""
        from .pair import Snapshot
        agent = self.target(name)
        if self.busy(agent):
            raise Refusal(f"Wait for {agent.label} to finish before checking its work.")
        mark = self.marks.get(agent.id)
        if mark:
            snapshot = Snapshot(agent.cwd, mark.before)
        else:  # Nothing from this run: read whatever is not committed yet.
            snapshot = Snapshot(agent.cwd, head(agent.cwd))
        if not self.session.pairs.check(agent, snapshot, engine):
            raise Refusal(f"There is nothing of {agent.label}'s to check, or the other model couldn't start.")
