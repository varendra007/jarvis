"""A folder as it was at one moment, so that a review sees the whole change and a turn can be taken back.

A snapshot is a git tree holding tracked and untracked files, but not ignored ones. It is made with a
spare index, so your index, branches and stash are left alone, and no ref points at it: nothing pushes
it anywhere, and git's own clean-up drops it after a couple of weeks.
"""

import os
import shutil
import tempfile
from pathlib import Path

from .workspaces import GitError, git

LIMIT = 200 * 1024 * 1024  # More untracked data than this is not copied into the repository.
QUIET = ("--no-renames", "--no-ext-diff", "--no-textconv")


def names(root, *arguments):
    return [name for name in git(root, *arguments).split("\0") if name]


def take(root):
    """The working folder of the checkout at ``root`` as a tree id."""
    size = 0
    for name in names(root, "ls-files", "-z", "--others", "--exclude-standard"):
        try:
            size += os.lstat(os.path.join(root, name)).st_size
        except OSError:
            continue
        if size > LIMIT:
            raise GitError("There is too much untracked data here to keep a copy of.")
    with tempfile.TemporaryDirectory() as scratch:
        spare = Path(scratch) / "index"
        real = Path(root) / git(root, "rev-parse", "--git-path", "index")
        if real.exists():
            shutil.copy2(real, spare)  # Its times tell git which files it can skip.
        git(root, "add", "--all", index=spare)
        return git(root, "write-tree", index=spare)


def changes(root, before, *after):
    """[(A, M, D or T, path from the top)] between two snapshots, or from one to the folder's tracked files."""
    found = names(root, "diff", "-z", "--name-status", *QUIET, before, *after)
    return [(status, path) for status, path in zip(found[::2], found[1::2])]


def diff(root, before, after):
    return git(root, "diff", *QUIET, before, after)


def folders(root, path):
    """The folders between ``root`` and ``path``, outermost first."""
    return [Path(root) / parent for parent in reversed(list(Path(path).parents)[:-1])]


def restore(root, before, changed):
    """Put the files in ``changed`` back as they were in ``before``. The paths left alone are returned: taking
    those back would have removed something that was never part of the change."""
    left, back = [], []
    for status, path in changed:
        if status != "A":
            continue
        target = Path(root) / path
        if any(folder.is_symlink() for folder in folders(root, path)):
            left.append(path)  # The file behind the link is somebody else's.
            continue
        if target.is_symlink() or target.is_file():
            target.unlink()
        parent = target.parent
        while parent != Path(root) and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    for status, path in changed:  # After the removals, which make room for what comes back.
        if status == "A":
            continue
        target = Path(root) / path
        # git would clear away a folder where the file goes, or a file where its folder goes, ignored files too.
        if (target.is_dir() and not target.is_symlink()) or any(
                folder.is_file() and not folder.is_symlink() for folder in folders(root, path)):
            left.append(path)
        else:
            back.append(f":(top,literal){path}")
    for start in range(0, len(back), 200):
        git(root, "restore", f"--source={before}", "--worktree", "--", *back[start:start + 200])
    return left
