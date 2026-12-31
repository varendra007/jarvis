"""The website's buttons: who may press them, and that each goes where the same words would."""

import http.client
import json
import threading
import time
import unittest

from jarvis import board, guard
from jarvis.engines import Approval, Questions
from jarvis.gate import Action

from support import FakeSession, arguments, folder


class Buttons(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.root = folder(self)
        self.session.workspaces.add("shop", self.root)
        self.board = self.session.board
        self.board.start(self.home, 0)
        self.addCleanup(self.board.close)
        self.port = self.board.server.server_port
        self.cookie = ""
        self.going = True
        self.addCleanup(setattr, self, "going", False)

    def request(self, method, path, body=None, *, cookie=None, key=None, kind="application/json", origin=None):
        answer = {}

        def fetch():
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            headers = {"Authorization": f"Bearer {self.board.key if key is None else key}", "Content-Type": kind}
            if origin:
                headers["Origin"] = origin
            sent = self.cookie if cookie is None else cookie
            if sent:
                headers["Cookie"] = sent
            connection.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
            response = connection.getresponse()
            answer["found"] = response.status, response.read(), response.headers
            connection.close()

        thread = threading.Thread(target=fetch)
        thread.start()
        until = time.monotonic() + 10
        while thread.is_alive() and time.monotonic() < until:
            self.session.update()
            thread.join(0.01)
        status, raw, headers = answer["found"]
        return status, json.loads(raw or b"{}"), headers

    def unlock(self):
        code = self.board.link(unlock=True).rsplit(".", 1)[1]
        status, _, headers = self.request("POST", "/api/unlock", {"code": code})
        self.assertEqual(status, 200)
        self.cookie = headers["Set-Cookie"].split(";")[0]
        return code, headers["Set-Cookie"]

    def press(self, do, **values):
        status, found, _ = self.request("POST", "/api/act", {"do": do, **values})
        return status, found.get("said") or found.get("error")

    def now(self):
        return self.request("GET", "/api/now")[1]

    def ask(self, **fields):
        answers = []
        agent = self.session.conductor.spawn(self.root, "clean up", workspace="shop")
        self.session.enqueue(Approval("k", "Run a command", "rm -rf build", answers.append, **fields), agent)
        self.session.front_changed_at = float("-inf")
        return answers


class Locked(Buttons):
    def test_the_key_alone_presses_nothing_and_shows_no_command(self):
        answers = self.ask()
        self.assertEqual(self.press("answer", id=self.now()["request"]["front"]["id"], allow=True)[0], 403)
        self.assertEqual(self.now()["request"]["front"]["details"], "")
        self.assertEqual(answers, [])

    def test_a_code_works_once_and_the_cookie_is_the_browsers_alone(self):
        code, cookie = self.unlock()
        for part in ("HttpOnly", "SameSite=Strict", "Path=/api"):
            self.assertIn(part, cookie)
        self.assertEqual(self.request("POST", "/api/unlock", {"code": code}, cookie="")[0], 403)
        self.assertTrue(self.now()["unlocked"])
        kept = (self.home / "board-sessions.json").read_text()
        self.assertNotIn(self.cookie.split("=", 1)[1], kept)  # Only its fingerprint.
        other = board.Board(self.session)
        other.home = self.home
        self.assertTrue(other.remembered_browsers())

    def test_another_page_or_a_form_cannot_press_them(self):
        self.unlock()
        body = {"do": "setting", "name": "queue", "on": False}
        self.assertEqual(self.request("POST", "/api/act", body, origin="http://evil.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/act", body, kind="text/plain")[0], 415)
        self.assertEqual(self.request("POST", "/api/act", body, key="wrong")[0], 401)
        self.assertTrue(self.session.cards.queue_on())

    def test_locking_ends_it(self):
        self.unlock()
        self.board.command("lock", open_page=None)
        self.assertEqual(self.press("setting", name="queue", on=False)[0], 403)

    def test_an_agent_reaching_for_them_is_put_to_you(self):
        for command in ("curl -X POST http://127.0.0.1:47623/api/act -d x", "cat ~/.jarvis/board-sessions.json"):
            self.assertTrue(guard.destroys("Bash", {"command": command}), command)
        self.assertTrue(guard.destroys("Write", {"file_path": "/Users/a/.jarvis/board-sessions.json", "content": "{}"}))

    def test_jarvis_cannot_click_them_itself(self):
        address = f"http://127.0.0.1:{self.port}/#board"
        click = Action("click", app="Google Chrome", url=address, label="Allow", through="extension")
        self.assertIn("Only you", self.session.gate.check(click).refused)
        self.assertFalse(self.session.gate.check(Action("look", url=address)).refused)


class Pressing(Buttons):
    def setUp(self):
        super().setUp()
        self.unlock()

    def test_allowing_what_destroys_takes_two_presses(self):
        answers = self.ask(destructive=True)
        request = self.now()["request"]["front"]
        self.assertEqual((request["details"], request["destructive"]), ("rm -rf build", True))
        self.assertEqual(self.press("answer", id=request["id"], allow=True)[0], 409)
        self.assertEqual(self.press("answer", id=request["id"], allow=True, sure=True)[0], 200)
        self.assertEqual(answers, [True])
        self.assertEqual(self.press("answer", id=request["id"], allow=True, sure=True)[1], "That is no longer waiting.")

    def test_a_question_takes_a_choice_and_no_words(self):
        answers = []
        agent = self.session.conductor.spawn(self.root, "deploy", workspace="shop")
        self.session.enqueue(Questions("q", [{"question": "Which region?", "options": [{"label": "east"}]}],
                                       answers.append), agent)
        number = self.now()["request"]["front"]["id"]
        self.assertEqual(self.press("answer", id=number, allow=True, choices=["rm -rf"])[0], 409)
        self.assertEqual(self.press("answer", id=number, allow=True, choices=["east"])[0], 200)
        self.assertEqual(answers, [["east"]])

    def test_cards_are_moved_and_it_is_on_the_record(self):
        self.session.cards.add("add a health check", workspace="shop")
        self.assertEqual(self.press("card", number=1, priority="urgent", state="next")[0], 200)
        card = self.session.cards.find(1)
        self.assertEqual((card["state"], card["priority"]), ("next", 2))
        self.assertEqual(self.press("card", number=1, state="running")[0], 409)
        self.assertEqual(self.press("card", number=9, state="done")[1], "There is no card 9.")
        self.session.trail.update()
        self.assertEqual([event["title"] for event in self.session.trail.events(kind="board")], ["Card 1 changed."])

    def test_the_board_and_a_card_with_its_attempts(self):
        atlas = self.session.conductor.spawn(self.root, "fix the checkout", workspace="shop")
        self.session.on_engine("delta", "Fixed.", atlas)
        self.session.on_engine("done", None, atlas)
        self.session.trail.update()
        found = self.request("GET", "/api/board")[1]
        self.assertEqual([(card["title"], card["state"]) for card in found["cards"]], [("fix the checkout", "done")])
        self.assertTrue(found["settings"]["queue"])
        card = self.request("GET", "/api/card/1")[1]
        self.assertEqual([(run["asked"], run["answer"]) for run in card["runs"]], [("fix the checkout", "Fixed.")])
        self.assertEqual(self.request("GET", "/api/card/7")[0], 404)

    def test_every_new_view_answers_and_no_key_comes_back(self):
        self.session.cards.add("tidy the logs", workspace="shop")
        self.assertEqual(self.press("look", what="chart", measure="cards", by="project")[0], 200)
        self.assertEqual(self.press("look", what="theme", theme="forest")[0], 200)
        self.assertEqual(self.press("look", what="theme", theme="pink")[0], 409)
        self.assertEqual(self.now()["theme"], "forest")
        board_now = self.request("GET", "/api/board")[1]
        self.assertEqual(board_now["charts"][0]["points"], [{"name": "shop", "value": 1}])
        for path in ("/api/timeline?days=7", "/api/metrics?days=7", "/api/setup?words=linear", "/api/known", "/api/plans"):
            self.assertEqual(self.request("GET", path)[0], 200, path)
        secret = "made-up-" + "key" * 9
        self.session.connections.put("acme", type="http", url="https://acme.example/mcp", auth="key", held=False)
        self.assertEqual(self.now()["needs"][0]["name"], "acme")
        status, said = self.press("key", name="acme", key=secret)
        self.assertEqual(status, 200)
        self.session.trail.update()
        everything = said + json.dumps([self.request("GET", path)[1] for path in ("/api/setup", "/api/now", "/api/events")])
        self.assertNotIn(secret, everything)
        self.assertEqual(self.session.connections.needs(), [])

    def test_agents_and_automations_are_stopped(self):
        atlas = self.session.conductor.spawn(self.root, "fix the checkout", workspace="shop")
        self.assertEqual(self.press("agent", agent=atlas.id, what="close")[0], 200)
        self.assertIsNone(self.session.fleet.get(atlas.id))
        self.session.schedule.add("stretch", in_minutes=30)
        self.assertEqual(self.press("unschedule", which="1")[1], "Cancelled: stretch")
        self.session.workflows.save("release", ["tag it"], "shop")
        self.assertEqual(self.press("workflow", name="release", what="run")[0], 200)
        self.assertEqual(self.press("workflow", name="release", what="delete")[0], 409)  # It is running.
        self.assertEqual(self.press("nothing")[0], 409)


if __name__ == "__main__":
    unittest.main()
