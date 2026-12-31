import http.server
import json
import stat
import sys
import threading
import time
import unittest
from unittest import mock

from jarvis import embed, vault
from jarvis.vault import Vault

from support import FakeSession, arguments, folder

DAY = 86400


def said(hits):
    return " | ".join(hit["text"] for hit in hits)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = folder(self) / "memory"
        self.vault = self.open()

    def open(self):
        opened = Vault(self.root, "letters", background=False)
        self.addCleanup(opened.close)
        opened.catch_up()
        return opened

    def fill(self):
        for number in range(40):
            self.vault.add("exchange", f"User: tidy the garden shed number {number}\nJarvis: Done, shed {number} is tidy.")
        self.vault.add("fact", "The staging database is Postgres 16 on port 6543")
        self.vault.add("report", "Atlas: switched checkout to Stripe webhooks", "webshop")
        self.vault.catch_up()


class Finding(Base):
    def test_only_what_matches_comes_back(self):
        self.fill()
        self.assertIn("6543", self.vault.search("which port does staging postgres use")[0]["text"])
        self.assertIn("Stripe", said(self.vault.search("what did we do about stripe")))
        self.assertEqual(self.vault.search("what is the weather in Lisbon"), [])
        self.assertEqual(self.vault.search("ok thanks, go on then"), [])

    def test_a_misheard_word_is_still_found_by_its_letters(self):
        self.vault.add("fact", "kubernetes")
        self.vault.catch_up()
        self.assertTrue(self.vault.search("kubernetis"))

    def test_the_budget_holds(self):
        for number in range(20):
            self.vault.add("fact", f"Invoice rule {number}: " + f"invoices clause{number} " * 30)
        text, used = self.vault.about("invoice rules", 900, limit=20)
        self.assertLessEqual(len(text), 900 + len(used))
        self.assertTrue(used)

    def test_what_is_in_the_conversation_is_not_repeated(self):
        self.fill()
        hit = self.vault.search("staging postgres port")[0]
        self.assertNotIn("6543", said(self.vault.search("staging postgres port", skip={hit["id"]})))
        self.assertNotIn("6543", said(self.vault.search("staging postgres port", known=hit["text"])))
        self.assertEqual(self.vault.search("garden shed", since=time.time() - DAY), [])

    def test_newer_wins_between_equals(self):
        self.vault.add("fact", "Office wifi password hint: tulips", at=time.time() - 400 * DAY)
        self.vault.add("fact", "Office wifi password hint: roses")
        self.assertIn("roses", self.vault.search("office wifi hint")[0]["text"])


class Keeping(Base):
    def test_nothing_is_lost_with_the_index(self):
        self.fill()
        count = self.vault.size()
        self.vault.close()
        for path in (self.root / ".index").iterdir():
            path.unlink()
        again = self.open()
        self.assertEqual(again.size(), count)
        self.assertIn("6543", said(again.search("staging postgres port")))

    def test_a_damaged_index_is_made_again(self):
        self.fill()
        self.vault.close()
        (self.root / ".index" / "memory.sqlite").write_bytes(b"not a database" * 100)
        self.assertTrue(self.open().search("staging postgres port"))

    def test_your_notes_are_learnt_and_follow_your_edits(self):
        note = self.root / "notes" / "work" / "team.md"
        note.parent.mkdir()
        note.write_text("# Team\n\nPriya leads the billing squad.\n\n" + "Filler words here. " * 100)
        self.vault.catch_up()
        self.assertIn("Priya", said(self.vault.search("who leads billing squad")))
        time.sleep(0.01)
        note.write_text("# Team\n\nOmar leads the billing squad now.\n")
        self.vault.catch_up()
        found = said(self.vault.search("who leads billing squad"))
        self.assertIn("Omar", found)
        self.assertNotIn("Priya", found)
        self.assertTrue(note.exists())

    def test_secrets_stay_out_and_files_are_private(self):
        self.vault.add("said", "User: the token is token=abcdef123456 ok")
        log = next((self.root / "log").iterdir())
        self.assertNotIn("abcdef123456", log.read_text())
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual((self.root / ".gitignore").read_text(), "*\n")

    def test_the_profile_is_added_to_once_and_yours_to_edit(self):
        (self.root / "profile.md").write_text("- Works on security products")
        self.vault.know("Prefers tea")
        self.vault.know("Prefers tea")
        self.assertEqual(self.vault.profile(), "- Works on security products\n- Prefers tea")


class Embedders(unittest.TestCase):
    def test_a_local_ollama_is_used_when_it_has_an_embedding_model(self):
        class Fake(http.server.BaseHTTPRequestHandler):
            def answer(self, value):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(value).encode())

            def do_GET(self):
                self.answer({"models": [{"name": "llama3:8b"}, {"name": "nomic-embed-text:latest"}]})

            def do_POST(self):
                texts = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
                self.answer({"embeddings": [[3.0, 4.0] for _ in texts]})

            def log_message(self, *_):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.object(embed, "OLLAMA", f"http://127.0.0.1:{server.server_port}"):
            found = embed.best()
            self.assertEqual(found.name, "ollama:nomic-embed-text:latest")
            self.assertEqual([round(value, 3) for value in found.embed(["hello"])[0]], [0.6, 0.8])

    def helper(self, body):
        path = folder(self) / "helper"
        path.write_text(f"#!{sys.executable}\nimport json, sys, time\nfor line in sys.stdin:\n"
                        f"    texts = json.loads(line)['texts']\n    {body}\n")
        path.chmod(0o700)
        return path

    def test_the_helper_protocol(self):
        apple = embed.Apple(self.helper("print(json.dumps({'vectors': [[0.0, 2.0] for _ in texts]}), flush=True)"))
        self.addCleanup(apple.close)
        self.assertEqual(apple.embed(["one", "two"]), [[0.0, 1.0], [0.0, 1.0]])

    def test_a_silent_helper_does_not_hold_up_a_search(self):
        apple = embed.Apple(self.helper("print(json.dumps({'vectors': [[1.0]]}), flush=True) if 'hello there' in texts "
                                        "else time.sleep(9)"))
        started = time.monotonic()
        for _ in range(2):  # Also once it has been given up on.
            with self.assertRaises(OSError):
                apple.embed(["anything"], timeout=0.2)
        self.assertLess(time.monotonic() - started, 2)


class InJarvis(unittest.TestCase):
    def setUp(self):
        self.home, self.cwd = folder(self), folder(self)
        self.session = self.open()

    def open(self):
        session = FakeSession(arguments(engine=None, brain=True, cwd=self.cwd, home=self.home))
        self.addCleanup(session.close)
        return session

    def ask(self, session, text, reply="Noted."):
        brain = session.fleet.primary
        session.input(text)
        sent = [message for message in session.sent[brain.id] if message["type"] == "user"][-1]
        session.on_engine("delta", reply, brain)
        session.on_engine("done", None, brain)
        return sent["message"]["content"][0]["text"]

    def later(self):
        """Another run, days on, with the last exchanges no longer handed over."""
        self.session.close()
        self.session.memory.write("brain.json", {})
        return self.open()

    def test_an_exchange_is_remembered_in_a_later_conversation_and_only_when_it_matters(self):
        self.ask(self.session, "the investor demo moved to the harbour office", "Got it, harbour office.")
        self.assertNotIn("<recalled-memory>", self.ask(self.session, "where is the investor demo"))  # Still in view.
        later = self.later()
        self.assertNotIn("<recalled-memory>", self.ask(later, "good morning"))
        self.assertNotIn("<recalled-memory>", self.ask(later, "write a poem about autumn leaves"))
        sent = self.ask(later, "where is the investor demo again")
        self.assertIn("harbour office", sent.split("</recalled-memory>")[0])
        self.assertNotIn("harbour office", self.ask(later, "and who comes to the investor demo"))  # Given once.

    def test_what_is_known_about_you_opens_a_conversation(self):
        self.session.vault.know("Runs a brick business")
        self.assertIn("Runs a brick business", self.ask(self.session, "hi"))
        self.assertNotIn("Runs a brick business", self.ask(self.session, "hello"))

    def test_an_agent_is_given_what_bears_on_its_task(self):
        self.session.memory.remember("Checkout talks to Stripe through webhooks", "webshop")
        self.session.memory.remember("The cat is called Miso")
        self.session.archive("exchange", "User: Stripe checkout fees annoy me")
        told = self.session.background_for("fix the Stripe checkout", "blog")
        self.assertIn("webhooks", told)
        self.assertNotIn("Miso", told)
        self.assertNotIn("annoy", told)

    def test_nothing_that_scrolls_out_of_the_journal_is_lost(self):
        for number in range(310):
            self.session.memory.journal(f"event{number} happened")
        self.assertFalse(any("event3 " in entry for entry in self.session.memory.read("journal.json", [])))
        self.assertIn("event3 ", self.session.recollect("event3", 900)[0])

    def test_what_was_remembered_before_is_brought_along(self):
        home = folder(self)
        old = home / "modes" / "home"
        (old / "projects" / "shop").mkdir(parents=True)
        (old / "preferences.md").write_text("- Prefers tabs (2026-01-02 10:00)\n")
        (old / "projects" / "shop" / "board.md").write_text("- [2026-02-03 11:00] Atlas: Found the race\n")
        (old / "tasks.json").write_text('[{"number": 1, "text": "Fix docs", "done": false, "workspace": "shop"}]')
        self.home = home
        found = self.open().vault
        self.assertEqual([(hit["kind"], hit["text"], vault.when(hit["at"])) for hit in found.search("prefers tabs")],
                         [("fact", "Prefers tabs", "2026-01-02")])
        self.assertEqual(found.search("found the race")[0]["project"], "shop")
        self.assertTrue((old / "preferences.md").exists())
        size = found.size()
        self.assertEqual(self.open().vault.size(), size)  # Once.

    def test_a_long_conversation_is_not_carried_over(self):
        self.ask(self.session, "one")
        memory = self.session.memory
        memory.write("brain.json", {**memory.read("brain.json", {}), "session": "brain-1", "context": 60_000})
        self.assertEqual(self.open().fleet.primary.options.resume, "")

    def test_it_can_be_switched_off(self):
        home = folder(self)
        (home / "config.json").write_text('{"memory_folder": false}')
        self.home = home
        session = self.open()
        self.ask(session, "remember the harbour")
        self.assertIsNone(session.vault)
        self.assertFalse((home / "Jarvis-Memory").exists())


if __name__ == "__main__":
    unittest.main()
