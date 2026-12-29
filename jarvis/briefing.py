"""What Jarvis tells you out loud when work is done, kept so that you can ask to hear it again."""

import re
import time

from .memory import stamp
from .speech import SENTENCE, plain

LONGEST = 2600  # Characters of one briefing: about three minutes aloud.
PIECE = 300  # A briefing is said a few sentences at a time, so a question never waits long behind it.
KEPT = 20
FRESH = 3 * 24 * 3600  # Unheard work older than this is no longer news.


def sentences(text):
    """``text`` cut after each sentence."""
    found, start = [], 0
    for match in SENTENCE.finditer(text):
        found.append(text[start:match.end()].strip())
        start = match.end()
    found.append(text[start:].strip())
    return [sentence for sentence in found if sentence]


def pieces(text, size=PIECE):
    """``text`` as short runs of whole sentences. A sentence longer than ``size`` is cut between words."""
    found, run = [], ""
    for sentence in sentences(" ".join(text.split())):
        while len(sentence) > size:
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > 0 else size
            found.extend(filter(None, (run, sentence[:cut])))
            run, sentence = "", sentence[cut:].strip()
        if run and len(run) + len(sentence) + 1 > size:
            found.append(run)
            run = ""
        run = f"{run} {sentence}".strip()
    if run:
        found.append(run)
    return found


def headline(text, limit=300):
    """The opening of a briefing, for the screen and for other agents."""
    opening = pieces(text, limit)
    return opening[0] if opening else ""


def points(report):
    """The paragraphs, headings and list items of a written report, without its code and tables."""
    report = re.sub(r"(?ms)^[ \t]*(```|~~~).*?(?:^[ \t]*\1[ \t]*$|\Z)", "", report)
    found, paragraph = [], []

    def close():
        if paragraph:
            found.append(" ".join(paragraph))
            paragraph.clear()

    for line in report.splitlines():
        line = line.strip()
        item = re.match(r"(?:#{1,6}|[-*+]|\d{1,2}[.)])\s+(.*)", line)
        if item:
            close()
            paragraph.append(item[1])
        elif not line or line.startswith(("|", "<")):
            close()
        else:
            paragraph.append(line)
    close()
    return [point for point in map(plain, found) if any(char.isalnum() for char in point)]


def from_report(report, limit=LONGEST):
    """A briefing made from the written report, for when the engine sent none: each point's first sentence."""
    said, left = "", 0
    for number, point in enumerate(points(report)):
        first = " ".join(sentences(point)[:3 if number == 0 else 1])  # The opening usually says the outcome.
        if not first.endswith((".", "!", "?", "…")):
            first = first.rstrip(":;,") + "."
        if left or len(said) + len(first) + 1 > limit:
            left += 1
        else:
            said = f"{said} {first}".strip()
    if left:
        said += f" There {'is one more point' if left == 1 else f'are {left} more points'} I haven't read out."
    return said.strip()


class Briefings:
    """The last pieces of finished work, and whether you have heard about each."""

    def __init__(self, store):
        self.store = store
        self.ending = {}  # The last piece of a briefing being said -> the records it covers.

    def all(self):
        return self.store.read("briefings.json", [])

    def add(self, who, task, said):
        records = self.all()
        record = {"id": max((kept["id"] for kept in records), default=0) + 1, "who": who,
                  "task": " ".join(task.split())[:200], "when": stamp(), "at": time.time(), "said": said,
                  "heard": False}
        self.store.write("briefings.json", [*records, record][-KEPT:])
        return record

    def unheard(self):
        return [record for record in self.all() if not record["heard"] and time.time() - record["at"] < FRESH]

    def latest(self, who=""):
        return next((record for record in reversed(self.all())
                     if not who or record["who"].lower() == who.lower()), None)

    def expect(self, records, line):
        """``line`` is about to be said. Once its last piece has been, ``records`` count as heard."""
        last = pieces(line)
        if last:
            self.ending[last[-1]] = [record["id"] for record in records]

    def played(self, piece):
        covered = self.ending.pop(piece, None)
        if covered:
            self.store.write("briefings.json", [{**record, "heard": True} if record["id"] in covered else record
                                                for record in self.all()])
