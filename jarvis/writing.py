"""Which files an agent may write without a word from you.

Writing and editing files is ordinary work. What still has to be asked about is a write that loses something
hard to get back: emptying a file, or writing over secrets, settings, databases and other binary files.
"""

import os
import re
import tempfile
from pathlib import Path

# Keys, logins, history, and the settings that say what agents may do.
SECRET_FOLDERS = {".ssh", ".aws", ".gnupg", ".kube", ".docker", ".azure", ".git", ".jarvis", ".claude", ".codex"}
SECRET_NAMES = re.compile(
    r"(?i)(?:\.env(?:\.(?!example$|sample$|template$)[\w.-]+)?|\.envrc"
    r"|\.(?:zshrc|zshenv|zprofile|zlogin|bashrc|bash_profile|profile|netrc|npmrc|pypirc|gitconfig)"
    r"|credentials(?:\.(?:json|ya?ml))?|authorized_keys|known_hosts|id_(?:rsa|dsa|ecdsa|ed25519)[\w.-]*"
    r"|.*\.(?:pem|key|p12|pfx|keychain|keychain-db|db|sqlite|sqlite3|tfstate|tfstate\.backup))")
# Jarvis's own code, approval checks included.
JARVIS = str(Path(__file__).resolve().parent.parent)


def temporary():
    """The folders made for files nobody keeps."""
    return {os.path.realpath(folder) for folder in (tempfile.gettempdir(), "/tmp")}


def within(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def in_project(path, cwd):
    """Inside the folder the agent was started in. A home folder, or anything above it, is not a project."""
    if not cwd:
        return False
    work, home = os.path.realpath(cwd), os.path.realpath(os.path.expanduser("~"))
    return not within(home, work) and within(os.path.realpath(path), work)


def passing(path, cwd):
    """A temporary file that is no part of the project."""
    real = os.path.realpath(path)
    return not in_project(real, cwd) and any(within(real, folder) for folder in temporary())


def sensitive(path):
    """Secrets, settings and databases: writing over one is worth asking about."""
    real = os.path.realpath(path)
    parts = [part.lower() for part in Path(real).parts]
    for position, part in enumerate(parts[:-1]):
        # A worktree kept under .claude is an ordinary copy of the project.
        if part in SECRET_FOLDERS and not (part == ".claude" and parts[position + 1:position + 2] == ["worktrees"]):
            return True
        if part == ".config" and parts[position + 1] == "gcloud":
            return True
    home = os.path.realpath(os.path.expanduser("~")).lower()
    return within(real.lower(), os.path.join(home, "library")) or bool(SECRET_NAMES.fullmatch(os.path.basename(real)))


def ordinary(path, cwd=None):
    """Whether an agent working in ``cwd`` may write here unasked: its project, temporary files, or a plain
    file in your home folder. Hidden files outside the project, the Library and Jarvis itself are not."""
    real = os.path.realpath(path)
    if sensitive(real):
        return False
    if passing(real, cwd) or in_project(real, cwd):
        return True
    home = os.path.realpath(os.path.expanduser("~"))
    if within(real, JARVIS) or not within(real, home):
        return False
    return not any(part.startswith(".") for part in Path(real).relative_to(home).parts)


def binary(path):
    try:
        with open(path, "rb") as file:
            return b"\0" in file.read(8192)
    except OSError:
        return True


def loses(path, content):
    """Whether writing ``content`` as the whole of ``path`` would lose something hard to get back."""
    try:
        if not os.path.isfile(path) or not os.path.getsize(path):
            return False
    except OSError:
        return True
    return not str(content or "").strip() or sensitive(path) or binary(path)


def emptied(path, call):
    """Whether this edit, or list of edits, leaves nothing of a file that had something in it."""
    try:
        if not os.path.isfile(path):
            return False
        with open(path, encoding="utf-8", errors="replace") as file:
            before = text = file.read()
    except OSError:
        return True
    for edit in call.get("edits") or [call]:
        old, new = str(edit.get("old_string") or ""), str(edit.get("new_string") or "")
        if old:
            text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
    return bool(before.strip()) and not text.strip()
