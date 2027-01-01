"""Responsive terminal interface for engine selection, activity and review."""

import curses
import textwrap
import time
import unicodedata
from datetime import datetime
from functools import lru_cache
from itertools import chain, islice
from pathlib import Path

from . import consent, projects
from .engines import ENGINES, Questions
from .visuals import Orb, waveform


KEYS = (("F2", "Mic"), ("F3", "Voice"), ("F4", "Listen"), ("F5", "Approve"),
        ("F6", "Decline"), ("F7", "Review"), ("F8", "Mic check"))
AWAKE = 5  # Seconds after a key in which every picture counts.

# Per state: six shades for the orb, then two glow hues of four shades each.
SPECTRUM = {
    "c": (29, 36, 42, 48, 121, 194, 29, 35, 42, 84, 30, 37, 43, 86),
    "m": (28, 35, 41, 83, 157, 194, 28, 34, 77, 120, 29, 36, 43, 85),
    "i": (30, 37, 43, 49, 122, 195, 29, 36, 43, 85, 30, 37, 44, 87),
    "v": (29, 36, 42, 78, 120, 194, 28, 35, 41, 84, 30, 37, 43, 50),
    "a": (237, 94, 130, 172, 220, 230, 58, 94, 136, 214, 58, 100, 142, 178),
}


def safe(text):
    if text.isprintable():  # Nearly always, and several hundred times for every picture of the screen.
        return text
    return "".join(char if char.isprintable() else " " for char in text)


@lru_cache(maxsize=4096)
def width_of(char):
    return 0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1


def cells(text):
    return len(text) if text.isascii() else sum(map(width_of, text))


def clip(text, width):
    if text.isascii():
        return text[:max(0, width)]
    result = ""
    length = 0
    for char in text:
        length += width_of(char)
        if length > width:
            break
        result += char
    return result


def wrap(text, width):
    output = []
    for line in text.split("\n"):
        for row in textwrap.wrap(safe(line), width=max(1, width), replace_whitespace=False) or [""]:
            while cells(row) > width:
                part = clip(row, width)
                if not part:
                    break
                output.append(part)
                row = row[len(part):]
            output.append(row)
    return output


class Terminal:
    def __init__(self, window, session, glow=None):
        self.window = window
        self.glow = glow  # Pixel renderer for the orb; None draws it with Braille.
        self.image = None  # Screen area (top, left, columns, rows) holding a picture.
        self.session = session
        self.orb = Orb()
        self.typed_at = time.monotonic()
        self.buffer = ""
        # Reuse recent finished messages while the orb animates. Streaming text changes every frame.
        self.wrap_note = lru_cache(maxsize=8)(wrap)
        self.offset = 0
        self.review_key = None
        self.focus_key = None
        self.voice_draft = ""
        self.shown = self.drafted = (None, 0)  # What was on screen: now, and when the box was begun.
        self.parked = ""  # Words kept out of the box while an approval they were not written for shows.
        self.notice = None  # (prompt, why the box was not sent)
        self.started = time.monotonic()
        self.palette()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        window.keypad(True)
        window.timeout(32)

    def palette(self):
        self.colors = {}
        if not curses.has_colors():
            return
        curses.start_color()
        base, surface, keycap = (232, 233, 236) if curses.COLORS >= 256 else (0, 0, 0)
        colors = {
            "base": (253, 7, base), "edge": (238, 4, base), "frame": (24, 4, base),
            "dim": (247, 7, base), "text": (255, 7, base), "brand": (158, 6, base),
            "time": (109, 7, base), "surface": (253, 7, surface), "muted": (248, 7, surface),
            "panel_edge": (238, 4, surface), "heading": (195, 6, surface), "user": (117, 6, surface),
            "warm": (223, 3, surface), "issue": (216, 3, surface),
            "primary": (158, 6, surface), "key": (252, 7, keycap),
            "hotkey": (222, 3, keycap), "tag": (159, 6, keycap), "selected": (121, 2, keycap),
            "statec": (121, 6, base), "statem": (120, 2, base),
            "statei": (123, 6, base), "statev": (86, 6, base), "statea": (221, 3, base),
        }
        for prefix, shades in SPECTRUM.items():
            for shade, foreground in enumerate(shades, 1):
                low = {"c": 6, "m": 2, "i": 6, "v": 6, "a": 3}[prefix]
                colors[f"{prefix}{shade}"] = (foreground, 4 if shade == 1 or shade > 6 else low, base)
        pairs = {}
        for name, (high, low, background) in colors.items():
            value = (high if curses.COLORS >= 256 else low, background)
            if value not in pairs:
                number = len(pairs) + 1
                if number >= curses.COLOR_PAIRS:
                    self.colors[name] = 0
                    continue
                curses.init_pair(number, *value)
                pairs[value] = curses.color_pair(number)
            self.colors[name] = pairs[value]
        self.window.bkgd(" ", self.colors.get("base", 0))

    def put(self, y, x, text, color="text", bold=False, limit=None):
        if y < 0 or y >= self.height or x < 0 or x >= self.width - 1:
            return
        length = self.width - 1 - x
        if limit is not None:
            length = min(length, limit)
        text = clip(safe(text), length)
        try:
            attr = self.colors.get(color, 0)
            self.window.addstr(y, x, text, attr | (curses.A_BOLD if bold else 0))
        except curses.error:
            pass

    def middle(self, y, x, width, text, color="text", bold=False):
        text = clip(text, width)
        self.put(y, x + max(0, (width - cells(text)) // 2), text, color, bold, width)

    def frame(self, top, left, bottom, right, color, title="", fill=None):
        if bottom - top < 2 or right - left < 3:
            return
        width = right - left - 1
        self.put(top, left, "╭" + "─" * width + "╮", color)
        self.put(bottom, left, "╰" + "─" * width + "╯", color)
        for y in range(top + 1, bottom):
            if fill:
                self.put(y, left + 1, " " * width, fill)
            self.put(y, left, "│", color)
            self.put(y, right, "│", color)
        if title:
            self.put(top, left + 3, f" {title} ", color, True, width - 3)

    def shade(self, y, x, width, label, tone):
        self.put(y, x, " " + clip(label, max(0, width - 2)).ljust(max(0, width - 2)) + " ", tone)

    def footer(self, y, x, width, approval):
        state = self.session
        right = x + width
        for key, name in KEYS:
            size = len(key) + len(name) + 5
            if x + size > right:
                self.put(y, x, "/help", "dim", limit=right - x)
                break
            engaged = (key == "F2" and state.capturing) or (key == "F3" and state.voice) or (key == "F7" and state.review_enabled)
            tone = "hotkey" if approval and key in {"F5", "F6"} else "selected" if engaged else "key"
            self.put(y, x, f" {key} ", tone, True)
            self.put(y, x + len(key) + 3, name, "dim")
            x += size

    def strip(self, y, x, width):
        """One line naming every agent and what it is doing."""
        state = self.session
        marks = {"working": ("●", "statev"), "waiting for you": ("▲", "statea"), "offline": ("✕", "statea"),
                 "starting": ("◌", "statev"), "idle": ("○", "dim")}
        entries = []
        for agent in state.fleet.visible():
            mark, tone = marks[state.conductor.state(agent)]
            focused = agent is state.fleet.focused
            entries.append((mark, agent.label, agent.workspace, tone, focused))
        detailed = sum(cells(f"{m} {name} {where}") + 3 for m, name, where, _, _ in entries) <= width
        right = x + width
        for mark, name, where, tone, focused in entries:
            text = f"{mark} {name}" + (f" {where}" if detailed and where else "")
            if x + cells(text) > right:
                self.put(y, x, "…", "dim")
                break
            self.put(y, x, text, "tag" if focused else tone, focused)
            x += cells(text) + 3

    def board(self, y, x, width, agents):
        """A line for each agent: who, where, what it is doing and for how long."""
        state = self.session
        now = time.monotonic()
        for row, agent in enumerate(agents):
            status = state.conductor.state(agent)
            job = state.progress.jobs.get(agent.id)
            doing, tone = status, "dim"
            if status == "waiting for you":
                mark, tone, doing = "▲", "statea", "needs your answer"
            elif status == "offline":
                mark, tone = "✕", "statea"
            elif job:
                mark, tone = "●", "statev"
                doing = " · ".join(filter(None, (state.progress.doing(job), f"{max(1, round(job.elapsed(now) / 60))} min",
                                                 state.worklog.brief(agent))))
            else:
                mark = "○"
            focused = agent is state.fleet.focused
            number = state.cards.number_of(agent)
            name = f"{mark} {agent.label}" + (f" #{number}" if number else "")
            self.put(y + row, x, name, "tag" if focused else tone, focused)
            where = self.project(agent) if agent.role == "worker" else agent.workspace
            self.put(y + row, x + 14, clip(where, 34), "time", limit=width - 14)
            self.put(y + row, x + 50, doing, tone, limit=width - 50)

    def whereabouts(self, y, x, width, agent):
        """The project in front of you, with its branch and what is uncommitted there. Jarvis itself is on no
        project, so beside it are the work folder and who is working where."""
        state = self.session
        if agent.role in {"brain", "secretary", "services", "browser"}:
            workers = [worker for worker in state.fleet.visible() if worker.role == "worker"]
            folder = str(projects.default_folder(state)).replace(str(Path.home()), "~", 1)
            text = f"⌂  Work folder {folder}"
            self.put(y, x, text, "dim", limit=width)
            busy = " · ".join(f"{worker.label} → {self.project(worker)}" for worker in workers)
            self.put(y, x + cells(text) + 3, busy or "no project open", "time" if busy else "dim",
                     limit=width - cells(text) - 3)
            return
        folder = agent.cwd
        found = state.worklog.place(folder)
        branch = clip(found.line(), width // 2) if found else ""
        room = width - (cells(branch) + 3 if branch else 0)
        name = clip("⌂  " + str(folder), room)
        self.put(y, x, name, "dim")
        if branch:
            self.put(y, x + cells(name) + 3, branch, "time")

    def project(self, agent):
        """"billing ⎇ main", or only the name until the branch is known."""
        branch = self.session.worklog.branch(agent)
        return " ".join(filter(None, (agent.workspace or agent.cwd.name,
                                      branch and (f"({branch})" if branch == "no git" else f"⎇ {branch}"))))

    def work(self, top, left, bottom, right):
        """A card under the conversation with the work under way or just done. Returns the row the
        conversation ends on; with too little height it keeps everything."""
        state = self.session
        room = (bottom - top + 1) // 2 - 2
        found = state.worklog.shown() if room >= 4 else None
        if not found:
            return bottom
        rows = state.worklog.card(found, min(room, 12))
        start = bottom - len(rows) - 1
        self.frame(start, left, bottom, right, "frame", f"Work · {found.agent.label} on {found.workspace}", "surface")
        x, width = left + 3, right - left - 5
        for y, (text, tone, counts) in enumerate(rows, start + 1):
            space = width - (cells(counts) + 2 if counts else 0)
            if cells(text) > space:  # The end of a path says more than its start.
                text = f"{text[:2]}…{text[2:][-(space - 3):]}" if counts else clip(text, space - 1) + "…"
            self.put(y, x, text, tone, limit=space)
            if counts:
                self.put(y, x + width - cells(counts), counts, "muted")
        return start - 1

    def stage_status(self, approval, question, label):
        state = self.session
        notice = self.notice[1] if self.notice and self.same(self.notice[0], self.prompt()) else ""
        if state.mic_test:
            return "MICROPHONE CHECK", "Speak freely · F8 or Esc to return", "m", "listen"
        if question:
            hint = "Type now or speak after playback" if state.speaking else "Say “Jarvis, …” or type your answer"
            hint = notice or state.approval_feedback or hint
            return "WAITING FOR AN ANSWER", hint, "a", "review"
        if approval:
            hint = consent.hint(approval) if approval.can_allow else "Decline this request with F6"
            if approval.can_allow and state.speaking:
                hint = "Type now or speak after playback"
            hint = notice or state.approval_feedback or hint
            return "APPROVAL REQUESTED", hint, "a", "review"
        if state.review:
            return "REVIEW VOICE REQUEST", "Edit below · Enter sends · Esc discards", "a", "review"
        if state.talking:
            hint = "Say “Jarvis, stop” or press Esc" if getattr(state, "talk_over", False) else "Esc stops playback"
            return "SPEAKING", hint, "i", "voice"
        if state.selected is None:
            hint = "Say “Use Codex” or “Use Claude Code”" if state.mic and state.can_recognize is not False else "Press 1 or 2"
            if state.heard:
                hint = f"Hearing: {state.heard}"
            elif state.speech_feedback:
                hint = state.speech_feedback
            elif state.transcribing:
                hint = "Voice detected · transcribing…"
            elif state.picker_heard:
                hint = f"No engine matched: {state.picker_heard}"
            return "CHOOSE AN ENGINE", hint, "c", "idle"
        if state.listening:
            hint = state.heard or state.speech_feedback
            if not hint:
                if state.speech_state in {"checking", "retrying", "blocked"}:
                    hint = state.speech_message
                elif state.transcribing:
                    hint = "Voice detected · transcribing…"
                else:
                    hint = "Say a follow-up" if state.followup else "Say your request"
                    if state.conversing:
                        hint = "Talk freely · “that's all” to finish"
            return "LISTENING", hint, "m", "listen"
        if state.busy:
            return "WORKING", label, "v", "work"
        if state.engine_failed:
            return "ENGINE OFFLINE", "Use /engine to reconnect", "a", "idle"
        if not state.ready:
            return "CONNECTING", label, "v", "work"
        hint = "Hey Jarvis · double clap" if state.mic else "Type a request below"
        if state.mic and state.speech_state in {"blocked", "retrying", "checking"}:
            hint = f"Speech {state.speech_state} · F8 Mic check"
        return "STANDBY", hint, "c", "idle"

    def prompt(self):
        """What the box would answer now: the request in front and, for questions, which one."""
        request = self.session.requests[0] if self.session.requests else None
        return request, len(request.answers) if isinstance(request, Questions) else 0

    @staticmethod
    def same(one, other):
        return one[0] is other[0] and one[1] == other[1]

    def follow(self):
        """Keep the box in step with what is about to be shown."""
        state = self.session
        self.shown = self.prompt()
        if state.review != self.voice_draft:
            self.voice_draft = state.review
            self.buffer, self.parked = state.review, ""
            self.drafted = (None, 0)  # Speech is only held for checking while nothing is being asked.
        if self.parked and not self.buffer and not state.requests:
            self.buffer, self.parked, self.drafted = self.parked, "", (None, 0)

    def hold(self):
        """Enter on words begun before what is on screen now. They were not meant for it, so nothing is
        sent: an old “yes” must never approve something that has appeared since."""
        now = self.prompt()
        if now[0] and not isinstance(now[0], Questions):
            self.parked, self.buffer = self.buffer, ""
            message = "Not sent: typed before this approval appeared."
        else:
            self.drafted = now
            message = "Not sent: what is asked changed. Enter sends it."
        self.notice = (now, message)
        if not now[0]:
            self.session.log("System", message)

    def draw(self):
        self.height, self.width = self.window.getmaxyx()
        h, w = self.height, self.width
        window, state = self.window, self.session
        window.erase()
        previous, self.image = self.image, None
        if h < 18 or w < 48:
            self.put(1, 2, "J A R V I S", "brand", True)
            self.put(3, 2, "Resize to at least 48 × 18.")
            self.show(previous)
            return

        approval = state.requests[0] if state.requests and not state.holding_back() else None
        question = isinstance(approval, Questions)
        key = (approval.owner, approval.key, len(approval.answers) if question else 0) if approval else None
        focused = state.fleet.focused
        if focused.id != self.focus_key:
            self.focus_key, self.offset = focused.id, 0
        self.follow()
        if key != self.review_key:
            self.review_key, self.offset = key, 0

        left, right = 2, w - 3
        label = ENGINES[focused.engine_key][0] if state.selected else "Select engine"
        if focused.name:
            label = f"{focused.name} · {label}"
        runtime = "DEMO" if state.args.demo else "READY" if state.ready else "OFFLINE" if state.engine_failed else ""
        status, hint, prefix, phase = self.stage_status(approval, question, label)
        tone = "state" + prefix
        accent = f"{prefix}3"
        clock = datetime.now().strftime("%H:%M")
        header = f" {label}  /  {runtime} " if runtime else f" {label} "
        if state.hands.granted:
            header = " HANDS ON " + header
        self.put(1, left + 1, "◈  J A R V I S", "brand", True)
        self.put(1, right - len(clock), clock, "time")
        self.put(1, max(left + 17, right - len(clock) - len(header) - 3), header, "tag", limit=right - left - 27)
        self.whereabouts(2, left + 1, right - left - 2, focused)
        top, bottom = 4, h - 7
        workers = [agent for agent in state.fleet.visible() if agent.id != state.fleet.primary_id]
        if workers and h >= 30 and w >= 90:
            self.board(3, left + 1, right - left - 1, workers)
            top = 3 + len(workers)
        elif len(state.fleet.visible()) > 1:
            self.strip(3, left + 1, right - left - 1)
        cards = state.cards.summary() if h >= 30 and w >= 90 else ""
        if cards:  # One line under the agents, or under the folder when there are none.
            row = top if workers else 3
            self.put(row, left + 1, f"▤  Board   {cards}", "time", limit=right - left - 2)
            top = max(top, row + 1)
        wide = w >= 90
        compact = not wide and h < 24
        if wide:
            stage_right = left + min(right - left - 36, round((right - left) * 0.56))
            panel_top, panel_left = top, stage_right + 2
            stage_bottom = bottom
        elif compact:
            stage_right = right
            stage_bottom = top + 2
            panel_top, panel_left = stage_bottom + 1, left
        else:
            stage_right = right
            stage_bottom = top + max(7, (bottom - top) // 2)
            panel_top, panel_left = stage_bottom + 1, left

        t = time.monotonic() - self.started
        stage_width = stage_right - left - 1
        if compact:
            self.put(top, left + 2, f"◈  {status}", tone, True, stage_width)
            self.put(top + 1, left + 2, hint, "dim", limit=stage_width - 2)
        else:
            self.frame(top, left, stage_bottom, stage_right, accent, "Audio field")
            trace_height = 2 if wide and h >= 26 else 0
            orb_height = max(1, stage_bottom - top - trace_height - (5 if trace_height else 3))
            pixels = self.glow is not None and self.glow.alive
            if pixels:
                # The picture has its own voice wave, so it also takes the trace's rows.
                orb_height = max(1, stage_bottom - top - (5 if trace_height else 3))
                self.image = (top + 1, left + 1, stage_width, orb_height)
                self.glow.request(stage_width, orb_height, t=t, level=state.level, state=phase,
                                  wave=state.wave, reduced=state.args.reduced_motion)
            else:
                for y, x, text, shade in self.orb.frame(stage_width, orb_height, t, state.level, phase, state.args.reduced_motion):
                    self.put(top + 1 + y, left + 1 + x, text, f"{prefix}{shade}")
            text_y = top + orb_height + 1
            self.middle(text_y, left + 1, stage_width, f"◆  {status}", tone, True)
            self.middle(text_y + 1, left + 2, stage_width - 2, hint, "dim")
            if trace_height:
                wave_width = max(1, stage_width - 8)
                trace = () if pixels else waveform(wave_width, trace_height, state.wave, state.args.reduced_motion)
                for y, x, text, shade in trace:
                    self.put(text_y + 2 + y, left + 5 + x, text, f"{prefix}{shade}")
                mic = "MIC LIVE" if state.capturing else "MIC ON" if state.mic else "MIC OFF"
                voice = "VOICE ON" if state.voice else "VOICE OFF"
                phases = {"ready": "SPEECH READY", "checking": "SPEECH STARTING",
                          "blocked": "SPEECH OFF", "retrying": "SPEECH RETRYING"}
                audio = [mic]
                if state.mic and state.speech_state in phases:
                    audio.append(phases[state.speech_state])
                audio.append(voice)
                level = f"{state.mic_db} dBFS"
                if state.capturing and state.mic_db is not None and len("   ·   ".join([*audio, level])) <= stage_width:
                    audio.insert(-1, level)
                self.middle(text_y + (3 if pixels else 4), left + 1, stage_width, "   ·   ".join(audio), "dim")

        title = "Approval" if approval and not question else "Question" if question else "Diagnostics" if state.mic_test else "Engines" if state.selected is None else "Conversation"
        if len(state.fleet.visible()) > 1 and title in {"Approval", "Question", "Conversation"}:
            owner = state.fleet.get(approval.owner) if approval else focused
            title += f" · {owner.label}" if owner else ""
        panel_width = right - panel_left - 3
        panel_bottom = bottom
        if wide and title.startswith("Conversation"):
            panel_bottom = self.work(panel_top, panel_left, bottom, right)
        self.frame(panel_top, panel_left, panel_bottom, right, "a3" if approval else "frame", title, "surface")
        self.panel(panel_top + 1, panel_left + 2, panel_width, panel_bottom, approval, compact)

        composer_top = h - 6
        self.frame(composer_top, left, h - 3, right, accent if state.review else "edge", fill="surface")
        self.put(composer_top + 1, left + 2, "›", tone, True)
        visible = clip(self.buffer[::-1], w - 12)[::-1]
        if visible != self.buffer:
            visible = "…" + visible[1:]
        placeholder = "1 Codex   /   2 Claude Code" if state.selected is None else "Type a request or /help"
        if question:
            placeholder = "Type your answer"
        elif approval:
            placeholder = "Type yes or no" if approval.can_allow else "Type no to decline"
        if state.review:
            placeholder = "Edit the voice request"
        if state.mic_test:
            placeholder = "Say a phrase to test transcription"
        self.put(composer_top + 1, left + 5, visible or placeholder, "surface" if visible else "muted",
                 limit=right - left - 6)
        if visible and (state.args.reduced_motion or int(t * 2) % 2 == 0):
            self.put(composer_top + 1, left + 5 + cells(visible), "▏", "primary")
        self.footer(h - 2, left + 1, right - left - 1, approval)
        self.show(previous)

    def show(self, previous):
        """Send the text to the terminal, then lay the picture over its empty area."""
        if self.glow and self.image != previous:
            self.window.clearok(True)  # curses cannot see the old picture, so wipe everything.
            self.glow.redraw()
        self.window.refresh()
        if self.image:
            self.glow.paint(*self.image)

    def panel(self, y, x, width, bottom, approval, compact):
        state = self.session
        rows = max(1, bottom - y)
        if state.mic_test:
            signal = f"{state.mic_db} dBFS" if state.mic_db is not None and time.monotonic() - state.mic_at < 0.6 else "no input samples"
            self.put(y, x, "Microphone input · " + signal, "heading", True, width)
            written = wrap(state.speech_message, width)
            transcript = state.heard or state.last_heard
            if not transcript and rows == 2:
                self.put(y + 1, x, written[0], "muted", limit=width)
                return
            for index, line in enumerate(written[:max(0, min(2, rows - 2))], 1):
                self.put(y + index, x, line, "muted", limit=width)
            start = min(bottom - 1, y + min(2, len(written)) + 1)
            lines = wrap(("Heard: " + transcript) if transcript else
                         state.speech_feedback or ("Voice detected · transcribing…" if state.transcribing else
                                                   "Say any phrase. The words will appear here."), width)
            for index, line in enumerate(lines[:bottom - start]):
                self.put(start + index, x, line, "surface", limit=width)
            return
        if approval:
            if isinstance(approval, Questions):
                question = approval.current
                title = f"Question {len(approval.answers) + 1} of {len(approval.prompts)}"
                choices = [f"{index}. {option['label']}   {option.get('description', '')}"
                           for index, option in enumerate(question.get("options") or [], 1)]
                details = "\n".join([question["question"], *choices])
                choice = "Commas for several · =words sends them as is" if question.get("multiSelect") \
                    else "Say or type · =words sends as is · Esc skips"
            else:
                title = approval.title
                details = "\n\n".join(filter(None, [approval.question, approval.details]))
                choice = "F5 Approve once    F6 Decline" if approval.can_allow else "F6 Decline"
            self.put(y, x, title, "warm", True, width)
            start = y + (2 if rows >= 6 else 1)
            detail = wrap(details, width)
            count = max(1, bottom - 1 - start)
            offset = min(self.offset, max(0, len(detail) - count))
            for index, line in enumerate(detail[offset:offset + count]):
                if start + index < bottom - 1:
                    self.put(start + index, x, line, "surface", limit=width)
            if rows >= 6:
                if len(detail) > count:
                    self.put(y + 1, x, f"PgUp / PgDn · {offset + 1}–{min(len(detail), offset + count)} of {len(detail)}", "muted", limit=width)
                else:
                    self.put(y + 1, x, "─" * width, "panel_edge")
            self.shade(bottom - 1, x, width, choice, "hotkey")
            return

        if state.selected is None:
            if rows >= 8:
                self.put(y + 1, x + 1, "Choose an engine", "heading", True, width - 2)
                for row, title, detail in ((y + 3, "[1] Codex", "OpenAI CLI"),
                                           (y + 5, "[2] Claude Code", "Anthropic CLI")):
                    self.shade(row, x, width, title, "tag")
                    if width >= 27:
                        self.put(row, x + width - len(detail) - 2, detail, "key")
                hint = state.audio_problem or ("Say “Use Codex” or “Use Claude Code”." if state.mic else "Press 1 or 2.")
                self.put(y + 7, x + 1, hint, "muted", limit=width - 2)
            else:
                self.put(y, x, "Choose an engine", "heading", True, width)
                self.put(y + 1, x, "[1] Codex    [2] Claude Code", "surface", True, width)
            return

        inset = 0 if compact else 1
        x += inset
        width -= 2 * inset
        activity = rows >= 5 and state.activity
        if activity:
            self.put(bottom - 2, x, "─" * width, "panel_edge")
            self.put(bottom - 1, x, "↳ " + state.activity[-1], "muted", limit=width)

        count = max(1, rows - (2 if activity else 0))
        # Walk backwards only far enough to fill the viewport and tell whether PgUp has more.
        history = self.history(width, compact)
        first = next(history, None)
        if first and first[0]:  # Skip a trailing blank row.
            history = chain([first], history)
        content = list(islice(history, count + self.offset + 1))
        offset = min(self.offset, max(0, len(content) - count))
        if len(content) > count + offset:
            self.put(y - 1, x + max(0, width - 16), " ↑ PgUp for more ", "muted")
        for index, (line, color, bold) in enumerate(reversed(content[offset:offset + count])):
            self.put(y + index, x, line, color, bold, width)

    def history(self, width, compact):
        """Conversation rows, newest first, including the live response and voice draft."""
        state = self.session
        if state.review:
            for entry in reversed(wrap(self.buffer, width)):
                yield entry, "surface", False
            yield "HEARD · EDIT BELOW · ENTER SENDS", "user", True
        partial = (state.fleet.focused.label, state.partial)
        for note in chain([partial], reversed(state.notes)):
            role, text = note
            if not text:
                continue
            if not compact:
                yield "", "surface", False
            lines = wrap(text, width) if note is partial else self.wrap_note(text, width)
            for entry in reversed(lines):
                yield entry, "surface", False
            color = {"You": "user", "Engine": "issue", "System": "muted", "Audio": "muted"}.get(role, "heading")
            yield role.upper(), color, True

    def key(self, key):
        state = self.session
        if key in ("\x03", "\x04"):
            return False
        if key in ("\n", "\r", curses.KEY_ENTER):
            if self.buffer.strip().lower() == "/quit":
                return False
            self.offset = 0
            if self.buffer.strip() and not self.same(self.drafted, self.prompt()):
                self.hold()
                return True
            if state.review and not state.requests:
                state.submit_review(self.buffer)
            else:
                if state.review and self.buffer.strip():  # The spoken draft went as typed words.
                    state.review = self.voice_draft = ""
                    state.capture(force=True)
                state.input(self.buffer)
            self.buffer = ""
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            self.buffer = self.buffer[:-1]
        elif key == "\x15":
            self.buffer = ""
        elif key == "\x1b":
            if state.busy or state.requests or state.listening or state.talking or state.mic_test or state.review:
                state.cancel()
            else:
                self.buffer = ""
        elif key in ("\t", curses.KEY_BTAB) and len(state.fleet.visible()) > 1:
            state.conductor.focus(state.fleet.cycle(1 if key == "\t" else -1))
        elif key == curses.KEY_F2:
            if state.audio:
                state.mic = not state.mic
                state.capture()
        elif key == curses.KEY_F3:
            state.toggle_voice()
        elif key == curses.KEY_F4:
            state.listen_key()
        elif key == curses.KEY_F5:
            state.decide(True, written=True)
        elif key == curses.KEY_F6:
            state.decide(False)
        elif key == curses.KEY_F7:
            state.review_enabled = not state.review_enabled
            state.log("Audio", "Review every spoken request." if state.review_enabled else "Review uncertain speech only.")
        elif key == curses.KEY_F8:
            state.toggle_mic_test()
        elif key == curses.KEY_PPAGE:
            self.offset = max(0, self.offset - 4) if state.requests else self.offset + 4
        elif key == curses.KEY_NPAGE:
            self.offset = self.offset + 4 if state.requests else max(0, self.offset - 4)
        elif state.selected is None and not state.mic_test and not self.buffer and key in ("1", "2"):
            state.input(key)
        elif isinstance(key, str) and key.isprintable() and len(self.buffer) < 8000:
            if not self.buffer:
                self.drafted = self.shown
            self.buffer += key
        return True

    def quiet(self):
        """Nobody talks, types or waits for anything, so the picture needn't be drawn as often."""
        state = self.session
        return not (state.requests or state.listening or state.talking or state.transcribing
                    or any(agent.busy for agent in state.fleet)) and time.monotonic() - self.typed_at > AWAKE

    def run(self):
        waiting = False
        while True:
            self.session.update()
            waiting = not waiting and self.quiet()  # Every other time, then. What is said or typed is seen at once.
            if not waiting:
                self.draw()
            try:
                key = self.window.get_wch()
            except curses.error:
                continue
            self.typed_at, waiting = time.monotonic(), True
            if not self.key(key):
                return
