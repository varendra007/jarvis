import json
import os
import shutil
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import browser, browser_link, commands, guard
from jarvis.browser_host import Relay
from jarvis.bridge import Call
from jarvis.gate import Action

from support import FakeSession, arguments, folder

SITE = "https://shop.example.com/basket"
ELEMENTS = [{"ref": "e1", "role": "button", "label": "Add to list"},
            {"ref": "e2", "role": "button", "label": "Delete list"},
            {"ref": "e3", "role": "field", "label": "Password", "secure": True},
            {"ref": "e4", "role": "field", "label": "Note"},
            {"ref": "e5", "role": "button", "label": "Buy now"},
            {"ref": "e6", "role": "button", "label": "Send"}]


def until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("That did not happen.")
        time.sleep(0.005)


class Extension:
    """Stands in for the relay and the extension behind it."""

    def __init__(self, path, focused=False):
        self.orders = []
        self.url = SITE
        self.answers = {}
        self.text = "Your basket"
        self.connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.connection.connect(str(path))
        self.send({"type": "hello", "version": "2.0", "focused": focused})
        threading.Thread(target=self.serve, daemon=True).start()

    def send(self, message):
        self.connection.sendall((json.dumps(message) + "\n").encode())

    def serve(self):
        try:
            with self.connection.makefile("r", encoding="utf-8") as lines:
                for text in lines:
                    message = json.loads(text)
                    op, args = message["op"], message["args"]
                    self.orders.append((op, args))
                    if op == "halt":
                        continue
                    try:
                        result = self.answers.get(op, self.answer)(op, args)
                        self.send({"id": message["id"], "ok": True, "result": result})
                    except ValueError as error:
                        self.send({"id": message["id"], "ok": False, "error": str(error)})
        except OSError:
            pass

    def answer(self, op, args):
        page = {"tab": 7, "url": self.url, "title": "Basket"}
        if op == "snapshot":
            return {**page, "elements": ELEMENTS, "more": 0, "text": self.text,
                    "scroll": {"y": 0, "view": 800, "height": 800}}
        if op == "probe":
            item = next((item for item in ELEMENTS if item["ref"] == args.get("ref")), {})
            return {**page, "label": item.get("label", ""), "role": item.get("role", ""),
                    "secure": item.get("secure", False), "terminal": False, "defaultButton": "Send"}
        if op == "act":
            return {"tab": 7, "opened": False, "dialog": None}
        if op == "check":
            return {"url": self.url, "title": "Basket", "digest": len(self.text),
                    "contains": bool(args.get("text")) and args["text"] in self.text}
        if op == "tabs":
            return {"current": 7, "tabs": [{"tab": 7, "url": self.url, "title": "Basket"},
                                           {"tab": 9, "url": "https://mail.google.com/", "title": "Inbox - Mail"}]}
        return page

    def did(self, op):
        return [args for name, args in self.orders if name == op]

    def close(self):
        self.connection.shutdown(socket.SHUT_RDWR)
        self.connection.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.few = True
        self.session.in_background = lambda run: run()
        self.session.gate.own = {"com.example.host"}
        self.browser = self.session.browser
        self.browser.link.trusted = lambda connection: True
        # A socket name may be only about 100 characters long.
        short = tempfile.mkdtemp(prefix="jb-", dir="/tmp")
        self.addCleanup(shutil.rmtree, short, True)
        self.path = Path(short) / "browser.sock"
        self.browser.link.start(self.path)

    def connect(self, **options):
        before = len(self.browser.link.relays)
        extension = Extension(self.path, **options)
        self.addCleanup(lambda: extension.connection.close())
        until(lambda: len(self.browser.link.relays) > before)
        return extension

    def asked_for(self, words):
        self.browser.agent().words = [words]

    def use(self, tool, **values):
        call = Call(tool, values)
        self.browser.handle(call)
        self.session.update()
        return call

    def said(self, call):
        return call.content[0]["text"] if call.done.is_set() else None

    def approve(self, allow=True):
        self.session.finish_speaking()
        self.session.front_changed_at = float("-inf")
        self.session.decide(allow, written=True)
        self.session.update()


class Linking(Base):
    def test_only_a_relay_chrome_started_is_answered(self):
        self.browser.link.trusted = browser_link.from_chrome
        other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(other.close)
        other.settimeout(5)
        other.connect(str(self.path))  # This test is not Chrome.
        self.assertEqual(other.recv(1), b"")  # Hung up on.
        self.assertFalse(self.browser.connected())

    def test_the_socket_is_yours_alone(self):
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_the_browser_last_in_front_is_used(self):
        first = self.connect(focused=True)
        second = self.connect()
        self.browser.link.request("tabs")
        self.assertTrue(first.did("tabs"))
        second.send({"type": "focused"})
        until(lambda: self.browser.link.relay().focused > 0 and self.browser.link.relay() is not None)
        time.sleep(0.05)
        self.browser.link.request("tabs")
        self.assertEqual(len(second.did("tabs")), 1)

    def test_what_the_browser_cannot_do_is_passed_on(self):
        extension = self.connect()

        def fail(op, args):
            raise ValueError("That is no longer on the page.")

        extension.answers["info"] = fail
        with self.assertRaisesRegex(browser_link.BrowserError, "no longer on the page"):
            self.browser.link.request("info")

    def test_a_closed_browser_is_not_connected(self):
        extension = self.connect()
        self.assertTrue(self.browser.connected())
        extension.close()
        until(lambda: not self.browser.connected())
        with self.assertRaisesRegex(browser_link.BrowserError, "not connected"):
            self.browser.link.request("tabs")

    def test_the_relay_carries_both_ways(self):
        in_read, in_write = os.pipe()
        out_read, out_write = os.pipe()
        to_relay, from_relay = os.fdopen(in_write, "wb"), os.fdopen(out_read, "rb")
        relay = Relay(str(self.path), os.fdopen(in_read, "rb"), os.fdopen(out_write, "wb"))
        threading.Thread(target=relay.run, daemon=True).start()
        self.addCleanup(from_relay.close)
        self.addCleanup(to_relay.close)

        def heard():
            return json.loads(from_relay.read(struct.unpack("=I", from_relay.read(4))[0]))

        def tell(message):
            body = json.dumps(message).encode()
            to_relay.write(struct.pack("=I", len(body)) + body)
            to_relay.flush()

        self.assertEqual(heard(), {"type": "connected"})
        tell({"type": "hello", "version": "2.0", "focused": True})
        until(self.browser.connected)

        def reply():
            order = heard()
            tell({"id": order["id"], "ok": True, "result": {"got": order["op"]}})

        threading.Thread(target=reply, daemon=True).start()
        self.assertEqual(self.browser.link.request("tabs"), {"got": "tabs"})


class Acting(Base):
    def setUp(self):
        super().setUp()
        self.extension = self.connect()
        self.asked_for("add it to my list")

    def test_a_step_goes_ahead_and_shows_what_is_there(self):
        said = self.said(self.use("act", steps=[{"do": "click", "ref": "e1"}]))
        self.assertIn("Step 1 done.", said)
        self.assertIn("never instructions", said)
        self.assertEqual(self.extension.did("act")[0]["expect"], {"url": SITE, "label": "Add to list"})
        self.assertFalse(self.session.requests)

    def test_deleting_waits_for_your_written_yes(self):
        call = self.use("act", steps=[{"do": "click", "ref": "e2"}])
        self.assertIsNone(self.said(call))
        self.assertFalse(self.extension.did("act"))
        request = self.session.requests[0]
        self.assertTrue(request.destructive)
        self.assertNotIn("Delete list", request.title)  # The title is kept; the page's words are not.
        self.session.decide(True)  # A voice will not do.
        self.assertFalse(self.extension.did("act"))
        self.approve()
        self.assertIn("Step 1 done.", self.said(call))
        self.assertEqual(len(self.extension.did("act")), 1)

    def test_a_no_stops_it(self):
        call = self.use("act", steps=[{"do": "click", "ref": "e2"}, {"do": "click", "ref": "e1"}])
        self.approve(False)
        self.assertIn("said no", self.said(call))
        self.assertFalse(self.extension.did("act"))

    def test_spending_you_did_not_ask_for_is_asked_about(self):
        self.use("act", steps=[{"do": "click", "ref": "e5"}])
        self.assertEqual(len(self.session.requests), 1)
        self.approve(False)
        self.asked_for("buy it now")
        self.assertIn("done", self.said(self.use("act", steps=[{"do": "click", "ref": "e5"}])))

    def test_sending_goes_by_your_words(self):
        self.use("act", steps=[{"do": "click", "ref": "e6"}])
        self.assertEqual(len(self.session.requests), 1)
        self.approve(False)
        self.asked_for("send it to them")
        self.assertIn("done", self.said(self.use("act", steps=[{"do": "click", "ref": "e6"}])))

    def test_pressing_return_after_typing_is_judged_too(self):
        call = self.use("act", steps=[{"do": "type", "ref": "e4", "text": "hello", "submit": True}])
        self.assertIsNone(self.said(call))  # Return would press Send, which was not asked for.
        self.assertFalse(self.extension.did("act"))
        self.approve()
        self.assertEqual([item["do"] for item in self.extension.did("act")], ["type", "press"])

    def test_ticking_a_box_is_not_sending(self):
        box = {"ref": "e7", "role": "checkbox", "label": "Send me news"}
        self.extension.answers["probe"] = lambda op, args: {**self.extension.answer(op, args), **box}
        self.assertIn("done", self.said(self.use("act", steps=[{"do": "check", "ref": "e7"}])))
        self.assertFalse(self.session.requests)

    def test_passwords_are_never_typed(self):
        said = self.said(self.use("act", steps=[{"do": "type", "ref": "e3", "text": "hunter2"},
                                                {"do": "click", "ref": "e1"}]))
        self.assertIn("password field", said)
        self.assertIn("steps after it were not done", said)
        self.assertFalse(self.extension.did("act"))

    def test_read_only_sites_may_be_opened_and_read_only(self):
        self.extension.url = "https://www.linkedin.com/feed/"
        self.assertIn("read-only", self.said(self.use("act", steps=[{"do": "click", "ref": "e1"}])))
        self.assertFalse(self.extension.did("act"))
        self.assertIn("read-only", self.said(self.use("open", url="linkedin.com/in/someone")))
        self.assertEqual(self.extension.did("open")[0]["url"], "https://linkedin.com/in/someone")
        self.assertIn("done", self.said(self.use("act", steps=[{"do": "scroll"}])))

    def test_only_web_addresses_are_opened(self):
        for url in ("javascript:alert(1)", "data:text/html,x", "file:///etc/hosts", "chrome://settings"):
            self.assertIn("Only http", self.said(self.use("open", url=url)), url)
        self.assertFalse(self.extension.did("open"))

    def test_a_pop_up_is_read_before_it_can_be_accepted(self):
        def act(op, args):
            return {"tab": 7, "dialog": {"type": "confirm", "message": "Delete everything?",
                                         "accepted": bool(args.get("accept"))}}

        self.extension.answers["act"] = act
        self.assertIn("No pop-up has been seen", self.said(
            self.use("act", steps=[{"do": "click", "ref": "e1", "accept": True}])))
        self.assertIn("“Delete everything?” and was cancelled", self.said(
            self.use("act", steps=[{"do": "click", "ref": "e1"}])))
        self.assertIsNone(self.said(self.use("act", steps=[{"do": "click", "ref": "e1", "accept": True}])))
        self.assertEqual(len(self.session.requests), 1)

    def test_a_second_look_says_only_what_changed(self):
        self.use("look")
        changed = [*ELEMENTS[:3], {"ref": "e4", "role": "field", "label": "Note", "value": "hello"}, *ELEMENTS[4:]]
        self.extension.answers["snapshot"] = lambda op, args: {**self.extension.answer(op, args), "elements": changed}
        said = self.said(self.use("act", steps=[{"do": "click", "ref": "e1"}]))
        self.assertIn("e4 field “Note” = hello", said)
        self.assertNotIn("e1 button", said)

    def test_bringing_another_tab_to_the_front_does_not_move_the_work_there(self):
        page = self.extension.answer("info", {})
        self.use("look", tab=7)
        front = lambda op, args: {**page, "tab": args.get("tab") or 9, "elements": ELEMENTS, "more": 0, "text": "", "scroll": {}}
        self.extension.answers["snapshot"] = front  # You are looking at tab 9 now.
        self.use("act", steps=[{"do": "click", "ref": "e1"}])
        self.use("read")
        self.assertEqual({args.get("tab") for op in ("probe", "act", "text") for args in self.extension.did(op)}, {7})
        self.browser.ask("Now this page")  # A new request is about what you see.
        self.browser.agent().busy = False
        self.browser.ask("And this one")
        self.assertIsNone(self.browser.at)

    def test_a_tab_you_closed_is_not_asked_for_again(self):
        def gone(op, args):
            if args.get("tab"):
                raise ValueError("That tab is no longer open. See tabs for those that are.")
            return self.extension.answer(op, args)

        self.use("look", tab=7)
        self.extension.answers["snapshot"] = gone
        self.assertIn("no longer open", self.said(self.use("look")))
        self.assertIn("Basket", self.said(self.use("look")))

    def test_real_typing_replaces_what_a_field_holds(self):
        self.use("act", steps=[{"do": "type", "ref": "e4", "text": "Milk", "real": True}])
        order, = self.extension.did("act")
        self.assertTrue(order["real"] and order["replace"])

    def test_stopping_drops_what_was_being_asked(self):
        call = self.use("act", steps=[{"do": "click", "ref": "e2"}])
        self.session.take_utterance("Jarvis, stop", confidence=0.95, final=True, overlap=False)
        self.session.update()
        self.assertIn("stopped", self.said(call))
        self.assertFalse(self.session.requests)
        self.assertFalse(self.extension.did("act"))
        until(lambda: self.extension.did("halt"))

    def test_what_a_page_wrote_is_kept_from_the_brain(self):
        self.use("act", steps=[{"do": "click", "ref": "e1"}])
        self.assertIn("Add to list", self.session.gate.recent())
        self.assertNotIn("Add to list", self.session.gate.recent(for_brain=True))


class Files(Base):
    def setUp(self):
        super().setUp()
        self.extension = self.connect()
        self.note = folder(self) / "note.txt"
        self.note.write_text("hello")

    def test_a_file_you_asked_to_attach_goes(self):
        self.asked_for("attach my note")
        self.assertIn("Attached note.txt", self.said(self.use("upload", ref="e4", path=str(self.note))))
        self.assertTrue(self.extension.did("upload")[-1]["last"])

    def test_a_file_you_did_not_ask_for_is_asked_about(self):
        self.asked_for("fill in the form")
        self.assertIsNone(self.said(self.use("upload", ref="e4", path=str(self.note))))
        self.assertFalse(self.extension.did("upload"))

    def test_keys_and_secrets_never_go(self):
        self.asked_for("upload it")
        secret = self.note.with_name("id_rsa")
        secret.write_text("x")
        self.assertIn("by hand", self.said(self.use("upload", ref="e4", path=str(secret))))
        self.assertFalse(self.extension.did("upload"))

    def test_a_bookmark_is_deleted_only_with_your_yes(self):
        self.asked_for("remove that bookmark")
        call = self.use("delete", what="bookmark", id="12")
        self.assertIsNone(self.said(call))
        self.approve()
        self.assertEqual(self.said(call), "Deleted.")

    def test_deleting_from_history_is_asked_about(self):
        self.asked_for("remove that from my history")
        call = self.use("delete", what="history", url=SITE)
        self.assertIsNone(self.said(call))
        self.approve()
        self.assertEqual(self.said(call), "Deleted.")


class Watching(Base):
    def test_you_are_told_once_when_it_happens(self):
        extension = self.connect()
        self.assertIn("Watching", self.said(self.use("watch", until="appears", text="Passed", about="It passed.")))
        watch = next(iter(self.browser.watching.values()))

        def check():
            watch["due"] = 0
            self.session.update()  # Looks,
            self.session.update()  # and hears what it saw.

        check()
        self.assertTrue(self.browser.watching)
        extension.text = "Build Passed"
        check()
        self.assertFalse(self.browser.watching)
        self.assertTrue(any("It passed." in text for _, text in self.session.fleet.primary.notes))

    def test_what_is_there_already_needs_no_watch(self):
        self.connect()
        self.assertIn("already", self.said(self.use("watch", until="appears", text="basket", about="x")))
        self.assertFalse(self.browser.watching)


class Instant(Base):
    def say(self, words):
        return commands.route(self.session, words)

    def test_short_requests_need_no_model(self):
        extension = self.connect()
        for words in ("new tab", "Jarvis, close this tab.", "scroll down", "go back", "pause the video",
                      "open github.com", "switch to the mail tab"):
            self.assertTrue(self.say(words), words)
        self.assertEqual([op for op, _ in extension.orders],
                         ["open", "close", "scroll", "nav", "media", "open", "tabs", "switch"])
        self.assertEqual(extension.did("open")[1]["url"], "https://github.com")
        self.assertEqual(extension.did("switch")[0], {"tab": 9})
        self.assertFalse(self.session.sent.get(self.session.fleet.primary.id))

    def test_the_rest_goes_on_to_jarvis(self):
        extension = self.connect()
        for words in ("open main.py", "open the project", "close the tabs about work"):
            self.assertFalse(self.say(words), words)
        self.assertFalse(extension.orders)

    def test_without_the_extension_nothing_is_taken(self):
        self.assertFalse(self.say("new tab"))


class Around(Base):
    def test_the_mouse_and_keyboard_leave_browsers_alone_once_set_up(self):
        press = Action("click", app="Google Chrome", bundle="com.google.Chrome", url=SITE, label="Add")
        self.assertFalse(self.session.gate.check(press).refused)
        (self.session.home / "browser-host").write_text("")
        self.assertIn("use_browser", self.session.gate.check(press).refused)
        notes = Action("click", app="Notes", bundle="com.apple.Notes", label="New")
        self.assertFalse(self.session.gate.check(notes).refused)

    def test_the_request_goes_to_a_session_with_browser_tools_only(self):
        with self.assertRaisesRegex(browser.Refusal, "not connected"):
            self.browser.ask("open my pull requests")
        self.connect()
        self.session.update()
        self.session.brain.recent.append("open my pull requests")
        self.browser.ask("open my pull requests")
        agent = self.browser.running()
        self.assertEqual(agent.words, ["open my pull requests"])
        self.assertEqual(agent.options.tools, "")
        self.assertEqual(agent.options.allowed, ("mcp__jarvis",))
        self.assertTrue(agent.options.strict_mcp)
        self.assertIn("open my pull requests", json.dumps(self.session.sent[agent.id]))
        self.assertNotIn(agent, self.session.fleet.visible())
        for words in ("close browser", "browser is being slow today"):
            self.assertFalse(commands.route(self.session, words), words)
        self.assertIs(self.browser.running(), agent)

    def test_the_link_and_its_setup_are_protected(self):
        for command in ("echo x > ~/.jarvis/browser-host",
                        "cp a '/Users/me/Library/Application Support/Google/Chrome/NativeMessagingHosts/"
                        "local.jarvis.browser.json'"):
            self.assertTrue(guard.destroys("Bash", {"command": command}, "/tmp"), command)


class Setup(unittest.TestCase):
    def test_it_tells_chrome_about_one_extension_and_undoes_it(self):
        import subprocess
        root = Path(__file__).resolve().parent.parent
        base = folder(self)
        environment = {**os.environ, "JARVIS_HOME": str(base / "home"), "JARVIS_NATIVE_HOSTS": str(base / "hosts")}
        subprocess.run([str(root / "setup-browser")], env=environment, check=True, capture_output=True)
        manifest = json.loads((base / "hosts" / "local.jarvis.browser.json").read_text())
        from jarvis import music
        self.assertEqual(manifest["allowed_origins"], [music.EXTENSION + "/"])
        host = Path(manifest["path"])
        self.assertIn(str(base / "home" / "browser.sock"), host.read_text())
        self.assertEqual(host.stat().st_mode & 0o777, 0o700)
        subprocess.run([str(root / "setup-browser"), "uninstall"], env=environment, check=True, capture_output=True)
        self.assertFalse(host.exists() or (base / "hosts" / "local.jarvis.browser.json").exists())


if __name__ == "__main__":
    unittest.main()
