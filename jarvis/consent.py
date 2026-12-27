"""What counts as agreeing out loud, as opposed to something Jarvis happened to hear.

A call, a video or someone nearby can easily say "okay". So a spoken yes counts only when it starts with
the name and says plainly what to do, and an action that cannot easily be undone needs its own phrase.
Declining needs neither, and the keyboard is not affected.
"""

import re

NAME = re.compile(r"^\s*(?:(?:hey|hello)[\s,.!]+)?jarvis\b[\s,.:;!?-]*", re.I)
EXPLICIT = {
    "approve", "approve it", "approve this", "approve that", "approve once", "approved",
    "i approve", "i approve it", "i approve this", "accept", "accept once", "i accept",
    "allow", "allow it", "allow once", "proceed", "go ahead", "go head", "go a head", "go for it",
    "go ahead and do it", "go ahead and run it", "go ahead and proceed", "you can go ahead",
    "do it", "do that", "run it", "run that", "run the command", "please do", "you can do it", "you can run it",
}
NUMBERS = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8"}

# Commands that delete, overwrite history or reach past this project. A match only asks for more care.
DESTRUCTIVE = tuple(re.compile(pattern, re.I) for pattern in (
    r"(?<![\w.-])(?:rm|rmdir|unlink|shred|srm|trash|mkfs(?:\.\w+)?|sudo|kill|killall|pkill|shutdown|reboot)(?![\w-])",
    r"\bfind\b.*\s-delete\b",
    r"\bgit\b.*\b(?:reset\b.*--hard|clean\b.*\s-\w*f|push\b.*(?:--force|--delete|--mirror|\s-f\b|\s:\S)"
    r"|branch\b.*(?:\s-D\b|--delete)|checkout\s+(?:--|\.)(?=\s|$|[\"'])|restore\b|stash\s+(?:drop|clear)"
    r"|worktree\s+remove|rebase\b|filter-(?:branch|repo))",
    r"\b(?:drop|truncate)\s+(?:table|database|schema|index)\b|\bdelete\s+from\b|\btruncate\s+-",
    r"\b(?:kubectl|helm|terraform|aws|gcloud|az|gh|docker|podman|gsutil)\b.*\b"
    r"(?:delete|destroy|terminate|remove|rm|rmi|rb|prune|purge|uninstall)\b",
    r"\bterraform\b.*\bapply\b",
    r"\bdd\b.*\bof=|\bdiskutil\b.*\b(?:erase|partition)|>\s*/dev/(?:r?disk|sd)",
    r"\b(?:npm|yarn|pnpm)\s+(?:un)?publish\b|\bcurl\b.*(?:-X\s*|--request[ =])DELETE\b",
))
# Tools from connected services that remove or send something.
DESTRUCTIVE_TOOL = re.compile(r"^Use mcp__.*(?:delete|remove|trash|destroy|drop|purge|terminate|discard|wipe|send)",
                              re.I)
WRITES_TEXT = {"Use Write", "Use Edit", "Use NotebookEdit"}  # What they write is not a command.


def words(text):
    found = re.findall(r"[a-z0-9]+", text.lower().replace("’", "'").replace("don't", "do not"))
    return " ".join(NUMBERS.get(word, word) for word in found)


def addressed(text):
    """What was said after the name, or None when it was not said to Jarvis."""
    match = NAME.match(text)
    rest = text[match.end():].strip() if match else ""
    return rest or None


def request_words(text):
    rest = addressed(text)
    phrase = words(rest) if rest else ""
    phrase = re.sub(r" (?:please|thanks|thank you|jarvis)$", "", phrase)
    if phrase != "please do":
        phrase = re.sub(r"^(?:(?:yes|yeah|okay|ok) )?(?:please )?(?!$)", "", phrase)
    return phrase


def agrees(text):
    return request_words(text) in EXPLICIT


def confirms(text, phrase):
    return request_words(text) == words("confirm " + phrase)


def approves(text, approval):
    """Whether these words are enough to allow this approval."""
    return confirms(text, approval.confirm) if approval.confirm else agrees(text)


def phrase_for(title, details):
    """What has to be confirmed for an engine's request: "" when "approve" is enough."""
    if DESTRUCTIVE_TOOL.match(title):
        return "this action"
    if title in WRITES_TEXT:
        return ""
    lines = str(details).replace("\\n", "\n").replace("\\t", " ")
    return "this action" if any(pattern.search(lines) for pattern in DESTRUCTIVE) else ""


def reminder(approval):
    """Said once when a reply fell short, so that how to answer is never a guess."""
    if approval.confirm:
        return f"That can't easily be undone. To go ahead, say: Jarvis, confirm {approval.confirm}."
    return "To approve, say: Jarvis, approve."


def hint(approval):
    """The same, for the screen."""
    said = f"Jarvis, confirm {approval.confirm}" if approval.confirm else "Jarvis, approve"
    return f"Say “{said}” or “no” · F5 approves"
