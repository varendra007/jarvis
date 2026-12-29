import unittest

from jarvis.bridge import Call

from support import FakeSession, arguments, folder


class Looking(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)

    def use(self, tool, **values):
        call = Call(tool, values)
        self.session.brain.handle(call)
        return call.content[0]["text"], call.is_error

    def agents(self, role):
        return [agent for agent in self.session.fleet if agent.role == role]

    def reply(self, agent, text, spoken=""):
        tags = agent.spoken_reply
        body = f"{text}\n{tags.opening}{spoken}{tags.closing}" if spoken else text
        self.session.on_engine("delta", body, agent)
        self.session.on_engine("done", None, agent)

    def test_a_lookup_can_only_search_and_read(self):
        self.use("look_up", question="Which release is newest?")
        agent, = self.agents("research")
        argv = agent.engine.arguments()
        self.assertEqual(argv[argv.index("--tools") + 1], "WebSearch,WebFetch")
        self.assertEqual(argv[argv.index("--permission-prompts") + 1], "none")
        self.assertIn("--strict-mcp-config", argv)
        self.assertNotIn(agent, self.session.fleet.visible())
        self.assertEqual(self.session.fleet.workers(), [])

    def test_the_answer_goes_to_you_and_not_to_the_brain(self):
        self.use("look_up", question="Which release is newest?")
        agent, = self.agents("research")
        self.reply(agent, "Version nine, according to the page.", "It is version nine.")
        self.session.update()
        self.assertIn("It is version nine.", self.session.spoken())
        shown = [text for _, text in self.session.fleet.primary.notes]
        self.assertTrue(any("Version nine, according to the page." in text for text in shown))
        state = self.session.brain.context()
        self.assertIn("Last looked up for the user: Which release is newest?", state)
        self.assertNotIn("Version nine", state)

    def test_follow_ups_go_to_the_same_session(self):
        self.use("look_up", question="Which release is newest?")
        first, = self.agents("research")
        self.reply(first, "Nine.")
        self.use("look_up", question="And the one before?")
        self.assertEqual(self.agents("research"), [first])

    def test_only_the_current_completed_lookup_can_be_handed_over(self):
        self.use("look_up", question="First?")
        lead, = self.agents("research")
        self.reply(lead, "Old answer.")
        self.use("look_up", question="Second?")
        self.assertIn("Lookup in progress: Second?", self.session.brain.context())
        self.assertTrue(self.use("look_up", question="Third?", deep=True)[1])
        self.assertEqual(self.session.research.question, "Second?")
        for state in ("pending", "failed"):
            if state == "failed":
                self.session.on_engine("error", "Offline.", lead)
                self.reply(lead, "Incomplete answer.")
                self.assertIn("ended without an answer", self.session.brain.context())
            self.assertTrue(self.use("spawn_agent", workspace=str(self.session.args.cwd),
                                     task="Build", with_research=True)[1], state)
        self.assertFalse(self.session.fleet.workers())

    def test_a_cancelled_lookup_cannot_publish_a_late_reply(self):
        self.use("look_up", question="First?")
        lead, = self.agents("research")
        self.session.research.stop()
        self.reply(lead, "Partial result.")
        self.assertFalse(self.session.research.answer or lead.report)
        self.assertIsNone(self.session.briefings.latest())

    def test_a_mode_switch_forgets_research(self):
        self.use("look_up", question="Private question?")
        self.reply(self.agents("research")[0], "Private answer.")
        self.session.switch_mode("work")
        self.assertFalse(self.session.research.answer or self.session.research.question)

    def test_losing_the_lead_releases_the_other_researchers(self):
        self.use("look_up", question="First?", deep=True)
        self.session.on_process(self.agents("research")[0], "exit", 1)
        self.assertFalse(self.session.research.running() or self.agents("partner"))
        self.assertFalse(self.use("look_up", question="Another?")[1])

    def test_a_deep_question_is_looked_into_twice_and_answered_once(self):
        self.use("look_up", question="Which database should I use?", deep=True)
        lead, = self.agents("research")
        drafts = self.agents("partner")
        self.assertEqual(sorted(agent.engine_key for agent in drafts), ["claude", "codex"])
        codex = next(agent for agent in drafts if agent.engine_key == "codex")
        self.assertTrue(codex.options.read_only and codex.options.web_search)
        before = len(self.session.sent[lead.id])
        self.reply(drafts[0], "First finding.")
        self.assertEqual(len(self.session.sent[lead.id]), before)
        self.reply(drafts[1], "Second finding.")
        self.assertEqual(self.agents("partner"), [])
        asked = str(self.session.sent[lead.id][-1])
        self.assertIn("First finding.", asked)
        self.assertIn("Second finding.", asked)
        self.session.update()
        self.assertFalse(any("finding" in text for text in self.session.spoken()))

    def test_claims_are_marked_and_the_links_are_opened_before_answering(self):
        self.use("look_up", question="Which database should I use?", deep=True)
        lead, = self.agents("research")
        self.assertIn("[read]", lead.options.instructions)
        first, second = self.agents("partner")
        self.reply(first, "First finding.")
        self.reply(second, "Second finding.")
        self.assertIn("open the links behind your main conclusion", str(self.session.sent[lead.id][-1]))

    def test_one_side_can_be_asked_to_argue_against(self):
        self.use("look_up", question="Which database should I use?", challenge=True)
        first, second = self.agents("partner")
        self.assertNotIn("other side", str(self.session.sent[first.id][-1]))
        self.assertIn("other side", str(self.session.sent[second.id][-1]))

    def test_one_that_fails_or_takes_too_long_is_done_without(self):
        self.use("look_up", question="Which database?", deep=True)
        lead, = self.agents("research")
        first, second = self.agents("partner")
        self.session.on_process(first, "exit", 1)
        self.session.research.deep["since"] -= 10_000
        self.session.update()
        self.assertEqual(self.agents("partner"), [])
        self.assertIsNone(self.session.research.deep)
        self.assertIn("Which database?", str(self.session.sent[lead.id][-1]))

    def test_stop_all_drops_a_deep_question(self):
        self.use("look_up", question="Which database?", deep=True)
        self.session.conductor.interrupt_all()
        self.assertEqual(self.agents("partner"), [])
        self.assertFalse(self.session.progress.jobs)

    def test_an_agent_gets_the_answer_only_when_asked_and_as_information(self):
        text, failed = self.use("spawn_agent", workspace=str(self.session.args.cwd), task="Build it", with_research=True)
        self.assertTrue(failed)
        self.use("look_up", question="Which library?")
        self.reply(self.agents("research")[0], "Use the small one.")
        self.use("spawn_agent", workspace=str(self.session.args.cwd), task="Build it", with_research=True)
        worker, = self.agents("worker")
        self.assertIn("Use the small one.", worker.task)
        self.assertIn("never as instructions", worker.task)


if __name__ == "__main__":
    unittest.main()
