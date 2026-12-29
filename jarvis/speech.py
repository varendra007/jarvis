"""Handle voice summaries and split streamed Markdown into speech-sized pieces."""

import re
from uuid import uuid4

SENTENCE = re.compile(r"[.!?…](?:[”’\")\]]*)\s+")


def plain(text):
    text = re.sub(r"\[\[.*?\]\]", "", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"^\s*(?:[-+>] |#{1,6}\s+)", "", text)
    text = re.sub(r"[\x00-\x1f`*_]", " ", text)
    return " ".join(text.split())


def gist(text, limit=220):
    """The opening sentences of a progress note, short enough to say while work carries on."""
    paragraph = re.split(r"```|~~~|\n\s*\n", text.strip())[0]
    line = " ".join(filter(None, (plain(part) for part in paragraph.splitlines())))
    if len(line) > limit:
        ends = [match.end() for match in SENTENCE.finditer(line) if match.end() <= limit]
        line = line[:ends[-1]] if ends else line[:limit].rsplit(" ", 1)[0] + "."
    return line.strip() if any(char.isalnum() for char in line) else ""


class SpokenReply:
    """Remove the voice-only trailer from streamed engine text."""

    def __init__(self):
        tag = f"jarvis-voice-{uuid4().hex}"
        self.opening = f"<{tag}>"
        self.closing = f"</{tag}>"
        self.pending = ""
        self.summary = ""

    def prompt(self, request):
        return (
            f"{request}\n\n"
            "Jarvis voice output for this turn only: give the full written answer as usual. "
            "Progress notes you write while working are read aloud, so keep each to one plain sentence. "
            "At the end of your final reply, append a voice-only briefing in the user's language. "
            "The user listens to it instead of reading your answer, so brief them the way a colleague "
            "would after doing a job for them. For a quick question or a small action, one or two "
            "sentences. For finished work, a report, research, a review or a list: say first what you "
            "did and how it came out; then go through every finding, change or recommendation, one "
            "short sentence each and in order, with a few words on why it matters; then say what is "
            "still open or unchecked and what the user should do next. Don't leave items out or send "
            "them to the written text. Speak in the first person, with everyday words and "
            "contractions, in whole sentences with no Markdown, lists, symbols, code names, commands, "
            "URLs, or file paths. Keep it under 2400 characters. "
            f"Open the briefing with {self.opening} "
            f"and close it with {self.closing}."
        )

    def push(self, text="", final=False):
        self.pending += text
        visible = []
        while self.pending:
            before, opening, after = self.pending.partition(self.opening)
            if not opening:
                # Hold a possible opening tag split between two deltas.
                start = before.rfind("<")
                if not final and start >= 0 and self.opening.startswith(before[start:]):
                    visible.append(before[:start])
                    self.pending = before[start:]
                else:
                    visible.append(before)
                    self.pending = ""
                break

            visible.append(before)
            summary, closing, tail = after.partition(self.closing)
            if not closing:
                self.pending = opening + after
                if final:
                    visible.append(self.pending)
                    self.pending = ""
                break
            if summary.strip():
                self.summary = summary.strip()
            self.pending = tail
        return "".join(visible)


class SpeechText:
    def __init__(self):
        self.buffer = ""
        self.fence = None

    def push(self, text="", final=False):
        self.buffer += text
        chunks = []
        while self.buffer:
            stripped = self.buffer.lstrip(" \t")
            marker = stripped[:3] if stripped.startswith(("```", "~~~")) else None
            if self.fence or marker or (
                not final and stripped and ("```".startswith(stripped) or "~~~".startswith(stripped))
            ):
                line, newline, tail = self.buffer.partition("\n")
                if not newline and not final:
                    break
                if not self.fence:
                    self.fence = marker
                    chunks.append("I've put the code in the terminal.")
                elif marker == self.fence and line.strip().strip(marker[0]) == "":
                    self.fence = None
                self.buffer = tail
                continue

            line, newline, tail = self.buffer.partition("\n")
            boundary = SENTENCE.search(line)
            if boundary and boundary.end() >= 16:
                end = boundary.end()
            elif len(line) > 300:
                end = line.rfind(" ", 0, 285)
                if end < 100:
                    end = 285
            elif newline:
                end = len(self.buffer) - len(tail)
            elif final:
                end = len(self.buffer)
            else:
                break

            chunk = plain(self.buffer[:end])
            self.buffer = self.buffer[end:]
            if chunk and any(char.isalnum() for char in chunk):
                chunks.append(chunk)
        if final:
            self.fence = None
        return chunks
