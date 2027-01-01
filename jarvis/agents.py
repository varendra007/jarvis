"""One Agent per engine conversation, and the Fleet that holds them."""

import itertools
import time
from collections import deque
from uuid import uuid4

from .speech import SpeechText
from .usage import spent

# Short names that are easy to say and hard to confuse with each other.
NAMES = ("Atlas", "Nova", "Orion", "Vega", "Juno", "Titan", "Sage", "Comet")

_ids = itertools.count(1)


class Agent:
    """Everything that belongs to a single conversation.

    ``role`` is "solo" (one engine, no conductor), "brain", "worker", "secretary", "research" (web lookups) or
    "partner" (a second model helping a worker or a lookup, which stays behind the scenes).
    """

    def __init__(self, engine_key, cwd, *, role="worker", name="", workspace="", voice_replies="summary"):
        self.id = next(_ids)
        self.engine_key = engine_key
        self.cwd = cwd
        self.role = role
        self.name = name
        self.workspace = workspace
        self.mode = ""
        self.task = ""
        self.options = None
        self.carried = ""  # What it is told of an earlier conversation of its own.
        self.asked = ""  # Your last request, until it is kept with its answer.
        self.asked_effort = ""  # Named for the next request, over what its words suggest.
        self.session_id = ""
        self.record = uuid4().hex  # Key of the saved record used to resume or merge.
        self.worktree = None  # workspaces.Worktree when the agent has its own copy.

        self.engine = None
        self.ready = False
        self.busy = False
        self.doing = None  # The step between agents this turn is, if it is one.
        self.aside = False  # Its turn answers something said while a question waited.
        self.failed = False
        self.sent = ""  # The last prompt it was given.
        self.used_tools = False
        self.alive = False  # Its process has worked on something since it was started.
        self.began_at = time.monotonic()  # When its process was last started.
        self.in_tool = False  # It waits for a tool, which may take a while without a word.
        self.turn_at = self.heard_at = time.monotonic()  # When this turn began, and its last sign of life.
        self.context = 0  # Tokens in the conversation at the last model call.
        self.rested_at = 0.0  # When its last turn ended, by the clock: a Mac that sleeps counts too.
        self.notes = deque(maxlen=500)
        self.activity = deque(maxlen=10)
        self.partial = ""
        self.report = ""
        self.pending_prompts = deque()
        self.voice_turn = False
        self.silence_output = False
        self.demo_at = 0.0
        self.reset_reply(voice_replies)

    def reset_reply(self, voice_replies):
        self.speech_text = SpeechText()
        self.said = []  # The sentences of this turn said as they were written.
        self.turn_text = []  # Everything said in this turn, piece by piece.
        self.turn_voice_replies = voice_replies
        self.spoken_reply = None
        self.last_reply = ""
        self.progress = ""  # A finished note, read aloud if more work follows it.
        self.reply_failed = False

    def log(self, role, text):
        if text:
            self.notes.append((role, text))

    def rested(self):
        """Whether it has paused so long that a new conversation costs less than going on with this one."""
        return bool(self.rested_at and not (self.busy or self.pending_prompts)
                    and spent(self.context, time.time() - self.rested_at))

    def close(self, wait=True):
        if self.engine:
            self.engine.close(wait)
            self.engine = None
        self.ready = self.busy = False
        self.demo_at = 0.0
        self.pending_prompts.clear()

    @property
    def label(self):
        return self.name or "Jarvis"


class Fleet:
    def __init__(self, limit=4):
        self.limit = limit  # Workers that may run at once.
        self.agents = {}
        self.primary_id = None
        self.focus_id = None

    def __len__(self):
        return len(self.agents)

    def __iter__(self):
        return iter(list(self.agents.values()))

    @property
    def primary(self):
        return self.agents[self.primary_id]

    @property
    def focused(self):
        return self.agents.get(self.focus_id) or self.primary

    def set_primary(self, agent):
        """Replace the conversation Jarvis itself speaks for, keeping the workers."""
        previous = self.agents.pop(self.primary_id, None)
        if previous:
            previous.close(wait=False)
        self.agents = {agent.id: agent, **self.agents}
        if self.focus_id in (None, self.primary_id):
            self.focus_id = agent.id
        self.primary_id = agent.id

    def add(self, agent):
        self.agents[agent.id] = agent

    def remove(self, agent):
        if agent.id == self.primary_id:
            return
        self.agents.pop(agent.id, None)
        agent.close(wait=bool(agent.worktree))  # Its folder may be removed next.
        if self.focus_id == agent.id:
            self.focus_id = self.primary_id

    def get(self, key):
        return self.agents.get(key)

    def find(self, name):
        name = name.strip().lower()
        if name == "jarvis":
            return self.primary
        return next((agent for agent in self if agent.name.lower() == name), None)

    def visible(self):
        """The agents you are shown: all but partners, lookups and the browser."""
        return [agent for agent in self if agent.role not in {"partner", "research", "browser"}]

    def workers(self):
        return [agent for agent in self if agent.role == "worker"]

    def new_name(self, avoid=()):
        taken = {agent.name.lower() for agent in self} | {name.lower() for name in avoid}
        for round_number in itertools.count(1):
            for name in NAMES:
                candidate = name if round_number == 1 else f"{name} {round_number}"
                if candidate.lower() not in taken:
                    return candidate

    def cycle(self, step=1):
        order = [agent.id for agent in self.visible()]
        position = order.index(self.focused.id) if self.focused.id in order else 0
        self.focus_id = order[(position + step) % len(order)]
        return self.focused
