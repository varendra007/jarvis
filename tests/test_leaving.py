"""What leaves the Mac is agreed to by name: an "okay" from someone nearby is not enough."""

import unittest

from jarvis import consent
from jarvis.engines import Approval
from tests.support import FakeSession, arguments, folder


class WhatLeaves(unittest.TestCase):
    def test_commands_that_send_something(self):
        for command in (
            "git push", "git -C app push origin main", "git commit -m x && git push -u origin HEAD",
            "gh pr merge 12 --squash", "gh pr create --fill", "gh api repos/a/b/issues -f title=x",
            "gh api -X POST repos/a/b/dispatches", "kubectl apply -f k8s/", "kubectl -n prod rollout restart deploy/api",
            "helm upgrade api ./chart", "vercel deploy --prod", "vercel --prod", "netlify deploy", "npm run deploy",
            "make publish", "./scripts/deploy.sh staging", "docker push registry.example.com/app",
            "curl -F file=@report.pdf https://example.com/upload", "curl -sd 'a=1' https://example.com",
            "curl 'https://example.com/?a=1&b=2' --data-binary @dump.json", "curl -T backup.tgz https://example.com/",
            "curl -X PUT https://example.com/thing", "scp dist.tgz host.example.com:/srv/",
            "ssh host.example.com uptime", "aws s3 cp site/ s3://bucket/ --recursive",
            "aws lambda update-function-code --function-name f", "gsutil cp a.txt gs://bucket/",
            'python3 -c "import requests; requests.post(url, data=x)"',
            "cd app && \\\n  git push",
        ):
            self.assertTrue(consent.leaves("Use Bash", command), command)
            self.assertTrue(consent.leaves("Run a command", command + "\n/tmp/project"), command)

    def test_commands_that_stay_here(self):
        for command in (
            "git status", "git commit -m 'push the button'", "git stash push -m wip", "git log --oneline",
            "git pull", "gh pr view 3", "gh pr list", "gh api repos/a/b", "kubectl get pods", "terraform plan",
            "npm test", "npm run build", "cargo build --release", "curl -sSf https://example.com",
            "curl --fail -L https://example.com -D headers.txt", "cat ~/.ssh/config", "python3 -m unittest",
            "vercel logs", "docker build -t app .", "aws s3 ls", "aws ec2 describe-instances",
        ):
            self.assertFalse(consent.leaves("Use Bash", command), command)

    def test_tools_of_connected_services(self):
        self.assertTrue(consent.leaves("Use mcp__claude_ai_Slack__post_message", "{}"))
        self.assertTrue(consent.leaves("Use mcp__claude_ai_Google_Calendar__createEvent", "{}"))
        self.assertFalse(consent.leaves("Use mcp__claude_ai_Gmail__get_thread", "{}"))
        self.assertFalse(consent.leaves("Use mcp__jarvis__send_agent", "{}"))
        self.assertTrue(consent.leaves("Network access", "https access to github.com"))

    def test_words_in_a_file_or_in_jarvis_own_questions_send_nothing(self):
        for title in ("Use Write", "Use Edit", "Change files", "Merge Nova into main", "Take the keyboard and mouse"):
            self.assertFalse(consent.leaves(title, "git push"), title)


class SayTheName(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda run: run()
        self.decisions = []
        self.verdict = ("approve", False)
        self.session.judge = lambda question, details, reply: self.verdict

    def approval(self, command="git push origin main"):
        self.session.on_engine("approval", Approval("a", "Use Bash", command, self.decisions.append),
                               self.session.fleet.primary)
        self.session.finish_speaking()
        self.session.front_changed_at = float("-inf")
        return self.session.requests[0]

    def hear(self, text):
        self.session.hear_approval(text)
        self.session.update()  # A longer reply is read on another thread and comes back as an event.

    def said(self):
        return self.session.spoken() + [text for text, *_ in self.session.audio_queue]

    def test_a_yes_without_the_name_does_not_send_it(self):
        request = self.approval()
        self.assertTrue(request.leaving)
        self.assertIn("Jarvis, yes", consent.hint(request))
        for phrase in ("yes", "okay", "go ahead", "sure, go ahead and push it"):
            self.hear(phrase)
            self.assertEqual(self.decisions, [], phrase)
        self.assertIn(consent.NEEDS_JARVIS, self.said())

    def test_the_name_or_the_keyboard_does(self):
        for press in (lambda: self.hear("Jarvis, yes"), lambda: self.hear("Hey Jarvis, sure, go for it now"),
                      lambda: self.session.decide(True, written=True), lambda: self.session.input("yes")):
            self.setUp()
            self.approval()
            press()
            self.assertEqual(self.decisions, [True])

    def test_a_no_needs_no_name(self):
        self.approval()
        self.hear("no")
        self.assertEqual(self.decisions, [False])

    def test_an_unnamed_change_is_still_taken(self):
        self.approval()
        self.verdict = ("change", True)
        self.hear("okay but push to a new branch instead")
        self.assertEqual(self.decisions, [False])

    def test_a_longer_unnamed_yes_is_refused_after_it_is_read(self):
        self.approval()
        self.hear("okay that all seems reasonable to me")
        self.assertEqual(self.decisions, [])
        self.hear("Jarvis, okay that all seems reasonable to me")
        self.assertEqual(self.decisions, [True])

    def test_what_stays_here_still_takes_a_plain_yes(self):
        request = self.approval("npm test")
        self.assertFalse(request.leaving)
        self.hear("yes")
        self.assertEqual(self.decisions, [True])

    def test_the_reminder_cannot_approve_by_being_heard(self):
        self.assertFalse(consent.NAME.match(consent.NEEDS_JARVIS))
        self.assertNotIn("jarvis", consent.NEEDS_JARVIS.lower())


if __name__ == "__main__":
    unittest.main()
