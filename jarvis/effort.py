"""How hard a request needs thinking about, decided from its words, so that small things stay quick.

This is plain code, so choosing costs no tokens and no time. ``"effort"`` in config.json fixes one level
instead, and ``""`` leaves it to the CLI."""

import re

from .engines import EFFORTS

QUICK, NORMAL, DEEP = "quick", "normal", "deep"

# Work where a wrong answer is costly or the answer is not obvious. These win over how short the request is.
HARD = re.compile(
    r"\b(?:architect\w*|redesign|design|refactor\w*|migrat\w+|secur\w+|vulnerab\w+|race condition|deadlock|concurren\w+|"
    r"root cause|investigat\w+|debug\w*|performance|optimi[sz]\w+|from scratch|end.to.end|"
    r"(?:entire|whole) (?:codebase|project|repo\w*|app)|research|analy[sz]e|trade.?offs?|strategy|"
    r"think (?:hard|harder|carefully|deeply)|thoroughly?|carefully|implement\w*|authenticat\w+|authori[sz]\w+|"
    r"sign.?in|log.?in flow|payments?|data loss|production|"
    r"build (?:a|an|the|this|me|out)\b|why .{0,60}(?:fail|crash|break|broke|slow|hang|error|wrong|not work))", re.I)
# A short look-up or a mechanical step.
SMALL = re.compile(
    r"^\W*(?:(?:hey |ok(?:ay)? |please |can you |could you |just |jarvis[, ]+)*)"
    r"(?:what|which|where|when|who|how (?:many|much|long|are|is)|is|are|do|does|did|show|list|open|read|check|"
    r"tell me|find|run|commit|push|pull|rename|status|play|pause|stop|remind|note|add (?:a )?task|thanks?|"
    r"hi|hello|hey|good (?:morning|afternoon|evening|night)|fix (?:a |the |this )?typo)\b", re.I)
SMALL_WORDS = 16  # A longer request is not treated as small, however it starts.
BARE_WORDS = 5  # One this short is, however it starts.
LONG_WORDS = 70
# "Yes, do it" says nothing about how big "it" is, so the last level stands.
CARRY_ON = re.compile(r"^\W*(?:(?:yes|yeah|yep|sure|ok(?:ay)?|go ahead|do (?:it|that)|carry on|continue|proceed|"
                      r"try again|same)\b\W*){1,3}$", re.I)

# You ask Jarvis itself to think. Anything else that is hard it hands to an agent, which does the thinking.
COUNSEL = re.compile(r"\bthink (?:hard|harder|carefully|deeply)|\b(?:thoroughly?|carefully)\b", re.I)

# Jarvis itself mostly talks and hands out work. Thinking longer about that keeps you waiting and does not word the
# task any better.
LEVELS = {"brain": {QUICK: "low", NORMAL: "low", DEEP: "medium"},
          "worker": {QUICK: "low", NORMAL: "medium", DEEP: "high"}}


def tier(text):
    text = " ".join(str(text).split())
    count = len(text.split())
    if HARD.search(text) or count > LONG_WORDS:
        return DEEP
    if count <= BARE_WORDS or (count <= SMALL_WORDS and SMALL.match(text)):
        return QUICK
    return NORMAL


def level(text, role, setting="auto", last=""):
    """The effort for one request, or "" to leave the CLI's own."""
    if setting != "auto":
        return setting if setting in EFFORTS else ""
    if last and CARRY_ON.match(str(text)):
        return last
    if role == "brain" and COUNSEL.search(str(text)):
        return "high"
    return LEVELS["brain" if role == "brain" else "worker"][tier(text)]
