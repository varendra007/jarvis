"""Ways of doing things that Jarvis was taught or learned, as Markdown files you can read and edit.

    <memory folder>/skills/ship-it.md
        # Ship it
        When: the user says ship it, or wants a release out
        1. …
    <memory folder>/skills/any-name/SKILL.md      a skill in the open Agent Skills format, dropped in by you

Jarvis is always told which skills there are, in a line each, and reads the steps only when it uses one. Those it
learned from your conversations by itself (see learn.py) are listed in ``skills/.learned.json``. One you wrote,
taught or edited is yours: it is never changed or put away by itself. Nothing is deleted: an earlier version goes to
``skills/.earlier`` and a skill that is dropped to ``skills/.retired``. A skill allows nothing that is not allowed
already."""

import hashlib
import json
import os
import re
import time

from .conductor import Refusal
from .memory import redact
from .toolkit import clip
from .vault import stem, terms

LISTED = 1500  # Characters of the list that is always known.
LONGEST = 6000
MOST = 40  # Learned skills kept in use. More than that is noise.
UNUSED = 60 * 86400  # A learned skill that nobody used for this long is put away.
WRONG = 2  # Times you corrected Jarvis right after it used a learned skill, before it is put away.
RECORD = ".learned.json"


def folder(session):
    if not session.vault:
        raise Refusal("Skills are kept with long-term memory, which is off.")
    return session.vault.root / "skills"


def slug(name):
    return "-".join(re.findall(r"[a-z0-9]+", name.lower()))[:60]


def front(lines):
    """The fields at the top of a SKILL.md, and where its text starts."""
    fields, key = {}, ""
    for number, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return fields, number + 1
        match = re.match(r"([\w-]+):\s*(.*)", line)
        if match:
            key = match[1].lower()
            fields[key] = match[2].strip().strip("\"'").lstrip("|>").strip()
        elif key and line.strip():  # A value that goes on over several lines.
            fields[key] = f"{fields[key]} {line.strip()}".strip()
    return {}, 0


def parse(path):
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        fields, start = front(lines)
        name = fields.get("name") or (path.parent.name if path.name == "SKILL.md" else path.stem)
        return {"name": name, "when": fields.get("description", ""), "path": path,
                "text": "\n".join([f"# {name}", *lines[start:]])}
    named = path.parent.name if path.name == "SKILL.md" else path.stem
    name = lines[0].lstrip("# ").strip() if lines and lines[0].startswith("#") else named.replace("-", " ")
    when = next((line[5:].strip() for line in lines[:6] if line.lower().startswith("when:")), "")
    return {"name": name, "when": when, "path": path, "text": text}


def digest(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def record(session):
    """What is known about the learned skills: {"skills": {slug: …}, "dropped": [slugs you did not want]}."""
    try:
        kept = json.loads((folder(session) / RECORD).read_text(encoding="utf-8"))
        return {"skills": dict(kept["skills"]), "dropped": list(kept["dropped"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"skills": {}, "dropped": []}


def keep_record(session, kept):
    root = folder(session)
    root.mkdir(mode=0o700, exist_ok=True)
    fresh = root / (RECORD + ".new")
    write(fresh, json.dumps(kept, ensure_ascii=False, indent=1))
    fresh.replace(root / RECORD)


def write(path, text):
    descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)


def every(session):
    """All skills in use, yours first, then the learned ones by how much they are used."""
    if not session.vault:
        return []
    root = session.vault.root / "skills"
    found = [skill for skill in map(parse, [*sorted(root.glob("*.md")), *sorted(root.glob("*/SKILL.md"))])
             if skill and not skill["path"].parent.name.startswith(".")]
    known = record(session)["skills"]
    for skill in found:
        about = known.get(skill["path"].stem) if skill["path"].parent == root else None
        # One you edited is yours from then on.
        skill["learned"] = about if about and about.get("digest") == digest(skill["path"]) else None
    return sorted(found, key=lambda skill: (bool(skill["learned"]), -(skill["learned"] or {}).get("used", 0)))


def listing(session, left_out=None):
    """A line for each, as much as fits. ``left_out`` is given the others."""
    lines, size = [], 0
    for skill in every(session):
        line = f"{skill['name']}: {clip(skill['when'], 120)}"
        size += len(line) + 2
        if size > LISTED:
            if left_out is not None:
                left_out.append(skill)
            continue
        lines.append(line)
    return "; ".join(lines)


def fitting(session, request):
    """The skills that did not fit in the list but may be what this request is about."""
    left_out = []
    listing(session, left_out)
    wanted = {stem(word) for word in terms(request)} if left_out else set()
    found = []
    for skill in left_out:
        shared = len(wanted & {stem(word) for word in terms(f"{skill['name']} {skill['when']}")})
        if shared >= 2:
            found.append((shared, f"{skill['name']}: {clip(skill['when'], 120)}"))
    return [line for _, line in sorted(found, key=lambda one: -one[0])[:3]]


def find(session, name):
    wanted = slug(name)
    known = every(session)
    found = [skill for skill in known if wanted in (slug(skill["name"]), skill["path"].stem)] or [
        skill for skill in known if wanted and wanted in slug(skill["name"])]
    if len(found) != 1:
        raise Refusal("Several match: " + ", ".join(skill["name"] for skill in found) if found
                      else f"There is no skill called {name}. There are: {listing(session) or 'none yet'}")
    return found[0]


def read(session, name):
    skill = find(session, name)
    beside = f"\n\nIts own files are in {skill['path'].parent}" if skill["path"].name == "SKILL.md" else ""
    return skill["text"][:LONGEST] + beside


def put_away(session, path, where):
    away = folder(session) / where
    away.mkdir(mode=0o700, exist_ok=True)
    path.replace(away / f"{path.stem}-{time.time_ns()}.md")


def save(session, name, when, steps, learned=None):
    """Write a skill down. ``learned`` says what in a conversation it came from, for one that nobody asked for."""
    root, key = folder(session), slug(name)
    if not key or not steps.strip():
        raise Refusal("A skill needs a name and its steps.")
    root.mkdir(mode=0o700, exist_ok=True)
    path = root / f"{key}.md"
    changed = path.exists()
    if changed:
        put_away(session, path, ".earlier")
    source = f"Learned {time.strftime('%Y-%m-%d')} from: {learned['why']}\n" if learned else ""
    write(path, redact(f"# {' '.join(name.split())}\nWhen: {' '.join(when.split())}\n{source}\n{steps.strip()}\n"))
    kept = record(session)
    before = kept["skills"].pop(key, {})
    if learned:
        kept["skills"][key] = {**learned, "digest": digest(path), "at": time.time(), "wrong": 0,
                               "used": before.get("used", 0), "last": before.get("last", 0)}
    else:
        kept["dropped"] = [gone for gone in kept["dropped"] if gone != key]
    if learned or before or changed:
        keep_record(session, kept)
    return changed


def keep(session, name):
    """A learned skill becomes yours: from now on only you change it."""
    skill, kept = find(session, name), record(session)
    if kept["skills"].pop(skill["path"].stem, None) is not None:
        keep_record(session, kept)
    return skill["name"]


def drop(session, name):
    """Out of use at your word, and not learned again. The file is kept."""
    skill, kept = find(session, name), record(session)
    if skill["path"].name == "SKILL.md":
        raise Refusal(f"{skill['name']} is a folder you put there: move {skill['path'].parent} away to stop using it.")
    key = skill["path"].stem
    put_away(session, skill["path"], ".retired")
    kept["skills"].pop(key, None)
    kept["dropped"] = [*[gone for gone in kept["dropped"] if gone != key], key][-200:]
    keep_record(session, kept)
    return skill["name"]


def retired(session):
    """The skills that were put away and can be brought back, by the names restore takes."""
    if not session.vault:
        return []
    root = folder(session)
    names = {path.stem.rpartition("-")[0] for path in (root / ".retired").glob("*.md")}
    return sorted(name for name in names if name and not (root / f"{name}.md").exists())


def restore(session, name):
    """Bring back the last version that was put away, as yours."""
    root, key = folder(session), slug(name)
    found = sorted((root / ".retired").glob(f"{key}-*.md"), key=lambda path: path.stem.rpartition("-")[2])
    found = [path for path in found if path.stem.rpartition("-")[0] == key]
    if not key or not found:
        raise Refusal(f"No skill called {name} was put away.")
    if (root / f"{key}.md").exists():
        raise Refusal(f"There is a skill called {name} in use already.")
    found[-1].replace(root / f"{key}.md")
    kept = record(session)
    kept["skills"].pop(key, None)
    kept["dropped"] = [gone for gone in kept["dropped"] if gone != key]
    keep_record(session, kept)
    return parse(root / f"{key}.md")["name"]


def count(session, key, **more):
    """Note that a learned skill was used, or was followed by a correction."""
    kept = record(session)
    if key in kept["skills"]:
        about = kept["skills"][key]
        for field, value in more.items():
            about[field] = value if field == "last" else about.get(field, 0) + value
        keep_record(session, kept)


def tidy(session, now=None):
    """Put away the learned skills that nobody uses or that keep being corrected. Returns their names with why."""
    now, gone = now or time.time(), []
    learned = [skill for skill in every(session) if skill["learned"]]
    idle = lambda skill: now - max(skill["learned"].get("last", 0), skill["learned"].get("at", now))
    for skill in learned:
        about = skill["learned"]
        if about.get("wrong", 0) >= WRONG:
            gone.append((skill, "it kept being wrong"))
        elif idle(skill) > UNUSED:
            gone.append((skill, "it was never needed"))
    left = [skill for skill in learned if skill not in [one for one, _ in gone]]
    for skill in sorted(left, key=idle, reverse=True)[:max(0, len(left) - MOST)]:
        gone.append((skill, "others are used more"))
    if gone:
        kept = record(session)
        for skill, _ in gone:
            put_away(session, skill["path"], ".retired")
            kept["skills"].pop(skill["path"].stem, None)
        keep_record(session, kept)
    return [(skill["name"], why) for skill, why in gone]
