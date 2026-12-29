"""Music as a screen saver.

After a quiet minute, with nobody talking to Jarvis and nobody at the keyboard or mouse, Jarvis asks whether you
would like some music, and plays YouTube Music only if you say yes.

A yes lasts until you say "stop the music" (or /music off), across restarts of Jarvis: it is never asked again
in the meantime. The music pauses while you or Jarvis talk and comes back by itself after a quiet minute. A
pause you make in YouTube Music is left alone.
"""

import re
import time
from pathlib import Path

from . import consent, mac

ASK = "Would you like some music?"
DELAY = 60  # Seconds of quiet before asking. "music_after_seconds" in config.json.
ANSWER = 20  # Seconds to answer. Saying nothing means no.
GAP = 600  # At least this long between two questions, however you come and go.
AFTER_NO = 3600  # After a "no" or a "stop", restarts included.
START_WAIT = 30  # Seconds for the music to begin before saying that it did not.
SETTLE = 1.5  # Seconds of quiet before music of your own comes back.
NUDGE = 3  # Seconds for a paused page to carry on before it is asked to start.
APP = Path("~/Applications/Chrome Apps.localized/YouTube Music.app")

# "Jarvis, stop the music", in the ways it tends to be said.
SAID_TO = r"(?:(?:hey|hello|ok|okay) )?(?:jarvis )?(?:(?:please|can you|could you) )?"
SAID_AFTER = r"(?: please)?(?: now)?(?: for (?:a )?(?:moment|minute|second|sec))?(?: jarvis)?"
STOP = re.compile(
    SAID_TO + r"(?:(?:stop|turn off|switch off|shut off|kill) (?:the |this |my |that )?(?:music|song)|"
    r"(?:turn|switch|shut) (?:the |this |my |that )?(?:music|song) off|(?:the )?music stop)" + SAID_AFTER)
# The next song. Words that name a song are clear; "skip this" is taken only while there is music.
NEXT = re.compile(SAID_TO + r"(?:(?:skip|change) (?:the |this |that )?(?:song|track)|(?:play )?(?:the )?next "
                  r"(?:song|track)|skip to the next (?:one|song|track))" + SAID_AFTER)
NEXT_BARE = re.compile(SAID_TO + r"(?:skip this(?: one)?|next one)" + SAID_AFTER)
# Only a hush: it comes back.
PAUSE = re.compile(SAID_TO + r"pause (?:the |this |my |that )?(?:music|song)" + SAID_AFTER)
NAMES_MUSIC = re.compile(r"\b(?:music|songs?|play)\b")
LEADING = consent.YES | consent.FILLERS | {"and", "can you", "could you", "i want to hear", "i would like"}
ANYTHING = {"", "music", "some music", "something", "anything", "it", "that", "some", "whatever", "songs"}


def asked_for(text):
    """What a plain "yes, play lofi" names: "lofi", or "" when it names nothing. None when it is not that plain."""
    tokens = consent.words(text).split()
    while tokens:
        for length in (4, 3, 2, 1):
            if " ".join(tokens[:length]) in LEADING:
                del tokens[:length]
                break
        else:
            break
    if tokens[:1] == ["play"]:
        rest = tokens[1:]
    elif tokens[:2] == ["put", "on"]:
        rest = tokens[2:]
    else:
        return None
    while rest and rest[0] in {"me", "some", "a", "an", "the", "us"}:
        rest = rest[1:]
    while rest and rest[-1] in {"please", "thanks", "jarvis", "music"}:
        rest = rest[:-1]
    # A condition or a long sentence wants reading properly.
    if len(rest) > 8 or {"but", "not", "no", "later", "after", "if", "unless"} & set(rest):
        return None
    name = " ".join(rest)
    return "" if name in ANYTHING else name


class ScreenSaver:
    def __init__(self, session):
        self.session = session
        self.judge = None  # Set by the app: consent.judge_music.
        self.asking = False
        self.asked = False  # Already asked during this idle stretch.
        self.asked_at = float("-inf")  # When the question finished being said.
        self.deadline = 0.0
        self.confused_until = float("-inf")  # A "yes" heard now may be for the music question.
        self.wanted = self.settings().get("music_yes") is True  # You said yes, and have not said stop.
        self.hushed_at = time.monotonic()  # Last talk while music was wanted: it waits a while after that.
        self.silent_since = None  # Since when wanted music has not been heard, when nothing explains it.
        self.tried = False  # Already asked the page to carry on since the last talk or the last music heard.
        self.starting = None  # {"id", "query", "since", "unasked"} until the page says how it went.
        self.stopped = 0
        self.skipped = 0
        until = self.settings().get("music_quiet_until")
        left = until - time.time() if isinstance(until, (int, float)) else 0
        self.snooze_until = time.monotonic() + min(left, AFTER_NO) if left > 0 else float("-inf")
        self.last_talk = self.last_input = time.monotonic()
        self.mode = "idle"
        self.mode_due = ("idle", 0.0)
        self.playing = False
        self.seen_extension = False

    # --- settings ---------------------------------------------------------------------------------------

    def settings(self):
        return self.session.config.read("config.json", {})

    def enabled(self):
        settings = self.settings()  # "thinking_music" is what /music off used to write.
        return (getattr(self.session.args, "music", True) and settings.get("music", True) is not False
                and settings.get("thinking_music", True) is not False)

    def remember(self, **values):
        self.session.config.write("config.json", {**self.settings(), **values})

    def delay(self):
        value = self.settings().get("music_after_seconds", DELAY)
        return max(5, value) if isinstance(value, (int, float)) else DELAY

    def volume(self):
        settings = self.settings()
        value = settings.get("music_volume", settings.get("thinking_music_volume"))
        return max(0.0, min(1.0, value)) if isinstance(value, (int, float)) else None

    def report(self):
        player = self.session.player
        return player.report if player and player.connected() else None

    # --- what counts as activity ------------------------------------------------------------------------

    def engaged(self):
        """You spoke or typed to Jarvis: a new idle stretch starts after this, and you have moved on from
        any question about music."""
        if self.asking:
            self.unanswered()
        self.last_talk = time.monotonic()
        self.asked = False

    def used_mac(self):
        """You touched the keyboard or mouse."""
        self.last_input = time.monotonic()
        self.asked = False

    def talking(self):
        """Jarvis, you, or something waiting for your answer."""
        s = self.session
        return bool(s.speaking or s.playing or s.audio_queue or s.announcements or s.requests
                    or s.listening or s.review or s.mic_test)

    def name_needed(self):
        """Whether a "yes" might still be meant for the music question, so anything else needs the name."""
        return self.asking or time.monotonic() < self.confused_until

    # --- asking -----------------------------------------------------------------------------------------

    def reachable(self):
        """The extension is connected, or has been before and the app is there to open."""
        if self.report() is not None:
            return True
        return bool(self.settings().get("music_connected")) and APP.expanduser().exists()

    def blocker(self):
        """What, apart from the time, keeps Jarvis from asking right now, or "" when nothing does."""
        s = self.session
        report = self.report()
        checks = (
            (not self.enabled(), "it is switched off"),
            (not (s.voice and s.mic and s.audio), "voice or the microphone is off"),
            (s.speech_state != "ready" or s.selected is None, "Jarvis is not ready"),
            (self.talking() or s.transcribing or s.mind.proposal, "Jarvis is busy talking or waiting for you"),
            (s.screen_locked, "the screen is locked"),
            (s.mic_in_use, "another application has a microphone open"),
            (s.other_audio or (report is None and s.chrome_audio) or (report or {}).get("noise"),
             "something else is playing sound"),
            ((report or {}).get("playing"), "music is already playing"),
            (not self.reachable(), "the Jarvis extension has not connected"),
        )
        return next((reason for blocked, reason in checks if blocked), "")

    def due(self, now):
        if self.wanted or self.asked or now < self.snooze_until:
            return False
        if min(now - self.last_talk, now - self.last_input) < self.delay():
            return False
        return not self.blocker()

    def ask(self):
        now = time.monotonic()
        self.asking = self.asked = True
        self.snooze_until = now + GAP
        self.deadline = now + 45  # Until it has been said.
        self.session.log("Jarvis", ASK)
        self.session.speak(ASK)
        self.session.capture(force=True)

    def heard_out(self):
        """The question has just been said."""
        now = time.monotonic()
        self.asked_at = now
        self.deadline = now + ANSWER
        self.session.approval_voice_at = now + 0.35

    def close_question(self):
        self.asking = False
        s = self.session
        s.judging += 1  # A reading still under way is no longer wanted.
        s.audio_queue = type(s.audio_queue)(job for job in s.audio_queue if job[0] != ASK)
        if s.playing and s.playing[1] == ASK:
            s.stop_speech()
        s.capture()

    def interrupted(self):
        """Something that matters more wants your answer. The music question is dropped, and until a "yes"
        could no longer be meant for it, answering the other thing by voice takes the name."""
        now = time.monotonic()
        if self.asking:
            self.confused_until = now + consent.REPLY_WINDOW
            self.close_question()
        elif now - self.asked_at < consent.REPLY_WINDOW and self.unanswered_at == self.asked_at:
            self.confused_until = self.asked_at + consent.REPLY_WINDOW

    unanswered_at = None

    def unanswered(self):
        self.unanswered_at = self.asked_at
        self.close_question()

    def reply(self, text):
        """What was said while the question was open. False when it was about something else."""
        s = self.session
        named = consent.addressed(text)
        said = named or text
        opens = consent.opens_like_reply(said) or asked_for(said) is not None
        if not opens and not (named and NAMES_MUSIC.search(consent.words(said))):
            return False
        if not named and s.background_audio():
            s.log("System", f'Heard “{text}”. With other sound playing, start with Jarvis.')
            return True
        if consent.hesitates(said):
            return True
        decision = consent.plain_reply(said)
        query = asked_for(said)
        if decision is not None:
            self.yes() if decision else self.no()
        elif query is not None:
            self.yes(query)
        elif self.judge:
            self.read(said)
        else:
            s.log("System", f'Heard “{said}”. Say yes or no, or “yes, play” and what to hear.')
        return True

    def read(self, said):
        """Have a longer reply read, without holding up the screen. Only the newest reading counts."""
        s = self.session
        s.judging += 1
        ticket = s.judging
        self.deadline = max(self.deadline, time.monotonic() + 35)

        def apply(verdict):
            if not self.asking:
                return
            meaning, query = verdict
            if meaning == "yes":
                self.yes(query)
            elif meaning == "no":
                self.no()
            else:
                s.log("System", f'Heard “{said}”. Is that a yes or a no?')
                self.deadline = time.monotonic() + ANSWER

        def run():
            try:
                verdict = self.judge(said)
            except Exception:  # Whatever went wrong, nothing starts.
                verdict = ("unclear", "")
            s.events.put(("judged", None, "reply", (ticket, apply, verdict)))

        s.in_background(run)

    def yes(self, query=""):
        now = time.monotonic()
        self.close_question()
        self.wanted = True
        self.remember(music_yes=True)
        self.hushed_at = float("-inf")  # Now, not after a quiet minute.
        self.mode, self.mode_due = "play", ("play", now)
        self.start(query)
        self.session.log("System", (f"Starting music: {query}" if query else "Starting music.")
                         + " Say “stop the music” to end it.")
        if self.report() is None:
            self.open_app()

    def start(self, query="", *, unasked=False):
        self.starting = {"id": int(time.time() * 1000), "query": query[:100], "since": time.monotonic(),
                         "unasked": unasked}
        self.tried, self.silent_since = True, None

    def open_app(self):
        def run():
            try:
                mac.open_app("YouTube Music")
            except (mac.MacError, OSError):
                pass  # What did not start is reported when the wait is over.

        self.session.in_background(run)

    def no(self):
        self.close_question()
        self.leave_alone()
        self.session.log("System", "No music.")

    def leave_alone(self):
        """No question for a good while, even if Jarvis is restarted."""
        self.snooze_until = time.monotonic() + AFTER_NO
        self.remember(music_yes=False, music_quiet_until=time.time() + AFTER_NO)

    # --- playing ----------------------------------------------------------------------------------------

    def said(self, text):
        return " ".join(re.findall(r"[a-z0-9]+", text.lower()))

    def stop_phrase(self, text):
        """Whether this is "stop the music" and there is music of ours to stop. With none, it is a request
        like any other, perhaps about another application."""
        ours = (self.wanted and self.enabled()) or self.playing or self.asking
        return bool(STOP.fullmatch(self.said(text))) and ours

    def pause_phrase(self, text):
        return bool(PAUSE.fullmatch(self.said(text))) and (self.wanted or self.playing)

    def skip_phrase(self, text):
        """Whether this asks for the next song and there is music on. "Skip this" is not taken while an
        agent is waiting for an answer: it may be about that."""
        said = self.said(text)
        named = NEXT.fullmatch(said) or (not self.session.requests and NEXT_BARE.fullmatch(said))
        return bool(named) and (self.wanted or self.playing)

    def skip(self):
        """Ask the page for its next song. Returns why it can't, or ""."""
        report = self.report()
        if report is None:
            return "YouTube Music isn't open, or its extension hasn't connected."
        if not report.get("skips"):
            return "Reload the Jarvis extension in Chrome, and then I can skip songs."
        if not report.get("track"):
            return "There's no song to skip."
        self.skipped = int(time.time() * 1000)
        self.session.log("System", "Next song.")
        return ""

    def stop(self):
        """The only thing, with /music off, that ends a yes."""
        if self.asking:
            self.close_question()
        self.wanted = False
        self.starting = None
        self.stopped = int(time.time() * 1000)
        self.mode, self.mode_due = "idle", ("idle", time.monotonic())
        self.leave_alone()
        self.session.log("System", "Music stopped.")

    def hush(self):
        """"Jarvis, stop" or "pause the music": quiet now, and back after a while. Music you started
        yourself, without a yes, is simply stopped."""
        if not self.wanted:
            return self.stop()
        self.hushed_at = time.monotonic()
        self.mode, self.mode_due = "quiet", ("quiet", self.hushed_at)
        self.session.log("System", "Music paused. It comes back after a quiet while; “stop the music” ends it.")

    def give_up(self, message):
        """A start that failed. The yes stands; it is tried again only after you next talk."""
        unasked, self.starting = self.starting["unasked"], None
        self.session.log("System", message)
        if not unasked:  # Nobody is waiting to hear about one Jarvis made by itself.
            self.session.speak(message)

    def check_start(self, now):
        if not self.starting:
            return
        report = self.report()
        if report is not None and report.get("api") != 2:
            self.give_up("The Jarvis extension is out of date. Reload it in Chrome, then reopen YouTube Music.")
        elif report is not None and report.get("started") == self.starting["id"]:
            result, query = report.get("result"), self.starting["query"]
            if result == "playing":
                self.starting = None
            elif result == "notfound":
                self.give_up(f"I couldn't find {query} on YouTube Music.")
            else:
                self.give_up("YouTube Music didn't start playing.")
        elif now - self.starting["since"] > START_WAIT:
            self.give_up("I can't reach YouTube Music. Quit it and open it again, so the extension loads."
                         if report is None else "YouTube Music didn't start playing.")

    # --- carrying on ------------------------------------------------------------------------------------

    def waiting(self, now):
        return now - self.hushed_at < self.delay()

    def unwelcome(self):
        """Why music should not start by itself just now, or ""."""
        s = self.session
        report = self.report()
        checks = (
            (s.screen_locked, "the screen is locked"),
            (s.mic_in_use, "another application has a microphone open"),
            (s.other_audio or (report or {}).get("noise"), "something else is playing sound"),
            (report is None, "YouTube Music is not open or its extension has not connected"),
            ((report or {}).get("userPaused"), "you paused it in YouTube Music"),
        )
        return next((reason for blocked, reason in checks if blocked), "")

    def resume(self, now):
        """A page that paused for talking carries on by itself. One that was reloaded or reopened since, or
        Jarvis after a restart, has nothing to carry on with, so it is asked to start. The app is never
        opened for this: closing it is a way of saying not now."""
        if self.report() is not None and self.report().get("playing"):
            self.tried, self.silent_since = False, None
        elif (not self.wanted or self.starting or self.tried or self.mode != "play" or self.waiting(now)
                or self.talking() or self.unwelcome()):
            self.silent_since = None
        else:
            self.silent_since = now if self.silent_since is None else self.silent_since
            if now - self.silent_since >= NUDGE:
                self.start(unasked=True)

    # --- every frame ------------------------------------------------------------------------------------

    def update(self):
        now = time.monotonic()
        s = self.session
        if self.talking() or s.transcribing:
            self.last_talk = now
        # A call hushes it too. Talk that Jarvis merely overhears only makes a pause longer.
        if self.wanted and (self.talking() or s.mic_in_use or (s.transcribing and self.waiting(now))):
            self.hushed_at, self.tried = now, False
        if self.report() is not None and not self.seen_extension:
            self.seen_extension = True
            if not self.settings().get("music_connected"):
                s.config.write("config.json", {**self.settings(), "music_connected": True})
        if self.asking:
            if s.requests or s.mind.proposal or s.listening:
                self.interrupted()
            elif not self.enabled() or s.mic_in_use or not (s.mic and s.voice):
                self.close_question()
            elif now > self.deadline and not s.talking and not s.transcribing:
                self.unanswered()
        elif self.due(now):
            self.ask()
        self.check_start(now)
        self.publish(now)
        self.resume(now)
        playing = bool(s.player and s.player.playing())
        if playing != self.playing:
            self.playing = playing
            s.capture()  # Over music, Jarvis listens for its name differently.

    def publish(self, now):
        s = self.session
        if not self.enabled():
            mode = "off"
        elif self.talking() or (self.wanted and s.mic_in_use):
            mode = "quiet"
        elif not self.wanted:
            mode = "idle"
        else:  # Once paused it stays so for a quiet while, and is not brought back into a locked room.
            held = (self.waiting(now) or s.screen_locked or s.other_audio
                    or (self.report() or {}).get("noise"))
            mode = "quiet" if self.mode == "quiet" and held else "play"
        if mode != self.mode_due[0]:
            self.mode_due = (mode, now)
        # Silence is immediate. Sound waits until things have settled.
        if mode in {"quiet", "off"} or now - self.mode_due[1] >= SETTLE:
            self.mode = mode
        if s.player:
            start = self.starting and {"id": self.starting["id"], "query": self.starting["query"]}
            s.player.publish(self.mode, volume=self.volume(), start=start, stop=self.stopped,
                             skip=self.skipped)

    # --- /music -----------------------------------------------------------------------------------------

    def command(self, argument):
        """/music, /music on|off, /music 0-100, /music default, /music after SECONDS."""
        s = self.session
        settings = dict(self.settings())
        word = argument.lower().rstrip("%")
        after = re.fullmatch(r"after (\d+)", word)
        if word in {"on", "off"}:
            settings["music"] = word == "on"
            settings.pop("thinking_music", None)
            if word == "on":
                settings.pop("music_quiet_until", None)
        elif word.isdigit() and int(word) <= 100:
            settings["music_volume"] = int(word) / 100
        elif word == "default":
            settings.pop("music_volume", None)
            settings.pop("thinking_music_volume", None)
        elif after and int(after[1]) >= 5:
            settings["music_after_seconds"] = int(after[1])
        elif word:
            s.log("Audio", "Use /music on, off, 0-100, default, or after 5 seconds or more.")
            return
        s.config.write("config.json", settings)
        if word == "off":
            self.stop()
        elif word == "on" or after:  # Asking for it forgets an earlier no.
            self.snooze_until, self.asked = float("-inf"), False
        state = "on" if settings.get("music", True) else "off"
        level = self.volume()
        level = "as set in YouTube Music" if level is None else str(round(level * 100))
        link = "connected" if self.report() is not None else "not connected · quit and reopen YouTube Music"
        if self.wanted:
            reason = self.unwelcome()
            now = "you said yes: it plays until you say stop the music" + (f" (waiting: {reason})" if reason else "")
        else:
            reason = self.blocker()
            now = f"not asking now: {reason}" if reason else ""
        s.log("Audio", f"Music is {state}, after {self.delay():g} quiet seconds · volume {level} · "
                       f"YouTube Music {link}" + (f" · {now}" if now else ""))
