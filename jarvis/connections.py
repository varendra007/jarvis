"""Connecting services without setting them up by hand.

Jarvis puts a service from its catalogue in the list itself, finds out what the server wants, and puts to you only
what nobody else can give: a key, or your sign-in. Both are kept in the Keychain (credentials.py), entered on the
website or in your browser, and never read back."""

import re
import time
from urllib.parse import urlparse

from . import catalog, credentials, services, signin
from .conductor import Refusal

SIGN_IN_FOR = 600  # Seconds a sign-in page has to send its answer back.
CALLBACK = "/oauth/callback"
FIELD = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
PREFIX = re.compile(r"(?:[A-Za-z]{1,20} )?")


def slug(title):
    name = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return name if name[:1].isalpha() else f"service-{name}".rstrip("-")


class Connections:
    def __init__(self, session):
        self.session = session
        self.keys = credentials.Keychain()
        self.pending = {}  # State of a sign-in under way: (name, what finishes it, when it is too old).
        self.problems = {}  # What last went wrong, by name.

    # The list -----------------------------------------------------------------

    def servers(self):
        return self.session.services.registry()["mcpServers"]

    def get(self, name):
        found = self.servers().get(name)
        if found is None:
            raise Refusal(f"There is no server of your own called {name}.")
        return found

    def put(self, name, **fields):
        registry = self.session.services.registry()
        registry["mcpServers"][name] = {**registry["mcpServers"].get(name, {}), **fields}
        self.session.services.save(registry)

    def search(self, words, most=8):
        words = " ".join(str(words).lower().split())
        if not words:
            return []
        exact = [item for item in catalog.SERVICES if item[0].lower() == words]
        return exact or [item for item in catalog.SERVICES if words in item[0].lower()][:most]

    def state(self, name, server):
        """"ready", or what it waits for: "key", "signin", "values", or "looking" while that is being found out."""
        if server.get("secrets"):
            return "ready" if server.get("held") else "values"
        wants = server.get("auth")
        if wants is None or wants == "open" or server.get("held"):
            return "ready"
        return wants or "looking"

    def needs(self):
        """What only you can give, for the list of what waits for you."""
        return [{"name": name, "title": server.get("title") or name, "wants": state}
                for name, server in self.servers().items()
                if (state := self.state(name, server)) in ("key", "signin", "values")]

    def listing(self):
        """Everything the setup page shows. No key and no token is in it."""
        seen = self.session.config.read(services.SEEN, {})
        found = []
        for name, server in self.servers().items():
            found.append({
                "name": name, "title": server.get("title") or name, "state": self.state(name, server),
                "level": self.session.services.level(name), "held": bool(server.get("held")),
                "auth": server.get("auth") or "", "secrets": server.get("secrets") or [],
                "where": urlparse(str(server.get("url", ""))).hostname or "a command on this Mac",
                "seen": seen.get(name, ""), "problem": self.problems.get(name, "")})
        return found

    # Connecting ---------------------------------------------------------------

    def connect(self, title="", url=""):
        """Put a service in the list and find out what it wants. Returns its name."""
        if not url:
            found = self.search(title)
            if len(found) != 1:
                names = ", ".join(item[0] for item in found)
                raise Refusal(f"Which one: {names}?" if found else
                              f"“{title}” is not in the catalogue. Add it by its address on the website, under Setup.")
            title, url = found[0]
        try:
            signin.safe(url)
        except signin.SignInError as error:
            raise Refusal(str(error)) from error
        title = " ".join(str(title).split())[:60] or urlparse(url).hostname
        name = slug(title)
        if name == "jarvis" or name.startswith("claude-ai") or not services.SERVER_NAME.fullmatch(name):
            raise Refusal("Give it another name.")
        existing = next((item for item in self.servers() if item.lower() == name), "")
        if existing and self.servers()[existing].get("url") != url:
            raise Refusal(f"There is another server called {existing}. Remove it first.")
        if not existing:
            kind = "sse" if urlparse(url).path.rstrip("/").endswith("/sse") else "http"
            server = {"type": kind, "url": url, "title": title, "auth": "", "held": False}
            if services.social(name, server):
                server["access"] = "read"
            self.put(name, **server)
        self.session.in_background(lambda: self.find_out(existing or name, url))
        return existing or name

    def find_out(self, name, url):
        try:
            wants, problem = signin.probe(url), ""
        except signin.SignInError as error:
            wants, problem = "", str(error)
        self.later(lambda: self.found_out(name, url, wants, problem))

    def later(self, run):
        self.session.events.put(("later", None, "call", run))

    def found_out(self, name, url, wants, problem):
        server = self.servers().get(name)
        if not server or server.get("url") != url:
            return
        title = server.get("title") or name
        if problem:
            self.problems[name] = problem
            self.put(name, auth="key")
            return self.tell(f"I couldn't reach {title}. {problem}")
        self.problems.pop(name, None)
        self.put(name, auth="key" if server.get("held") and wants == "open" else wants)
        if server.get("held"):
            return
        self.tell({"open": f"{title} is connected.",
                   "signin": f"{title} needs you to sign in. Press Sign in on the website, under Setup.",
                   "key": f"{title} needs a key. Add it on the website, under Setup."}[wants])

    def tell(self, words):
        self.session.log("Jarvis", words)
        self.session.announce(words)
        self.session.trail.add("system", words, "", "done")
        self.session.trail.touch()

    # What you give ---------------------------------------------------------------

    def keep(self, name, secret):
        try:
            self.keys.set(name, secret)
        except (OSError, ValueError) as error:
            raise Refusal("The Keychain would not keep it.") from error
        self.problems.pop(name, None)
        self.put(name, held=True)

    def set_key(self, name, key, header="Authorization", prefix="Bearer "):
        server = self.get(name)
        key = str(key).strip()
        if not server.get("url"):
            raise Refusal("That one is a command: give it its values.")
        if not key or len(key) > 8000 or not key.isprintable():
            raise Refusal("That does not look like a key.")
        header, prefix = str(header or "Authorization").strip(), str(prefix)
        if not FIELD.fullmatch(header) or not PREFIX.fullmatch(prefix):
            raise Refusal("That is not a header.")
        self.keep(name, {"url": server["url"], "header": header, "prefix": prefix, "key": key})
        self.put(name, auth="key")
        return server.get("title") or name

    def set_values(self, name, values):
        """The values a server's command takes from its environment."""
        server = self.get(name)
        wanted = server.get("secrets") or []
        given = {field: str(values.get(field, "")).strip() for field in wanted}
        if not wanted or not all(given.values()):
            raise Refusal(f"Give {', '.join(wanted) or 'nothing'}.")
        self.keep(name, {"command": [server["command"], *server.get("args", [])], "env": given})
        return server.get("title") or name

    # Signing in -----------------------------------------------------------------

    def redirect(self):
        board = self.session.board
        if not board.server:
            raise Refusal("Signing in needs the website, which is switched off here.")
        return f"http://127.0.0.1:{board.server.server_port}{CALLBACK}"

    def sign_in(self, name, open_page):
        server = self.get(name)
        redirect = self.redirect()
        title, url = server.get("title") or name, server.get("url", "")

        def run():
            try:
                page, pending = signin.begin(url, redirect)
            except signin.SignInError as error:
                return self.later(lambda error=str(error): self.failed(name, error, wants="key"))
            self.later(lambda: self.opened(name, page, pending, open_page))

        self.session.in_background(run)
        return f"Opening {title}'s sign-in page on the Mac."

    def opened(self, name, page, pending, open_page):
        now = time.monotonic()
        self.pending = {state: item for state, item in self.pending.items() if item[2] > now}
        self.pending[pending["state"]] = (name, pending, now + SIGN_IN_FOR)
        try:
            open_page(page)
        except Exception as error:
            self.failed(name, str(error))

    def failed(self, name, problem, wants=""):
        if name not in self.servers():
            return
        self.problems[name] = problem
        if wants:
            self.put(name, auth=wants)
        self.tell(f"Signing in to {self.get(name).get('title') or name} did not work. {problem}")

    def finish(self, state, code, refused=""):
        """The sign-in page's answer. Only a state Jarvis made, and only once."""
        name, pending, until = self.pending.pop(state, ("", None, 0))
        if not pending or time.monotonic() > until or name not in self.servers():
            return False
        if refused or not code:
            self.failed(name, f"The page said: {refused[:200] or 'nothing'}.")
            return False

        def run():
            try:
                record = signin.finish(pending, code)
            except signin.SignInError as error:
                return self.later(lambda error=str(error): self.failed(name, error))
            self.later(lambda: self.signed_in(name, record))

        self.session.in_background(run)
        return True

    def signed_in(self, name, record):
        server = self.servers().get(name)
        if not server or server.get("url") != record["url"]:
            return
        try:
            self.keep(name, record)
        except Refusal as refusal:
            return self.failed(name, str(refusal))
        self.put(name, auth="signin")
        self.tell(f"You're signed in to {server.get('title') or name}.")

    # Leaving ---------------------------------------------------------------------

    def forget(self, name):
        try:
            self.keys.delete(name)
        except OSError:
            pass
        self.problems.pop(name, None)

    def disconnect(self, name):
        self.get(name)
        registry = self.session.services.registry()
        title = registry["mcpServers"].pop(name).get("title") or name
        self.session.services.save(registry)
        self.forget(name)
        return title
