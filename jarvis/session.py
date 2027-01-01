"""Main-thread router: voice, keys and one approval queue shared by every agent."""

import queue
import re
import shutil
import sqlite3
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path

from . import audio, commands, consent, effort, guard, handsfree, mac, projects
from .agents import Agent, Fleet
from .brain import Brain, with_rules
from .briefing import LONGEST, Briefings, from_report, headline, pieces
from .board import Board
from .cards import Cards
from .browser import Browser
from .connections import Connections
from .looks import Looks
from .metrics import Metrics
from .conductor import Conductor, Refusal
from .deeds import Deeds
from .engines import AROUND, ENGINES, Approval, Options, Questions, user_said
from .gate import Gate
from .goals import Goals
from .hands import Hands
from .chat import Chat
from .heardlog import HeardLog
from .meetings import Meetings
from .memory import Memory, Store
from .mind import Mind
from .pair import Pairs, Step
from .steady import Resent, Steady
from .phone import Phone, as_said
from .progress import Progress
from .learn import Learning
from .reflect import Reflection
from .research import Research
from .services import Services
from .schedule import Schedule
from .screensaver import ASK as MUSIC_QUESTION, ScreenSaver
from .speech import SpokenReply, gist, plain
from .talks import Question, Talks
from .triggers import Triggers
from .trail import Trail
from .transport import see_out
from .undo import Undo
from .usage import Ledger
from .workflows import Workflows
from .worklog import Worklog
from .vault import FOR_AGENTS, Vault
from .workspaces import Workspaces


WAKE = re.compile(r"^(?:hey[ ,]+jarvis|hello[ ,]+jarvis|wake[ -]+up[ ,]+buddy)\b[\s,.:;!?-]*", re.I)
MUSIC_SWITCH = re.compile(
    r"(?:(?:hey|hello) )?(?:jarvis )?(?:(?:turn |switch )?(?:the )?music (?P<after>off|on)|"
    r"(?:turn|switch) (?P<before>off|on) (?:the )?music offer)")
# Left alone, a conversation grows to hundreds of thousands of tokens, all read again at every step.
COMPACT_AT = {"brain": 100_000, "worker": 150_000}
DEFAULT_MODEL = "sonnet"  # The CLI's name for the latest Sonnet.
# A reply that says the name, or something like it, is never listened through.
SAYS_NAME = re.compile(r"\b(?:jarv|jerv|javi|java)", re.I)
# How the recognizer writes "Javis", "Javas" and "Javi"; only a name right after a greeting counts.
ALIKE = re.compile(r"^(hey|hello)([ ,]+)(?:javis|javies|javez|javas|javaas|javers|javavis|javi)\b(?!['’])", re.I)
# While Jarvis has your mouse, any of these gives it back, however the sentence goes.
HALT = re.compile(r"\b(?:stop|wait|hold on|hang on|cancel)\b")
DICTATED = re.compile(r"^answer\b[\s,.:;!?\-–—]*(?=\S)", re.I)
PUNCTUATION = re.compile(r"[\s\-_.,;:!?…\"'“”‘’()\[\]।]+")
STOP = {"jarvis stop", "jarvis pause", "hey jarvis stop", "hey jarvis pause"}
# "Stay with me" keeps Jarvis listening without its name until you end it or go quiet.
CONVERSE = {"stay with me", "keep listening", "conversation mode", "let s talk", "lets talk"}
CONVERSED = {"that s all", "that is all", "that s it for now", "stop listening", "go to sleep", "end conversation"}
CONVERSATION_MINUTES = 5  # Quiet minutes after which it ends; "conversation_minutes" in config.json.
SPEECH_PAUSE = 0.4  # Seconds of quiet before the next thing is said; "speech_pause_seconds" in config.json.
HEARD_FOR = 4.0  # How long one report from the microphone counts as you still talking.
CLEAR = 0.72  # Confidence from which words are taken as heard.
PLAUSIBLE = 0.5  # From here Jarvis is given them marked as unclear, and works out what you meant.
UNSURE = " (heard unclearly)"
MURMURS = {"um", "uh", "hmm", "mm", "mhm", "ah", "er"}
CANCEL = {"jarvis cancel", "hey jarvis cancel"}
ENGINE_NAMES = {
    "1": "codex", "one": "codex", "codex": "codex", "openai codex": "codex", "code x": "codex",
    "2": "claude", "two": "claude", "claude": "claude", "claude code": "claude", "cloud code": "claude",
    "anthropic claude": "claude", "anthropic claude code": "claude",
}
ENGINE_PREFIX = re.compile(
    r"^(?:(?:(?:hey |hello |hi )?jarvis|please|(?:can|could|would) you|let s|"
    r"use|choose|select|pick|start|launch|open|run|go with|switch to|option|"
    r"i want(?: to use)?) )+"
)
YES = {"yes", "yeah", "yep", "yup", "okay", "ok", "sure", "absolutely"}
NO = {"no", "nope", "nah"}
ALLOW = {
    "approve", "approved", "i approve", "i approve it", "i approve this", "approve once",
    "accept", "i accept", "accept once", "allow", "allow it", "allow once",
    "go ahead", "go head", "go a head", "go for it", "proceed", "do it", "do that",
    "run it", "run the command", "run that", "please do", "you can do it", "you can run it",
    "go ahead and do it", "go ahead and run it", "go ahead and proceed", "you can go ahead",
    "that is fine", "that is okay", "that works", "sounds good", "looks good to me",
}
DENY = {
    "decline", "deny", "reject", "i decline", "i deny", "skip it", "skip this",
    "do not", "do not approve", "do not do it", "do not do that",
    "do not run it", "do not run the command", "do not run that", "do not accept", "deny it", "cancel it",
}


def words(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def fold(text):
    """A label or reply as compared with another, in any language: case and punctuation set aside."""
    return PUNCTUATION.sub(" ", unicodedata.normalize("NFC", text).casefold()).strip()


def matching(text, labels):
    """The one label these words name, or None."""
    exact = next((label for label in labels if label.casefold().strip() == text.casefold().strip()), None)
    if exact:
        return exact
    close = [label for label in labels if fold(label) == fold(text)] if fold(text) else []
    return close[0] if len(close) == 1 else None


def chosen(question, text):
    """What your words answer: a choice named by its label or number, else the words as you put them.
    Where several may be picked, the choices lead and whatever follows them stays in one piece."""
    labels = [option["label"] for option in question.get("options") or []]
    decisions = {label: approval_reply(label) for label in labels}
    binary = len(labels) == 2 and set(decisions.values()) == {True, False}

    def option(value):
        number = value.rstrip(".")
        if number.isascii() and number.isdecimal() and len(number) < 4 and 0 < int(number) <= len(labels):
            return labels[int(number) - 1]
        label = matching(value, labels)
        if label or not binary:
            return label
        decision = approval_reply(value)
        return next((label for label, choice in decisions.items() if choice is decision), None)

    if not question.get("multiSelect"):
        return option(text) or text
    if matching(text, labels):  # A label may have a comma of its own.
        return [matching(text, labels)]
    picked, rest = [], text
    while rest:
        part, _, after = rest.partition(",")
        label = option(part.strip())
        if part.strip() and not label:
            break
        if label and label not in picked:
            picked.append(label)
        rest = after
    return picked + [rest.strip()] if rest.strip() else picked


def engine_choice(text):
    phrase = ENGINE_PREFIX.sub("", words(text))
    phrase = re.sub(r" (?:please|thanks|thank you)$", "", phrase)
    return ENGINE_NAMES.get(phrase)


def as_jarvis(text):
    return ALIKE.sub(r"\1\2Jarvis", text)


# Speech that is for Jarvis even while a question waits.
LEAD_IN = r"^(?:(?:and|also|hey|okay|ok|so|jarvis)[\s,.]+)*(?:(?:can|could|will|would) you |please )?"
FOR_LATER = re.compile(LEAD_IN + r"(?:(?:take|make) (?:(?:a|one more|this) )?note\b|note (?:this|that|down)\b|"
                       r"(?:take )?one more (?:note|thing)\b|remind me\b|remember (?:this|that|to)\b|"
                       r"add (?:(?:a|this|one more) )?(?:task|feature|reminder|note)\b)", re.I)
NEW_REQUEST = re.compile(r"^(?:(?:hey|jarvis)[\s,.]+)*(?:(?:can|could|will|would) you\b|i (?:want|need)\b|"
                         r"we (?:want|need)\b|one more\b|another thing\b|what(?:'s| is| are)\b|"
                         r"how(?:'s| is| are| do)\b)", re.I)
LONG_TALK = 15  # Words: nobody answers yes or no at this length without opening with one of them.
TAKEN = "Got it, I'll take care of that. "
STILL_ASKING = " Your approval is still waiting."


class Aside(str):
    """Something you said while a question waited: Jarvis's reply to it does not wait for that question."""


def for_a_question(text):
    """What follows “=” or “answer”, the ways words are sent to a question. None when neither starts it.

    Such words are never a yes or a no to an approval, however they go on.
    """
    said = (consent.addressed(text) or text).strip()
    match = DICTATED.match(said)
    if not match and not said.startswith("="):
        return None
    return said[match.end() if match else 0:].lstrip("= ").strip()


def approval_reply(text):
    # Match whole answers so a quotation, caveat, or mixed answer stays pending.
    if consent.literally(text) or any(not c.isascii() and unicodedata.category(c)[0] in "LN" for c in text):
        return None  # words() would drop other scripts, and with them whatever a yes depended on.
    text = text.lower().replace("’", "'").replace("don't", "do not").replace("that's", "that is")
    phrase = re.sub(r"\bdon t\b", "do not", words(text))
    phrase = re.sub(r"^(?:(?:hey jarvis|jarvis) )+", "", phrase)
    phrase = re.sub(r" (?:please|thanks|thank you|jarvis)$", "", phrase)
    if phrase != "please do":
        phrase = phrase.removeprefix("please ")
    if phrase in YES or phrase in ALLOW:
        return True
    if phrase in NO or phrase in DENY:
        return False
    first, _, tail = phrase.partition(" ")
    if tail != "please do":
        tail = tail.removeprefix("please ")
    if first in YES and (tail in YES or tail in ALLOW):
        return True
    if first in NO and (tail in NO or tail in DENY):
        return False
    return None


def spoken(text, limit):
    text = plain(text)
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + ". The rest is in the terminal."


def focused_field(name):
    """A view of one field of whichever agent is on screen."""
    return property(lambda self: getattr(self.fleet.focused, name),
                    lambda self, value: setattr(self.fleet.focused, name, value))


class Session:
    settled = True  # Whether memory is indexed in the background. Tests do it themselves.
    engine = focused_field("engine")
    ready = focused_field("ready")
    busy = focused_field("busy")
    engine_failed = focused_field("failed")
    notes = focused_field("notes")
    activity = focused_field("activity")
    partial = focused_field("partial")
    pending_prompts = focused_field("pending_prompts")
    spoken_reply = focused_field("spoken_reply")
    voice_turn = focused_field("voice_turn")
    silence_output = focused_field("silence_output")
    demo_at = focused_field("demo_at")

    @property
    def selected(self):
        """The engine Jarvis itself runs on, or None while the picker is open."""
        return self.fleet.primary.engine_key

    def __init__(self, args, binary):
        self.binary = binary
        self.args = args
        self.events = queue.Queue()
        self.wave = deque([0.0] * 100, maxlen=100)
        self.level = 0.0
        self.level_at = 0.0
        self.picker_heard = ""
        self.voice_replies = getattr(args, "voice_replies", "summary")
        self.fleet = Fleet(getattr(args, "max_agents", 4))
        self.fleet.set_primary(Agent(None, args.cwd, role="solo", voice_replies=self.voice_replies))
        self.conductor = Conductor(self)
        self.brain = Brain(self)
        self.ledger = Ledger()
        self.progress = Progress(self)
        self.steady = Steady(self)
        self.workflows = Workflows(self)
        self.board = Board(self)
        self.cards = Cards(self)
        self.connections = Connections(self)
        self.metrics = Metrics(self)
        self.looks = Looks(self)
        self.pairs = Pairs(self)
        self.talks = Talks(self)
        self.undo = Undo(self)
        self.worklog = Worklog(self)
        self.research = Research(self)
        self.services = Services(self)
        self.browser = Browser(self)
        self.schedule = Schedule(self)
        self.goals = Goals(self)
        self.deeds = Deeds(self)
        self.triggers = Triggers(self)
        self.reflection = Reflection(self)
        self.learning = Learning(self)
        self.gate = Gate(self)
        self.hands = Hands(self)
        self.mind = Mind(self)
        self.phone = Phone(self)  # Listens only once the launcher starts it.
        self.meetings = Meetings(self)
        # Without a home folder (tests and previews) nothing is written for later runs.
        self.saved_to = getattr(args, "home", None)
        self.home = Path(self.saved_to or Path.home() / ".jarvis")
        self.config = Store(self.saved_to)
        self.trail = Trail(self, self.saved_to)
        self.briefings = Briefings(self.config)
        self.last_said = ""
        self.mode = getattr(args, "mode", "") or self.config.read("config.json", {}).get("mode", "home")
        self.next_mode = ""
        self.memories = {}
        self.vaults = {}  # By mode: a vault.Vault, or None when it cannot be used.
        self.default_voice = getattr(args, "voice", "auto")
        self.open_memory()
        self.listening = False
        self.conversing = False  # Listening without the name until you end it.
        self.conversed = 0.0  # When the conversation last did anything.
        self.deadline = 0.0
        self.requests = deque()
        self.front = None
        self.several = False  # More than one request has waited at once, so each answer is acknowledged.
        self.front_changed_at = float("-inf")  # The monotonic clock can start near zero.
        self.audio_queue = deque()
        self.announcements = deque(maxlen=12)
        self.audio_id = 0
        self.playing = None
        self.quiet_until = 0.0  # Nothing new is said before this.
        self.hearing_until = 0.0  # The stretch in which you are talking.
        self.before_question = False  # Keep decoding words begun before a new question arrived.
        self.approval_voice_at = 0.0
        self.approval_feedback = ""
        self.reminded = False
        self.glimpse = None  # Set by the app: a mac.Glimpse for what was there before Jarvis came forward.
        self.notifier = None  # Set by the app: posts a macOS notification.
        self.alerter = None  # The same, posted even while you are looking at Jarvis.
        self.heardlog = HeardLog(self)
        self.chat = Chat(self)
        self.player = None  # Set by the app: a music.Player, which the Jarvis extension listens to.
        self.other_audio = False
        self.mic_in_use = False  # Another application has a microphone open, as in a call.
        self.screen_locked = False
        self.judge = None  # Set by the app: consent.judge, which reads longer replies to approvals.
        self.judging = 0
        self.unread = None  # (request, words) of a reply still being read, kept if nothing comes of it.
        self.in_background = lambda run: threading.Thread(target=run, daemon=True).start()
        self.asked_at = float("-inf")
        self.asked_words = ""
        self.question_line = ""  # The words that ask the question at hand.
        self.flowing = deque(maxlen=60)  # Lines that carry on from the one before, with no pause between.
        self.unheard = set()  # Lines asking for a yes that you did not get to hear.
        self.failed = None  # The playback that stopped on an error.
        self.urgent = ""  # A line that does not wait for a pending question to be answered.
        self.chrome_audio = False
        self.screensaver = ScreenSaver(self)
        self.talk_over = False  # Whether the sentence being spoken can be talked over.
        self.followup = False
        self.followup_pending = False
        self.review = ""
        self.review_enabled = args.confirm_voice
        self.audio = None
        self.audio_problem = ""
        self.capturing = False
        self.speaking = False
        self.narration = ""  # The progress note waiting or playing.
        self.can_recognize = None
        self.transcribing = False
        self.speech_feedback = ""
        self.speech_state = "checking"
        self.speech_message = ("Waiting for the microphone…" if binary else "The native audio helper is unavailable.")
        self.mic_db = None
        self.mic_at = 0.0
        self.heard = ""
        self.last_heard = ""
        self.mic_test = args.mic_test
        self.mic = bool(binary and not args.no_mic)
        self.voice = bool(binary and not args.mute)
        self.whisper = audio.whisper_config() if binary else {}
        self.capture_mode = None
        # Started hands-free: open the listening window once the greeting is over and speech works.
        self.listen_at_start = getattr(args, "listen", False) and not self.mic_test
        self.full_screen = None  # Set by the launcher when this terminal window can be made full screen.
        self.full_screen_due = getattr(args, "listen", False)
        self.full_screen_asked = handsfree.full_screen_asked(self.home) if self.saved_to else 0.0
        self.epoch = 0
        self.last_sample = 0.0
        if binary:
            self.start_audio()
        if self.mic_test:
            self.log("Audio", "Microphone check. Recognition stays in this window.")
        elif args.engine:
            self.select(args.engine)
        elif getattr(args, "brain", False):
            self.start_brain()
        else:
            self.speak("Hi, I'm here. Should we use Codex, or Claude Code?")
        if not self.mic_test:
            self.mind.start()
        self.capture()

    def start_audio(self):
        self.audio = audio.start(self.binary, self.incoming("audio"))
        self.audio_problem = ""

    def memory_for(self, mode):
        if mode not in self.memories:
            memory = self.memories[mode] = Memory(Path(self.saved_to) / "modes" / mode if self.saved_to else None)
            vault = self.vault_for(mode)
            if vault:
                memory.archive = lambda kind, text, project="": self.archive(kind, text, project, mode=mode)
        return self.memories[mode]

    def vault_folder(self):
        """Where everything is kept for good: in your projects folder, unless ``memory_folder`` names another."""
        chosen = self.config.read("config.json", {}).get("memory_folder")
        if isinstance(chosen, str) and chosen:
            return projects.configured(chosen)
        if Path(self.saved_to) == Path("~/.jarvis").expanduser().resolve():
            return projects.default_folder(self) / "Jarvis-Memory"
        return Path(self.saved_to) / "Jarvis-Memory"  # A home of its own, as in tests, keeps to itself.

    def vault_for(self, mode):
        if mode not in self.vaults:
            self.vaults[mode] = None
            settings = self.config.read("config.json", {})
            if self.saved_to and not self.args.demo and settings.get("memory_folder") is not False:
                try:
                    root = self.vault_folder() / mode
                    new = not (root / "log").is_dir()
                    self.vaults[mode] = Vault(root, settings.get("embeddings", "auto"), background=self.settled)
                    if new:
                        self.vaults[mode].bring(Path(self.saved_to) / "modes" / mode)
                except (OSError, sqlite3.Error) as error:
                    self.log("System", f"Long-term memory is unavailable: {error}")
        return self.vaults[mode]

    @property
    def vault(self):
        return self.vault_for(self.mode)

    def archive(self, kind, text, project="", mode=""):
        """Keep something for good. Trouble with that never gets in the way of the work."""
        vault = self.vault_for(mode or self.mode)
        if vault:
            try:
                vault.add(kind, text, project)
            except (OSError, sqlite3.Error) as error:
                self.log("System", f"Could not save to long-term memory: {error}")

    def recollect(self, query, budget, **options):
        """(what the vault holds on this, the ids used), or two empties."""
        if not self.vault or budget <= 0:
            return "", []
        try:
            return self.vault.about(query, budget, **options)
        except (OSError, sqlite3.Error) as error:
            self.log("System", f"Could not search long-term memory: {error}")
            return "", []

    def background_for(self, task, workspace):
        """What an agent is given from the vault for its task."""
        return self.recollect(task, 1800, project=workspace, kinds=FOR_AGENTS)[0] if task else ""

    def mode_settings(self):
        return self.config.read("config.json", {}).get("modes", {}).get(self.mode, {})

    def known_modes(self):
        return {"home", "work", *self.config.read("config.json", {}).get("modes", {})}

    def compact_at(self, role):
        """When a conversation is compacted. ``compact_at`` in config.json changes it; 0 switches it off."""
        role = "brain" if role == "brain" else "worker"
        value = self.config.read("config.json", {}).get("compact_at", {})
        value = value.get(role, COMPACT_AT[role]) if isinstance(value, dict) else value
        return value if isinstance(value, int) and value >= 0 else COMPACT_AT[role]

    def model(self):
        """The Claude model for Jarvis and its agents: ``model`` in config.json, or the latest Sonnet.
        "" leaves it to your account."""
        value = self.config.read("config.json", {}).get("model", DEFAULT_MODEL)
        return value if isinstance(value, str) else DEFAULT_MODEL

    def effort_for(self, text, role, last=""):
        setting = self.config.read("config.json", {}).get("effort", "auto")
        return effort.level(text, role, setting, last)

    def pace(self, agent, text):
        """Set how hard the engine thinks about this request."""
        asked, agent.asked_effort = agent.asked_effort, ""
        chosen = asked or self.effort_for(text, agent.role, agent.options.effort if agent.options else "")
        if agent.options:
            agent.options.effort = chosen

    def has_engine(self, engine_key):
        return shutil.which(engine_key) is not None

    def engine_environment(self, engine_key):
        """Extra variables for this mode, such as a separate account for work."""
        setting, variable = (("claude_config_dir", "CLAUDE_CONFIG_DIR") if engine_key == "claude"
                             else ("codex_home", "CODEX_HOME"))
        folder = self.mode_settings().get(setting)
        return {variable: str(Path(folder).expanduser())} if folder else None

    def switch_mode(self, name):
        """Change projects, memory, voice and brain. Running agents carry on."""
        name = "".join(re.findall(r"[a-z0-9-]+", name.lower()))
        if not name:
            raise Refusal("Name the mode, such as work or home.")
        primary = self.fleet.primary
        if primary.role == "brain" and primary.busy:
            raise Refusal("Wait for me to finish, then switch.")
        self.hands.release(by_you=False)
        self.browser.cancel()
        self.research.cancel()
        self.research = Research(self)
        self.mode = name
        self.config.write("config.json", {**self.config.read("config.json", {}), "mode": name})
        self.open_memory()
        self.args.voice = self.mode_settings().get("voice", self.default_voice)
        for agent in self.fleet:
            if agent.role in {"secretary", "services", "browser", "research"}:  # They belong to the account of the mode you left.
                self.progress.drop(agent)
                self.remove_requests(agent)
                self.fleet.remove(agent)
        if primary.role == "brain":
            self.remove_requests(primary)
            self.start_brain()
        self.log("System", f"Switched to {name} mode.")

    def open_memory(self):
        self.memory = self.memory_for(self.mode)
        self.workspaces = Workspaces(self.memory, lambda: projects.in_work_folder(self) if self.saved_to else ())
        if self.saved_to and not self.workspaces.find(self.args.cwd.name):
            try:
                self.workspaces.add(self.args.cwd.name, self.args.cwd)
            except (OSError, ValueError) as error:
                self.log("System", f"Could not save the workspace list: {error}")

    def incoming(self, source, generation=None):
        return lambda event, data: self.events.put((source, generation, event, data))

    def log(self, role, text):
        self.fleet.focused.log(role, text)

    @property
    def talking(self):
        """Whether Jarvis is being heard, here or on the phone."""
        return self.speaking or self.phone.talking

    @property
    def is_fleet(self):
        """Whether agent names and Jarvis commands apply to what you say."""
        return len(self.fleet) > 1 or self.fleet.primary.role == "brain"

    def send_audio(self, message):
        if not self.audio:
            return
        try:
            self.audio.send(message)
        except OSError:  # It has gone. Its end arrives as an event too, and what was waiting to be said waits on.
            if self.audio:
                self.log("System", "Audio helper disconnected.")
            self.sound_gone()

    def sound_gone(self):
        """There is no microphone and no voice until the audio helper runs again."""
        helper, self.audio = self.audio, None
        if not helper:
            return False
        back = self.steady.sound_lost()
        self.audio_problem = "The microphone and the voice stopped. Starting them again." if back else "Audio helper disconnected."
        self.mic = self.voice = self.speaking = self.capturing = self.transcribing = False
        if self.playing and self.playing[1] and back:  # You did not hear the end of it.
            self.audio_queue.appendleft((self.playing[1], self.playing[2], None))
        self.playing = None
        if not back:
            self.audio_queue.clear()
            self.announcements.clear()
        return back

    def speak(self, text, *, prompt=False, path=None):
        note = not prompt and bool(self.narration) and text == self.narration
        if self.phone.speaks(text, prompt, note):  # The app is open on your phone, so it is said there only.
            return
        speaks = self.voice and self.audio or self.steady.sound and self.steady.wanted[1]  # Said once it is back.
        if not speaks or not (text or path):
            return
        job = (text, prompt, path)
        if prompt:
            # A question is next in line. It never cuts off a sentence; only an older question gives way.
            self.drop_narration()  # A progress note is stale once a decision is waiting.
            self.audio_queue = deque(waiting for waiting in self.audio_queue if not waiting[1])
            if self.playing and self.playing[2]:
                self.stop_speech()
            self.audio_queue.appendleft(job)
        else:
            self.audio_queue.append(job)
        self.pump_speech()

    def busy_hearing(self):
        """Whether this is a bad moment for something urgent: you are being asked, or are answering."""
        return (self.awaiting() or self.transcribing or self.review or self.mic_test or self.screensaver.asking
                or (self.playing and self.playing[2]) or any(job[1] for job in self.audio_queue)
                or (self.requests and self.expecting_reply()))

    def heads_up(self, text):
        """Say something that cannot wait for a pending question to be answered. It asks nothing, so a reply
        to it without the name is not taken as the answer to that question."""
        self.asked_at = float("-inf")
        if self.phone.connected:
            self.phone.queue(as_said(text))  # Not held behind the question, as ordinary news would be.
            return
        if not (self.voice and self.audio):
            return
        self.urgent = text
        asked = sum(1 for job in self.audio_queue if job[1])  # Questions keep their place in front.
        self.audio_queue.insert(asked, (text, False, None))
        self.pump_speech()

    def tell(self, text):
        """Say something that may be long, a few sentences at a time, so that it can be stopped and a
        question can be asked part of the way through."""
        for number, piece in enumerate(pieces(text)):
            if number:
                self.flowing.append(piece)
            self.speak(piece)

    def say_live(self, agent, chunks):
        """Say a reply sentence by sentence as it is written."""
        for chunk in chunks:
            if agent.said:
                self.flowing.append(chunk)
            agent.said.append(chunk)
            self.speak(chunk)

    def mid_reply(self):
        """Whether what was just said carries on, so that a pause would break up one answer."""
        if self.audio_queue:
            return not self.audio_queue[0][1] and self.audio_queue[0][0] in self.flowing
        primary = self.fleet.primary
        return primary.busy and primary.turn_voice_replies == "live" and not self.requests

    def lead_in(self):
        """What Jarvis had still to say when it asked you something: it belongs in front of the question."""
        waiting = [job[0] for job in self.audio_queue if not job[1] and job[0] in self.fleet.primary.said]
        self.audio_queue = deque(job for job in self.audio_queue if job[1] or job[0] not in waiting)
        text = " ".join(waiting)
        return text if len(text) <= 300 else ""  # The question matters more; the rest is on screen.

    def speech_pause(self):
        value = self.config.read("config.json", {}).get("speech_pause_seconds", SPEECH_PAUSE)
        usable = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
        return min(value, 10) if usable else SPEECH_PAUSE

    def breathe(self):
        """Someone has just stopped talking: leave a pause before the next thing is said."""
        now = time.monotonic()
        self.quiet_until = now + self.speech_pause()

    def hear_you(self, seconds=HEARD_FOR):
        """The microphone has you talking. Without another report, it is over after ``seconds``."""
        self.hearing_until = max(self.hearing_until, time.monotonic() + seconds)

    def you_finished(self):
        if self.hearing_until:
            self.hearing_until = 0.0
            self.breathe()

    def my_turn(self):
        """Whether something new may be said: the pause is over and you are not talking."""
        now = time.monotonic()
        return now >= self.quiet_until and now >= self.hearing_until

    def pump_speech(self):
        if self.playing or not self.audio_queue or not self.voice or not self.audio:
            return
        text, prompt, path = self.audio_queue[0]
        if self.requests and not prompt and text != self.urgent:
            return
        if not path and not self.my_turn():  # The sound that says it is listening does not wait.
            return
        self.audio_queue.popleft()
        if text == self.urgent:
            self.asked_at = float("-inf")
        self.audio_id += 1
        self.playing = (self.audio_id, text, prompt)
        self.speaking = True
        if path:
            self.send_audio({"action": "play", "id": self.audio_id, "path": str(path)})
        else:
            self.talk_over = self.interruptible(text)
            self.send_audio({"action": "speak", "id": self.audio_id, "voice": self.args.voice,
                             "text": text, "profile": self.args.voice_profile, "interrupt": self.talk_over,
                             **({"music": True} if self.screensaver.wanted else {})})

    def interruptible(self, text):
        """Whether you may talk over this sentence. It must not be able to interrupt itself."""
        return (getattr(self.args, "voice_interrupt", True) and self.mode_settings().get("voice_interrupt", True)
                and self.config.read("config.json", {}).get("voice_interrupt", True) is not False
                and self.mic and not self.mic_test and not SAYS_NAME.search(text))

    def take_back(self):
        """Stop what is being done with the keyboard and mouse, and in the browser."""
        halted = self.browser.halt()
        return self.hands.release() or halted

    def barge_in(self, action):
        """You said Jarvis's name over its voice. This stops talking; it never answers an approval."""
        self.approval_voice_at = time.monotonic() + 0.35
        if self.screensaver.asking and self.playing and self.playing[1] == MUSIC_QUESTION:
            if action == "wake":
                self.screensaver.engaged()
                self.wake(silent=True)
            else:
                self.screensaver.no()
            return
        if action in {"stop", "cancel"}:
            self.take_back()
        if action == "music":  # "Stop the music", said over Jarvis's voice.
            self.screensaver.stop()
        if action in {"stop", "music"}:
            self.announcements.clear()
            self.silence_reply()
        elif action == "cancel":
            self.silence_reply()
            if self.busy and self.engine and not self.requests:
                self.conductor.interrupt(self.fleet.focused)
        elif action == "wake":
            self.silence_reply(news=False)
            self.wake(silent=True)

    def spotted(self, action):
        """What was said to Jarvis over music. Like talking over its voice, it never answers an approval."""
        if self.capture_mode != "music":
            return
        self.screensaver.engaged()
        if action in {"stop", "cancel"}:
            self.take_back()
        if action == "music":
            self.screensaver.stop()
        elif action == "stop":
            self.screensaver.hush()
        elif action == "cancel":
            self.silence_reply()
            if self.busy and self.engine and not self.requests:
                self.conductor.interrupt(self.fleet.focused)
        elif action == "wake":
            self.wake(silent=True)

    def consent_line(self, text):
        """Whether ``text`` asks for your yes: the question at hand, an offer, or the offer of music."""
        proposal = self.mind.proposal
        return bool(text) and (text == self.question_line or text == MUSIC_QUESTION
                               or bool(proposal) and text == proposal.get("line"))

    def stop_speech(self, *, clear=False):
        asking = [job for job in self.audio_queue if job[1]] if clear and self.requests and self.voice else []
        if clear:
            self.unheard.update(job[0] for job in self.audio_queue if not job[1] and self.consent_line(job[0]))
            self.audio_queue.clear()
        else:
            self.audio_queue = deque(job for job in self.audio_queue if not job[1])
        if self.playing:
            if self.consent_line(self.playing[1]):  # Cut off, so not heard: no spoken yes can be to it.
                self.unheard.add(self.playing[1])
            self.playing = None
            self.speaking = False
            self.send_audio({"action": "stop"})
            self.breathe()
        if asking:  # A question you have not heard yet is still asked.
            self.audio_queue.extend(asking)
            self.pump_speech()

    def hand_to_phone(self):
        """The app has just opened: what has not been started here is said there, so there is one voice."""
        waiting = [job for job in self.audio_queue if job[0]]
        self.audio_queue = deque(job for job in self.audio_queue if not job[0])
        for text, prompt, _path in waiting:
            self.phone.speaks(text, prompt)

    def drop_narration(self):
        """Forget a progress note that has not started playing."""
        self.audio_queue = deque(job for job in self.audio_queue if job[1] or job[0] != self.narration)
        self.phone.drop_notes()

    def narrate(self, agent):
        """Say what the agent on screen is doing. Only the newest note waits its turn."""
        note, agent.progress = gist(agent.progress), ""
        if self.pairs.of(agent):  # Its notes are about the steps between the two; progress.py speaks instead.
            return
        if (not note or agent is not self.fleet.focused or agent.turn_voice_replies != "summary"
                or agent.silence_output or self.awaiting() or self.transcribing or self.review
                or self.requests or self.screensaver.asking or self.mic_test):
            return
        self.drop_narration()
        self.narration = note
        self.speak(note)

    def announce(self, text):
        """Say something from a background agent once you are not busy talking."""
        if text and ((self.voice and self.audio) or self.steady.sound or self.phone.connected):  # The phone has a voice of its own.
            self.announcements.append(text)
            self.pump_announcements()

    def pump_announcements(self):
        if (self.announcements and not (self.playing or self.audio_queue or self.phone.talking
                                        or self.awaiting() or self.transcribing or self.mic_in_use  # A call.
                                        or self.requests or self.screensaver.asking or self.review or self.mic_test)):
            self.tell(self.announcements.popleft())

    def awaiting(self):
        """Whether Jarvis is holding its tongue for what you are about to say. In a conversation it may
        still speak up; it only waits while you are speaking."""
        return self.listening and not self.conversing

    def converse(self, on, why="", *, say=True):
        if on == self.conversing:
            return
        self.conversing, self.conversed = on, time.monotonic()
        self.listening = self.followup = False
        if on:
            self.log("System", "Conversation on: talk without saying my name. “That's all” ends it.")
            if say:
                self.speak("I'm with you.")
        else:
            self.log("System", "Conversation off." + (f" {why}" if why else ""))
            if say and not why:
                self.speak("Okay.")
        self.capture()

    def keep_conversing(self, now):
        if not self.conversing:
            return
        if not self.mic or self.screen_locked or self.mic_test:
            self.converse(False, "The microphone or the screen went off.")
            return
        if self.talking or self.transcribing or self.requests or self.fleet.primary.busy:
            self.conversed = now
        minutes = self.config.read("config.json", {}).get("conversation_minutes", CONVERSATION_MINUTES)
        if now - self.conversed > minutes * 60:
            self.converse(False, "It went quiet.")
        elif not self.review and not self.screensaver.playing:
            self.deadline = now + 60
            if not self.listening:
                self.listening = self.followup = True
                self.capture()

    def silence_reply(self, *, news=True):
        """Stop talking. ``news`` drops what the phone was holding for later too, as Stop should."""
        if news:
            self.phone.held.clear()
        self.silence_output = True
        if self.fleet.primary.busy:  # It may be the one talking while another conversation is on screen.
            self.fleet.primary.silence_output = True
        self.stop_speech(clear=True)
        self.phone.barge_in()

    def phone_said(self, line, question, ended=True):
        """The phone has finished with something. As after the Mac's own voice, your answer is timed from here."""
        if ended:
            self.briefings.played(line)
        if ended and self.screensaver.asking and line == MUSIC_QUESTION:
            self.screensaver.heard_out()
        if ended and question:
            self.approval_voice_at = time.monotonic() + 0.35
            self.asked_at = time.monotonic()
        if self.listening:
            self.deadline = time.monotonic() + 15
        self.capture()

    def toggle_voice(self):
        if self.audio:
            self.voice = not self.voice
            if not self.voice:
                self.stop_speech(clear=True)
                self.announcements.clear()
            elif self.requests:
                self.ask()

    def capture(self, force=False):
        mode = "off"
        if self.mic:
            if self.mic_test:
                mode = "test"
            elif self.phone.saying:  # Its voice is not yours. Only a call by name is listened for.
                mode = "music" if self.screensaver.playing else "wake"
            elif self.requests:
                request = self.requests[0]
                if isinstance(request, Questions):
                    mode = "listen"
                else:
                    mode = "approval" if request.can_allow else "meter"
            elif self.review and not self.listening:
                mode = "wake"
            elif self.selected is None:
                mode = "engine"
            elif self.listening:
                mode = "listen"
            elif self.mind.proposal or self.screensaver.asking:
                mode = "approval"  # A bare yes or no answers what Jarvis just asked.
            elif self.screensaver.playing:
                mode = "music"  # Over music, listen only for phrases with the name.
            else:
                mode = "wake"
        if self.before_question and self.requests and mode in {"approval", "listen"} and self.transcribing:
            return  # Changing the capture epoch cancels the recognizer, including a running Whisper job.
        if mode != self.capture_mode or force:
            self.before_question = False
            self.followup_pending = False
            self.capture_mode = mode
            self.epoch += 1
            self.heard = ""
            self.transcribing = False
            self.speech_feedback = ""
            self.send_audio({"action": "capture", "mode": mode, "epoch": self.epoch,
                             "predecode": mode in {"wake", "listen"} and not self.requests,
                             "locale": self.args.speech_locale,
                             "backend": getattr(self.args, "speech_backend", "auto"),
                             "whisper": self.whisper,
                             "workspace": self.vocabulary()})

    def vocabulary(self):
        """Names the recognizer should expect to hear."""
        names = [agent.name for agent in self.fleet if agent.name]
        names += [self.args.cwd.name, *self.workspaces.all()]
        names = (name.replace("-", " ").replace("_", " ").replace(",", " ").strip() for name in names)
        return ", ".join(dict.fromkeys(filter(None, names)))

    def toggle_mic_test(self):
        if self.mic_test:
            self.mic_test = False
        elif self.busy or self.requests:
            self.log("Audio", "Finish the active request before running the microphone check.")
            return
        elif not self.audio:
            self.speech_message = "The native audio helper is unavailable. Restart without --text-only."
            self.mic_test = True
        else:
            self.mic_test = self.mic = True
            self.last_heard = ""
            self.stop_speech(clear=True)
        self.listening = False
        self.capture(force=True)

    def select(self, key):
        """Put Jarvis on one engine (or back on the picker). Workers keep running."""
        self.remove_requests(self.fleet.primary)
        self.stop_speech(clear=True)
        self.picker_heard = ""
        self.listening = self.followup = False
        self.review = ""
        agent = Agent(key, self.args.cwd, role="solo", voice_replies=self.voice_replies)
        self.fleet.set_primary(agent)
        self.fleet.focus_id = agent.id
        if key is None:
            self.speak("Sure. Codex, or Claude Code?")
        elif self.launch(agent) and not self.args.demo:
            self.speak(f"Okay, connecting to {ENGINES[key][0]}.")
        self.capture(force=True)

    def start_brain(self, *, resume=True):
        """Put Jarvis on its conductor session, continuing the last one when possible."""
        folder = self.memory.root / "brain" if self.memory.root else self.args.cwd
        agent = Agent("claude", folder, role="brain", voice_replies=self.voice_replies)
        agent.mode = self.mode
        if resume:
            previous = self.brain.open()
        else:  # The saved conversation could not be reopened.
            previous = ""
            self.brain.told.clear()
            self.brain.hand_over()
        self.fleet.set_primary(agent)
        self.fleet.focus_id = agent.id
        if not self.args.demo:
            try:
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                agent.options = self.brain.options(previous)
                agent.options.env = self.engine_environment("claude")
            except OSError as error:
                agent.failed = True
                self.log("System", f"Jarvis could not start: {error}")
                return
        if self.launch(agent):
            self.speak("Welcome back." if previous else "Hi, I'm here.")
        if self.args.demo:
            for task in ("Write the documentation", "Add a missing test", "Review the last change"):
                self.send_prompt(self.conductor.spawn(self.args.cwd, engine="claude"), task)
        self.capture(force=True)

    def launch(self, agent):
        """Start the engine process behind an agent."""
        if self.args.demo:
            self.on_engine("ready", None, agent)
            return True
        if agent.role not in {"secretary", "services", "browser", "research", "partner"}:  # Those stay as they were set up.
            agent.options = agent.options or Options(compact_at=self.compact_at(agent.role))
            agent.options.permission_mode = getattr(self.args, "permission_mode", "auto")
            if agent.role != "brain":  # Jarvis itself has its persona.
                agent.options.instructions = with_rules(agent.options.instructions)
                try:
                    self.services.equip(agent)
                except OSError as error:
                    agent.log("System", f"Your servers were not given to {agent.label}: {error}")
                if agent.engine_key == "claude":
                    agent.options.disallowed = tuple(dict.fromkeys((*agent.options.disallowed, *AROUND)))
        if agent.engine_key == "claude" and agent.options and not agent.options.model:
            agent.options.model = self.model()
        engine = ENGINES[agent.engine_key][1](
            agent.cwd, lambda event, data: self.on_engine(event, data, agent), agent.options)
        agent.engine, agent.began_at = engine, time.monotonic()
        try:
            engine.start(self.incoming("engine", agent.id))
        except OSError as error:
            agent.engine = None
            agent.failed = True
            agent.log("System", str(error))
            if agent.role != "partner":  # The work carries on without one.
                self.speak("Sorry, I couldn't start that one.")
            return False
        return True

    def wake(self, silent=False):
        if self.selected is None or not self.mic or self.requests:
            return
        if self.talking or self.audio_queue:
            self.silence_reply(news=False)
        self.listening = True
        self.followup = False
        self.deadline = time.monotonic() + 15
        if not silent and self.args.wake_audio:
            self.speak("", path=self.args.wake_audio)
        self.capture()

    def called(self):
        """A bare wake phrase or a double clap asks for the window too. A request does not,
        so that Jarvis stays out of the way of whatever it is being asked about."""
        if not self.saved_to:
            return
        if not self.glimpse or self.config.read("config.json", {}).get("remember_screen", True) is False:
            handsfree.call(self.home)
            return

        def bring():  # Look first: coming forward covers what "this" means.
            try:
                self.glimpse.take()
            except (mac.MacError, OSError):
                pass
            finally:
                handsfree.call(self.home)

        threading.Thread(target=bring, daemon=True).start()

    def keep_full_screen(self):
        """Fill the screen after a hands-free start, and whenever Jarvis Wake brings this window forward."""
        if not self.full_screen:
            return
        asked = handsfree.full_screen_asked(self.home) if self.saved_to else 0.0
        if self.full_screen_due or asked > self.full_screen_asked:
            self.full_screen_due, self.full_screen_asked = False, asked
            self.full_screen()

    def listen_key(self):
        if self.listening or self.mic_test:
            if self.transcribing or self.heard:
                self.send_audio({"action": "finish-dictation", "epoch": self.epoch})
                self.deadline = time.monotonic() + 15
                return
        self.wake(silent=True)

    def input(self, text, *, voice=False):
        text = text.strip()
        if not text:
            return
        command = text.lower()
        self.screensaver.engaged()
        self.phone.away = False  # You are at the Mac.
        if command == "/mic-test":
            self.toggle_mic_test()
        elif self.mic_test:
            return
        elif text.startswith("=") and self.requests and isinstance(self.requests[0], Questions):
            self.answer(text[1:], literal=True)
        elif command in {"/voice", "/voice summary", "/voice verbose"}:
            if command != "/voice":
                self.voice_replies = command.split()[1]
            applies = " starting with the next reply" if self.busy else ""
            self.log("Audio", f"Voice replies use {self.voice_replies} mode{applies}.")
        elif command == "/engine":
            if self.busy:
                self.log("System", "Press Esc to interrupt the active turn first.")
            else:
                self.select(None)
        elif command == "/wake":
            self.wake(silent=True)
        elif command == "/talk" or (words(text).removeprefix("jarvis ") in CONVERSE and self.mic):
            self.converse(True if command != "/talk" else not self.conversing)
        elif self.conversing and words(text).removeprefix("jarvis ") in CONVERSED:
            self.converse(False)
        elif command == "/sleep":
            self.conversing = False
            self.followup_pending = False
            self.listening = self.followup = False
            self.review = ""
            self.capture()
        elif command in {"/approve", "/decline"}:
            self.decide(command == "/approve", written=not voice)
        elif command == "/music" or command.startswith("/music "):
            self.screensaver.command(text[len("/music"):].strip())
        elif command == "/help":
            self.log("System", "F2 mic · F3 voice · F4 listen · F5 approve · F6 decline · F7 review · F8 mic check · Esc interrupt\n"
                     "/voice summary or /voice verbose sets how Jarvis reads replies\n"
                     "/music on, off, 0-100 or after SECONDS sets the music offer\n"
                     "/engine picks an engine · /mic-test checks speech · /wake listens · /sleep returns to standby · /quit exits\n"
                     "/talk (or “stay with me”) listens without the name until “that's all”\n"
                     + commands.HELP)
        elif command.startswith("/") and commands.slash(self, text):
            return
        elif self.selected is None:
            choice = engine_choice(text)
            if choice:
                self.select(choice)
            else:
                self.picker_heard = text
        elif self.is_fleet and commands.route(self, text, voice=voice):
            return
        elif self.requests and (voice and self.aside(text) or FOR_LATER.match(text)) and self.take_aside(text):
            return
        elif self.requests:
            if isinstance(self.requests[0], Questions):
                self.answer(text)
            elif voice:
                self.hear_approval(text)
            else:
                self.answer_approval(text)
        elif self.mind.proposal and not voice and approval_reply(text) is not None:
            self.mind.answer(approval_reply(text))
        else:
            self.dispatch(self.fleet.focused, text, voice=voice)

    def dispatch(self, agent, text, *, voice=False):
        """Hand one request to an agent now, or queue it until it can take it."""
        if self.pairs.hold(agent, text):
            return
        focused = agent is self.fleet.focused
        if not agent.ready and (agent.role == "solo" or agent.failed):
            self.log("System", "Waiting for the engine. Use /engine to retry or switch."
                     if agent.role == "solo" else f"{agent.label} is offline.")
        elif not agent.ready or agent.busy:
            agent.pending_prompts.append(text)
            kept = self.steady.waiting(agent)
            if kept:
                self.speak(kept)
            self.heardlog.did(f"queued for {agent.label}")
            self.log("You", "Queued follow-up: " + text if focused else f"Queued for {agent.label}: {text}")
            self.listening = False
            self.capture()
        elif self.conductor.worn(agent):
            self.conductor.begin_again(agent, text)
        else:
            self.send_prompt(agent, text, voice=voice)

    def send_prompt(self, agent, text, *, voice=False):
        focused = agent is self.fleet.focused
        if agent.role == "brain":
            self.mind.proposal = None  # A new turn moves the conversation on.
        again = isinstance(text, Resent)
        agent.doing = text.of if again and isinstance(text.of, Step) else text if isinstance(text, Step) and not again else None
        agent.sent = text.of if again else text
        self.trail.began(agent, agent.sent)
        self.cards.began(agent, agent.sent)
        agent.used_tools = agent.in_tool = False
        agent.turn_at = agent.heard_at = time.monotonic()
        internal = isinstance(text, Step)  # Part of working on something, not a request of yours.
        shown = text.shown if internal else text
        voiced = text.voiced if internal else True
        if shown:
            agent.log("You", shown)
            if not focused:
                self.log("System", f"Sent to {agent.label}: {shown}")
        if not internal:
            self.heardlog.did(f"sent to {agent.label}")
        if not internal and agent.role in {"brain", "solo", "worker"} and not self.args.demo:
            self.pace(agent, str(text))
            agent.asked = str(text)
            if agent.role == "brain":
                self.learning.heard(agent.asked)
            if agent.role == "worker":
                self.archive("said", f"To {agent.label}: {text}", agent.workspace, mode=agent.mode)
        agent.busy = True
        agent.voice_turn = voice
        agent.aside = isinstance(text, Aside)
        if agent.role in {"services", "browser"} and not again:  # Typed or said to it directly, the request is your own words.
            agent.words = getattr(text, "words", [str(text)])
        if focused and not internal:
            self.followup_pending = False
            if not self.conversing:
                self.listening = self.followup = False
            self.stop_speech(clear=True)
        if not internal and agent.role not in {"brain", "browser"} and not self.args.demo:
            self.undo.start(agent)  # A request of yours: keep the folder as it is now.
            self.progress.followed(agent, str(text))
            self.worklog.start(agent, text)
        # Only the conversation on screen is narrated as it streams.
        agent.reset_reply(self.voice_replies if focused else "summary")
        if agent.role == "brain":  # Talk is said as it is written, unless it has to get past a waiting question.
            agent.turn_voice_replies = "summary" if agent.aside else "live"
        if agent.role in {"worker", "research"} and not isinstance(text, Question):
            agent.report = ""  # New work. A colleague's question leaves what it had reported.
        agent.silence_output = False
        self.capture()
        if agent.role in {"worker", "research"} and not (again and agent.id in self.progress.jobs):
            self.progress.start(agent, "research" if agent.role == "research" else "solo")
        if self.args.demo:
            agent.demo_at = time.monotonic() + 0.7
            return
        if agent.role == "brain":
            if not again:
                self.brain.asked = text
                self.brain.recent.append(str(text))
            text = self.brain.message(text)
        if (agent.turn_voice_replies == "summary" and agent.role not in {"partner", "brain"}
                and (self.voice or self.phone.connected or agent.role == "worker") and voiced):
            agent.spoken_reply = SpokenReply()
            text = agent.spoken_reply.prompt(text)
        self.undo.then(agent, lambda: self.try_engine(lambda: agent.engine.prompt(text), agent))

    def brief_later(self, line):
        """News of finished work. While you have asked for quiet it waits until you ask for it."""
        if self.mind.quiet:
            self.log("System", "Quiet: say “brief me” when you want to hear how it went.")
        else:
            self.announce(line)

    def reply_to_speak(self, agent):
        if agent.spoken_reply and agent.spoken_reply.summary:
            return spoken(plain(agent.spoken_reply.summary), LONGEST)
        reply = agent.last_reply
        if not reply:
            return ""
        if agent.role == "brain":
            return spoken(plain(reply), LONGEST)
        if len(reply) <= 240 and not any(marker in reply for marker in ("\n", "`", "~~~", "<", "://")):
            return plain(reply)
        return from_report(reply) or "I've put the full answer in the terminal."

    def try_engine(self, action, agent=None):
        agent = agent or self.fleet.focused
        try:
            action()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            agent.log("System", f"Engine connection error: {error}")
            agent.busy = False
            self.remove_requests(agent)
            self.capture(force=True)

    def who(self, request):
        """Name the agent asking, so a spoken answer goes to the request you heard."""
        agent = self.fleet.get(request.owner)
        if not agent or agent.role == "brain" or len(self.fleet) == 1:
            return ""
        return f"{agent.label}, in {agent.workspace or agent.cwd.name}: "

    def enqueue(self, request, agent):
        if agent.role in {"research", "partner"}:  # They only read, so there is nothing for you to allow.
            request.respond(None if isinstance(request, Questions) else False)
            return
        if agent.role == "services" and isinstance(request, Approval) and not self.services.judge(agent, request):
            return
        if agent.role == "browser":  # Its own tools ask you themselves; it has no others.
            self.try_engine(lambda: request.respond(None if isinstance(request, Questions) else False), agent)
            return
        request.owner = agent.id
        self.add_request(request)

    def enqueue_own(self, request):
        """Queue an approval for something Jarvis does itself; no agent's turn can cancel it."""
        request.owner = 0
        self.add_request(request)

    def notice(self, text):
        """A macOS notification for when you are elsewhere. Never put commands or replies in one:
        it can show on a locked screen."""
        if self.notifier and self.config.read("config.json", {}).get("notifications", True) is not False:
            self.notifier(text)

    def alert(self, text):
        """A notification with its words, for what you asked to be told, such as a reminder."""
        if self.alerter and self.config.read("config.json", {}).get("notifications", True) is not False:
            self.alerter(text)

    def asks_everything(self):
        """Whether every request is put to you, as with ``--permission-mode manual``, and not only the few
        that lose something or take the mouse."""
        return self.args.demo or getattr(self.args, "permission_mode", "auto") == "manual"

    def loses(self, request, cwd):
        """Whether what is asked deletes, or writes over, something hard to get back."""
        if request.judged:
            return False
        if request.title == "Run a command":
            return guard.destroys("Bash", {"command": request.details}, cwd)
        if request.title in {"Use Bash", "Grant permissions", "Network access"}:
            return False  # The engine has judged the first already; the others lose nothing themselves.
        return consent.destructive(request.title, request.details, cwd=cwd)

    def go_ahead(self, request, asker):
        """Answer a request that you need not hear about, and keep a line of it on screen."""
        agent = asker or self.fleet.primary
        allow = request.can_allow
        said = "Went ahead" if allow else "Declined, because it can't be allowed from here"
        agent.log("System", f"{said} · {request.title}: {str(request.details)[:200]}")
        self.try_engine(lambda: request.respond(allow), agent)

    def add_request(self, request):
        asker = self.fleet.get(request.owner)
        if isinstance(request, Approval):
            cwd = asker.cwd if asker else self.args.cwd
            if not request.destructive:
                request.destructive = (consent.destructive(request.title, request.details, cwd=cwd)
                                       if self.asks_everything() else self.loses(request, cwd))
            if not (request.destructive or request.always or self.asks_everything()):
                self.go_ahead(request, asker)
                return
            # A delete needs your hand already, and the mouse a plain yes.
            request.leaving = request.leaving or consent.leaves(request.title, request.details)
        if self.mic_test:
            self.toggle_mic_test()
        self.screensaver.interrupted()
        first = not self.requests
        self.requests.append(request)
        if first:
            self.before_question = (self.capture_mode in {"wake", "listen"} and self.transcribing
                                    and time.monotonic() < self.hearing_until)
            self.ask(self.lead_in() if asker is self.fleet.primary else "")
        else:  # One at a time: it is mentioned when its turn comes.
            self.several = True

    def withdraw(self, key):
        """Take back something Jarvis itself asked."""
        front = self.requests[0] if self.requests else None
        self.requests = deque(item for item in self.requests if item.key != key)
        if front is not None and (not self.requests or self.requests[0] is not front):
            self.ask()

    def remove_requests(self, agent, key=None):
        """Drop one agent's pending requests and leave everyone else's in place."""
        if not self.requests:
            return
        front = self.requests[0]
        self.requests = deque(item for item in self.requests
                              if item.owner != agent.id or (key is not None and item.key != key))
        if not self.requests or self.requests[0] is not front:
            self.ask()

    def aside(self, said):
        """Whether what you said while something waits is plainly not the answer to it: a note, a new job
        or a long stretch of talk."""
        if not self.requests or for_a_question(said) is not None:
            return False
        if FOR_LATER.match(said):
            return True
        if isinstance(self.requests[0], Questions) or approval_reply(said) is not None \
                or consent.plain_reply(said) is not None or consent.opens_like_reply(said):
            return False
        return bool(NEW_REQUEST.match(said)) or len(consent.words(said).split()) >= LONG_TALK

    def take_aside(self, said):
        """Jarvis takes it on now, says so, and asks again. False when there is no one to take it."""
        primary = self.fleet.primary
        if primary.role != "brain" or self.requests[0].owner == primary.id:
            return False  # It is Jarvis that is asking, and cannot take anything else until answered.
        self.dispatch(primary, Aside(said), voice=True)
        primary.log("Jarvis", TAKEN.strip())
        # A copy of the question still waiting its turn would have it asked twice.
        self.audio_queue = deque(job for job in self.audio_queue if not job[1])
        self.phone.lines = deque((job for job in self.phone.lines if not job[1]), maxlen=self.phone.lines.maxlen)
        self.say_question(TAKEN + self.question_line.removeprefix(TAKEN))
        return True

    def remind(self, words):
        """Say how to answer, once per request, when something like an answer was not enough."""
        if not self.reminded:
            self.reminded = True
            self.speak(words, prompt=True)

    def asker_name(self, request):
        agent = self.fleet.get(request.owner)
        return agent.label if agent and agent.role != "brain" else "Jarvis"

    def acknowledgement(self, request, said):
        """What to say about an answer before moving on, while there are several to get through."""
        if not self.several:
            return ""
        name = self.asker_name(request)
        if said is None:  # A question.
            return "Got it." if name == "Jarvis" else f"Got it, I told {name}."
        if name == "Jarvis":
            return "Okay, going ahead." if said else "Okay, I won't."
        return f"Okay, {name} is going ahead." if said else f"Okay, I told {name} no."

    def introduction(self, request, previous):
        """Who is asking, worded as the next in line when another was just answered."""
        who = self.who(request)
        if previous is None:
            return who
        if request.owner == previous:
            return "There is one more. " if not who else f"{self.asker_name(request)} has one more. "
        if not who:
            return "And one from me. "
        agent = self.fleet.get(request.owner)
        more = "has a question as well" if isinstance(request, Questions) else "is waiting on you as well"
        return f"Now {agent.label}, in {agent.workspace or agent.cwd.name}, {more}. "

    def ask(self, after="", previous=None):
        """Put the request at the head of the line to you. ``after`` acknowledges the one just answered,
        and ``previous`` is who that was."""
        self.approval_feedback = ""
        self.reminded = False
        self.judging += 1  # A reading still under way was about an earlier request.
        self.question_line = ""  # What is said to ask it.
        if not self.requests:
            self.audio_queue = deque(job for job in self.audio_queue if not job[1])  # Nothing left to ask.
            if self.playing and self.playing[2]:
                self.stop_speech()
            self.several = False
            if after:
                self.speak(f"{after} That was the last one.")
            self.capture(force=True)
            self.pump_speech()
            return
        request = self.requests[0]
        if not getattr(request, "announced", False):
            request.announced = True
            name = self.asker_name(request)
            self.notice(f"{name} has a question for you." if isinstance(request, Questions)
                        else f"{name} is waiting for your approval.")
            if self.config.read("config.json", {}).get("notifications", True) is not False:
                self.phone.nudge()
        lead = f"{after} {self.introduction(request, previous)}".lstrip()
        front = (request.owner, request.key)
        if self.front not in (None, front):
            self.front_changed_at = time.monotonic()
        self.front = front
        if isinstance(request, Questions):
            question = request.current
            options = " or ".join(option["label"] for option in question.get("options") or [])
            self.say_question(lead + spoken(f"{question['question']} {options}", 310))
            self.capture(force=True)
            return
        question = (spoken(request.question, 520) if request.can_allow
                    else "I can't approve this one from here. Please decline it.")
        self.asked_words = consent.words(lead + question)
        self.asked_at = time.monotonic()
        self.say_question(lead + question)
        self.capture(force=True)

    def say_question(self, line):
        self.question_line = line
        self.unheard.discard(line)
        self.speak(line, prompt=True)

    def waiting_to_say(self, text):
        return any(job[0] == text for job in self.audio_queue)

    def question_unsaid(self):
        """Whether the question at hand is still waiting its turn, here or on the phone."""
        return any(job[1] for job in self.audio_queue) or any(line[1] for line in self.phone.lines)

    def answer_approval(self, text):
        """A typed reply. Writing may approve anything."""
        request = self.requests[0]
        if for_a_question(text) is not None:
            self.refuse_for_a_question(request, text)
            return
        decision = approval_reply(text)
        if decision is None:
            decision = consent.plain_reply(text)
        if decision is None and not request.destructive:
            self.judge_reply(request, text, written=True)
        elif decision is None:
            kept = " I’ll pass that on." if self.set_aside(request, text) else ""
            self.approval_feedback = f'Heard “{text}”.{kept} Please answer yes or no.'
        elif decision and not request.can_allow:
            self.approval_feedback = "Please decline this request."
        else:
            self.decide(decision, written=True)

    def background_audio(self):
        """Whether something other than you may be making the words Jarvis hears."""
        report = self.player.report if self.player and self.player.connected() else None
        if report is None:  # Without the extension, any sound from Chrome could be anything.
            return self.other_audio or self.chrome_audio
        return self.other_audio or self.player.playing() or report.get("noise") is True

    def expecting_reply(self):
        return (time.monotonic() - self.asked_at <= consent.REPLY_WINDOW and not self.background_audio()
                and not self.screensaver.name_needed())

    def hear_approval(self, text, *, by_name=None):
        """A spoken reply to an approval. ``by_name`` says whether Jarvis was really named, where the caller
        put the name there itself."""
        request = self.requests[0]
        named = consent.addressed(text)
        said = named or text
        by_name = bool(named) if by_name is None else by_name
        # Without the name it must come right after the question, in quiet, and begin like an answer.
        if not named and not (consent.opens_like_reply(said) and self.expecting_reply()):
            self.approval_feedback = f'Heard “{text}”. {consent.hint(request)}'
            if consent.opens_like_reply(said):
                self.remind(consent.NEEDS_NAME)
            return
        # Jarvis's own question, heard back.
        if len(consent.words(said).split()) >= 4 and f" {consent.words(said)} " in f" {self.asked_words} ":
            return
        if for_a_question(said) is not None:
            self.refuse_for_a_question(request, text)
            self.remind("Please answer with just yes or no.")
            return
        decision = consent.plain_reply(said)
        self.judging += 1  # A newer reply replaces one still being read.
        if decision is None:
            self.judge_reply(request, said, named=by_name)
        elif decision and not request.can_allow:
            self.approval_feedback = "Please decline this request."
        else:
            self.decide(decision, named=by_name)

    def refuse_for_a_question(self, request, text):
        """Words meant for a question decide nothing at an approval, though real words are kept."""
        self.judging += 1  # Nothing still being read is to decide it after this.
        if self.unread and self.unread[0] is request:
            self.set_aside(*self.unread)
        self.unread = None
        kept = " I’ll pass that on." if self.set_aside_rest(request, for_a_question(text)) else ""
        self.approval_feedback = f'Heard “{text}”.{kept} This is an approval: answer yes or no, without “=” or “answer”.'

    def judge_reply(self, request, said, *, written=False, named=False):
        """Have a longer reply read. Nothing is allowed while in doubt."""
        if self.unread and self.unread[0] is request:  # This one replaces it, so keep what it said.
            self.set_aside(*self.unread)
            self.unread = None
        if not self.judge:
            self.set_aside(request, said)
            self.approval_feedback = f'Heard “{said}”. Answer with just yes or no.'
            self.remind("Please answer with just yes or no.")
            return
        self.approval_feedback = "Checking what you meant…"
        self.unread = request, said
        self.read_reply(request.question, request.details, said,
                        lambda verdict: self.judged(request, said, written, verdict, named=named))

    def read_reply(self, question, details, said, apply):
        """Ask the reader without holding up the screen. Only the newest reading counts."""
        self.judging += 1
        ticket = self.judging

        def run():
            try:
                verdict = self.judge(question, details, said)
            except Exception:  # Whatever went wrong, it is not an approval.
                verdict = ("unclear", False)
            if verdict[0] == "approve" and consent.hesitates(said):
                verdict = ("unclear", False)
            self.events.put(("judged", None, "reply", (ticket, apply, verdict)))

        self.in_background(run)

    def judged(self, request, said, written, verdict, *, named=False):
        if not self.requests or self.requests[0] is not request:
            return
        self.unread = None
        meaning, remark = verdict
        if meaning == "approve" and request.can_allow:
            self.decide(True, written=written, named=named, note=said if remark else "")
        elif meaning == "change":
            passed_on = "I haven't allowed that as it is. I passed on what you said."
            queued = self.several
            self.decide(False, note=said, ack=passed_on)
            if not queued:  # With others waiting it is said on the way to the next one.
                self.speak(passed_on)
        elif meaning == "decline":
            self.decide(False, note=said if remark else "")
        else:
            self.set_aside(request, said)  # Still waiting, and what you said goes with whatever you decide.
            self.approval_feedback = f'Heard “{said}”. Is that a yes or a no?'
            self.remind("I didn't take that as a yes or a no.")

    def set_aside(self, request, said):
        """Keep what you said about an approval, to go with whatever you decide. It decides nothing itself."""
        said = said.strip()
        if not said or (consent.hesitates(said) and len(consent.words(said).split()) < 4):
            return False  # "Hold on" tells whoever asked nothing.
        if said not in request.remarks:
            request.remarks.append(said)
        self.heardlog.did("kept to go with your decision")
        return True

    def set_aside_rest(self, request, rest):
        """Keep what followed “=” or “answer”, unless that is only a yes or a no."""
        if not consent.words(rest) or approval_reply(rest) is not None or consent.plain_reply(rest) is not None:
            return False
        return self.set_aside(request, rest)

    def pass_on(self, agent, request, allowed):
        """Tell whoever asked what you said, when the answer itself could not carry it."""
        note = user_said(allowed, request.note)
        self.dispatch(agent, f"About “{request.title}”: {note}", voice=True)

    def decide(self, allow, *, written=False, named=False, note="", ack=""):
        """``written`` means it came from the keyboard: the only way to allow what destroys work.
        ``named`` means a spoken answer began with Jarvis, which allowing what leaves the Mac also takes."""
        if not self.requests:
            return
        request = self.requests[0]
        agent = self.fleet.get(request.owner) or self.fleet.primary
        if isinstance(request, Questions):
            if not allow:
                self.heardlog.did("declined the question")
                after = self.acknowledgement(request, False)
                self.phone.hush()
                self.requests.popleft()
                self.try_engine(lambda: request.respond(None), agent)
                self.ask(after, request.owner)
            return
        if self.unread and self.unread[0] is request:  # Decided before your longer reply was read.
            self.set_aside(*self.unread)
            self.unread = None
        if note:  # Kept even when this attempt is not enough to decide it.
            self.set_aside(request, note)
        if allow and not request.can_allow:
            return
        if allow and request.destructive and not written:
            self.approval_feedback = consent.hint(request)
            self.remind(consent.NEEDS_WRITING)
            return
        if allow and getattr(request, "leaving", False) and not (written or named):
            self.approval_feedback = consent.hint(request)
            self.remind(consent.NEEDS_JARVIS)
            return
        if allow and (time.monotonic() - self.front_changed_at < 0.5 or self.holding_back()):
            # The request on screen only just replaced another one.
            self.approval_feedback = "A new request just appeared. Check it, then approve."
            return
        if self.playing and self.playing[2]:
            self.stop_speech()
        after = self.acknowledgement(request, allow)
        if ack and after:
            after = ack
        self.phone.hush()
        self.requests.popleft()
        verdict = "Approved once" if allow else "Declined"
        self.heardlog.did(f"{'approved' if allow else 'declined'}: {request.title}")
        agent.log("System", f"{verdict} · {request.title}")
        if agent is not self.fleet.focused:
            self.log("System", f"{verdict} · {agent.label} · {request.title}")
        request.note = "; ".join(request.remarks)
        # Jarvis's own actions say what they are in the title. An agent's title is only the tool's name.
        own = request.owner == 0
        # What a service is sent can hold other people's words, and the brain can ask what you approved.
        what = request.title if own or agent.role == "services" else f"{request.title}: {request.details}"
        self.memory.decided("Jarvis" if own else agent.label, what, allow)
        self.trail.add("approval", request.title, "" if own or agent.role == "services" else request.details,
                       "allowed" if allow else "declined", None if own else agent)
        self.try_engine(lambda: request.respond(allow), agent)
        if request.note and not request.delivered:
            self.pass_on(agent, request, allow)
        self.ask(after, request.owner)

    def holding_back(self):
        """A question not yet put to you is kept off the screen while you are talking."""
        return bool(self.requests) and time.monotonic() < self.hearing_until and self.question_unsaid()

    def names_option(self, text):
        """Whether these words are one of the choices on offer, which outranks a command of the same name."""
        request = self.requests[0] if self.requests else None
        return isinstance(request, Questions) and matching(
            text, [option["label"] for option in request.current.get("options") or []]) is not None

    def dictated(self, text):
        """The words after “Jarvis, answer”, which go to the asking agent exactly: no command, no option."""
        said = consent.addressed(text) or ""
        match = DICTATED.match(said)
        if not match or self.names_option(said):
            return None
        return said[match.end():].strip() or None

    def answer(self, text, *, literal=False):
        """Answer the question in front in your own words; ``literal`` sends them exactly."""
        question, text = self.requests[0].current, text.strip()
        if not text:
            return
        if literal:
            self.answered([text] if question.get("multiSelect") else text)
        else:
            self.answered(chosen(question, text))

    def answered(self, value):
        self.heardlog.did("given as your answer")
        """Record one answer, and send them all once the last question has its own."""
        if not value:
            return
        request = self.requests[0]
        if self.playing and self.playing[2]:
            self.stop_speech()
        request.answers.append(value)
        self.phone.hush()
        if len(request.answers) < len(request.prompts):
            self.ask()
            return
        after = self.acknowledgement(request, None)
        self.requests.popleft()
        agent = self.fleet.get(request.owner) or self.fleet.primary
        self.try_engine(lambda: request.respond(request.answers), agent)
        self.ask(after, request.owner)

    def submit_review(self, text):
        if not self.review:
            return
        self.review = ""
        self.capture(force=True)
        self.input(text, voice=True)

    def hear_proposal(self, text):
        """A spoken answer to "Should I …?". False when this was about something else."""
        named = consent.addressed(text)
        said = named or text
        if not consent.opens_like_reply(said):
            return False
        decision = consent.plain_reply(said)
        if not named and (self.background_audio() or self.screensaver.name_needed()):
            self.log("System", f'Heard “{text}”. Start with Jarvis, so that it is clear what you are answering.')
        elif consent.hesitates(said):
            self.log("System", f'Heard “{text}”. Nothing started.')
        elif decision is not None:
            self.mind.answer(decision)
        elif self.judge:
            proposal = self.mind.proposal

            def apply(verdict):
                if self.mind.proposal is not proposal:
                    return
                meaning, remark = verdict
                if meaning in {"approve", "change"}:  # The brain gets your words, conditions and all.
                    self.mind.answer(True, said=said if remark or meaning == "change" else "")
                elif meaning == "decline":
                    self.mind.answer(False, said=said if remark else "")
                else:
                    self.log("System", f'Heard “{said}”. Nothing started.')

            self.read_reply(f"Should I {proposal['action']}?", proposal["remark"], said, apply)
        else:
            self.log("System", f'Heard “{said}”. Answer with just yes or no.')
        return True

    def utterance(self, text, *, confidence=None, final=True, overlap=False):
        heard = {"confidence": confidence, "final": final, "overlap": overlap}
        if overlap or not final or self.mic_test:
            self.take_utterance(text, **heard)
            return
        said = as_jarvis(text)
        addressed = bool(WAKE.match(said)) or consent.addressed(said) is not None
        with self.heardlog.taking(text, "Mac", addressed=addressed):
            self.take_utterance(text, **heard)

    def take_utterance(self, text, *, confidence, final, overlap):
        if overlap:
            return
        if self.mic_test:
            self.last_heard = text
            self.heard = ""
            return
        text = as_jarvis(text)
        normalized = words(text)
        wake = WAKE.match(text)
        if self.phone.saying:  # Through this microphone that is Jarvis too: only a call by name is yours.
            if SAYS_NAME.search(self.phone.saying[1]) or not (wake or consent.addressed(text) is not None):
                return
            self.phone.barge_in()
        if self.screensaver.stop_phrase(text):
            # With another application playing and none of ours to be heard, it may be meant for that one too.
            elsewhere = self.other_audio and not self.screensaver.playing
            self.screensaver.stop()
            if not elsewhere:
                return
        music = MUSIC_SWITCH.fullmatch(normalized)
        if music and (self.listening or self.screensaver.playing or consent.addressed(text) is not None):
            self.screensaver.command("on" if (music["after"] or music["before"]) == "on" else "off")
            return
        # In a conversation a passing "wait" or "stop" is talk; ending it takes "Jarvis, stop".
        if self.hands.granted and not self.requests and not self.chat.active and HALT.search(normalized):
            self.hands.release()  # Then it is heard as usual.
        if self.chat.active and words(consent.addressed(text) or "") in commands.HANDS_OFF:
            self.hands.release()  # Also while something else is waiting on you.
            self.heardlog.did("carried out here")
            return
        if self.screensaver.asking and (normalized in STOP or normalized in CANCEL):
            self.screensaver.no()
            return
        if self.screensaver.pause_phrase(text):
            self.screensaver.hush()
            return
        if self.screensaver.skip_phrase(text):
            problem = self.screensaver.skip()
            if problem:
                self.speak(problem)
            return
        if normalized in STOP or normalized in CANCEL or normalized in commands.STOP_ALL:
            self.take_back()
        if normalized in STOP:
            if self.screensaver.playing and not self.playing:
                self.screensaver.hush()
            self.announcements.clear()
            self.silence_reply()
            return
        if normalized in CANCEL:
            self.silence_reply()
            if self.busy and self.engine and not self.requests:
                self.conductor.interrupt(self.fleet.focused)
            return
        if self.is_fleet and normalized in commands.STOP_ALL:
            self.silence_reply()
            self.conductor.interrupt_all()
            return
        if self.requests:
            if self.speaking or not final or time.monotonic() < self.approval_voice_at:
                return
            own = self.dictated(text) if isinstance(self.requests[0], Questions) else None
            # A new request for Jarvis or a named agent is not an answer to the pending one.
            if wake and own is None and self.is_fleet and confidence is not None and confidence >= 0.72:
                rest = text[wake.end():].strip()
                if approval_reply(rest) is None and consent.plain_reply(rest) is None \
                        and commands.route(self, rest, voice=True):
                    return
            # Something else for Jarvis, said by name or while it listens: taken on, never dropped.
            other = consent.addressed(text) or (text[wake.end():].strip() if wake else
                                                text if self.listening or self.conversing else "")
            if other and confidence is not None and confidence >= 0.72 and self.aside(other) \
                    and self.take_aside(other):
                return
            if self.before_question or self.question_unsaid():
                # You have not heard it, so this was never its answer. A request for Jarvis is taken on.
                if other and confidence is not None and confidence >= 0.72 and approval_reply(other) is None \
                        and consent.plain_reply(other) is None:
                    if self.take_aside(other):
                        return
                self.heardlog.did("not answered because the question came later")
                return
            question = isinstance(self.requests[0], Questions)
            if self.question_line in self.unheard:
                said = consent.addressed(text) or text
                reply = approval_reply(said)
                if reply is None:
                    reply = consent.plain_reply(said)
                if question or reply is not False:  # Declining is always safe.
                    self.approval_feedback = "That question did not play to the end, so nothing was answered."
                    if consent.addressed(text) or consent.opens_like_reply(said):
                        self.remind(self.question_line)
                    return
            answer = consent.addressed(text) if question else text
            if answer is None:  # Background talk must not become the answer.
                self.approval_feedback = f'Heard “{text}”. Start your answer with “Jarvis”, or type it.'
                if approval_reply(text) is not None or self.names_option(text):
                    self.remind("To answer, start with Jarvis.")
            elif confidence is not None and confidence < 0.72:
                self.approval_feedback = f'Heard “{text}” unclearly. Please say it again.'
                if question or consent.opens_like_reply(consent.addressed(text) or text):
                    self.speak("Sorry, say that once more?" if question else "Sorry, was that a yes or a no?",
                               prompt=True)
            elif question:
                self.answer(answer if own is None else own, literal=own is not None)
            else:
                self.hear_approval(text)
            return
        if self.selected is None:
            # This is an ended utterance, even when macOS only supplied a partial transcript.
            # Engine selection uses a closed grammar and does not submit a task.
            self.input(text, voice=True)
            return
        if self.mind.proposal and not self.speaking and not self.waiting_to_say(self.mind.proposal.get("line")) \
                and self.mind.proposal.get("line") not in self.unheard and final and confidence is not None and confidence >= 0.72:
            if self.hear_proposal(text):
                return
        if self.screensaver.asking and not self.speaking and not self.waiting_to_say(MUSIC_QUESTION) \
                and MUSIC_QUESTION not in self.unheard and final and confidence is not None and confidence >= 0.72 and time.monotonic() >= self.approval_voice_at:
            if self.screensaver.reply(text):
                return
        if not wake:
            rest = consent.addressed(text)  # “Jarvis, …” calls as surely as “Hey Jarvis” does.
            if rest and not rest.startswith(("'", "’")):  # “Jarvis's voice…” is talk about it.
                if not self.background_audio():
                    wake = consent.NAME.match(text)
                elif not self.listening or self.review or self.conversing:
                    self.speech_feedback = "Other audio playing. Say “Hey Jarvis” first."
                    self.heardlog.did("not sent because other audio was playing. Say “Hey Jarvis” first")
                    self.log("Audio", self.speech_feedback)
                    return
        if wake or self.listening:
            self.screensaver.engaged()
            self.phone.away = False
        if wake:
            text = text[wake.end():].strip()
            if not text:
                self.called()
                self.wake()
                self.mind.on_wake()
                return
        elif not self.listening or (self.review and self.review_enabled):
            return
        elif self.conversing:
            heard = words(text).split()
            if self.background_audio():  # Something else is talking; without the name it is not for Jarvis.
                self.speech_feedback = "Other audio playing. Say “Hey Jarvis” first."
                return
            if not heard or set(heard) <= MURMURS:
                return
            if not self.review_enabled and (confidence is None or confidence < PLAUSIBLE):
                self.speech_feedback = f'Didn’t catch that: “{text}”.'
                return
        if not text:
            return
        self.last_heard = text
        self.conversed = time.monotonic()
        focused = self.fleet.focused
        if (not self.review_enabled and final and confidence is not None and PLAUSIBLE <= confidence < CLEAR
                and focused.role == "brain" and not focused.failed):
            self.review = ""
            self.dispatch(focused, text + UNSURE, voice=True)
            return
        if self.review_enabled or not final or confidence is None or confidence < CLEAR:
            self.review = text
            self.listening = False
            if self.review_enabled:
                self.heardlog.did("held on screen for review")
            else:  # Silence would read as deafness, and you may just say it again.
                self.heardlog.did(f"held on screen, not heard clearly ({confidence or 0:.2f})")
                if self.background_audio():  # Listening without the name would pick up the other sound.
                    self.speak("I didn't catch that clearly. Say Hey Jarvis and try again, or press Enter to send it.")
                else:
                    self.speak("Sorry, I didn't catch that. Say it again?")
                    self.listening = self.followup = True
                    self.deadline = time.monotonic() + 15
            self.capture(force=True)
            return
        self.review = ""
        self.input(text, voice=True)

    def on_audio(self, message):
        event = message.get("event")
        if event == "level":
            self.level = float(message["value"])
            self.level_at = time.monotonic()
            self.wave.append(self.level)
            if message.get("source") == "mic":
                self.mic_db = message.get("db")
                self.mic_at = self.level_at
        elif event == "speaking":
            if not self.playing or message.get("id") != self.playing[0]:
                return
            if not message["active"]:
                text = self.playing[1]
                if self.playing[0] == self.failed:  # It stopped on an error, so you did not hear it.
                    if self.consent_line(text):
                        self.unheard.add(text)
                else:
                    self.unheard.discard(text)
                    self.briefings.played(text)
                    if self.screensaver.asking and text == MUSIC_QUESTION:
                        self.screensaver.heard_out()
                    if self.playing[2]:
                        self.approval_voice_at = time.monotonic() + 0.35
                        self.asked_at = time.monotonic()  # The time to reply starts when the question ends.
                self.playing = None
                self.speaking = False
                if not self.mid_reply():
                    self.breathe()
                if self.listening:
                    self.deadline = time.monotonic() + 15
                self.pump_speech()
        elif event == "barge":
            if self.playing and message.get("id") == self.playing[0]:
                self.barge_in(message.get("action"))
        elif event == "other_audio":
            self.other_audio = message.get("playing") is True
            self.chrome_audio = message.get("chrome") is True
            self.mic_in_use = message.get("microphone") is True
            self.screen_locked = message.get("locked") is True
        elif event == "input":
            self.screensaver.used_mac()
        elif event == "microphone":
            self.capturing = message["active"]
            if not self.capturing:
                self.heard = ""
                self.transcribing = False
        elif event == "speech_status" and self.mic:
            self.speech_state = message["state"]
            self.speech_message = message["message"]
            self.can_recognize = self.speech_state == "ready"
        elif event == "voice_note":
            self.log("Audio", message["message"])
        elif event == "error":
            if message.get("source") == "speaker" and self.playing:
                self.failed = self.playing[0]
            self.audio_problem = message["message"]
            self.log("Audio", self.audio_problem)
        elif message.get("epoch") == self.epoch and self.mic and not message.get("overlap"):
            if event == "spotted":  # Your name, heard over the music.
                self.spotted(message.get("action"))
            elif event == "utterance":
                self.heard = ""
                self.transcribing = False
                self.speech_feedback = ""
                self.you_finished()
                self.utterance(message["text"], confidence=message.get("confidence"),
                               final=message.get("final", True))
                if self.before_question:
                    self.capture(force=True)
            elif event == "speech_activity":
                self.transcribing = self.capture_mode != "meter"  # Nothing is made out in that one.
                if not self.phone.saying:  # Through this microphone, that is Jarvis on your phone.
                    self.hear_you(max(HEARD_FOR, message.get("wait", 0) + 1))
                self.speech_feedback = ""
                if self.listening:
                    # A long recording takes longer to decode; do not close the window on it.
                    self.deadline = time.monotonic() + max(15, message.get("wait", 0) + 2)
            elif event == "no_transcript":
                self.transcribing = False
                self.you_finished()
                if self.before_question:
                    self.capture(force=True)
                self.speech_feedback = message["message"]
                if self.listening:
                    self.deadline = time.monotonic() + 15
            elif event == "partial":
                if not self.phone.saying:
                    self.hear_you()
                if self.mic_test or self.listening or self.requests or self.selected is None or WAKE.match(as_jarvis(message["text"])):
                    self.heard = message["text"]
                    self.transcribing = True
                    self.speech_feedback = ""
                if self.listening:
                    self.deadline = max(self.deadline, time.monotonic() + 3)
            elif (event == "clap" and self.capture_mode == "wake" and not (self.player and self.player.playing())
                  and handsfree.clap_enabled(self.saved_to and self.home)):
                self.called()
                self.wake()

    def on_engine(self, event, data, agent=None):
        agent = agent or self.fleet.primary
        focused = agent is self.fleet.focused
        if event == "ready":
            agent.ready = True
            label = ENGINES[agent.engine_key][0]
            agent.log("System", f"{label} ready." if not self.args.demo else f"{label} preview · simulated engine.")
            if agent.role == "solo":
                self.speak(f"{label} is ready.")
            if agent.pending_prompts and not agent.busy:
                self.send_prompt(agent, agent.pending_prompts.popleft())
        elif event == "session":
            agent.session_id = data
            if agent.role == "brain":
                self.brain.saved(self.memory_for(agent.mode), session=data)
            self.conductor.remember(agent)
        elif event == "context":
            self.ledger.context(agent, data)
            if agent.role == "brain":
                self.brain.saved(self.memory_for(agent.mode), context=data)
        elif event == "usage":
            self.ledger.add(agent, data)
            self.trail.spent(agent, data)
            self.progress.spent(agent, data)
        elif event == "servers":
            if agent.role == "services":
                self.services.seen(data)
        elif event == "limits":
            self.ledger.limit(agent.engine_key, data)
        elif event == "compacted":
            self.ledger.compacted(agent)
            if agent.role == "brain":
                self.brain.compacted()
        elif event == "activity":
            agent.activity.append(data.replace("mcp__jarvis__", "") if isinstance(data, str) else data)
            self.narrate(agent)
        elif event == "step":
            self.deeds.start(agent, data)
        elif event == "step_done":
            self.deeds.finish(agent, data)
        elif event == "delta":
            agent.partial += agent.spoken_reply.push(data) if agent.spoken_reply else data
            if agent.turn_voice_replies == "live":
                if not agent.silence_output:
                    self.say_live(agent, agent.speech_text.push(data))
            elif focused and agent.turn_voice_replies == "verbose" and not agent.silence_output:
                for chunk in agent.speech_text.push(data):
                    self.speak(chunk)
        elif event in {"done", "segment"}:
            self.finish_segment(agent)
            if event == "done":
                self.deeds.over(agent)
                self.finish_turn(agent)
        elif event in {"approval", "question"}:
            self.enqueue(data, agent)
        elif event == "resolved":
            self.remove_requests(agent, data)
        elif event == "unheard":
            self.dispatch(agent, data, voice=True)
        elif event == "retrying":
            self.steady.retrying(agent, data)
        elif event == "error":
            if self.steady.fault(agent, data):
                return
            agent.reply_failed = True
            if agent.role == "brain":
                self.brain.told.clear()  # What was just sent may never have arrived.
            if not agent.ready:
                agent.failed = True
            agent.log("Engine", data)
            self.trail.add("error", str(data).splitlines()[0] if str(data) else "Error", data, "failed", agent)
            agent.activity.append("Engine reported an error")
            reopening = agent.role == "brain" and agent.options and agent.options.resume and not agent.report
            if agent.role == "worker":
                self.memory.journal(f"{agent.label} hit an error: {data}")
            # A failed reopen is retried, and a partner's trouble is not yours: neither is read aloud.
            written = "".join(agent.turn_text) + agent.partial
            said = agent.turn_voice_replies == "live" and str(data).strip() in written  # Claude streams some.
            if not (agent.silence_output or reopening or said or agent.role == "partner"):
                if agent.role == "worker":
                    self.announce(f"{agent.label} hit an error. {spoken(data, 200)}")
                else:
                    self.speak(spoken(data, 235))

    def finish_segment(self, agent):
        if agent.spoken_reply:
            agent.partial += agent.spoken_reply.push(final=True)
        if agent.turn_voice_replies == "live":
            if not agent.silence_output:
                self.say_live(agent, agent.speech_text.push(final=True))
        elif agent is self.fleet.focused and agent.turn_voice_replies == "verbose" and not agent.silence_output:
            for chunk in agent.speech_text.push(final=True):
                self.speak(chunk)
        if agent.partial.strip():
            agent.last_reply = agent.progress = agent.partial.strip()
            summarized = agent.spoken_reply and agent.spoken_reply.summary
            body = agent.partial.rstrip() if summarized else agent.partial
            agent.turn_text.append(body.strip())
            self.trail.note(agent, body)
            agent.log(agent.name or "Jarvis", body)
            if agent.role in {"secretary", "services", "browser", "research"} and agent is not self.fleet.focused:
                # Shown here; never part of the brain's own conversation.
                self.log("Jarvis" if agent.role == "research" else agent.name, body)
        agent.partial = ""

    def finish_turn(self, agent):
        if self.steady.keeps(agent):  # It is about to be sent again.
            return
        agent.busy, agent.rested_at = False, time.time()
        agent.progress = ""
        if agent is self.fleet.focused:
            self.drop_narration()  # The answer replaces it.
        self.remove_requests(agent)
        if self.research.turn_done(agent):
            self.trail.ended(agent, "failed" if agent.reply_failed else "done", "\n\n".join(agent.turn_text))
            self.capture()
            return
        if self.talks.turn_done(agent):  # One agent asked another, or answered.
            self.capture()
            return
        if self.pairs.turn_done(agent):  # One step of two models working together, not news yet.
            if not agent.busy:
                if agent.pending_prompts:
                    self.send_prompt(agent, agent.pending_prompts.popleft())
                else:
                    agent.spoken_reply, agent.last_reply = None, ""
            self.capture()
            return
        self.undo.settle(agent)
        ended_early = agent.reply_failed or agent.silence_output
        if not ended_early:
            self.steady.well(agent)
            if not (agent.last_reply or agent.turn_text or isinstance(agent.doing, Step)):
                self.steady.answered(agent, agent.used_tools)
        self.keep_exchange(agent)
        self.trail.ended(agent, "done" if not ended_early else "stopped" if agent.silence_output else "failed",
                         "\n\n".join(agent.turn_text) if agent.role == "brain" else agent.last_reply or agent.partial)
        self.worklog.finish(agent, "stopped" if ended_early else "done", agent.last_reply,
                            agent.spoken_reply.summary if agent.spoken_reply else "")
        if ended_early:
            self.progress.drop(agent)
        else:
            self.progress.finish(agent)
        if agent.role != "brain":  # Jarvis's own replies are conversation, not news.
            if agent.reply_failed and not agent.silence_output:
                self.notice(f"{agent.label} failed.")
            elif agent.last_reply and not agent.reply_failed:
                self.notice("Your answer is ready." if agent.role == "research" else f"{agent.label} finished.")
        reply = ""
        if agent.turn_voice_replies == "summary" and not agent.silence_output and not agent.reply_failed:
            reply = self.reply_to_speak(agent)
        if agent.last_reply and not agent.reply_failed:
            agent.report = agent.last_reply
            summary = agent.spoken_reply.summary if agent.spoken_reply else ""
            if agent.role == "brain":
                self.brain.finished(self.memory_for(agent.mode), summary or agent.report)
            if agent.role == "research":
                self.research.finished(agent, agent.report)
            self.conductor.finished(agent, headline(summary) or agent.report)
        record = None
        if agent.said and not agent.silence_output:
            self.last_said = " ".join(agent.said)
        if reply:
            self.last_said = reply
            if agent.role != "brain":
                record = self.briefings.add(agent.label, agent.task or "", reply)
        if record and agent.role == "research":
            self.briefings.expect([record], reply)
        if reply and agent.aside and self.requests:
            still = STILL_ASKING if isinstance(self.requests[0], Approval) else " My question still stands."
            self.heads_up(reply + still)
        elif reply and agent.role == "research":
            self.brief_later(reply)  # When you are not in the middle of saying something.
        elif reply:
            if agent.role in {"worker", "secretary", "services"} and len(self.fleet) > 1:
                # A name is only needed when there is more than one piece of work to tell apart.
                named = agent.role in {"secretary", "services"} or len(self.fleet.workers()) > 1
                asked = agent is self.fleet.focused and agent.voice_turn
                line = f"{agent.label}: {reply}" if named else reply
                if record:
                    self.briefings.expect([record], line)
                (self.tell if asked else self.brief_later)(line)
            else:
                if record:
                    self.briefings.expect([record], reply)
                self.tell(reply)
        agent.spoken_reply = None
        agent.last_reply = ""
        if agent.failed and agent.role != "brain":
            agent.pending_prompts.clear()  # It never started, so there is nothing to send them to.
        if agent.role == "brain" and self.hands.waiting:  # Its turn is over, so nobody is waiting for them.
            self.hands.release(by_you=False)
        if agent.role == "worker" and not agent.pending_prompts:
            self.schedule.agent_finished(agent, agent.reply_failed or agent.silence_output)
            self.goals.agent_finished(agent, agent.reply_failed or agent.silence_output)
            self.workflows.agent_finished(agent, agent.reply_failed or agent.silence_output)
            self.deeds.file(agent)
        if agent.role == "brain" and self.next_mode:
            name, self.next_mode = self.next_mode, ""
            waiting = list(agent.pending_prompts)
            try:
                self.switch_mode(name)
            except (Refusal, OSError) as error:
                self.log("System", str(error))
            else:
                self.fleet.primary.pending_prompts.extend(waiting)
                return
        if agent.pending_prompts:
            self.send_prompt(agent, agent.pending_prompts.popleft(), voice=agent.role != "worker")
        elif agent is self.fleet.focused and agent.voice_turn:
            self.open_followup()
        self.capture()

    def keep_exchange(self, agent):
        """What was said goes to long-term memory. Mail, services and web pages in the browser do not."""
        if self.args.demo or agent.role not in {"brain", "solo", "research"}:
            return
        reply = "\n".join(agent.turn_text).strip()
        if agent.role == "research":
            if reply and not agent.reply_failed:
                self.archive("research", f"{agent.task}\n{reply}", mode=agent.mode)
            return
        if agent.asked:
            answered = reply and not agent.reply_failed
            self.archive("exchange" if answered else "said", f"User: {agent.asked}" +
                         (f"\nJarvis: {reply}" if answered else ""), mode=agent.mode)
            agent.asked = ""

    def open_followup(self):
        """Don't reset an active recognizer when an engine answers midway through a wake phrase."""
        self.followup_pending = False
        if not self.mic or self.review or self.phone.away or self.mic_test:
            return
        if self.transcribing and self.capture_mode == "wake":
            self.followup_pending = True
            return
        self.listening = self.followup = True
        self.deadline = time.monotonic() + 15

    def preview(self, allow, agent=None):
        agent = agent or self.fleet.primary
        self.on_engine("activity", "Demo approval resolved", agent)
        if allow:
            self.on_engine("delta", "Permission received. Voice, visuals, and approval controls are ready for a live engine.", agent)
        else:
            self.on_engine("delta", "Permission declined. The demonstration is complete.", agent)
        self.on_engine("done", None, agent)

    def on_process(self, agent, event, data):
        if event == "message":
            if agent.engine:
                agent.heard_at = time.monotonic()
                if data.get("type") == "assistant":
                    agent.alive = True
                    agent.in_tool = any(isinstance(block, dict) and block.get("type") == "tool_use"
                                        for block in (data.get("message") or {}).get("content") or [])
                    agent.used_tools = agent.used_tools or agent.in_tool
                elif data.get("type") in {"user", "stream_event"}:
                    agent.in_tool = False
                elif data.get("method") == "item/completed":
                    agent.alive = True
                self.try_engine(lambda: agent.engine.receive(data), agent)
        elif event == "exit":
            self.deeds.over(agent, gone=True)
            if agent.role == "brain" and agent.options and agent.options.resume and not (
                    agent.report or agent.alive or self.steady.troubled(agent)):
                # The saved conversation could not be reopened. Start a new one.
                waiting = ([agent.sent] if agent.busy and agent.sent else []) + list(agent.pending_prompts)
                self.remove_requests(agent)
                self.log("System", "The last conversation couldn't be reopened. Starting a new one.")
                self.start_brain(resume=False)
                self.fleet.primary.pending_prompts.extend(waiting)
                return
            if self.steady.lost(agent):
                if agent.role == "brain":
                    self.hands.release(by_you=False)
                self.capture(force=True)
                return
            agent.ready = agent.busy = False
            agent.failed = True
            self.trail.ended(agent, "failed", "Its session stopped unexpectedly.")
            self.remove_requests(agent)
            if agent.role == "brain":
                self.hands.release(by_you=False)
            if agent.role == "partner":
                agent.log("Engine", f"Engine exited ({data}).")
                self.research.gone(agent)
                self.talks.gone(agent)
                self.pairs.gone(agent)
                return
            if agent.role == "research":
                self.research.gone(agent)
                agent.pending_prompts.clear()
                self.progress.drop(agent)
                self.log("System", f"The lookup stopped unexpectedly ({data}).")
                self.announce("I couldn't finish looking that up.")
                self.capture(force=True)
                return
            self.conductor.unsent(agent, "stopped unexpectedly")
            self.talks.gone(agent)
            self.pairs.gone(agent)
            self.progress.drop(agent)
            if agent.role == "worker":
                self.schedule.agent_finished(agent, True)
                self.goals.agent_finished(agent, True)
                self.workflows.agent_finished(agent, True)
            hint = "Use /engine to reconnect." if agent.role == "solo" else "It can be resumed."
            agent.log("Engine", f"Engine exited ({data}). {hint}")
            if agent.activity:
                agent.log("Engine", agent.activity[-1])
            if agent.role != "brain":
                self.notice(f"{agent.label} failed.")
            if agent.role in {"worker", "secretary", "services", "browser"}:
                self.announce(f"{agent.label} stopped unexpectedly.")
            self.capture(force=True)
        elif event == "stderr":
            agent.activity.append(data)

    def update(self):
        for _ in range(160):
            if self.events.empty():
                break
            source, key, event, data = self.events.get_nowait()
            if source == "engine":
                agent = self.fleet.get(key)  # Events from a closed agent are dropped.
                if agent:
                    self.on_process(agent, event, data)
            elif source == "tool":
                self.brain.handle(data)
            elif source == "later":
                data()
            elif source == "window":
                self.log("System", data)
            elif source == "seen":
                self.log("System", "Looked at your screen: " + data)
            elif source == "judged":
                ticket, apply, verdict = data
                if ticket == self.judging:  # Nothing newer has been said or asked since.
                    apply(verdict)
            elif source == "watch":
                self.mind.observe(data)
                self.triggers.news(data)
            elif source == "thought":
                self.mind.received(data)
            elif source == "audio":
                if event == "message":
                    self.on_audio(data)
                elif event == "exit":
                    back = self.sound_gone() or self.steady.sound is not None
                    self.log("Audio", f"Audio helper exited ({data}). " + (
                        "Starting it again." if back else "Keyboard controls are active."))
        # A short noise can trigger speech_activity without enough audio for a transcript.
        # Expire it on the same clock as speech playback, including a decoder's longer wait.
        if self.transcribing and self.hearing_until and time.monotonic() >= self.hearing_until:
            self.transcribing = False
            self.heard = ""
        if self.before_question and not self.transcribing:
            self.capture(force=True)
        if self.followup_pending and not self.transcribing:
            self.open_followup()
            self.capture()
        self.pump_speech()
        self.screensaver.update()
        self.keep_full_screen()
        self.meetings.update()
        if self.listen_at_start and self.speech_state == "ready" and not self.playing and not self.audio_queue:
            self.listen_at_start = False
            self.wake(silent=True)
        now = time.monotonic()
        if self.listening and not self.talking and now > self.deadline:
            self.listening = self.followup = False
            self.capture()
        self.keep_conversing(now)
        self.pump_announcements()
        self.pairs.update()
        self.talks.update()
        self.hands.update()
        self.phone.update()
        self.research.update()
        self.browser.update()
        self.schedule.update()
        self.goals.update()
        self.triggers.update()
        self.reflection.update()
        self.learning.update()
        self.progress.update()
        self.steady.update()
        self.brain.update()
        self.workflows.update()
        self.cards.update()
        self.metrics.update()
        self.trail.update()
        self.worklog.update()
        self.mind.update()
        if now - self.level_at > 0.1:
            self.level *= 0.82
            if now - self.last_sample > 0.045:
                self.wave.append(self.level)
                self.last_sample = now
        for agent in self.fleet:
            if agent.demo_at and now > agent.demo_at:
                agent.demo_at = 0.0
                self.on_engine("approval", Approval(
                    "demo", "Run a command", "printf 'Jarvis preview\\n'\nSimulated request for this preview.",
                    lambda allow, agent=agent: self.preview(allow, agent),
                    "Can I print a short message for this preview?",
                ), agent)

    def cancel(self):
        self.browser.halt()
        if self.hands.granted:  # A question about them that is still open is declined like any other.
            self.hands.release()
        if self.mic_test:
            self.toggle_mic_test()
        elif self.review:
            self.review = ""
            self.capture(force=True)
        elif (self.talking or self.audio_queue) and not self.requests:
            self.announcements.clear()  # Stop means the news waiting behind it too.
            self.silence_reply()
        elif self.demo_at:
            self.demo_at = 0.0
            self.on_engine("done", None)
        elif self.requests:
            self.decide(False)
        elif self.busy and self.engine:
            self.silence_reply()
            self.conductor.interrupt(self.fleet.focused)
        elif self.listening:
            self.listening = False
            self.capture()

    def close(self):
        self.hands.release(by_you=False)
        self.phone.close()
        if self.player:
            self.player.close()
        self.mind.close()
        self.brain.close()
        self.services.close()
        self.browser.close()
        for agent in self.fleet:
            agent.close(wait=False)
        see_out()  # Together, so that leaving takes as long as one of them.
        if self.audio:
            self.audio.close()
        self.board.close()
        self.trail.close()
        for vault in filter(None, self.vaults.values()):
            vault.close()
