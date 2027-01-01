"""Native permission and conversation protocols for the installed coding CLIs."""

import itertools
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import codex_guard, guard, reading, writing
from .deeds import unwrap
from .transport import JsonProcess


def user_said(allowed, note):
    """What an agent is told when you answered it in your own words."""
    if allowed:
        return f"The user allowed that, and also said: “{note}”. Keep it in mind."
    return (f"The user did not allow that as it was. They said: “{note}”. "
            "Take that into account, and ask again if you still need to.")


class Fault(str):
    """An error of the engine's service, not of the work. ``kind`` is "limit", "auth" or "line": it could not be
    reached or could not answer now."""

    def __new__(cls, text, kind=""):
        fault = super().__new__(cls, text)
        fault.kind = kind
        return fault


FAULTS = {"rate_limit": "limit", "authentication_failed": "auth", "oauth_org_not_allowed": "auth",
          "overloaded": "line", "server_error": "line", "unknown": "line",  # Claude Code's names, then Codex's.
          "usageLimitExceeded": "limit", "unauthorized": "auth", "serverOverloaded": "line",
          "internalServerError": "line", "httpConnectionFailed": "line", "responseStreamConnectionFailed": "line",
          "responseStreamDisconnected": "line", "responseTooManyFailedAttempts": "line"}


def codex_fault(error):
    info = error.get("codexErrorInfo")
    name = next(iter(info), "") if isinstance(info, dict) else info
    return FAULTS.get(name, "") if isinstance(name, str) else ""


EXIT = re.compile(r"exit code (-?\d+)", re.I)


def claude_step(block):
    """A tool call of Claude's as something it does, for deeds.py, or None for mere reading."""
    name, given = block.get("name", ""), block.get("input") or {}
    if name == "Bash":
        kind, what = "command", given.get("command")
    elif name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        kind, what = "edit", f"{name} {given.get('file_path') or given.get('notebook_path') or ''}"
    elif name in ("WebSearch", "WebFetch"):
        kind, what = "web", given.get("query") or given.get("url")
    elif name in ("Task", "Agent"):
        kind, what = "helper", given.get("description")
    elif name.startswith("mcp__") and not name.startswith("mcp__jarvis__"):
        kind, what = "tool", name[5:].replace("__", " ")
    else:
        return None
    return {"id": block.get("id"), "kind": kind, "what": what, "why": given.get("description") if kind == "command" else "",
            "background": given.get("run_in_background") is True}


def claude_result(block, details):
    """How a tool call ended. One that carries on in the background has not."""
    if isinstance(details, dict) and details.get("backgroundTaskId"):
        return {"id": block.get("tool_use_id"), "background": True}
    content = block.get("content")
    if isinstance(content, list):
        content = "\n".join(part.get("text", "") for part in content if isinstance(part, dict))
    failed = block.get("is_error") is True
    code = EXIT.match(str(content or "")) if failed else None
    return {"id": block.get("tool_use_id"), "ok": not failed, "code": int(code[1]) if code else None, "output": content}


@dataclass
class Approval:
    key: object
    title: str
    details: str
    respond: Callable[[bool], None]
    question: str = "Can I proceed with the action shown in the terminal?"
    can_allow: bool = True
    owner: object = None  # Agent id, set when the request joins the shared queue.
    destructive: bool = False  # Approved in writing only, never by voice.
    leaving: bool = False  # Sends something off this Mac: a spoken yes counts only after the name.
    always: bool = False  # Put to you whatever else goes ahead unasked, such as taking the mouse.
    judged: bool = False  # Whether it loses anything is already decided, so its text is not searched again.
    note: str = ""  # What you said along with your answer, set before ``respond``.
    delivered: bool = False  # Set by ``respond`` when it passed the note on itself.
    remarks: list = field(default_factory=list)  # Said about this one so far. It goes with your decision.


@dataclass
class Questions:
    key: object
    prompts: list
    respond: Callable
    answers: list = field(default_factory=list)
    owner: object = None

    @property
    def current(self):
        return self.prompts[len(self.answers)]


def only_reads(tool, payload, cwd):
    """Whether a Claude tool call is clearly only reading."""
    if tool in {"Read", "Grep", "Glob", "LS", "NotebookRead", "WebSearch", "ListMcpResourcesTool", "ReadMcpResourceTool"}:
        return True
    if tool == "WebFetch":
        return reading.web_address(str(payload.get("url", "")))
    if tool == "Bash":
        return reading.read_only(str(payload.get("command", "")), cwd)
    return tool.startswith("mcp__") and reading.mcp(tool)


def plain_write(tool, payload, cwd):
    """Whether a Claude tool call only writes or edits an ordinary file."""
    if tool not in {"Write", "Edit", "MultiEdit", "NotebookEdit"}:
        return False
    path = str(payload.get("file_path") or payload.get("notebook_path") or "")
    return bool(path) and writing.ordinary(os.path.join(str(cwd), path), cwd)


def plain_changes(changes, cwd):
    """Whether a Codex file change only writes or edits ordinary files, losing none of them."""
    for change in changes:
        kind = change.get("kind")
        kind = kind if isinstance(kind, dict) else {"type": kind}
        if kind.get("type") not in ("add", "update") or kind.get("move_path"):
            return False
        diff = change.get("diff") or ""
        if kind["type"] == "update" and (not diff or re.search(r"^@@ -\d+(?:,\d+)? \+0,0 @@", diff, re.M)):
            return False  # Everything in it goes, or there is no telling.
        path = os.path.join(str(cwd), change["path"])
        if not writing.ordinary(path, cwd) or (kind["type"] == "update" and blanks(path, diff)):
            return False
    return bool(changes)


def blanks(path, diff):
    """Whether a Codex diff leaves a file that held something with nothing but blank lines."""
    lines = diff.splitlines()
    start = next((index for index, line in enumerate(lines) if line.startswith("@@")), None)
    if start is None:
        return True  # No hunks to read, so there is no telling.
    lines = [line for line in lines[start:] if not line.startswith("@@")]
    if any(line[1:].strip() for line in lines if line[:1] in ("+", " ")):
        return False
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            held = sum(bool(line.strip()) for line in file)
    except OSError:
        return True
    return 0 < held <= sum(bool(line[1:].strip()) for line in lines if line[:1] == "-")


def open_to_read(path, cwd):
    """Whether a path holds nothing secret, so that reading it needs no answer."""
    real = os.path.realpath(path)
    home = os.path.realpath(os.path.expanduser("~"))
    if (writing.within(home, real) or reading.SECRET.search(real) or writing.sensitive(real)
            or writing.sensitive(os.path.join(real, "_"))):  # A secret folder counts as much as what is in it.
        return False
    return writing.ordinary(real, cwd) or not writing.within(real, home)


def paths_to_read(permissions, cwd):
    """The paths extra Codex permissions would let it read, or None if they do more than that with files."""
    files = permissions.get("fileSystem") or {}
    if (set(permissions) - {"fileSystem", "network"} or files.get("write")
            or set(files) - {"read", "write", "entries", "globScanMaxDepth"}):
        return None
    paths = list(files.get("read") or [])
    for entry in files.get("entries") or []:
        path = entry.get("path") or {}
        if entry.get("access") == "deny":
            continue
        if entry.get("access") != "read" or path.get("type") != "path":
            return None
        paths.append(path.get("path"))
    return paths if all(path and open_to_read(path, cwd) for path in paths) else None


# Codex's connected tools work outside its file sandbox, so a session that may only read gets none of them.
NO_REACH = ("plugins", "apps", "computer_use", "browser_use", "browser_use_external", "in_app_browser")


def without_tools(cwd, env):
    """Codex arguments that switch every connected tool off. OSError when they cannot all be listed."""
    flags = [part for name in NO_REACH for part in ("-c", f"features.{name}=false")]
    try:
        listed = subprocess.run(["codex", *flags, "mcp", "list", "--json"], cwd=cwd, env=env, capture_output=True,
                                text=True, timeout=15, check=True)
        servers = [server["name"] for server in json.loads(listed.stdout) if server.get("enabled")]
    except (subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise OSError(f"Codex's connected tools could not be listed: {error}") from error
    for name in servers:
        if not re.fullmatch(r"[\w-]+", name):
            raise OSError(f"The connected tool {name!r} cannot be switched off.")
        flags += ["-c", f"mcp_servers.{name}.enabled=false"]
    return flags


def describe(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)


def approval_question(reason, fallback):
    """Use the engine's human explanation, with a direct question if needed."""
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason:
        return fallback
    if reason.endswith("?"):
        return reason
    if re.match(r"^(?:run|check|test|read|inspect|verify|install|download|build|open|update|create|edit)\b", reason, re.I):
        return f"Can I {reason[0].lower()}{reason[1:].rstrip('.')}?"
    return f"{reason.rstrip('.')}. {fallback}"


@dataclass
class Options:
    """How to launch one engine process. The defaults are a plain interactive session."""

    session_id: str = ""  # Claude: id to give a new session.
    resume: str = ""  # Session or thread id to continue.
    fork: bool = False  # Continue ``resume`` as a new session.
    own_prompt: bool = False  # Claude: ``instructions`` stand alone, without Claude Code's own for writing software.
    model: str = ""
    instructions: str = ""  # Appended to the engine's own system prompt.
    mcp_config: str = ""
    strict_mcp: bool = False
    tools: Optional[str] = None  # Claude built-in tools; "" disables all of them.
    allowed: tuple = ()
    disallowed: tuple = ()
    setting_sources: Optional[str] = None  # "" ignores user and project settings.
    prompts: str = "host"  # "none" denies anything that is not already allowed.
    permission_mode: str = "auto"  # Claude: "manual" asks before every action that is not allowed.
    env: Optional[dict] = None  # Extra environment variables.
    compact_at: int = 0  # Compact the conversation at about this many tokens; 0 leaves the CLI's own limit.
    read_only: bool = False  # Codex: a sandbox that writes nothing, no way out of it and no connected tools.
    web_search: bool = False  # Codex: live web search.
    effort: str = ""  # How hard to think: one of EFFORTS, or the CLI's own default.


# Claude Code tools an agent does without, because they go around Jarvis: it would never hear of what they set up, they
# write to sessions of its own such as the one that reads your mail, or they show something nobody sees. It is also
# spared reading what they are for at every step.
AROUND = (
    "CronCreate", "CronDelete", "CronList", "ScheduleWakeup", "EnterPlanMode", "ExitPlanMode", "EnterWorktree",
    "ExitWorktree", "ListAgents", "SendMessage", "Workflow", "PushNotification", "ReadNotifications", "ReportFindings",
    "SendUserFile", "ListConnectors", "SuggestConnectors", "SearchMcpRegistry", "ListPlugins", "SearchPlugins",
    "SuggestPluginInstall", "SavePlugin", "ListSkills", "SearchSkills", "SuggestSkills", "ShowOnboardingRolePicker")
EFFORTS = ("low", "medium", "high")
CLAUDE_WINDOWS = {"five_hour": "five-hour window", "seven_day": "week"}


def claude_limits(info):
    """The plan windows in Claude Code's rate_limit_event, with use as a percentage."""
    windows = info.get("unifiedWindows") or {}
    if not windows and info.get("rateLimitType"):
        windows = {info["rateLimitType"]: info}
    found = []
    for name, window in windows.items():
        used = window.get("utilization")
        found.append({"window": CLAUDE_WINDOWS.get(name, name.replace("_", " ") + " window"),
                      "used": None if used is None else round(used * 100), "resets": window.get("resetsAt"),
                      "reached": window.get("status") == "rejected"})
    return found


def codex_limits(snapshot):
    """The plan windows in a Codex rate limit snapshot, which may be a partial update."""
    if snapshot.get("limitId") not in (None, "codex"):
        return []  # A separate quota, not the one the agents draw on.
    found = []
    for key in ("primary", "secondary"):
        window = snapshot.get(key)
        if not window:
            continue
        minutes = window.get("windowDurationMins")
        if minutes == 7 * 24 * 60:
            name = "week"
        elif minutes == 5 * 60:
            name = "five-hour window"
        else:
            name = f"{key} window"
        used = window.get("usedPercent")
        found.append({"window": name, "used": used, "resets": window.get("resetsAt"),
                      "reached": None if used is None else used >= 100})
    return found


class Engine:
    def __init__(self, cwd, emit, options=None):
        self.cwd = str(cwd)
        self.emit = emit
        self.options = options or Options()
        self.transport = None

    def environment(self):
        return {**os.environ, **self.options.env} if self.options.env else None

    def close(self, wait=True):
        if self.transport:
            self.transport.close(wait)

    def retire(self):
        """Close it because another takes its place, so that its end is no news."""
        if self.transport:
            self.transport.emit = lambda *_: None
        self.close(wait=False)

    def send(self, message):
        self.transport.send(message)


class Codex(Engine):
    def __init__(self, cwd, emit, options=None):
        super().__init__(cwd, emit, options)
        self.ids = itertools.count(1)
        self.pending = {}
        self.thread = None
        self.turn = None
        self.items = {}
        self.streamed = {}
        self.counted = None  # The thread's token total already passed on.
        self.desk = None  # Where the hook that guards deletes waits for your answer.
        self.unguarded = False

    def start(self, incoming):
        flags = without_tools(self.cwd, self.environment()) if self.options.read_only else []
        if self.options.web_search:
            flags += ["-c", 'web_search="live"']
        env = self.environment()
        if not self.options.read_only:  # A session that writes nothing has nothing to guard.
            try:
                flags += codex_guard.flags(self.cwd, env)
                self.desk = codex_guard.Desk(
                    lambda request: incoming("message", {"method": "jarvis/destructive", "params": request}),
                    lambda key: incoming("message", {"method": "jarvis/gone", "params": {"key": key}}))
                env = {**(env or os.environ), codex_guard.SOCKET: self.desk.path}
            except OSError as error:
                self.unguarded = str(error)
        self.transport = JsonProcess(["codex", *flags, "app-server", "--stdio"], self.cwd, incoming, env=env)
        self.request("initialize", {
            "clientInfo": {"name": "jarvis_terminal", "title": "Jarvis Terminal", "version": "0.1.0"},
            "capabilities": {"experimentalApi": True},
        }, self.initialized)

    def request(self, method, params, callback=None):
        key = next(self.ids)
        self.pending[key] = (method, callback)
        self.send({"id": key, "method": method, "params": params})

    def initialized(self, _):
        self.send({"method": "initialized"})
        if not self.options.read_only:
            self.request("account/rateLimits/read", {"excludeResetCreditDetails": True}, self.limited)
        if self.options.read_only:
            self.open_thread()
        elif self.desk:  # Codex skips a hook it does not trust, and says nothing: make sure it did not.
            self.request("hooks/list", {"cwds": [self.cwd]}, self.check_guard)
        else:
            self.refuse(self.unguarded or "Its delete check was not set up.")

    def open_thread(self):
        method, params = self.thread_request()
        self.request(method, params, self.thread_started)

    def check_guard(self, result):
        hook = codex_guard.ours(result)
        if not hook or hook.get("trustStatus") != "trusted" or not hook.get("enabled"):
            self.refuse("Codex is not running Jarvis's hook.")
        else:
            self.open_thread()

    def refuse(self, why):
        """No thread, so nothing runs: a Codex that writes never works without the check before it deletes."""
        self.emit("error", f"I didn't start Codex, because I couldn't make it ask before it deletes. {why}")
        self.emit("done", None)

    def close(self, wait=True):
        if self.desk:
            self.desk.close()
        super().close(wait)

    def guarded(self, request):
        """The hook is holding something destructive until you answer."""
        key = request["key"]

        def respond(allow):
            message = user_said(allow, approval.note) if approval.note else ""
            self.desk.answer(key, allow, "" if allow else message)
            if message and not allow:
                approval.delivered = True  # The refusal carries your words to it.
            elif message and self.turn:
                self.steer(message)
                approval.delivered = True

        fallback = ("Codex wants to delete or overwrite something. Can it?" if request["title"] != "Run a command"
                    else "Codex wants to run a command that deletes or overwrites. Can it?")
        approval = Approval(key, request["title"], request["details"], respond, fallback, destructive=True)
        self.emit("approval", approval)

    def steer(self, message):
        self.request("turn/steer", {
            "threadId": self.thread, "expectedTurnId": self.turn,
            "input": [{"type": "text", "text": message, "text_elements": []}],
        }, lambda _: message)

    def limited(self, result):
        self.emit("limits", codex_limits(result.get("rateLimits") or {}))

    def thread_request(self):
        params = {
            "cwd": self.cwd, "approvalPolicy": "on-request",
            "approvalsReviewer": "user", "sandbox": "workspace-write",
        }
        if self.options.read_only:
            params.update(approvalPolicy="never", sandbox="read-only")
        if self.options.model:
            params["model"] = self.options.model
        if self.options.instructions:
            params["developerInstructions"] = self.options.instructions
        if self.options.compact_at:
            params["config"] = {"model_auto_compact_token_limit": self.options.compact_at}
        if not self.options.resume:
            return "thread/start", params
        params["threadId"] = self.options.resume
        return "thread/fork" if self.options.fork else "thread/resume", params

    def thread_started(self, result):
        self.thread = result["thread"]["id"]
        self.emit("session", self.thread)
        if self.options.effort and result.get("reasoningEffort"):
            self.emit("activity", f"Codex started at {result['reasoningEffort']} effort; "
                                  f"{self.options.effort} is asked for with each request")
        self.emit("ready", None)

    def prompt(self, text):
        self.items.clear()
        self.streamed.clear()
        params = {"threadId": self.thread, "input": [{"type": "text", "text": text, "text_elements": []}]}
        if self.options.effort:
            params["effort"] = self.options.effort
        self.request("turn/start", params, lambda result: self.set_turn(result["turn"]))

    def set_turn(self, turn):
        self.turn = turn["id"]

    def interrupt(self):
        if self.turn:
            self.request("turn/interrupt", {"threadId": self.thread, "turnId": self.turn})

    def receive(self, message):
        method = message.get("method")
        params = message.get("params") or {}
        key = message.get("id")
        if key is not None:
            if method:
                self.approval(key, method, params)
                return
            request, callback = self.pending.pop(key, ("", None))
            if "error" in message and request == "turn/steer":
                self.emit("unheard", callback(None))  # The turn had ended. The session passes it on instead.
                return
            if "error" in message and request == "account/rateLimits/read":
                return  # An older CLI, or an account without a plan: usage stays unknown.
            if "error" in message and request == "hooks/list":
                self.refuse("Codex would not say which hooks it runs.")
                return
            if "error" in message:
                self.emit("error", message["error"].get("message", "Codex request failed"))
                if request in {"initialize", "thread/start", "thread/resume", "thread/fork", "turn/start"}:
                    self.emit("done", None)
            elif callback:
                callback(message.get("result") or {})
            return

        if method == "jarvis/destructive":
            self.guarded(params)
        elif method == "jarvis/gone":
            self.emit("resolved", params.get("key"))
        elif method == "account/rateLimits/updated":
            self.emit("limits", codex_limits(params.get("rateLimits") or {}))
        elif method == "thread/tokenUsage/updated":
            self.tokens(params.get("tokenUsage") or {})
        elif method == "thread/compacted":
            self.emit("compacted", None)
        elif method == "item/agentMessage/delta":
            key = params.get("itemId")
            delta = params.get("delta", "")
            self.streamed.setdefault(key, []).append(delta)
            self.emit("delta", delta)
        elif method == "item/started":
            item = params["item"]
            self.items[item["id"]] = item
            if item["type"] == "commandExecution":
                self.emit("activity", item.get("command") or "Shell command")
                self.emit("step", {"id": item["id"], "kind": "command", "what": unwrap(item.get("command"))})
            elif item["type"] == "fileChange":
                paths = [change["path"] for change in item.get("changes", [])]
                self.emit("activity", "Edit " + ", ".join(paths))
                self.emit("step", {"id": item["id"], "kind": "edit", "what": "Edit " + ", ".join(paths)})
        elif method == "item/completed":
            item = params["item"]
            if item["type"] in ("commandExecution", "fileChange"):
                code = item.get("exitCode")
                self.emit("step_done", {"id": item["id"], "code": code, "output": item.get("aggregatedOutput"),
                                        "ok": item.get("status", "completed") == "completed" and not code})
            if item["type"] == "agentMessage":
                sent = "".join(self.streamed.pop(item["id"], []))
                final = item.get("text", "")
                if final.startswith(sent) and len(final) > len(sent):
                    self.emit("delta", final[len(sent):])
                self.emit("segment", None)
            elif item["type"] == "plan" and item.get("text"):
                self.emit("delta", item["text"])
                self.emit("segment", None)
        elif method == "turn/started":
            self.set_turn(params["turn"])
        elif method == "turn/completed":
            self.turn = None
            turn = params["turn"]
            error = turn.get("error") or {}
            if error or turn.get("status") in {"failed", "interrupted"}:
                self.emit("error", Fault(error.get("message") or f"Codex turn {turn.get('status') or 'failed'}.",
                                         codex_fault(error)))
            self.emit("done", None)
        elif method == "serverRequest/resolved":
            self.emit("resolved", params.get("requestId"))
        elif method == "error" and params.get("willRetry"):
            self.emit("activity", (params.get("error") or {}).get("message", "Retrying Codex"))

    def tokens(self, usage):
        """Codex counts for the whole thread; pass on only what is new since the last count."""
        def split(part):
            cached = part.get("cachedInputTokens", 0)
            return {"fresh": part.get("inputTokens", 0) - cached, "cached": cached,
                    "output": part.get("outputTokens", 0)}

        total, last = split(usage.get("total") or {}), split(usage.get("last") or {})
        before = self.counted or {name: total[name] - last[name] for name in total}  # A resumed thread has a past.
        self.counted = total
        self.emit("context", (usage.get("last") or {}).get("inputTokens", 0))
        self.emit("usage", {name: max(0, total[name] - before[name]) for name in total})

    def approval(self, key, method, params):
        item = self.items.get(params.get("itemId"), {})
        reason = params.get("reason") or ""
        available = params.get("availableDecisions")
        can_allow = available is None or "accept" in available
        destructive = False

        if method == "item/commandExecution/requestApproval":
            network = params.get("networkApprovalContext")
            command = params.get("command") or item.get("command")
            # Saying yes runs it outside the sandbox, so only what is plainly a reader passes unasked.
            # More room to read, or the network, changes nothing about a command that only reads.
            if (can_allow and command
                    and paths_to_read(params.get("additionalPermissions") or {}, self.cwd) is not None
                    and reading.read_only(command, params.get("cwd") or item.get("cwd") or self.cwd, outside=True)):
                self.emit("activity", f"Reading without asking: {command}")
                self.send({"id": key, "result": {"decision": "accept"}})
                return
            title = "Network access" if network else "Run a command"
            target = (
                f"{network.get('protocol', 'network')} access to {network.get('host', '')}"
                if network else command
            )
            parts = [target, params.get("cwd") or item.get("cwd"),
                     describe(params["additionalPermissions"]) if params.get("additionalPermissions") else ""]
            details = "\n".join(part for part in parts if part)
            fallback = (
                f"Can I connect to {network['host']}?" if network and network.get("host")
                else "Can I run the command shown in the terminal?"
            )
            can_allow = can_allow and bool(target)
        elif method == "item/fileChange/requestApproval":
            title = "Change files"
            paths = [change["path"] for change in item.get("changes", [])]
            if any("delete" in str(change.get("kind", "")).lower() for change in item.get("changes", [])):
                destructive = True
            for change in item.get("changes", []):  # Adding over a file, or moving onto one, overwrites it.
                kind = change.get("kind")
                kind = kind if isinstance(kind, dict) else {"type": kind}
                lands = kind.get("move_path") or (change["path"] if kind.get("type") == "add" else "")
                if lands and os.path.exists(os.path.join(self.cwd, lands)):
                    destructive = True
            # Ordinary writing and editing needs no answer, outside the sandbox's folders too.
            if (can_allow and not destructive and not self.options.read_only and not params.get("grantRoot")
                    and plain_changes(item.get("changes", []), self.cwd)):
                self.emit("activity", "Writing without asking: " + ", ".join(paths))
                self.send({"id": key, "result": {"decision": "accept"}})
                return
            details = "\n".join(filter(None, [*paths, params.get("grantRoot")]))
            fallback = "Can I make the file changes shown in the terminal?"
            can_allow = can_allow and bool(details)
        elif method == "item/permissions/requestApproval":
            permissions = params.get("permissions") or {}
            # Leave to read what is not secret is granted unasked. The network is another matter.
            if not (permissions.get("network") or {}).get("enabled") and paths_to_read(permissions, self.cwd):
                self.emit("activity", "Reading without asking: " + ", ".join(paths_to_read(permissions, self.cwd)))
                self.send({"id": key, "result": {"scope": "turn", "permissions": permissions}})
                return
            self.emit("approval", Approval(
                key, "Grant permissions", describe(permissions),
                lambda allow: self.send({"id": key, "result": {
                    "scope": "turn", "permissions": permissions if allow else {},
                }}),
                approval_question(reason, "Can I grant the permissions shown in the terminal for this turn?"),
            ))
            return
        elif method == "item/tool/requestUserInput":
            questions = params.get("questions", [])

            def answer(values):
                replies = {question["id"]: {"answers": value if isinstance(value, list) else [value]}
                           for question, value in zip(questions, values or [])}
                self.send({"id": key, "result": {"answers": replies}})

            if questions and not any(question.get("isSecret") for question in questions):
                self.emit("question", Questions(key, questions, answer))
            else:
                answer(None)
            return
        elif method == "mcpServer/elicitation/request":
            self.emit("activity", "This MCP request requires the engine's native interface.")
            self.send({"id": key, "result": {"action": "decline", "content": None}})
            return
        else:
            # Unknown requests must never authorize an engine action.
            self.emit("activity", f"Unsupported Codex request: {method}.")
            self.send({"id": key, "error": {"code": -32601, "message": "Request unavailable in Jarvis"}})
            return

        def respond(allow):
            decision = "accept" if allow and can_allow else "decline"
            if decision == "decline" and available is not None and "decline" not in available:
                decision = "cancel"
            self.send({"id": key, "result": {"decision": decision}})
            if approval.note and self.turn and decision != "cancel":
                self.steer(user_said(allow, approval.note))
                approval.delivered = True

        approval = Approval(key, title, details, respond, approval_question(reason, fallback), can_allow,
                            destructive=destructive)
        self.emit("approval", approval)


class Claude(Engine):
    def __init__(self, cwd, emit, options=None):
        super().__init__(cwd, emit, options)
        self.ids = itertools.count(1)
        self.init = None
        self.session = ""
        self.streamed = {}
        self.turn_text = []
        self.effort = self.options.effort  # What the running process was last told.
        self.fault = ""  # Why its service failed in this turn.

    def control(self, subtype, **fields):
        key = f"jarvis-{next(self.ids)}"
        self.send({"type": "control_request", "request_id": key,
                   "request": {"subtype": subtype, **fields}})
        return key

    def arguments(self):
        options = self.options
        argv = [
            "claude", "--print", "--verbose", "--input-format", "stream-json",
            "--output-format", "stream-json", "--include-partial-messages",
            "--permission-mode", options.permission_mode, "--permission-prompts", options.prompts,
        ]
        if options.prompts == "host":
            # Auto mode and allow rules would let destructive calls through without asking.
            argv += ["--permission-prompt-tool", "stdio", "--settings", guard.settings()]
        if options.resume:
            # Render the system prompt again so refreshed project notes reach a resumed session.
            argv += ["--resume", options.resume, "--system-prompt-snapshot", "off"]
            if options.fork:
                argv.append("--fork-session")
        elif options.session_id:
            argv += ["--session-id", options.session_id]
        if options.model:
            argv += ["--model", options.model]
        if options.effort:
            argv += ["--effort", options.effort]
        if options.compact_at:
            argv += ["--autocompact", str(max(options.compact_at, 100_000))]  # Claude takes nothing lower.
        if options.instructions:
            argv += ["--system-prompt" if options.own_prompt else "--append-system-prompt", options.instructions]
        if options.tools is not None:
            argv += ["--tools", options.tools]
        if options.setting_sources is not None:
            argv += ["--setting-sources", options.setting_sources]
        if options.strict_mcp:
            argv.append("--strict-mcp-config")
        # These flags take several values, so each is joined to keep the next flag separate.
        if options.mcp_config:
            argv.append("--mcp-config=" + options.mcp_config)
        if options.allowed:
            argv.append("--allowedTools=" + ",".join(options.allowed))
        if options.disallowed:
            argv.append("--disallowedTools=" + ",".join(options.disallowed))
        return argv

    def start(self, incoming):
        self.transport = JsonProcess(self.arguments(), self.cwd, incoming, env=self.environment())
        self.init = self.control("initialize")

    def prompt(self, text):
        self.streamed.clear()
        self.turn_text.clear()
        if self.options.effort and self.options.effort != self.effort:
            # Changed on the running process: no restart, and the cached conversation is kept.
            self.effort = self.options.effort
            self.control("apply_flag_settings", settings={"effortLevel": self.effort})
        self.send({"type": "user", "session_id": "", "parent_tool_use_id": None,
                   "message": {"role": "user", "content": [{"type": "text", "text": text}]}})

    def interrupt(self):
        self.control("interrupt")

    def text(self, delta):
        if delta:
            self.turn_text.append(delta)
            self.emit("delta", delta)

    def receive(self, message):
        kind = message.get("type")
        if kind == "control_response":
            result = message.get("response", {})
            if result.get("request_id") == self.init:
                if result.get("subtype") == "success":
                    self.emit("ready", None)
                else:
                    self.emit("error", describe(result.get("error", "Claude initialization failed")))
                    self.emit("done", None)
        elif kind == "system":
            session = message.get("session_id")
            if message.get("subtype") == "api_retry":
                self.emit("retrying", {"attempt": message.get("attempt"), "why": message.get("error")})
            if message.get("subtype") == "compact_boundary":
                self.emit("compacted", None)
            if message.get("subtype") == "task_started" and message.get("is_backgrounded"):
                self.emit("step_done", {"id": message.get("tool_use_id"), "background": True})
            if message.get("subtype") == "task_notification":
                summary, status = str(message.get("summary") or ""), message.get("status")
                code = EXIT.search(summary)
                self.emit("step_done", {"id": message.get("tool_use_id"), "code": int(code[1]) if code else None,
                                        "ok": {"completed": True, "failed": False}.get(status), "output": summary})
            if message.get("subtype") == "init" and message.get("mcp_servers"):
                self.emit("servers", message["mcp_servers"])
            if message.get("subtype") == "init" and session and session != self.session:
                self.session = session
                self.emit("session", session)
        elif kind == "rate_limit_event":
            self.emit("limits", claude_limits(message.get("rate_limit_info") or {}))
        elif kind == "control_request":
            self.permission(message["request_id"], message["request"])
        elif kind == "control_cancel_request":
            self.emit("resolved", message["request_id"])
        elif kind == "stream_event" and not message.get("parent_tool_use_id"):
            event = message.get("event", {})
            delta = event.get("delta", {})
            if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                part = delta.get("text", "")
                self.streamed.setdefault(event.get("index", 0), []).append(part)
                self.text(part)
        elif kind == "assistant" and message.get("error") and message.get("message", {}).get("model") == "<synthetic>":
            # Its service failed. The words are Claude Code's own, not an answer.
            self.fault = str(message["error"])
        elif kind == "assistant":
            # A block's position here can differ from its stream index (thinking blocks come
            # in their own events), so match the streamed text blocks in order.
            streamed = [self.streamed[index] for index in sorted(self.streamed)]
            for block in message.get("message", {}).get("content", []):
                if block["type"] == "tool_use":
                    given = block.get("input") or {}  # Jarvis's own do is known by what it does.
                    self.emit("activity", str(given.get("name") or "do") if block["name"] == "mcp__jarvis__do" else block["name"])
                    step = claude_step(block)
                    if step:
                        self.emit("step", step)
                elif block["type"] == "text" and not message.get("parent_tool_use_id"):
                    sent = "".join(streamed.pop(0)) if streamed else ""
                    final = block.get("text", "")
                    if final.startswith(sent):
                        self.text(final[len(sent):])
            if not message.get("parent_tool_use_id"):
                used = message.get("message", {}).get("usage")
                if used:
                    self.emit("context", sum(used.get(name) or 0 for name in
                                             ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")))
                self.emit("segment", None)
                self.streamed.clear()
        elif kind == "user":
            content = message.get("message", {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self.emit("step_done", claude_result(block, message.get("tool_use_result")))
        elif kind == "result":
            used = message.get("usage")
            if used:
                self.emit("usage", {
                    "fresh": (used.get("input_tokens") or 0) + (used.get("cache_creation_input_tokens") or 0),
                    "cached": used.get("cache_read_input_tokens") or 0,
                    "output": used.get("output_tokens") or 0,
                })
            result = message.get("result")
            fault, self.fault = self.fault, ""
            if fault or message.get("is_error") or str(message.get("subtype", "")).startswith("error"):
                error = describe(result or message.get("errors") or "Claude Code reported an error.")
                # Claude can stream the error as ordinary prose before identifying it as an error.
                self.emit("error", Fault(error, FAULTS.get(fault, "")))
            elif isinstance(result, str) and not self.turn_text:
                self.text(result)
            self.emit("done", None)

    def permission(self, key, request):
        if request.get("subtype") != "can_use_tool":
            self.send({"type": "control_response", "response": {
                "subtype": "error", "request_id": key, "error": "Request unavailable in Jarvis",
            }})
            return

        tool = request["tool_name"]
        payload = request.get("input") or {}
        description = payload.get("description")
        details = {field: value for field, value in payload.items() if field != "description"}
        fallback = {
            "Bash": "Can I run the command shown in the terminal?",
            "PowerShell": "Can I run the command shown in the terminal?",
            "Edit": "Can I edit the file shown in the terminal?",
            "Write": "Can I write the file shown in the terminal?",
            "WebFetch": "Can I open the web address shown in the terminal?",
            "WebSearch": "Can I search the web for this?",
        }.get(tool, "Can I proceed with the action shown in the terminal?")
        approval = None

        def respond(allow, data=payload):
            declined = "Permission declined. Ask in the conversation if needed."
            if not allow and approval and approval.note:  # An allow has no room for words.
                declined = user_said(False, approval.note)
                approval.delivered = True
            response = (
                {"behavior": "allow", "updatedInput": data}
                if allow else
                {"behavior": "deny", "message": declined}
            )
            self.send({"type": "control_response", "response": {
                "subtype": "success", "request_id": key, "response": response,
            }})

        if tool == "AskUserQuestion":
            questions = payload.get("questions", [])

            def answer(values):
                answers = {question["question"]: ", ".join(value) if isinstance(value, list) else value
                           for question, value in zip(questions, values or [])}
                respond(values is not None, {**payload, "answers": answers})

            if questions:
                self.emit("question", Questions(key, questions, answer))
            else:
                respond(False)
            return
        destructive = request.get("decision_reason") == guard.REASON or guard.destroys(tool, payload, self.cwd)
        # Reading needs no answer, unless a rule of yours is what asks for one.
        why = request.get("decision_reason_type")
        if not destructive and why != "rule" and only_reads(tool, payload, self.cwd):
            self.emit("activity", f"Reading without asking: {tool}")
            respond(True)
            return
        # Nor does ordinary file work, unless a rule, a hook or a safety check of Claude's asks, or this session
        # is one that asks about everything.
        if (not destructive and why in (None, "mode", "workingDir", "other")
                and self.options.permission_mode != "manual" and plain_write(tool, payload, self.cwd)):
            self.emit("activity", f"Writing without asking: {tool}")
            respond(True)
            return
        approval = Approval(key, f"Use {tool}", describe(details or payload), respond,
                            approval_question(description or request.get("reason"), fallback), destructive=destructive,
                            always=why in ("rule", "hook"))  # Your own settings ask for it.
        self.emit("approval", approval)


ENGINES = {"codex": ("Codex", Codex), "claude": ("Claude Code", Claude)}
