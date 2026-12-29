"""Named project folders, and git worktrees so parallel agents do not overwrite each other."""

import hashlib
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path


class GitError(Exception):
    pass


def git(folder, *arguments, index=None):
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    environment["GIT_TERMINAL_PROMPT"] = "0"
    # Looking must not take index.lock, or an agent's own commit fails now and then.
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    if index:
        environment["GIT_INDEX_FILE"] = str(index)
    try:
        result = subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True, text=True,
                                errors="replace", env=environment, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GitError(str(error)) from error
    if result.returncode:
        raise GitError((result.stderr or result.stdout).strip() or f"git {arguments[0]} failed")
    return result.stdout.rstrip("\n")


def repository(folder):
    """The top of the checkout containing this folder, or None outside git."""
    try:
        return Path(git(folder, "rev-parse", "--show-toplevel")).resolve()
    except GitError:
        return None


def has_commit(root):
    try:
        git(root, "rev-parse", "--verify", "--quiet", "HEAD")
        return True
    except GitError:
        return False


def uncommitted(root, *, untracked=True):
    return git(root, "status", "--porcelain", f"--untracked-files={'all' if untracked else 'no'}").splitlines()


def overlaps(first, second):
    return first == second or first in second.parents or second in first.parents


@dataclass
class Worktree:
    repo: str  # The checkout the copy was made from, and where merges land.
    path: str
    branch: str
    base: str

    def record(self):
        return asdict(self)

    def exists(self):
        return Path(self.path).is_dir()

    def summary(self):
        """What this copy adds on top of the commit it started from."""
        commits = git(self.path, "log", "--oneline", f"{self.base}..HEAD")
        stat = git(self.path, "diff", "--stat", self.base)
        untracked = [line[3:] for line in uncommitted(self.path) if line.startswith("??")]
        parts = []
        if commits:
            parts.append("Commits:\n" + commits)
        if stat:
            parts.append("Changes:\n" + stat)
        if untracked:
            parts.append("New files:\n" + "\n".join(untracked))
        return "\n\n".join(parts)

    def target(self):
        return git(self.repo, "rev-parse", "--abbrev-ref", "HEAD")

    def merge(self, message):
        """Commit what the agent left, then merge it into the original checkout."""
        if uncommitted(self.repo, untracked=False):
            raise GitError(f"{self.repo} has uncommitted changes. Commit or stash them, then merge again.")
        if uncommitted(self.path):
            git(self.path, "add", "--all")
            git(self.path, "commit", "-m", message)
        if not git(self.path, "log", "--oneline", f"{self.base}..HEAD"):
            raise GitError("There is nothing to merge.")
        target = self.target()
        try:
            git(self.repo, "merge", "--no-ff", "--no-edit", self.branch)
        except GitError as error:
            try:
                git(self.repo, "merge", "--abort")
            except GitError:
                pass  # The merge never started.
            raise GitError(f"The merge was stopped and undone: {error}") from error
        return target

    def remove(self, *, force=False):
        """Delete the copy and its branch. Without force, git refuses if work would be lost."""
        if self.exists():
            git(self.repo, "worktree", "remove", *(["--force"] if force else []), self.path)
        else:
            git(self.repo, "worktree", "prune")
        git(self.repo, "branch", "-D" if force else "-d", self.branch)


def create_worktree(root, label, base_folder, start="HEAD"):
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "agent"
    stamp = f"{slug}-{format(time.time_ns() // 1000000, 'x')}"
    digest = hashlib.sha256(str(root).encode()).hexdigest()[:8]
    path = Path(base_folder) / f"{root.name}-{digest}" / stamp
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    branch = f"jarvis/{stamp}"
    base = git(root, "rev-parse", start)
    git(root, "worktree", "add", "-b", branch, str(path), base)
    return Worktree(str(root), str(path.resolve()), branch, base)


def key(name):
    return "".join(re.findall(r"[a-z0-9]+", name.lower()))


class Workspaces:
    """Spoken names for folders. ``store`` is a memory.Store. ``discover`` lists the folders in your work
    folder, which are projects without being registered."""

    def __init__(self, store, discover=lambda: ()):
        self.store = store
        self.discover = discover

    def saved(self):
        """Those registered by name."""
        return self.store.read("workspaces.json", {})

    def all(self):
        entries = dict(self.saved())
        names, paths = {key(name) for name in entries}, {entry["path"] for entry in entries.values()}
        for path in self.discover():
            if key(path.name) and key(path.name) not in names and str(path) not in paths:
                names.add(key(path.name))
                entries[path.name] = {"path": str(path)}
        return entries

    def add(self, name, path, **settings):
        path = Path(path).expanduser().resolve()
        if not key(name):
            raise ValueError("A workspace needs a name.")
        if not path.is_dir():
            raise ValueError(f"Not a directory: {path}")
        entries = {label: entry for label, entry in self.saved().items() if key(label) != key(name)}
        previous = next((entry for label, entry in self.saved().items() if key(label) == key(name)), {})
        entries[name] = {**previous, **settings, "path": str(path)}
        self.store.write("workspaces.json", entries)

    def remove(self, name):
        entries = {label: entry for label, entry in self.saved().items() if key(label) != key(name)}
        found = len(entries) != len(self.saved())
        self.store.write("workspaces.json", entries)
        return found

    def find(self, name):
        """(name, path) for a spoken or typed name, or None."""
        for label, entry in self.all().items():
            if key(label) == key(name):
                return label, Path(entry["path"])
        return None

    def name_for(self, path):
        return next((label for label, entry in self.all().items() if Path(entry["path"]) == path), path.name)
