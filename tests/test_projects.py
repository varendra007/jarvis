import os
import unittest
from pathlib import Path
from unittest import mock

from jarvis import brain, projects
from jarvis.bridge import Call
from jarvis.workspaces import git, key

from support import FakeSession, arguments, folder


class Base(unittest.TestCase):
    """A pretend home folder, with Jarvis launched in ~/code/jarvis."""

    def setUp(self):
        self.home = folder(self) / "home"
        for name in ("code/jarvis", "code/web-shop/src", "code/clients/billing", "code/archive/billing",
                     "Notes", "Documents/taxes", ".ssh", "Library/Keys"):
            (self.home / name).mkdir(parents=True)
        patched = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patched.start()
        self.addCleanup(patched.stop)
        self.session = self.start()

    def start(self, cwd=None, **extra):
        session = FakeSession(arguments(engine=None, brain=True, cwd=cwd or self.home / "code" / "jarvis",
                                        home=self.home / ".jarvis", **extra))
        self.addCleanup(session.close)
        return session

    def use(self, tool, **values):
        """What the brain gets back from one tool call: (text, refused)."""
        call = Call(tool, values)
        self.session.brain.handle(call)
        return call.content[0]["text"], call.is_error

    def refused(self, tool, **values):
        text, error = self.use(tool, **values)
        self.assertTrue(error, text)
        return text

    def done(self, tool, **values):
        text, error = self.use(tool, **values)
        self.assertFalse(error, text)
        return text

    def registered(self, name):
        saved = {key(label): Path(entry["path"]) for label, entry in self.session.workspaces.saved().items()}
        return saved.get(key(name))

    def workers(self):
        return self.session.fleet.workers()


class WorkFolder(Base):
    def setUp(self):
        super().setUp()
        self.shop = self.home / "Projects" / "shop-site"
        self.shop.mkdir(parents=True)

    def test_a_folder_put_there_is_a_project_at_once(self):
        self.assertIsNone(self.registered("shop site"))
        self.assertIn("shop-site", self.session.brain.context())
        self.assertIn("shop site", self.session.vocabulary())
        self.done("spawn_agent", workspace="shop site", task="Fix it.")
        self.assertEqual(self.workers()[0].cwd, self.shop)
        self.assertEqual(self.registered("shop site"), self.shop)  # Used, so remembered.

    def test_a_folder_taken_away_is_no_longer_one(self):
        self.shop.rmdir()
        self.assertIsNone(self.session.workspaces.find("shop-site"))

    def test_a_registered_name_wins_and_private_links_are_left_out(self):
        (self.home / "Projects" / "billing").mkdir()
        (self.home / "Projects" / "keys").symlink_to(self.home / ".ssh")
        self.session.workspaces.add("billing", self.home / "code" / "clients" / "billing")
        self.assertEqual(self.session.workspaces.find("billing")[1], self.home / "code" / "clients" / "billing")
        self.assertIsNone(self.session.workspaces.find("keys"))

    def test_a_new_project_has_its_own_history(self):
        self.done("create_project", name="app")
        self.assertEqual(git(self.home / "Projects" / "app", "symbolic-ref", "--short", "HEAD"), "main")

    def test_the_command_lists_them(self):
        self.session.input("/projects")
        self.assertIn("shop-site  (no git yet)", self.session.notes[-1][1])

    def test_started_from_its_own_code_jarvis_works_elsewhere(self):
        with mock.patch.object(projects, "SOURCE", self.session.args.cwd):
            self.assertIn("Jarvis's own source, not a project", self.session.brain.context())
            self.assertEqual(self.session.conductor.folder("./shop-site")[0], self.shop)


class Creating(Base):
    def test_a_new_project_is_made_registered_and_started(self):
        self.done("create_project", name="My Cool App", task="Build a to-do list.")
        made = self.home / "Projects" / "my-cool-app"
        self.assertTrue(made.is_dir())
        self.assertEqual(self.registered("my cool app"), made)
        (agent,) = self.workers()
        self.assertEqual((agent.cwd, agent.workspace, agent.task), (made, "my-cool-app", "Build a to-do list."))
        self.assertEqual(agent.engine.cwd, str(made))
        self.assertIsNone(agent.worktree)
        # The usual approval rules: questions come to you, and nothing is allowed in advance.
        self.assertEqual((agent.options.prompts, agent.options.allowed), ("host", ()))

    def test_without_a_task_only_the_folder_is_made(self):
        self.done("create_project", name="ideas")
        self.assertTrue((self.home / "Projects" / "ideas").is_dir())
        self.assertEqual(self.workers(), [])

    def test_the_engine_can_be_chosen(self):
        self.done("create_project", name="tool", task="Write it.", engine="codex")
        self.assertEqual(self.workers()[0].engine_key, "codex")

    def test_nothing_with_content_is_reused_or_overwritten(self):
        taken = self.home / "Projects" / "taken"
        taken.mkdir(parents=True)
        (taken / "keep.txt").write_text("mine")
        (self.home / "Projects" / "a-file").write_text("mine")
        (self.home / "Projects" / "a-link").symlink_to(self.home / "Notes")
        for name in ("taken", "a file", "a link"):
            self.assertIn("left it alone", self.refused("create_project", name=name, task="Build."))
            self.assertIsNone(self.registered(name))
        self.assertEqual((taken / "keep.txt").read_text(), "mine")
        self.assertEqual(sorted(path.name for path in taken.iterdir()), ["keep.txt"])
        self.assertEqual(self.workers(), [])

    def test_an_empty_folder_is_fine(self):
        (self.home / "Projects" / "empty").mkdir(parents=True)
        self.done("create_project", name="empty")

    def test_an_existing_name_is_not_taken_over(self):
        self.session.workspaces.add("billing", self.home / "code" / "clients" / "billing")
        self.assertIn("already a workspace", self.refused("create_project", name="Billing"))
        self.assertEqual(self.registered("billing"), self.home / "code" / "clients" / "billing")
        self.assertFalse((self.home / "Projects" / "billing").exists())

    def test_names_that_are_not_folder_names_are_refused(self):
        for name in ("", "   ", "../escape", "a/b", ".hidden", "!!!", "x" * 100):
            self.refused("create_project", name=name)
        self.assertEqual([path.name for path in (self.home / "Projects").iterdir()], ["Jarvis-Memory"])
        self.assertNotIn("jarvis-memory", [name.lower() for name in self.session.workspaces.all()])

    def test_the_place_can_be_said_or_configured(self):
        self.done("create_project", name="one", location=str(self.home / "code"))
        self.assertTrue((self.home / "code" / "one").is_dir())
        self.session.workspaces.add("clients", self.home / "code" / "clients")
        self.done("create_project", name="two", location="clients")  # A registered name.
        self.assertTrue((self.home / "code" / "clients" / "two").is_dir())
        # The first project has its own history now, so another is not put inside it.
        self.assertIn("git repository", self.refused("create_project", name="in", location="one"))
        self.session.input("/projects ~/work")
        self.done("create_project", name="three")
        self.assertTrue((self.home / "work" / "three").is_dir())
        self.assertEqual(self.session.config.read("config.json", {})["projects_folder"], str(self.home / "work"))
        self.assertIn(f"new projects go: {self.home / 'work'}", self.session.brain.context())

    def test_a_mode_may_have_its_own_place(self):
        self.session.config.write("config.json", {"projects_folder": "~/work",
                                                  "modes": {"home": {"projects_folder": "~/hobby"}}})
        self.assertEqual(projects.default_folder(self.session), self.home / "hobby")
        self.session.input("/projects ~/play")
        self.assertEqual(projects.default_folder(self.session), self.home / "play")

    def test_places_it_will_not_create_in(self):
        for location in (str(self.home / ".ssh"), str(self.home / "Library"), "/etc", "/", str(self.home.parent),
                         str(self.home / "nowhere")):
            self.refused("create_project", name="app", location=location)
        self.session.input("/projects ~/.ssh")
        self.assertEqual(projects.default_folder(self.session), self.home / "Projects")

    def test_not_inside_someone_elses_repository(self):
        git(self.home / "code" / "web-shop", "init", "-q")
        self.assertIn("git repository", self.refused("create_project", name="app",
                                                     location=str(self.home / "code" / "web-shop" / "src")))
        self.assertFalse((self.home / "code" / "web-shop" / "src" / "app").exists())

    def test_a_home_folder_kept_in_git_is_not_one_project(self):
        git(self.home, "init", "-q")
        self.done("create_project", name="app", task="Build.")

    def test_no_folder_is_left_behind_when_no_agent_can_start(self):
        for number in range(self.session.fleet.limit):
            self.done("create_project", name=f"app{number}", task="Build.")
        self.assertIn("already running", self.refused("create_project", name="extra", task="Build."))
        self.assertFalse((self.home / "Projects" / "extra").exists())

    def test_not_under_a_folder_an_agent_is_writing_in(self):
        self.done("spawn_agent", workspace=str(self.home / "code"), task="Tidy.")
        self.assertIn("already working", self.refused("create_project", name="app", task="Build.",
                                                      location=str(self.home / "code")))
        self.assertFalse((self.home / "code" / "app").exists())


class Finding(Base):
    def test_a_spoken_name_finds_and_registers_the_folder(self):
        self.done("find_folder", name="Web Shop")
        self.assertEqual(self.registered("web shop"), self.home / "code" / "web-shop")
        self.assertIn("already registered", self.done("find_folder", name="web shop"))

    def test_extra_words_are_not_part_of_the_name(self):
        self.done("find_folder", name="my web shop folder")
        self.assertEqual(self.registered("web-shop"), self.home / "code" / "web-shop")
        self.assertIn("already registered", self.done("find_folder", name="the web shop project"))

    def test_the_top_of_the_home_folder_is_searched(self):
        self.done("find_folder", name="notes")
        self.assertEqual(self.registered("Notes"), self.home / "Notes")

    def test_several_matches_are_asked_about(self):
        text = self.done("find_folder", name="billing")
        self.assertIn("Ask the user", text)
        self.assertIn(str(self.home / "code" / "clients" / "billing"), text)
        self.assertIn(str(self.home / "code" / "archive" / "billing"), text)
        self.assertIsNone(self.registered("billing"))

    def test_a_near_match_is_asked_about(self):
        text = self.done("find_folder", name="web shot")
        self.assertIn(str(self.home / "code" / "web-shop"), text)
        self.assertIn("Ask the user", text)
        self.assertIsNone(self.registered("web shot"))

    def test_an_unknown_name_is_asked_about(self):
        self.assertIn("Ask the user where it is", self.done("find_folder", name="zebra"))

    def test_personal_hidden_and_repository_insides_are_not_searched(self):
        git(self.home / "code" / "web-shop", "init", "-q")
        names = {path.relative_to(self.home).as_posix() for path in projects.candidates(self.session)}
        self.assertIn("Documents", names)  # Its name only.
        for unwanted in ("Documents/taxes", ".ssh", "Library", "Library/Keys", "code/web-shop/src"):
            self.assertNotIn(unwanted, names)
        self.assertIn("won't register", self.refused("find_folder", name="documents"))
        self.assertIsNone(self.registered("documents"))

    def test_more_places_to_search_can_be_listed(self):
        (self.home / "Documents" / "work" / "ledger").mkdir(parents=True)
        self.assertIn("No folder", self.done("find_folder", name="ledger"))
        self.session.config.write("config.json", {"search_folders": ["~/Documents/work"]})
        self.done("find_folder", name="ledger")
        self.assertEqual(self.registered("ledger"), self.home / "Documents" / "work" / "ledger")

    def test_a_launch_from_home_does_not_widen_the_search(self):
        session = self.start(cwd=self.home / "Notes")
        self.assertNotIn(self.home.parent, projects.search_roots(session))


class Access(Base):
    def test_whole_or_private_folders_are_not_handed_over(self):
        for path in (self.home, self.home / "Documents", self.home / ".ssh", self.home / "Library" / "Keys",
                     self.home / "library", self.home.parent):
            if not path.exists():
                continue  # A file system that tells upper and lower case apart.
            self.refused("spawn_agent", workspace=str(path), task="Look.")
            self.refused("add_workspace", name="sneaky", path=str(path))
        self.refused("spawn_agent", workspace="~", task="Look.")
        self.assertEqual(self.workers(), [])
        self.assertIsNone(self.registered("sneaky"))

    def test_typing_it_yourself_still_works(self):
        self.session.input("/workspace add docs ~/Documents")
        self.done("spawn_agent", workspace="docs", task="Sort.")
        self.session.conductor.stop(self.workers()[0])  # Only one writer outside git.
        self.done("spawn_agent", workspace=str(self.home / "Documents" / "taxes"), task="Sum.")

    def test_folders_elsewhere_and_without_git_work(self):
        self.done("spawn_agent", workspace=str(self.home / "Notes"), task="Summarise.")
        self.assertEqual(self.workers()[0].cwd, self.home / "Notes")
        self.assertIn("only one agent", self.refused("spawn_agent", workspace="~/Notes", task="Also."))

    def test_every_tool_has_a_handler(self):
        names = {tool["name"] for tool in brain.TOOLS}
        self.assertEqual(names, set(brain.HANDLERS) | set(brain.DEFERRED))


if __name__ == "__main__":
    unittest.main()
