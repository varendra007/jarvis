"""Makes Codex ask before it deletes or overwrites, as Claude Code does (see guard.py).

Codex runs a PreToolUse hook before a shell command or a patch, but its hooks cannot answer "ask": they can
only refuse, or say nothing. So for what destroys, the hook waits on a socket while Jarvis asks you in
writing, and refuses unless you said yes. Whatever goes wrong on the way is a refusal too: Codex carries on
when a hook crashes, so this one must not.

The hook is trusted for the one Codex process Jarvis starts, by its hash, on the command line. Your Codex
settings are not changed, and no other hook is trusted by it. OpenAI calls hooks a guardrail rather than a
complete boundary: text typed into a program that is already running does not pass through them.
"""

import itertools
import json
import os
import queue
import select
import shlex
import socket
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

if __package__ in (None, ""):  # Run as a script by Codex. Import from Jarvis, never from the project.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SOCKET = "JARVIS_GUARD_SOCKET"
MATCHER = "^(Bash|apply_patch|mcp__.*)$"
WAIT = 3600  # Seconds Codex lets the hook run.
PATIENCE = WAIT - 60  # The hook gives up first, so that its refusal still arrives.
REFUSED = "Jarvis: the user did not allow this. Do not try to do the same thing another way."
UNASKED = "Jarvis could not ask the user about this, so it was not done."
HEADERS = ("*** Add File: ", "*** Delete File: ", "*** Update File: ", "*** Move to: ")


# --- What destroys ------------------------------------------------------------------------------------------

def patch_changes(patch, cwd):
    """What a Codex patch would destroy, one line for each, by the same rules as ordinary writing (writing.py).
    A patch that cannot be read counts as destroying."""
    from jarvis import engines, guard, writing

    lines = str(patch).splitlines()
    headers = [(index, prefix, line[len(prefix):].strip())
               for index, line in enumerate(lines) for prefix in HEADERS if line.startswith(prefix)]
    if not headers:
        return ["Apply a change that could not be read"]
    found = []
    ends = [index for index, _, _ in headers[1:]] + [len(lines)]
    for (start, prefix, name), end in zip(headers, ends):
        body = [line for line in lines[start + 1:end] if line != "*** End Patch"]
        path = os.path.join(str(cwd or "."), os.path.expanduser(name))
        if guard.PAIRING.search(name) or guard.BUTTONS.search(name):
            found.append(f"Change who may answer for you: {name}")
        elif prefix == "*** Delete File: ":
            found.append(f"Delete {name}")
        elif prefix == "*** Move to: " and os.path.exists(path):
            found.append(f"Move a file over {name}")
        elif prefix == "*** Add File: " and writing.loses(path, "\n".join(line[1:] for line in body)):
            found.append(f"Write over {name}")
        elif prefix == "*** Update File: " and os.path.isfile(path) and engines.blanks(path, "\n".join(["@@", *body])):
            found.append(f"Empty {name}")
    return found


def question(call):
    """What to ask you about this call: a title and its details, or None when nothing is destroyed."""
    from jarvis import guard

    tool, arguments, cwd = call.get("tool_name", ""), call.get("tool_input"), call.get("cwd")
    arguments = arguments if isinstance(arguments, dict) else {}
    if tool == "apply_patch":
        changes = patch_changes(arguments.get("command", ""), cwd)
        return {"title": "Change files", "details": "\n".join([*changes, str(cwd or "")])} if changes else None
    if not guard.destroys(tool, arguments, cwd):
        return None
    if tool == "Bash":
        details = f"{arguments.get('command', '')}\n{cwd or ''}"
        return {"title": "Run a command", "details": details}
    return {"title": f"Use {tool}", "details": json.dumps(arguments, ensure_ascii=False, indent=2)}


# --- The hook's side ----------------------------------------------------------------------------------------

def answer_from_jarvis(request):
    """(allowed, reason) as Jarvis gives them."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as line:
        line.settimeout(PATIENCE)
        line.connect(os.environ[SOCKET])
        line.sendall(json.dumps(request).encode() + b"\n")
        with line.makefile("rb") as reply:
            answer = json.loads(reply.readline())
    return answer["allow"] is True, str(answer.get("reason") or "")


def verdict(call):
    """The reason to refuse this call, or None to let it go on."""
    request = question(call)
    if request is None:
        return None
    allowed, reason = answer_from_jarvis(request)
    return None if allowed else " ".join(filter(None, (REFUSED, reason)))


def main():
    try:
        refusal = verdict(json.load(sys.stdin))
    except BaseException:  # A hook that fails lets the call through, so failing has to refuse.
        refusal = UNASKED
    if refusal:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": refusal}}))


# --- Jarvis's side ------------------------------------------------------------------------------------------

class Desk:
    """Where one Codex process's hook waits for your answer."""

    def __init__(self, ask, gone):
        self.ask, self.gone = ask, gone  # Called on this desk's threads.
        self.ids = itertools.count(1)
        self.waiting = {}
        self.closed = False
        self.folder = tempfile.mkdtemp(prefix="jarvis-guard-")
        self.path = os.path.join(self.folder, "socket")
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.listener.bind(self.path)
            self.listener.listen()
            self.listener.settimeout(0.2)
        except OSError:
            self.close()
            raise
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self.closed:
            try:
                line, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(line,), daemon=True).start()

    def _serve(self, line):
        """Only Jarvis answers on this socket, so a program that connects to it can ask and never approve."""
        key = f"guard-{next(self.ids)}"
        answered = queue.Queue()
        with line, suppress(OSError, ValueError, KeyError, TypeError):
            line.settimeout(10)
            with line.makefile("rb") as incoming:
                request = json.loads(incoming.readline())
            request = {"key": key, "title": str(request["title"]), "details": str(request["details"])}
            self.waiting[key] = answered
            self.ask(request)
            while not self.closed:
                try:
                    allow, reason = answered.get(timeout=0.2)
                except queue.Empty:
                    if select.select([line], [], [], 0)[0] and not line.recv(1):
                        self.gone(key)  # Codex stopped waiting: there is nothing left to answer.
                        break
                    continue
                line.sendall(json.dumps({"allow": allow, "reason": reason}).encode() + b"\n")
                break
        self.waiting.pop(key, None)

    def answer(self, key, allow, reason=""):
        waiting = self.waiting.get(key)
        if waiting:
            waiting.put((bool(allow), reason))

    def close(self):
        self.closed = True  # A hook still waiting sees its line close, and refuses.
        with suppress(OSError):
            self.listener.close()
        with suppress(OSError):
            os.unlink(self.path)
        with suppress(OSError):
            os.rmdir(self.folder)


def hook_setting():
    """The ``-c`` value that adds the hook to one Codex process."""
    command = f"{shlex.quote(sys.executable)} -I {shlex.quote(str(Path(__file__).resolve()))}"
    return (f"hooks.PreToolUse=[{{matcher={json.dumps(MATCHER)},hooks=[{{type=\"command\","
            f"command={json.dumps(command)},timeout={WAIT}}}]}}]")


def ours(listed):
    """The entry for Jarvis's hook in a ``hooks/list`` reply, or None."""
    script = str(Path(__file__).resolve())
    for entry in (listed or {}).get("data") or []:
        for hook in entry.get("hooks") or []:
            if hook.get("source") == "sessionFlags" and script in str(hook.get("command")):
                return hook
    return None


def listed_hooks(flags, cwd, env, timeout=15):
    """Ask a short-lived Codex which hooks it would run. OSError when it does not say."""
    from jarvis.transport import JsonProcess

    replies = queue.Queue()
    server = JsonProcess(["codex", *flags, "app-server", "--stdio"], cwd,
                         lambda event, data: replies.put((event, data)), env=env)

    def reply(key, end):
        while True:
            try:
                event, data = replies.get(timeout=max(0, end - time.monotonic()))
            except queue.Empty:
                raise OSError("Codex did not answer in time.") from None
            if event == "exit":
                raise OSError("Codex stopped before it answered.")
            if event == "message" and data.get("id") == key and "method" not in data:
                if "error" in data:
                    raise OSError(str(data["error"].get("message", "Codex refused the request.")))
                return data.get("result") or {}

    try:
        end = time.monotonic() + timeout
        server.send({"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "jarvis_terminal", "title": "Jarvis Terminal", "version": "0.1.0"},
            "capabilities": {"experimentalApi": True}}})
        reply(1, end)
        server.send({"method": "initialized"})
        server.send({"id": 2, "method": "hooks/list", "params": {"cwds": [str(cwd)]}})
        return reply(2, end)
    finally:
        server.close()


TRUSTED = {}  # The hook setting, to the setting that trusts it. Asked of Codex once while Jarvis runs.


def flags(cwd, env=None):
    """Codex arguments that add the hook and trust it, and it alone. OSError when that cannot be done."""
    hook = hook_setting()
    if hook not in TRUSTED:
        found = ours(listed_hooks(["-c", hook], cwd, env))
        if not found or not found.get("key") or not found.get("currentHash"):
            raise OSError("This version of Codex did not list Jarvis's hook.")
        TRUSTED[hook] = (f"hooks.state={{{json.dumps(found['key'])}="
                         f"{{trusted_hash={json.dumps(found['currentHash'])}}}}}")
    return ["-c", hook, "-c", TRUSTED[hook]]


if __name__ == "__main__":
    main()
