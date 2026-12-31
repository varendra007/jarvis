"""Keys and sign-ins of connected services: kept in the macOS Keychain, written once and never shown again.

No key goes into a config file, a prompt or the record. Claude Code runs this file as it connects to a server:

    credentials.py header <name>              prints the headers for a server at an address
    credentials.py run <name> -- command ...  starts a server's command with its keys in the environment

A key is given out only for the address it was stored for, so that an edited config cannot send it elsewhere.
It is a guardrail, not a sandbox: any program running as you can ask the Keychain for what `security` wrote."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # Run as a script by Claude Code. Import from Jarvis, never from the project.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import signin  # noqa: E402

SERVICE = "jarvis-services"
PIECE = 1500  # Bytes of each item. `security` reads no line much longer than twice this in hexadecimal.
SOON = 90  # Seconds before a token ends at which it is renewed.


class Keychain:
    """The login keychain, through `security`. What is written goes on its input, never in its arguments."""

    security = "/usr/bin/security"  # Tests put their own in place of this class's methods.

    def item(self, account):
        found = subprocess.run([self.security, "find-generic-password", "-s", SERVICE, "-a", account, "-w"],
                               capture_output=True, text=True, timeout=20)
        return found.stdout.rstrip("\n") if found.returncode == 0 else None

    def command(self, line):
        done = subprocess.run([self.security, "-i"], input=line + "\n", capture_output=True, text=True, timeout=20)
        return done.returncode == 0

    def get(self, name):
        """What is kept for a server, or None."""
        first = self.item(name)
        if first is None:
            return None
        count, _, value = first.partition(":")
        try:
            for number in range(1, int(count)):
                value += self.item(f"{name}#{number}") or ""
            return json.loads(value)
        except ValueError:
            return None

    def set(self, name, secret):
        self.delete(name)
        value = json.dumps(secret)  # Plain ASCII, so it comes back as it went in.
        pieces = [value[start:start + PIECE] for start in range(0, len(value), PIECE)]
        pieces[0] = f"{len(pieces)}:{pieces[0]}"
        for number, piece in reversed(list(enumerate(pieces))):
            account = f"{name}#{number}" if number else name
            if not self.command(f"add-generic-password -U -s {SERVICE} -a {account} -X {piece.encode().hex()}"):
                raise OSError("The Keychain would not keep it.")

    def delete(self, name):
        first = self.item(name)
        if first is None:
            return
        count = first.partition(":")[0]
        for number in range(int(count) if count.isdigit() else 1):
            self.command(f"delete-generic-password -s {SERVICE} -a {f'{name}#{number}' if number else name}")


def headers(keychain, name, url):
    """The headers that let Claude Code in, renewing a sign-in that is about to end."""
    secret = keychain.get(name)
    if not secret or secret.get("url") != url:
        raise SystemExit(f"Nothing is kept for {name} at that address.")
    if "key" in secret:
        return {secret.get("header") or "Authorization": f"{secret.get('prefix', 'Bearer ')}{secret['key']}"}
    if secret.get("refresh_token") and secret.get("expires_at", 0) - time.time() < SOON:
        secret = signin.refresh(secret)
        keychain.set(name, secret)
    return {"Authorization": f"Bearer {secret['access_token']}"}


def main(argv, keychain=None):
    keychain = keychain or Keychain()
    if len(argv) == 2 and argv[0] == "header":
        print(json.dumps(headers(keychain, argv[1], os.environ.get("CLAUDE_CODE_MCP_SERVER_URL", ""))))
    elif len(argv) > 3 and argv[0] == "run" and argv[2] == "--":
        secret = keychain.get(argv[1]) or {}
        command = argv[3:]
        if secret.get("command") != command:
            raise SystemExit(f"The keys of {argv[1]} are for another command.")
        os.execvpe(command[0], command, {**os.environ, **secret.get("env", {})})
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
