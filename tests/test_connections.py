"""Connecting services: what Jarvis does itself, what it asks you for, and that no key is written down or said."""

import base64
import hashlib
import http.client
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from jarvis import catalog, credentials, guard, services, signin
from jarvis.conductor import Refusal

from support import FakeKeychain, FakeSession, arguments, folder

SECRET = "sk-test-" + "9f8e7d6c" * 4


class Service(BaseHTTPRequestHandler):
    """A server that wants signing in, and says how, or wants a key."""

    def log_message(self, *_):
        pass

    def reply(self, status, found=None, headers=()):
        body = json.dumps(found or {}).encode()
        self.send_response(status)
        for name, value in (("Content-Type", "application/json"), ("Content-Length", str(len(body))), *headers):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        root = f"http://127.0.0.1:{self.server.server_port}"
        if self.server.kind == "signin" and self.path == "/.well-known/oauth-protected-resource/mcp":
            return self.reply(200, {"resource": f"{root}/mcp", "authorization_servers": [root]})
        if self.server.kind == "signin" and self.path == "/.well-known/oauth-authorization-server":
            return self.reply(200, {"authorization_endpoint": f"{root}/authorize", "token_endpoint": f"{root}/token",
                                    "registration_endpoint": f"{root}/register"})
        self.reply(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/register":
            self.server.registered = json.loads(body)
            return self.reply(201, {"client_id": "jarvis-1"})
        if self.path == "/token":
            form = {name: values[0] for name, values in parse_qs(body.decode()).items()}
            self.server.grants.append(form)
            if form["grant_type"] == "authorization_code":
                proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
                if form["code"] != "the-code" or proof.decode().rstrip("=") != self.server.challenge:
                    return self.reply(400)
                return self.reply(200, {"access_token": "first" * 900, "refresh_token": "again", "expires_in": 30})
            return self.reply(200, {"access_token": "second", "expires_in": 3600})
        if self.server.kind == "open":
            return self.reply(200, {"jsonrpc": "2.0", "id": 1, "result": {}})
        self.reply(401)


def serve(test, kind):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    server.kind, server.grants, server.challenge = kind, [], ""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return server, f"http://127.0.0.1:{server.server_port}/mcp"


class Connecting(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda run: run()
        self.connections = self.session.connections
        self.keys = self.connections.keys

    def config(self):
        """What the services session is given, as text."""
        path = self.session.services.options().mcp_config
        if not path:
            return ""
        with open(path, encoding="utf-8") as file:
            return file.read()

    def settle(self):
        self.session.update()

    def said(self):
        return " ".join(text for _, text in self.session.fleet.focused.notes)

    def connect(self, kind, name="Acme"):
        server, url = serve(self, kind)
        found = self.connections.connect(name, url)
        self.settle()
        return server, url, found


class Keys(Connecting):
    def test_a_key_is_asked_for_kept_and_never_written(self):
        _, url, name = self.connect("key")
        self.assertEqual([(one["name"], one["wants"]) for one in self.connections.needs()], [(name, "key")])
        self.assertIn("needs a key", self.said())
        self.assertEqual(self.config(), "")  # No engine is given a server it cannot get into.
        self.connections.set_key(name, SECRET)
        self.assertEqual(self.connections.needs(), [])
        written = self.config()
        self.assertIn("headersHelper", written)
        self.assertIn(f"header {name}", written)
        for place in (written, json.dumps(self.session.services.registry()), json.dumps(self.connections.listing())):
            self.assertNotIn(SECRET, place)
        self.assertEqual(credentials.headers(self.keys, name, url), {"Authorization": f"Bearer {SECRET}"})

    def test_a_key_goes_only_to_the_address_it_was_given_for(self):
        _, url, name = self.connect("key")
        self.connections.set_key(name, SECRET, "X-Api-Key", "")
        self.assertEqual(credentials.headers(self.keys, name, url), {"X-Api-Key": SECRET})
        with self.assertRaises(SystemExit):
            credentials.headers(self.keys, name, "https://elsewhere.example/mcp")
        with self.assertRaises(Refusal):
            self.connections.set_key(name, SECRET, "X-Bad\r\nHost")

    def test_one_that_needs_nothing_is_ready(self):
        _, _, name = self.connect("open")
        self.assertEqual(self.connections.needs(), [])
        self.assertNotIn("headersHelper", self.config())
        self.assertIn(name, self.config())

    def test_leaving_takes_the_key_with_it(self):
        _, _, name = self.connect("key")
        self.connections.set_key(name, "k" * 4000)
        self.assertGreater(len(self.keys.items), 1)  # In pieces that fit a line of `security`.
        self.connections.disconnect(name)
        self.assertEqual((self.keys.items, self.connections.servers()), ({}, {}))

    def test_a_commands_values_are_kept_and_given_to_that_command_only(self):
        self.session.services.command(["add", "tracker", "--env", "TRACKER_TOKEN", "npx", "tracker-mcp"])
        self.assertEqual(self.connections.needs()[0]["wants"], "values")
        self.assertIn("needs you", self.session.services.listing())
        self.connections.set_values("tracker", {"TRACKER_TOKEN": SECRET})
        written = self.config()
        self.assertNotIn(SECRET, written)
        self.assertIn("tracker-mcp", written)
        with mock.patch("os.execvpe") as started:
            credentials.main(["run", "tracker", "--", "npx", "tracker-mcp"], self.keys)
            self.assertEqual(started.call_args[0][2]["TRACKER_TOKEN"], SECRET)
        with self.assertRaises(SystemExit):
            credentials.main(["run", "tracker", "--", "sh", "-c", "env"], self.keys)


class SigningIn(Connecting):
    def setUp(self):
        super().setUp()
        self.session.board.start(self.home, 0)
        self.addCleanup(self.session.board.close)

    def visit(self, path):
        """As the browser coming back from the sign-in page would."""
        answer = {}

        def fetch():
            connection = http.client.HTTPConnection("127.0.0.1", self.session.board.server.server_port, timeout=10)
            connection.request("GET", path)
            answer["status"] = connection.getresponse().status
            connection.close()

        thread = threading.Thread(target=fetch)
        thread.start()
        until = time.monotonic() + 10
        while thread.is_alive() and time.monotonic() < until:
            self.session.update()
            thread.join(0.01)
        return answer["status"]

    def test_signing_in_from_start_to_a_renewed_token(self):
        server, url, name = self.connect("signin")
        self.assertEqual(self.connections.needs()[0]["wants"], "signin")
        opened = []
        self.connections.sign_in(name, opened.append)
        self.settle()
        query = {key: values[0] for key, values in parse_qs(urlsplit(opened[0]).query).items()}
        self.assertEqual((query["code_challenge_method"], query["resource"]), ("S256", url))
        server.challenge = query["code_challenge"]
        back = urlsplit(query["redirect_uri"]).path
        self.assertEqual(self.visit(f"{back}?state=guess&code=the-code"), 400)
        self.assertEqual(self.visit(f"{back}?state={query['state']}&code=the-code"), 200)
        self.settle()
        self.assertEqual(self.connections.needs(), [])
        self.assertEqual(self.visit(f"{back}?state={query['state']}&code=the-code"), 400)  # Once only.
        # The first token lasts 30 seconds, so the helper renews it as it hands it over.
        self.assertEqual(credentials.headers(self.keys, name, url), {"Authorization": "Bearer second"})
        self.assertEqual([grant["grant_type"] for grant in server.grants], ["authorization_code", "refresh_token"])
        self.assertEqual(self.keys.get(name)["refresh_token"], "again")
        self.assertNotIn("first", self.config() + self.said())

    def test_nothing_is_sent_to_an_address_that_is_not_encrypted(self):
        for url in ("http://example.com/mcp", "file:///etc/passwd", "https://"):
            with self.assertRaises(signin.SignInError):
                signin.safe(url)
        with self.assertRaises(Refusal):
            self.connections.connect("Acme", "http://example.com/mcp")


class Catalogue(Connecting):
    def test_it_is_found_by_name(self):
        self.assertTrue(all(url.startswith("https://") for _, url in catalog.SERVICES))
        for title, _ in catalog.SERVICES:
            self.assertTrue(services.SERVER_NAME.fullmatch(__import__("jarvis.connections").connections.slug(title)), title)
        self.assertEqual(self.connections.search("linear")[0][0], "Linear")
        with mock.patch.object(signin, "probe", return_value="signin"):
            self.assertEqual(self.connections.connect("GitHub"), "github")
            self.settle()
        with self.assertRaises(Refusal):
            self.connections.connect("zoho")  # Several.
        with self.assertRaises(Refusal):
            self.connections.connect("no such thing")

    def test_agents_are_kept_from_the_keychain(self):
        for command in ("security find-generic-password -s jarvis-services -a github -w", "security dump-keychain",
                        "python3 jarvis/credentials.py header github", "echo x | security -i"):
            self.assertTrue(guard.destroys("Bash", {"command": command}), command)
        self.assertFalse(guard.destroys("Bash", {"command": "cat jarvis/credentials.py"}))


if __name__ == "__main__":
    unittest.main()
