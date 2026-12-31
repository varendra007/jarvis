"""Ways of doing things that you taught Jarvis, as Markdown files you can read and edit.

    <memory folder>/skills/ship-it.md
        # Ship it
        When: the user says ship it, or wants a release out
        1. …

Jarvis is always told which skills there are, in a line each, and reads the steps only when it uses one. It saves
one only when you teach it or agree to its offer: a skill it wrote on its own idea could teach it a bad habit.
A changed skill keeps its earlier version under ``skills/.earlier``. A skill allows nothing that is not allowed already."""

import os
import re
import time

from .conductor import Refusal
from .memory import redact
from .toolkit import clip

LISTED = 1500  # Characters of the list that is always known.
LONGEST = 6000


def folder(session):
    if not session.vault:
        raise Refusal("Skills are kept with long-term memory, which is off.")
    return session.vault.root / "skills"


def slug(name):
    return "-".join(re.findall(r"[a-z0-9]+", name.lower()))[:60]


def parse(path):
    try:
        lines = path.read_text(encoding="utf-8").strip().splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    name = lines[0].lstrip("# ").strip() if lines and lines[0].startswith("#") else path.stem.replace("-", " ")
    when = next((line[5:].strip() for line in lines[:6] if line.lower().startswith("when:")), "")
    return {"name": name, "when": when, "path": path, "text": "\n".join(lines)}


def every(session):
    if not session.vault:
        return []
    found = [parse(path) for path in sorted((session.vault.root / "skills").glob("*.md"))]
    return [skill for skill in found if skill]


def listing(session):
    """A line for each, as much as fits."""
    lines, size = [], 0
    for skill in every(session):
        line = f"{skill['name']}: {clip(skill['when'], 120)}"
        size += len(line) + 2
        if size > LISTED:
            lines.append("and more; use_skill with a name finds them")
            break
        lines.append(line)
    return "; ".join(lines)


def read(session, name):
    wanted = slug(name)
    skills = every(session)
    found = [skill for skill in skills if slug(skill["name"]) == wanted or skill["path"].stem == wanted] or [
        skill for skill in skills if wanted and wanted in slug(skill["name"])]
    if len(found) != 1:
        raise Refusal("Several match: " + ", ".join(skill["name"] for skill in found) if found
                      else f"There is no skill called {name}. There are: {listing(session) or 'none yet'}")
    return found[0]["text"][:LONGEST]


def save(session, name, when, steps):
    root, key = folder(session), slug(name)
    if not key or not steps.strip():
        raise Refusal("A skill needs a name and its steps.")
    root.mkdir(mode=0o700, exist_ok=True)
    path = root / f"{key}.md"
    changed = path.exists()
    if changed:
        earlier = root / ".earlier"
        earlier.mkdir(mode=0o700, exist_ok=True)
        path.replace(earlier / f"{key}-{time.time_ns()}.md")
    text = redact(f"# {' '.join(name.split())}\nWhen: {' '.join(when.split())}\n\n{steps.strip()}\n")
    descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    return changed
