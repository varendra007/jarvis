import time
import unittest

from jarvis import commands
from jarvis.engines import Approval
from jarvis.memory import APPROVAL_LIMIT, Memory, redact
from support import FakeSession, arguments, folder


class Record(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))

    def ask(self, command):
        self.session.on_engine("approval", Approval("a", "Use Bash", command, lambda allow: None),
                               self.session.fleet.primary)
        self.session.front_changed_at = float("-inf")

    def test_what_was_allowed_and_refused_is_said_back(self):
        self.ask("npm test")
        self.session.decide(True)
        self.ask("npm publish")
        self.session.decide(False)
        self.assertEqual([entry["allowed"] for entry in self.session.memory.decisions()], [True, False])
        shown, said = commands.approval_history(self.session.memory, "today")
        self.assertIn("approved 1 and declined 1", said)
        self.assertIn("Use Bash: npm test", shown)
        self.assertTrue(commands.route(self.session, "What did I approve today?"))

    def test_what_jarvis_itself_asked_is_recorded_under_its_name(self):
        self.session.conductor.confirm("k", "Merge Atlas's work", "details", "Can I?", lambda: "Merged.")
        self.session.front_changed_at = float("-inf")
        self.session.decide(True, written=True)
        entry, = self.session.memory.decisions()
        self.assertEqual((entry["who"], entry["what"]), ("Jarvis", "Merge Atlas's work"))

    def test_a_refused_attempt_is_not_a_decision(self):
        self.session.on_engine("approval", Approval("a", "Use Bash", "rm -rf build", lambda allow: None,
                                                    destructive=True), self.session.fleet.primary)
        self.session.front_changed_at = float("-inf")
        self.session.decide(True)  # Spoken, which cannot allow this.
        self.assertEqual(self.session.memory.decisions(), [])

    def test_nothing_recorded_says_so(self):
        self.assertIn("no record", commands.approval_history(self.session.memory, "yesterday")[1])


class Kept(unittest.TestCase):
    def test_credentials_are_hidden(self):
        for command in ('curl -H "Authorization: Bearer abc123def" x', "API_KEY=abc123def make deploy",
                        "mysql --password abc123def", "git clone https://me:abc123def@example.com/r",
                        "curl -u me:abc123def x", "echo ghp_" + "a" * 36):
            with self.subTest(command=command):
                hidden = redact(command)
                self.assertIn("[hidden]", hidden)
                self.assertNotIn("abc123def", hidden)
                self.assertNotIn("a" * 36, hidden)
        self.assertEqual(redact("git push -u origin main"), "git push -u origin main")
        for said, secret in (("my password is swordfish.", "swordfish"), ("log in with password swordfish", "swordfish"),
                             ("mysql --password swordfish", "swordfish"), ("use the token Ab3kd9", "Ab3kd9"),
                             ('{"secretKey": "swordfish"}', "swordfish"), ("login me password 1234", "1234")):
            self.assertNotIn(secret, redact(said), said)

    def test_words_about_credentials_are_left_alone(self):
        for said in ("tokens refresh automatically", "The secretary reads the mail.", "Used tokens: 48213 today",
                     "the password is wrong", "Reset the password, then log in", "add a password reset page",
                     "the authorization header is missing", "bearer tokens are short", "tokenizer tests pass"):
            self.assertEqual(redact(said), said)

    def test_the_record_is_private_short_and_short_lived(self):
        root = folder(self)
        memory = Memory(root)
        memory.write("approvals.json", [{"at": time.time() - 30 * 86400, "who": "Atlas", "allowed": True,
                                         "what": "old"}])
        for number in range(APPROVAL_LIMIT + 5):
            memory.decided("Atlas", f"step {number}", True)
        kept = memory.read("approvals.json", [])
        self.assertEqual(len(kept), APPROVAL_LIMIT)
        self.assertNotIn("old", [entry["what"] for entry in kept])
        self.assertEqual((root / "approvals.json").stat().st_mode & 0o777, 0o600)


class Names(unittest.TestCase):
    def test_recognizers_are_given_each_name_on_its_own(self):
        session = FakeSession(arguments(cwd=folder(self)))
        session.workspaces.add("vuln-intel", folder(self))
        session.fleet.primary.name = "Atlas"
        names = session.vocabulary().split(", ")
        self.assertIn("Atlas", names)
        self.assertIn("vuln intel", names)


if __name__ == "__main__":
    unittest.main()
