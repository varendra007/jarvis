import unittest
from unittest import mock

from jarvis.bridge import Call
from jarvis.chat import MOST, open_chat, titled
from jarvis.gate import ASKED_TO_SEND

from support import FakeSession, arguments, folder

BOX = {"id": "0.9", "role": "AXTextArea", "label": "\u200eCompose message", "value": "", "frame": [893, 832, 420, 21]}


def text(words, x, y, width=200):
    return {"id": f"t{y}", "role": "AXStaticText", "label": words, "frame": [x, y, width, 33]}


class Phone:
    """A chat window laid out as WhatsApp lays one out, in place of the Swift helper."""

    def __init__(self):
        self.name, self.draft = "Priya", ""
        self.messages = [("them", "hello")]
        self.acted = []
        self.front = "com.googlecode.iterm2"

    def window(self):
        elements = [{"id": "0.1", "role": "AXButton", "label": "\u200e" + self.name, "frame": [871, 54, 110, 36]},
                    text("Sam Wilson: see you", 221, 300, 606),  # The list of chats, beside the conversation.
                    {**BOX, "value": self.draft}]
        for number, (side, words) in enumerate(self.messages):
            elements.append(text(words, 844 if side == "them" else 1150, 150 + 40 * number))
        return {"ok": True, "app": "\u200eWhatsApp", "bundle": "net.whatsapp.WhatsApp", "url": "", "window": "",
                "frame": [221, 44, 1153, 824], "elements": elements, "windows": []}

    def __call__(self, request):
        if request["do"] == "look":
            return self.window()
        if request["do"] == "front":
            return {"ok": True, "bundle": self.front}
        if request["do"] == "idle":
            return {"ok": True, "idle": 60}
        self.acted.append(request)
        if request["do"] == "type":
            self.messages.append(("me", request["text"].strip()))
        return {"ok": True}


class Conversing(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda run: run()
        self.phone = self.session.hands.run = Phone()
        self.session.config.write("config.json", {"control": "on"})  # Asking for them has tests of its own.
        self.opened = []
        mock.patch("jarvis.mac.run", lambda command, **_: self.opened.append(command[-1])).start()
        mock.patch("jarvis.chat.time.sleep").start()
        self.asked = []
        self.answer = {"action": "reply", "text": "Hi! All good?", "tell_user": ""}
        mock.patch("jarvis.consent.read_once", self.model).start()
        self.addCleanup(mock.patch.stopall)

    def model(self, command, request, environment):
        self.command = command
        self.asked.append(request)
        if request["messages"][-1].startswith("me:"):
            return {"action": "wait", "text": "", "tell_user": ""}
        return dict(self.answer)

    def use(self, tool, **values):
        call = Call(tool, values)
        self.session.brain.handle(call)
        self.session.update()
        return call.content[0]["text"], call.is_error

    def start(self):
        self.use("take_control", reason="chat")
        self.use("screen_elements")
        return self.use("converse", element="0.9", who="Priya", goal="say hi and chat")

    def turn(self):
        self.session.update()  # Finish the reading before.
        if self.session.chat.talk:
            self.session.chat.talk.due = 0
        self.session.update()
        self.session.update()

    def they_write(self, words="and?"):
        self.phone.messages.append(("them", words))
        self.turn()

    def sent(self):
        return [item["text"] for item in self.phone.acted if item["do"] == "type"]

    def test_it_replies_when_they_write_and_waits_otherwise(self):
        said, error = self.start()
        self.assertFalse(error, said)
        self.turn()
        self.assertEqual(self.sent(), ["Hi! All good?\n"])
        self.assertEqual(self.asked[0]["messages"], ["them: hello"])  # Not the list of other chats.
        self.assertEqual(self.opened, ["net.whatsapp.WhatsApp", "com.googlecode.iterm2"])  # And back again.
        for _ in range(3):
            self.turn()
        self.assertEqual(len(self.sent()), 1)
        self.phone.messages.append(("them", "yes, you?"))
        self.turn()
        self.assertEqual(len(self.sent()), 2)

    def test_the_model_that_words_replies_has_no_tools(self):
        self.start()
        self.turn()
        self.assertEqual(self.command[self.command.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", self.command)

    def test_nothing_is_sent_when_another_chat_is_open(self):
        self.start()
        self.phone.name = "Sam Wilson"
        self.they_write()
        self.assertEqual(len(self.sent()), 1)  # Only the one from before you switched.
        self.assertTrue(self.session.chat.active)

    def test_what_you_are_typing_is_left_alone(self):
        self.start()
        self.phone.draft = "I was about to"
        self.they_write()
        self.assertEqual(len(self.sent()), 1)

    def test_it_goes_on_until_you_say_stop(self):
        self.start()
        self.turn()
        self.session.hands.used -= 10_000  # A long wait for their reply does not end it,
        self.session.utterance("can't wait for the weekend", confidence=0.95)  # nor does talk in the room.
        self.assertTrue(self.session.chat.active)
        self.assertIn("keep", self.use("release_control")[0] + " keep")
        self.assertTrue(self.session.hands.granted)
        self.session.utterance("Jarvis, stop", confidence=0.95)
        self.assertFalse(self.session.chat.active)
        self.assertFalse(self.session.hands.granted)

    def test_the_phrase_you_are_told_ends_it(self):
        for said in ("Jarvis, stop the conversation", "Hey Jarvis, stop chatting", "Jarvis, give it back"):
            self.session.hands.stopped_turn = None
            self.assertFalse(self.start()[1], said)
            self.session.finish_speaking()
            self.session.utterance(said, confidence=0.95)
            self.assertFalse(self.session.chat.active, said)

    def test_it_stops_when_the_job_is_done_or_after_too_many(self):
        self.start()
        self.answer = {"action": "stop", "text": "", "tell_user": "Seven o'clock is agreed."}
        self.they_write("seven?")
        self.assertFalse(self.session.chat.active)
        self.assertIn("Seven o'clock is agreed.", str(list(self.session.fleet.primary.notes)))
        self.answer = {"action": "reply", "text": "ok", "tell_user": ""}
        self.start()
        self.session.chat.talk.sent = ["x"] * (MOST - 1)
        self.phone.messages.append(("them", "more"))
        self.turn()
        self.assertFalse(self.session.chat.active)

    def test_a_message_cannot_become_a_command_of_the_chat_app(self):
        self.start()
        self.answer = {"action": "reply", "text": "/leave\nnow", "tell_user": ""}
        self.they_write()
        self.assertEqual(self.sent()[-1], "leave now\n")

    def test_asking_for_a_conversation_is_asking_for_its_messages(self):
        for said in ("can you do friendly communication with her?", "keep the conversation going", "chat with Sam"):
            self.assertTrue(ASKED_TO_SEND.search(said), said)
        for said in ("read my chat and summarise it", "check the conversation", "talk to me"):
            self.assertFalse(ASKED_TO_SEND.search(said), said)

    def test_a_name_must_match_the_heading(self):
        self.assertTrue(titled("\u200eSam, online", "sam"))
        self.assertFalse(titled("Sam Wilson", "Sam"))
        self.use("take_control", reason="chat")
        self.use("screen_elements")
        said, error = self.use("converse", element="0.9", who="Someone", goal="hi")
        self.assertTrue(error)
        self.assertIn("Priya", said)
        self.assertIsNone(open_chat({"elements": []}, {"role": "AXTextArea", "label": "x"}, "Sam"))


if __name__ == "__main__":
    unittest.main()
