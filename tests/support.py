"""A Session whose engines record what they are sent instead of starting a CLI."""

import tempfile
from pathlib import Path
from types import SimpleNamespace

from jarvis import credentials
from jarvis.engines import ENGINES
from jarvis.session import Session


class FakeKeychain(credentials.Keychain):
    """The Keychain as `security` keeps it, held in memory: tests never touch the real one."""

    security = "/nonexistent/security"

    def __init__(self):
        self.items = {}

    def item(self, account):
        return self.items.get(account)

    def command(self, line):
        words = line.split()
        account = words[words.index("-a") + 1]
        if words[0] == "add-generic-password":
            self.items[account] = bytes.fromhex(words[words.index("-X") + 1]).decode()
        else:
            self.items.pop(account, None)
        return True


def folder(test):
    """A temporary directory that goes away with the test."""
    directory = tempfile.TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    return Path(directory.name).resolve()


def arguments(**overrides):
    values = dict(engine="claude", demo=False, no_mic=False, mute=True, mic_test=False, speech_locale="",
                  confirm_voice=False, wake_audio=None, voice="auto", voice_profile="natural",
                  cwd=Path.cwd())
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeSession(Session):
    """Engines are real protocol objects with their transport replaced by a list."""

    settled = False  # Tests index memory themselves.
    pause = 0  # Lines follow one another at once unless a test is about the pause.

    def speech_pause(self):
        return self.pause

    few = False  # Most tests are about how a request is put and answered, so every one is put.

    def asks_everything(self):
        return not self.few

    def __init__(self, args=None):
        self.sent = {}
        self.launched = []
        super().__init__(args or arguments(), None)
        self.connections.keys = FakeKeychain()
        self.undo.patience = self.undo.linger = 30  # Folders are kept in step unless a test is about the wait.
        self.audio_messages = []
        self.audio = SimpleNamespace(send=self.audio_messages.append, close=lambda: None)
        self.voice = self.mic = True
        self.capture()

    def has_engine(self, engine_key):
        return True

    def launch(self, agent):
        sent = self.sent[agent.id] = []
        engine = ENGINES[agent.engine_key][1](
            agent.cwd, lambda event, data: self.on_engine(event, data, agent), agent.options)
        engine.send = sent.append
        agent.engine = engine
        self.launched.append(agent)
        self.on_engine("ready", None, agent)
        return True

    def spoken(self):
        return [message["text"] for message in self.audio_messages if message["action"] == "speak"]

    def finish_speaking(self):
        while self.playing:
            self.on_audio({"event": "speaking", "active": False, "id": self.playing[0]})
        self.approval_voice_at = 0.0
