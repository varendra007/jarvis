"""A buzz on your phone when something waits for you and the web app is closed.

Web Push, sent with no payload: the push service (Apple's, for an iPhone) learns that the page should wake
and nothing else. The words on the lock screen are fixed in the page's service worker.
"""

import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import suppress

OPENSSL = "/usr/bin/openssl"
# Only the browsers' own push services are ever written to, whatever a phone or a file says.
SERVICES = (".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com", "fcm.googleapis.com")
# The services require a contact for the sender. This one says nothing about you.
SUBJECT = "mailto:jarvis@example.com"
KEPT = 3600  # Seconds a push service holds one for a phone that is off. Later than this it is old news.
SIGNED_FOR = 12 * 3600  # Seconds a signature is good for. The services allow a day.
RESIGN = 6 * 3600  # A signature is used again this long; Apple asks for a new one no more than hourly.

tokens = {}  # (public key, push service) to (signed token, when it was made).


class PushError(Exception):
    pass


def key_file(home):
    return home / "push-key.pem"


def subscription_file(home):
    return home / "push.json"


def encode(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def openssl(*arguments, data=None):
    try:
        done = subprocess.run([OPENSSL, *arguments], input=data, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as error:
        raise PushError(f"OpenSSL did not run: {error}") from None
    if done.returncode or not done.stdout:
        raise PushError("OpenSSL failed: " + done.stderr.decode("utf-8", "replace")[:200])
    return done.stdout


def private(path, data):
    """Write a file only you can read, whole or not at all."""
    staging = path.with_suffix(".new")
    with suppress(FileNotFoundError):
        staging.unlink()
    with os.fdopen(os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(data)
    staging.replace(path)


def public_key(home):
    """This Mac's public key, which the page subscribes with. The pair is made on first use."""
    path = key_file(home)
    if not path.is_file():
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        private(path, openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout"))
    point = openssl("ec", "-in", str(path), "-pubout", "-outform", "DER")[-65:]
    if len(point) != 65 or point[0] != 4:
        raise PushError("OpenSSL gave a public key that could not be read.")
    return encode(point)


def raw_signature(der):
    """OpenSSL writes a signature as two DER integers; a token wants them as 32 bytes each."""
    try:
        if der[0] != 0x30:
            raise ValueError
        at, parts = 2, []
        for _ in range(2):
            if der[at] != 0x02:
                raise ValueError
            length = der[at + 1]
            number = int.from_bytes(der[at + 2:at + 2 + length], "big")
            parts.append(number.to_bytes(32, "big"))
            at += 2 + length
    except (IndexError, ValueError, OverflowError):
        raise PushError("OpenSSL gave a signature that could not be read.") from None
    return b"".join(parts)


def token(home, audience, public):
    made = tokens.get((public, audience))
    now = time.time()
    if made and now - made[1] < RESIGN:
        return made[0]
    part = lambda value: encode(json.dumps(value, separators=(",", ":")).encode())  # noqa: E731
    signed = part({"typ": "JWT", "alg": "ES256"}) + "." + part(
        {"aud": audience, "exp": int(now) + SIGNED_FOR, "sub": SUBJECT})
    signature = openssl("dgst", "-sha256", "-sign", str(key_file(home)), data=signed.encode())
    value = signed + "." + encode(raw_signature(signature))
    tokens[(public, audience)] = (value, now)
    return value


def allowed(endpoint):
    """Whether this is an address at one of the push services."""
    try:
        url = urllib.parse.urlsplit(endpoint)
        host, port = url.hostname or "", url.port
    except (ValueError, TypeError, AttributeError):
        return False
    return (url.scheme == "https" and port in (None, 443) and not url.username and len(endpoint) < 2000
            and any(host == name.lstrip(".") or host.endswith(name) if name.startswith(".") else host == name
                    for name in SERVICES))


def subscribe(home, endpoint):
    """Remember where this phone's buzzes go. False when the address is not a push service's."""
    if not isinstance(endpoint, str) or not allowed(endpoint):
        return False
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(subscription_file(home), json.dumps({"endpoint": endpoint}).encode())
    return True


def subscription(home):
    try:
        value = json.loads(subscription_file(home).read_text(encoding="utf-8"))
        endpoint = value.get("endpoint", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return endpoint if isinstance(endpoint, str) and allowed(endpoint) else ""


def unsubscribe(home):
    with suppress(FileNotFoundError):
        subscription_file(home).unlink()


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *arguments, **keywords):
        return None  # A push service that sends us elsewhere is not followed.


def post(request):
    with urllib.request.build_opener(Stay).open(request, timeout=15) as response:
        return response.status


def send(home):
    """Wake the page on the phone. Says nothing, and returns False, when none has subscribed."""
    endpoint = subscription(home)
    if not endpoint:
        return False
    url = urllib.parse.urlsplit(endpoint)
    public = public_key(home)
    request = urllib.request.Request(endpoint, data=b"", method="POST", headers={
        "TTL": str(KEPT), "Urgency": "high", "Topic": "jarvis-waiting",
        "Content-Type": "application/octet-stream",
        "Authorization": f"vapid t={token(home, f'{url.scheme}://{url.netloc}', public)}, k={public}",
    })
    try:
        post(request)
    except urllib.error.HTTPError as error:
        if error.code in (404, 410):  # The phone has unsubscribed.
            unsubscribe(home)
        reason = ""
        with suppress(Exception):
            reason = str(json.loads(error.read(500)).get("reason", ""))
        raise PushError(f"The push service said {error.code} {reason}".strip()) from None
    except (OSError, ValueError) as error:
        raise PushError(f"The push service could not be reached: {error}") from None
    return True
