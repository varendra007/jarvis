"""The one place everything Jarvis does with your keyboard and mouse goes through, and the record of it.

Each action is put to a list of rules. A rule may refuse it, ask for your written approval, or say
nothing. The rules here are fixed text matching; something that judges an action against what you asked
for (``action.request``) can be added to ``Gate.rules`` without touching anything else.
"""

import os
import re
import subprocess
import time
import unicodedata
import uuid
from dataclasses import dataclass
from urllib.parse import urlparse

from . import consent

LOG = "actions.json"
KEPT = 500

# Where you let Jarvis read and nothing else: public social networks, and the Mac's own settings.
# ``"writable"`` in config.json takes entries out, ``"read_only"`` adds your own.
READ_ONLY_APPS = ("X", "Twitter", "LinkedIn", "Instagram", "Facebook", "System Settings")
READ_ONLY_SITES = (
    "x.com", "twitter.com", "linkedin.com", "instagram.com", "facebook.com", "threads.net", "threads.com",
    "reddit.com", "tiktok.com", "snapchat.com", "bsky.app", "mastodon.social",
)
# Where return sends what has been typed.
CHAT_APPS = ("slack", "whatsapp", "messages", "telegram", "discord", "signal", "microsoft teams", "messenger")
CHAT_SITES = ("whatsapp.com", "telegram.org", "slack.com", "discord.com", "teams.microsoft.com", "messenger.com")
# Never touched. What is typed into a terminal runs without any of the checks on agents' commands, and
# the terminal Jarvis runs in holds its approvals.
NO_TOUCH_BUNDLES = (
    "com.apple.Terminal", "com.googlecode.iterm2", "com.mitchellh.ghostty", "net.kovidgoyal.kitty",
    "dev.warp.Warp-Stable", "io.alacritty", "com.github.wez.wezterm", "co.zeit.hyper", "com.apple.ScriptEditor2",
    "com.apple.Automator", "com.apple.SecurityAgent", "com.apple.loginwindow",
)
# Not even read: their contents are secrets.
HIDDEN_BUNDLES = (
    "com.apple.keychainaccess", "com.apple.Passwords", "com.1password.1password", "com.agilebits.onepassword7",
    "com.bitwarden.desktop", "com.lastpass.LastPass", "com.dashlane.dashlanephonefinal",
)
BROWSERS = (
    "com.apple.Safari", "com.google.Chrome", "com.brave.Browser", "company.thebrowser.Browser",
    "company.thebrowser.dia", "com.microsoft.edgemac", "org.mozilla.firefox", "com.vivaldi.Vivaldi",
    "com.operasoftware.Opera",
)
# Editors have terminals inside them.
EDITORS = ("com.microsoft.VSCode", "com.todesktop.230313mzl4w4u92", "dev.zed.Zed", "com.apple.dt.Xcode",
           "com.jetbrains.", "com.exafunction.windsurf")

# Buttons and links that lose something. Pressing one is always approved in writing.
WEIGHTY = re.compile(
    r"\b(delete|remove|erase|discard|trash|empty|format|reset|uninstall|terminate|destroy|drop|revoke|"
    r"don.t save|replace)\b", re.I)
WEIGHTY_KEYS = {"cmd+delete", "cmd+forwarddelete", "cmd+shift+delete", "cmd+option+delete"}
# What spends or commits you, with the words that ask for it. Pressed unasked when you asked for just that.
COMMITS = tuple((re.compile(rf"\b({pressed})\b", re.I), re.compile(rf"\b({asked})", re.I)) for pressed, asked in (
    (r"pay|buy|purchase|order now|place order|checkout|check out|transfer", r"pay|buy|purchas|order|check ?out|transfer|book"),
    (r"authori[sz]e|allow|grant", r"authori[sz]|allow|grant|permi"),
    (r"merge", r"merg"), (r"deploy", r"deploy|releas|ship"), (r"unsubscribe", r"unsubscrib"),
    (r"sign out|log out", r"sign(?:ing)? out|log(?:ging)? out|sign me out|log me out"),
))
# What sends. Asked about only when you had not asked for anything to be sent.
SENDS = re.compile(r"\b(send|post|publish|tweet|repost)\b", re.I)
SEND_KEYS = {"cmd+return", "cmd+enter", "cmd+shift+d"}
# Your own words asking for something to be sent: "say hi to Sam", not "what did the message say".
ASKED_TO_SEND = re.compile(
    r"\b(send|reply|respond|forward|post|publish|tweet|share|ping|wish)\b|"
    r"\b(message|text|email|mail|tell|say|write)\s+(?!(?:me|us|that|from|says?|said)\b)\w|"
    # Asking for a conversation is asking for its messages.
    r"\b(keep|carry on|continue|hold|have|do|make|start)\b[^.?!]{0,40}\b(chat|convo|conversation|communication)\b|"
    r"\b(chat|talk|speak)\s+(with|to)\s+(?!(?:me|us)\b)\w|\b(chatting|communicate)\b", re.I)
NOT_TO_SEND = re.compile(r"\b(?:don.?t|do not|without|never)\s+(?:\w+ )?(?:send|reply|post|publish|sending)", re.I)
RECENT = 3  # Of your requests, so that "carry on" still counts for what you asked just before.
# What still works where Jarvis only reads: moving through a page, and leaving it.
READING_KEYS = {"up", "down", "pageup", "pagedown", "home", "end", "cmd+t", "cmd+w", "cmd+[", "cmd+]"}
# In the browser: going to a page, arranging tabs and playing what is there change nothing.
MOVING = {"open", "tab", "media"}
# Your own words asking for a file to be given to a page.
ASKED_TO_UPLOAD = re.compile(r"\b(upload|attach|send|share|submit|add|post|apply)\b", re.I)


@dataclass
class Action:
    """One thing Jarvis is about to do, and what was in front at the time."""

    kind: str  # "look", "click", "type", "key", "scroll" or "window"; in the browser also MOVING, "dialog",
    # "upload", "delete" and "tick": putting the keyboard or a mark somewhere, which presses nothing.
    app: str = ""
    bundle: str = ""
    url: str = ""
    window: str = ""
    label: str = ""  # Of what is clicked, or what has the keyboard.
    default_button: str = ""  # What return would press.
    text: str = ""  # What would be typed.
    keys: str = ""  # Such as "cmd+t".
    request: str = ""  # Your words that led to this.
    expect: str = ""  # Text the window should show once it has worked.
    through: str = ""  # "extension" for a step in the browser, done without the keyboard or mouse.
    words: tuple = ()  # Your words that asked for it, when not the latest you said to Jarvis.
    secure: bool = False  # What is acted on is a password field.
    terminal: bool = False  # What is typed there may be run as a command.
    field: bool = False  # What has the keyboard is a field, so its name is not a button's.

    def __post_init__(self):
        # Some names carry invisible marks (WhatsApp's does), which would slip past every list.
        for name in ("app", "label", "default_button"):
            value = "".join(c for c in str(getattr(self, name)) if unicodedata.category(c) != "Cf")
            setattr(self, name, value.strip())

    @property
    def site(self):
        return (urlparse(self.url).hostname or "").lower()

    def target(self):
        """What it acts on, in a few words."""
        if self.kind == "type":
            return f"“{self.text[:80]}”"
        if self.kind == "key":
            return self.keys
        return self.label[:80]


@dataclass
class Verdict:
    refused: str = ""
    ask: str = ""  # Why it needs your written approval.


def refuse(reason):
    return Verdict(refused=reason)


def ask(reason):
    return Verdict(ask=reason)


def host_applications():
    """Bundle ids and names of the application Jarvis itself runs in, so that it cannot act on it."""
    found = {os.environ.get("__CFBundleIdentifier", "")}
    process = os.getpid()
    for _ in range(20):
        try:
            line = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(process)], capture_output=True, text=True,
                                  timeout=5, check=False).stdout.strip()
            parent, command = line.split(None, 1)
            process = int(parent)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            break
        match = re.search(r"/([^/]+)\.app/", command)
        if match:
            found.add(match[1])
        if process <= 1:
            break
    return {item for item in found if item}


def bundled(bundle, known):
    return any(bundle == item or (item.endswith(".") and bundle.startswith(item)) for item in known)


class Gate:
    def __init__(self, session):
        self.session = session
        self.own = None  # Found the first time it is needed.
        self.trailed = {}  # Entry id: its number in the trail.
        self.rules = [self.own_board, self.secrets, self.no_touch, self.browsers, self.read_only, self.weighty, self.uncalled,
                      self.unasked]

    def listed(self, key, defaults):
        config = self.session.config.read("config.json", {})
        taken = {str(item).lower() for item in config.get("writable", [])}
        extra = [str(item) for item in config.get(key, [])]
        sites = key == "read_only_sites"
        extra = [item for item in config.get("read_only", []) if ("." in str(item)) == sites] + extra
        return {item.lower() for item in (*defaults, *extra) if item.lower() not in taken}

    def read_only_place(self, action):
        """The name of the read-only app or site in front, or ""."""
        if action.app.lower() in self.listed("read_only_apps", READ_ONLY_APPS):
            return action.app
        site = action.site
        for domain in self.listed("read_only_sites", READ_ONLY_SITES):
            if site == domain or site.endswith("." + domain):
                return domain
        return ""

    # The rules ------------------------------------------------------------------

    def own_board(self, action):
        """Jarvis does not press its own buttons: they answer what it asks you."""
        if action.kind in MOVING | {"look", "scroll"} or not action.url:
            return None
        board = getattr(self.session, "board", None)
        address = urlparse(action.url)
        host = (address.hostname or "").lower()
        if board and board.server and host in board.names and address.port == (
                board.server.server_port if host in ("127.0.0.1", "localhost") else 8444):
            return refuse("That is Jarvis's own board. Only you press its buttons.")

    def secrets(self, action):
        if bundled(action.bundle, HIDDEN_BUNDLES):
            return refuse(f"{action.app} holds passwords, so Jarvis does not read or touch it.")
        if action.secure and action.kind in {"type", "key"} and action.keys not in {"tab", "escape"}:
            return refuse("That is a password field. Jarvis does not type passwords.")

    def no_touch(self, action):
        if action.kind == "look":
            return None
        if self.own is None:
            self.own = host_applications()
        if action.bundle in self.own or action.app in self.own:
            return refuse(f"{action.app} is what Jarvis runs in, so it does not click or type there.")
        if bundled(action.bundle, NO_TOUCH_BUNDLES):
            return refuse(f"Jarvis does not click or type in {action.app}. An agent can run commands there instead.")

    def browsers(self, action):
        """With the extension set up, web pages are worked through it, never with your keyboard and mouse."""
        browser = getattr(self.session, "browser", None)
        if action.kind == "look" or action.through or not (browser and browser.installed()):
            return None
        if bundled(action.bundle, BROWSERS) or action.bundle.startswith("com.google.Chrome.app."):
            return refuse(f"Jarvis does not use the mouse or keyboard in {action.app}. Web pages are worked through "
                          "its browser extension: call use_browser.")

    def read_only(self, action):
        # Deleting here is from your own history, bookmarks or downloads, not on a site; it is asked about.
        if action.kind in MOVING | {"look", "scroll", "delete"} or (action.kind == "key"
                                                                    and action.keys in READING_KEYS):
            return None
        place = self.read_only_place(action)
        if place:
            return refuse(f"{place} is read-only for Jarvis. It can look and scroll there, nothing else.")
        if bundled(action.bundle, BROWSERS) or action.bundle.startswith("com.google.Chrome.app."):
            if not action.url:
                return refuse("Which site is open could not be read, so nothing was touched. "
                              "Open the address with open_url and look again.")

    def weighty(self, action):
        if action.kind == "delete":
            return ask(f"It deletes {action.label[:80]}.")
        if action.kind == "dialog" and (WEIGHTY.search(action.label) or "could not be read" in action.label):
            return ask(f"It accepts a pop-up saying “{action.label[:80]}”.")
        if action.kind == "click" and WEIGHTY.search(action.label):
            return ask(f"It presses “{action.label[:60]}”.")
        if action.kind == "key":
            if action.keys in WEIGHTY_KEYS:
                return ask(f"{action.keys} can delete.")
            if action.keys.split("+")[-1] in {"return", "enter", "space"}:
                for label in (action.label, action.default_button):
                    if label and len(label) <= 40 and WEIGHTY.search(label):
                        return ask(f"{action.keys} would press “{label}”.")
        if (action.kind == "type" and (action.terminal or bundled(action.bundle, EDITORS))
                and consent.destructive("Type", action.text)):
            return ask("It types what looks like a destructive command into an editor, which may have a terminal.")

    def uncalled(self, action):
        """Spending or committing you is asked about unless your own words asked for it."""
        labels = [action.label] if action.kind in {"click", "dialog", "tick"} else []
        if action.kind == "key" and action.keys.split("+")[-1] in {"return", "enter", "space"}:
            labels = [label for label in self.pressed(action) if len(label) <= 40]
        said = " ".join(self.recently(action))
        for pressed, asked in COMMITS:
            for label in labels:
                if pressed.search(label) and not asked.search(said):
                    return ask(f"It presses “{label[:60]}”, which you had not asked for.")

    @staticmethod
    def pressed(action):
        """The buttons return or space would press."""
        return (action.default_button,) if action.field else (action.label, action.default_button)

    def sending(self, action):
        """What would send something, in words, or ""."""
        site = action.site
        chat = action.app.lower() in CHAT_APPS or any(site == name or site.endswith("." + name) for name in CHAT_SITES)
        if action.kind == "click" and SENDS.search(action.label):
            return f"It presses “{action.label[:60]}”."
        if action.kind == "type" and chat and "\n" in action.text:
            return "It sends what it types."
        if action.kind == "key":
            last = action.keys.split("+")[-1]
            if action.keys in SEND_KEYS or (chat and action.keys in {"return", "enter"}):
                return f"{action.keys} sends."
            if last in {"return", "enter", "space"}:
                for label in self.pressed(action):
                    if label and len(label) <= 40 and SENDS.search(label):
                        return f"{action.keys} would press “{label}”."
        return ""

    def recently(self, action):
        """Your latest words, those that led to this."""
        if action.words:
            return list(action.words)[-RECENT:]
        return list(self.session.brain.recent)[-RECENT:] if self.session.brain else []

    def asked_to_send(self, action):
        recent = self.recently(action)
        if not recent or NOT_TO_SEND.search(recent[-1]):
            return False
        return any(ASKED_TO_SEND.search(words) for words in recent)

    def unasked(self, action):
        """Sending needs no second yes when you asked for it. When you did not, it may be what a window said."""
        if action.kind == "upload" and not any(ASKED_TO_UPLOAD.search(said) for said in self.recently(action)):
            return ask(f"It gives {action.text[:80]} to a page, and you had not asked me to send a file.")
        reason = self.sending(action)
        if reason and not self.asked_to_send(action):
            return ask(f"{reason} You had not asked me to send anything.")

    # Deciding and recording -------------------------------------------------------

    def check(self, action):
        asked = ""
        for rule in self.rules:
            verdict = rule(action)
            if verdict and verdict.refused:
                return verdict
            if verdict and verdict.ask:
                asked = asked or verdict.ask
        return Verdict(ask=asked)

    def record(self, action, outcome):
        memory = self.session.memory
        entry = {"id": uuid.uuid4().hex, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": action.kind, "app": action.app,
                 "site": action.site, "target": action.target(), "asked": " ".join(action.request.split())[:200],
                 "outcome": outcome, **({"web": True} if action.through else {})}
        memory.write(LOG, [*memory.read(LOG, []), entry][-KEPT:])
        self.trailed[entry["id"]] = self.session.trail.add(
            "action", f"{action.kind} {entry['target']}".strip(), entry["site"] or entry["app"], outcome.split(":")[0][:80],
            self.session.browser.running() if action.through else None)
        return entry["id"]

    def settle(self, entry_id, outcome):
        """Say what became of something already recorded."""
        memory = self.session.memory
        number = self.trailed.pop(entry_id, None)
        if number:
            self.session.trail.write("UPDATE event SET state = ? WHERE id = ?", outcome.split(":")[0][:80], number)
        memory.write(LOG, [{**item, "outcome": outcome} if item.get("id") == entry_id else item
                           for item in memory.read(LOG, [])])

    def recent(self, limit=20, *, for_brain=False):
        """``for_brain`` leaves out what web pages wrote: names of their buttons and pop-ups are strangers' words."""
        lines = []
        for item in self.session.memory.read(LOG, [])[-limit:]:
            where = item["site"] or item["app"]
            hidden = for_brain and item.get("web")
            target = "(on a web page)" if hidden else item["target"]
            outcome = item["outcome"].split(":")[0] if hidden else item["outcome"]
            lines.append(f"{item['at']} {item['kind']} {target} in {where}: {outcome}"
                         f" (asked: {item['asked'] or 'nothing'})")
        return "\n".join(lines) or "Jarvis has not used the keyboard or mouse."
