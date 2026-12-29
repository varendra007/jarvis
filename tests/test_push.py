import base64
import json
import stat
import subprocess
import unittest
import urllib.error
from io import BytesIO
from unittest import mock

from jarvis import phone, push
from jarvis.engines import Approval

from support import FakeSession, arguments, folder

APPLE = "https://web.push.apple.com/a-device"


def decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def der(raw):
    """The DER form of an r||s signature, so that OpenSSL can check it."""
    def integer(part):
        part = part.lstrip(b"\x00") or b"\x00"
        part = (b"\x00" if part[0] & 0x80 else b"") + part
        return bytes([2, len(part)]) + part
    body = integer(raw[:32]) + integer(raw[32:])
    return bytes([0x30, len(body)]) + body


class Push(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        push.tokens.clear()
        self.sent = []
        patch = mock.patch.object(push, "post", self.sent.append)
        patch.start()
        self.addCleanup(patch.stop)

    def test_only_a_browser_push_service_is_ever_written_to(self):
        for good in (APPLE, "https://fcm.googleapis.com/fcm/send/x", "https://updates.push.services.mozilla.com/w"):
            self.assertTrue(push.allowed(good), good)
        for bad in ("http://web.push.apple.com/a", "https://example.com/a", "https://push.apple.com.evil.test/a",
                    "https://127.0.0.1/a", "https://web.push.apple.com:8080/a", "https://me@web.push.apple.com/a",
                    "https://evilfcm.googleapis.com/a", "https://web.push.apple.com:x/a", ""):
            self.assertFalse(push.allowed(bad), bad)
        self.assertFalse(push.subscribe(self.home, "https://example.com/a"))
        self.assertFalse(push.subscribe(self.home, None))
        self.assertFalse(push.send(self.home))
        self.assertEqual(self.sent, [])

    def test_the_push_is_empty_and_signed_with_this_macs_key(self):
        self.assertTrue(push.subscribe(self.home, APPLE))
        self.assertTrue(push.send(self.home))
        request = self.sent[0]
        self.assertEqual((request.full_url, request.data, request.get_method()), (APPLE, b"", "POST"))
        for path in (push.key_file(self.home), push.subscription_file(self.home)):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        scheme, _, rest = request.get_header("Authorization").partition(" ")
        self.assertEqual(scheme, "vapid")
        fields = dict(part.strip().split("=", 1) for part in rest.split(","))
        self.assertEqual(fields["k"], push.public_key(self.home))
        header, claims, signature = fields["t"].split(".")
        self.assertEqual(json.loads(decode(header))["alg"], "ES256")
        claims_read = json.loads(decode(claims))
        self.assertEqual(claims_read["aud"], "https://web.push.apple.com")
        self.assertEqual(len(decode(signature)), 64)
        public = self.home / "public.pem"
        subprocess.run([push.OPENSSL, "ec", "-in", str(push.key_file(self.home)), "-pubout", "-out", str(public)],
                       check=True, capture_output=True)
        (self.home / "signature").write_bytes(der(decode(signature)))
        checked = subprocess.run([push.OPENSSL, "dgst", "-sha256", "-verify", str(public), "-signature",
                                  str(self.home / "signature")], input=f"{header}.{claims}".encode(),
                                 capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stdout)

    def test_a_phone_that_has_unsubscribed_is_forgotten(self):
        push.subscribe(self.home, APPLE)

        def gone(request):
            raise urllib.error.HTTPError(APPLE, 410, "Gone", {}, BytesIO(b'{"reason":"Unregistered"}'))

        with mock.patch.object(push, "post", gone), self.assertRaisesRegex(push.PushError, "410 Unregistered"):
            push.send(self.home)
        self.assertEqual(push.subscription(self.home), "")

    def test_a_new_pairing_or_forgetting_stops_the_old_phone_being_told(self):
        for end in (lambda: phone.pair(self.home, ["h"], "Mac"), lambda: phone.forget(self.home)):
            push.subscribe(self.home, APPLE)
            end()
            self.assertEqual(push.subscription(self.home), "")


class Nudge(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))
        self.addCleanup(self.session.close)
        self.home = folder(self)
        self.session.phone.home = self.home
        self.session.in_background = lambda work: work()
        self.sent = []
        patch = mock.patch.object(push, "send", lambda home: self.sent.append(home))
        patch.start()
        self.addCleanup(patch.stop)

    def waiting(self, key="one"):
        self.session.enqueue_own(Approval(key, "Run a command", "printf hi", lambda allow: None, "Run it?"))

    def test_something_waiting_buzzes_a_phone_that_has_the_app_closed(self):
        push.subscribe(self.home, APPLE)
        self.waiting()
        self.assertEqual(self.sent, [self.home])

    def test_an_open_app_needs_no_buzz_and_nor_does_a_phone_that_never_asked(self):
        self.waiting()
        push.subscribe(self.home, APPLE)
        self.session.phone.connected = True
        self.session.requests.clear()
        self.waiting("two")
        self.assertEqual(self.sent, [])

    def test_turning_notifications_off_covers_the_phone_too(self):
        push.subscribe(self.home, APPLE)
        self.session.config.read = lambda name, default: {"notifications": False}
        self.waiting()
        self.assertEqual(self.sent, [])

    def test_the_phone_says_where_to_send_them(self):
        self.session.phone.connected = True
        self.session.phone.receive({"type": "push", "endpoint": APPLE})
        self.assertEqual(push.subscription(self.home), APPLE)


if __name__ == "__main__":
    unittest.main()
