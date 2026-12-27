"""The one extra question Claude Code is made to ask: "this destroys something, may I?"

Claude Code runs this before a tool (a PreToolUse hook). For what deletes, overwrites or rewrites, it answers
"ask", which sends the call to Jarvis even in auto mode, where it is approved in writing. For everything else
it says nothing, so the permission mode decides as before.

It reads the command, so it has limits: what a script or program does inside itself is not seen. Where the
command alone cannot say whether something would be overwritten, it asks.
"""

import json
import os
import re
import shlex
import sys
from pathlib import Path

if __package__ in (None, ""):  # Run as a script by Claude Code. Import from Jarvis, never from the project.
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from jarvis import consent  # noqa: E402

REASON = "Jarvis: this can destroy work."
MATCHER = "Bash|PowerShell|Write|mcp__.*"

FRESH = "\0fresh"  # Stands for a folder or file made by mktemp in this command: nothing of yours is in it.
UNKNOWN = "\0unknown"  # A path that cannot be worked out from the command.

ALWAYS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "mv", "truncate", "sudo", "doas", "killall",
          "pkill", "shutdown", "reboot", "eval", "remove-item"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
INTERPRETERS = re.compile(r"^(?:python[\d.]*|node|ruby|perl|deno|bun)$")
CLOUD = {"kubectl", "helm", "terraform", "aws", "gcloud", "az", "gh", "docker", "podman", "gsutil"}
DATABASES = {"psql", "mysql", "mariadb", "sqlite3", "mongo", "mongosh", "clickhouse-client"}
REMOVES = re.compile(r"^(?:delete|destroy|terminate|remove|purge|prune|deregister|uninstall)(?:-[\w-]+)?$|^(?:rm|rmi|rb)$")
SQL = re.compile(r"\b(?:drop|truncate)\s+(?:table|database|schema|index|collection)\b|\bdelete\s+from\b"
                 r"|\.(?:drop|deleteMany|deleteOne|remove)\(", re.I)
CODE_REMOVES = re.compile(r"\b(?:rmtree|os\.remove|os\.unlink|os\.rmdir|os\.replace|os\.rename|shutil\.move|"
                          r"unlinkSync|rmSync|rmdirSync|renameSync|FileUtils\.rm\w*|File\.delete)\b"
                          r"|\.(?:unlink|rmdir)\(|(?:subprocess\.\w+|os\.system|execSync)\([^\n]*\brm\b")
ARGUMENT = r"(?:[^,()\n]|\((?:[^()\n]|\([^()\n]*\))*\))+"
CODE_WRITES = re.compile(rf"(?:\bopen\(\s*(?P<open>{ARGUMENT}),\s*(?:mode\s*=\s*)?[\"'][wx]|"
                         rf"\bwriteFileSync\(\s*(?P<node>{ARGUMENT}),|"
                         r"Path\(\s*(?P<path>[^()\n]*)\)\s*\.write_(?:text|bytes)\(|"
                         r"(?P<other>\.write_(?:text|bytes)\())")
CLOUD_CODE = re.compile(r"\b(?:delete|terminate|destroy|purge|deregister|remove)_\w+\s*\(")
TOOL_REMOVES = {"delete", "remove", "trash", "destroy", "drop", "purge", "terminate", "discard", "wipe", "send"}
TOOL_READS = {"get", "list", "search", "read", "describe", "find"}
REDIRECTS = {">", ">|", "&>"}
SEPARATORS = {";", "&", "&&", "||", "|", "|&", "(", ")", "\n", ";;"}


class Word(str):
    """One shell word, and the commands substituted into it."""
    inner = ()


HEREDOC = re.compile(r"<<-?[ \t]*\\?([\"']?)([\w.-]+)\1")


def closing(text, start):
    """The index of the bracket closing the one just before ``start``."""
    depth, quote, index = 1, "", start
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 1
        elif quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "<" and HEREDOC.match(text, index):
            match = HEREDOC.match(text, index)
            end = re.compile(rf"^[ \t]*{re.escape(match[2])}[ \t]*$", re.M).search(text, match.end())
            if not end:
                raise ValueError("unclosed here-document")
            index = end.end() - 1
        elif char in "()":
            depth += 1 if char == "(" else -1
            if not depth:
                return index
        index += 1
    raise ValueError("unclosed substitution")


def tokens(text):
    """Words and operators, the way a shell would cut them. Operators are plain strings."""
    result, word, inner, started, quote, index = [], [], [], False, "", 0
    heredocs = []

    def finish():
        nonlocal started
        if started:
            item = Word("".join(word))
            item.inner = tuple(inner)
            result.append(item)
        word.clear()
        inner.clear()
        started = False

    while index < len(text):
        char = text[index]
        if quote == "'":
            if char == "'":
                quote = ""
            else:
                word.append(char)
        elif char == "\\":
            if index + 1 < len(text) and text[index + 1] != "\n":
                word.append(text[index + 1])
                started = True
            index += 1
        elif char == "$" and text.startswith("$(", index):
            end = closing(text, index + 2)
            inner.append(text[index + 2:end])
            word.append("$()")
            started, index = True, end
        elif char == "`":
            end = text.index("`", index + 1)
            inner.append(text[index + 1:end])
            word.append("$()")
            started, index = True, end
        elif quote == '"':
            if char == '"':
                quote = ""
            else:
                word.append(char)
        elif char in "\"'":
            quote, started = char, True
        elif char in " \t\r":
            finish()
        elif char == "#" and not started:
            end = text.find("\n", index)
            index = (len(text) if end < 0 else end) - 1
        elif char == "<" and text.startswith("<<", index) and not text.startswith("<<<", index):
            finish()
            match = HEREDOC.match(text, index)
            if not match:
                raise ValueError("unreadable here-document")
            heredocs.append(match[2])
            result.append("<<")
            index = match.end() - 1
        elif char in ";&|<>()\n":
            if char in "<>" and started and "".join(word).isdigit():
                word.clear()  # The 2 of 2> names a stream.
                started = False
            finish()
            operator = next(op for op in (">>", "&>>", "&>", ">&", "<&", ">|", "&&", "||", "|&", ";;", "<<<", char)
                            if text.startswith(op, index))
            result.append(operator)
            index += len(operator) - 1
            if operator == "\n":
                for delimiter in heredocs:  # Their bodies follow this line.
                    body = []
                    while index + 1 < len(text):
                        end = text.find("\n", index + 1)
                        end = len(text) if end < 0 else end
                        line, index = text[index + 1:end], end
                        if line.strip() == delimiter:
                            break
                        body.append(line)
                    result.append(Body("\n".join(body)))
                heredocs.clear()
        else:
            word.append(char)
            started = True
        index += 1
    if quote:
        raise ValueError("unclosed quote")
    finish()
    return result


class Body(str):
    """The text of a here-document: data, unless what reads it runs it."""


class Shell:
    """Follows one command line far enough to say whether running it would destroy something."""

    def __init__(self, cwd, scratch=None):
        self.cwd = str(cwd or ".")
        self.scratch = os.path.join(os.path.realpath(scratch), "") if scratch else None
        self.variables = {}

    def path(self, word):
        """Where a word points, or FRESH or UNKNOWN."""
        text = str(word)
        made = getattr(word, "inner", ())
        if made and text.startswith("$()") and all(re.match(r"\s*mktemp\b", inner) for inner in made):
            text = FRESH + text[3:]
        for name, value in sorted(self.variables.items(), key=lambda item: -len(item[0])):
            text = re.sub(rf"\$(?:\{{{name}\}}|{name}(?!\w))", lambda _: value, text)
        if text.startswith(FRESH):
            return UNKNOWN if ".." in text else FRESH
        if text == "~" or text.startswith("~/"):
            text = os.path.expanduser(text)
        if "$" in text or "\0" in text or any(mark in text for mark in "*?["):
            return UNKNOWN
        if not os.path.isabs(text):
            if self.cwd in (FRESH, UNKNOWN):
                return self.cwd
            text = os.path.join(self.cwd, text)
        if self.scratch and os.path.realpath(text).startswith(self.scratch):
            return FRESH
        return text

    def overwrites(self, word):
        """Whether writing to this would lose something."""
        path = self.path(word)
        if path == FRESH or path.startswith("/dev/"):
            return False
        if path == UNKNOWN:
            return True
        try:
            return os.path.isfile(path) and os.path.getsize(path) > 0
        except OSError:
            return True

    def occupied(self, word):
        """Whether unpacking or copying a tree into this folder could land on something."""
        path = self.path(word)
        if path == FRESH:
            return False
        if path == UNKNOWN:
            return True
        try:
            return os.path.isfile(path) or (os.path.isdir(path) and bool(os.listdir(path)))
        except OSError:
            return True

    def apart(self, text, depth):
        """Follow a command that runs in its own shell: a cd or a variable there does not last."""
        before = self.cwd, dict(self.variables)
        try:
            return self.destroys(text, depth)
        finally:
            self.cwd, self.variables = before

    def destroys(self, text, depth=0):
        if depth > 6:
            return True
        command, redirects, bodies, piped, outside = [], [], [], False, []
        parts = tokens(text) + [";"]
        index = 0
        while index < len(parts):
            part = parts[index]
            if isinstance(part, Body):
                bodies.append(part)
            elif isinstance(part, Word):
                if any(self.apart(inner, depth + 1) for inner in part.inner):
                    return True
                command.append(part)
            elif part in REDIRECTS or part in {">>", "&>>", "<", "<<<", ">&", "<&"}:
                target = parts[index + 1] if index + 1 < len(parts) else Word("")
                index += 1
                if any(self.apart(inner, depth + 1) for inner in getattr(target, "inner", ())):
                    return True
                if part in REDIRECTS or (part == ">&" and not re.fullmatch(r"\d+|-", target)):
                    redirects.append(target)
            elif part in SEPARATORS:
                # The bodies of this line's here-documents come after it, so look ahead for them.
                if part == "\n":
                    while index + 1 < len(parts) and isinstance(parts[index + 1], Body):
                        index += 1
                        bodies.append(parts[index])
                if any(self.overwrites(target) for target in redirects):
                    return True
                if command and self.run(command, bodies, piped, depth):
                    return True
                command, redirects, bodies = [], [], []
                piped = part in {"|", "|&"}
                if part == "(":
                    outside.append(self.cwd)
                elif part == ")" and outside:
                    self.cwd = outside.pop()
            index += 1
        return False

    def assign(self, word):
        name, value = word.split("=", 1)
        if any(re.match(r"\s*mktemp\b", inner) for inner in word.inner) and value == "$()":
            self.variables[name] = FRESH
        elif "$" not in value:
            self.variables[name] = value
        else:
            self.variables.pop(name, None)

    def run(self, words, bodies, piped, depth):
        """One simple command."""
        words = list(words)
        while words:
            first = words[0]
            if re.match(r"[A-Za-z_]\w*\+?=", first):
                self.assign(words.pop(0))
            elif first in {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "time", "nohup",
                           "command", "builtin", "exec", "nice", "env", "stdbuf", "timeout", "xargs", "export"}:
                words.pop(0)
                while words and (words[0].startswith("-") or first == "timeout" and words[0][:1].isdigit()):
                    option = words.pop(0)
                    if first == "xargs" and option in {"-I", "-n", "-P", "-L", "-J"} and words:
                        words.pop(0)
            else:
                break
        if not words:
            return False
        name, args = os.path.basename(words[0]).lower(), words[1:]
        plain = [arg for arg in args if not arg.startswith("-")]
        flags = {arg for arg in args if arg.startswith("-")}
        short = "".join(flag[1:] for flag in flags if not flag.startswith("--"))

        def value(*names):
            for position, arg in enumerate(args):
                if arg in names and position + 1 < len(args):
                    return args[position + 1]
                for option in names:
                    if option.startswith("--") and arg.startswith(option + "="):
                        return arg.split("=", 1)[1]
            return None

        if name in {"cd", "pushd"}:
            self.cwd = self.path(plain[0]) if plain else os.path.expanduser("~")
            return False
        if name in {"rm", "rmdir", "unlink"} and plain and all(self.path(arg) == FRESH for arg in plain):
            return False  # Clearing up its own temporary files.
        if name in ALWAYS or name.startswith("mkfs"):
            return True
        if name == "kill":
            return "-0" not in args and "-l" not in args
        if name == "crontab":
            return "r" in short
        if name in {"docker", "docker-compose"} and "down" in plain and ("v" in short or "--volumes" in flags):
            return True
        if name == "gh" and (value("-X", "--method") or "").upper() == "DELETE":
            return True
        if name == "dd":
            return any(arg.startswith("of=") and self.overwrites(arg[3:]) for arg in args)
        if name == "diskutil":
            return any(re.match(r"(?i)erase|partition|secureErase", arg) for arg in plain)
        if name in SHELLS:
            if "c" in short and plain:
                return self.apart(plain[0], depth + 1)
            if any(self.apart(body, depth + 1) for body in bodies):
                return True
            return piped and not plain  # What is piped in cannot be read from here.
        if INTERPRETERS.match(name):
            if name == "perl" and "i" in short:
                return True
            code = [*bodies, value("-c", "-e", "--eval") or ""]
            return any(self.code_destroys(item) for item in code)
        if name == "git":
            return self.git(args)
        if name in {"cp", "ditto", "rsync", "install"}:
            return self.copy(name, args, plain, flags, short)
        if name == "ln":
            return ("f" in short or "--force" in flags) and bool(plain) and os.path.lexists(self.path(plain[-1]))
        if name == "tee":
            return "a" not in short and "--append" not in flags and any(self.overwrites(arg) for arg in plain)
        if name == "sed":
            if not ("i" in short or any(flag.startswith("--in-place") for flag in flags)):
                return False
            return not plain or self.path(plain[-1]) != FRESH
        if name == "sort":
            target = value("-o", "--output")
            return target is not None and self.overwrites(target)
        if name == "curl":
            if (value("-X", "--request") or "").upper() == "DELETE" or "-XDELETE" in args:
                return True
            target = value("-o", "--output")
            if target is not None and self.overwrites(target):
                return True
            remote = "--remote-name" in flags or any(re.fullmatch(r"-[a-zA-Z]*O[a-zA-Z]*", flag) for flag in flags)
            return remote and any(self.overwrites(url.rstrip("/").rsplit("/", 1)[-1]) for url in plain if "/" in url)
        if name == "wget":
            target = value("-O", "--output-document")
            return target not in (None, "-") and self.overwrites(target)
        if name == "tar":
            return self.tar(args, flags)
        if name == "unzip":
            if set(short) & set("lptvzn"):
                return False
            return self.occupied(value("-d") or ".")
        if name == "find":
            if "-delete" in args:
                return True
            for position, arg in enumerate(args):
                if arg in {"-exec", "-execdir", "-ok"}:
                    rest = args[position + 1:]
                    end = next((i for i, item in enumerate(rest) if item in {";", "+"}), len(rest))
                    if self.run(rest[:end], (), False, depth):
                        return True
            return False
        if name in CLOUD:
            if "--delete" in flags or (name == "terraform" and "apply" in plain):
                return True
            return any(REMOVES.match(arg) for arg in plain)
        if name in DATABASES:
            return any(SQL.search(item) for item in [*args, *bodies])
        if name in {"npm", "yarn", "pnpm"} and {"publish", "unpublish"} & set(plain[:1]):
            return True
        if name in {"make", "cargo", "gradle", "gradlew", "mvn", "npm", "yarn", "pnpm"}:
            return "clean" in plain
        return False

    def code_destroys(self, code):
        """Code given on the command line. A new file is fine; one that exists, or cannot be told, is not."""
        if CODE_REMOVES.search(code):
            return True
        for match in CODE_WRITES.finditer(code):
            target = next((match[group] for group in ("open", "node", "path") if match[group] is not None), "")
            literal = re.fullmatch(r"\s*[\"']([^\"'{}]*)[\"']\s*", target)
            if not literal or self.overwrites(literal[1]):
                return True
        return False

    def copy(self, name, args, plain, flags, short):
        if name == "rsync":
            if any(flag.startswith("--delete") or flag.startswith("--remove") for flag in flags):
                return True
            if "n" in short or "--dry-run" in flags:
                return False
        elif "n" in short or "--no-clobber" in flags:
            return False
        if len(plain) < 2:
            return False
        sources, target = plain[:-1], plain[-1]
        path = self.path(target)
        if path == FRESH:
            return False
        if path == UNKNOWN or ":" in target and name == "rsync":
            return True
        if not os.path.isdir(path):
            return self.overwrites(target)
        for source in sources:
            origin = self.path(source)
            if origin in (FRESH, UNKNOWN) or source.endswith("/") or name == "ditto":
                return self.occupied(target)
            if os.path.exists(os.path.join(path, os.path.basename(origin.rstrip("/")))):
                return True
        return False

    def tar(self, args, flags):
        mode = args[0].lstrip("-") if args and not args[0].startswith("--") else ""
        mode += "".join(flag[1:] for flag in flags if not flag.startswith("--"))
        archive = None
        for position, arg in enumerate(args):
            bundled = arg.startswith("-") and not arg.startswith("--") or position == 0
            if (arg == "--file" or bundled and arg.endswith("f")) and position + 1 < len(args):
                archive = args[position + 1]
        folder = "."
        for position, arg in enumerate(args):
            if arg in {"-C", "--directory"} and position + 1 < len(args):
                folder = args[position + 1]
        if "x" in mode or "--extract" in flags:
            if "O" in mode or "k" in mode or {"--to-stdout", "--keep-old-files"} & flags:
                return False
            return self.occupied(folder)
        if ("c" in mode or "--create" in flags) and archive not in (None, "-"):
            return self.overwrites(archive)
        return False

    def git(self, args):
        args = list(args)
        folder = self.cwd
        while args and args[0].startswith("-"):
            option = args.pop(0)
            if option in {"-C", "-c", "--git-dir", "--work-tree", "--namespace"} and args:
                value = args.pop(0)
                if option == "-C":
                    folder = self.path(value)
        if not args:
            return False
        verb, rest = args[0], args[1:]
        flags = {arg for arg in rest if arg.startswith("-")}
        short = "".join(flag[1:] for flag in flags if not flag.startswith("--"))
        plain = [arg for arg in rest if not arg.startswith("-")]
        if verb in {"rebase", "filter-branch", "filter-repo", "update-ref", "mv"}:
            return True
        if verb == "rm":
            return "--cached" not in flags and "n" not in short
        if verb == "reset":
            if {"--hard", "--merge", "--keep"} & flags:
                return True
            revisions = rest[:rest.index("--")] if "--" in rest else rest
            revisions = [item for item in revisions if not item.startswith("-")]
            # Moving the branch rewrites history; taking files out of the next commit does not.
            return bool(revisions) and revisions[0] != "HEAD" and (
                folder in (FRESH, UNKNOWN) or not os.path.exists(os.path.join(folder, revisions[0])))
        if verb == "restore":
            return not ({"--staged", "-S"} & flags) or bool({"--worktree", "-W"} & flags)
        if verb in {"checkout", "switch"}:
            if {"--force", "--discard-changes", "--ours", "--theirs", "--patch", "--force-create"} & flags \
                    or set(short) & set("fpBC"):
                return True
            if verb == "switch" or set(short) & set("b"):
                return False
            if "--" in rest or "." in plain:
                return True
            # Git itself refuses to switch branches over your changes; naming files throws changes away.
            return len(plain) > 1 or bool(plain) and (
                folder in (FRESH, UNKNOWN) or os.path.exists(os.path.join(folder, plain[0])))
        if verb == "commit":
            return "--amend" in flags
        if verb == "push":
            return bool({"--force", "--delete", "--mirror", "--prune"} & flags or set(short) & set("fd")
                        or any(flag.startswith("--force") for flag in flags)
                        or any(item.startswith(("+", ":")) for item in plain))
        if verb == "clean":
            return ("f" in short or "--force" in flags) and not ("n" in short or "--dry-run" in flags)
        if verb in {"branch", "tag"}:
            return bool(set(short) & set("dDfM") or {"--delete", "--force"} & flags)
        first = plain[0] if plain else ""
        if verb == "stash":
            return first in {"drop", "clear"}
        if verb == "reflog":
            return first in {"expire", "delete"}
        if verb == "gc":
            return any(flag.startswith("--prune") for flag in flags)
        if verb == "worktree":
            return first == "remove"
        if verb == "remote":
            return first in {"remove", "rm"}
        if verb == "pull":
            return "--rebase" in flags or "r" in short
        return False


def destroys(tool, arguments, cwd=None, scratch=None):
    """Whether this call deletes, overwrites or rewrites something, as far as can be told from it."""
    arguments = arguments if isinstance(arguments, dict) else {}
    if tool in {"Bash", "PowerShell"}:
        command = str(arguments.get("command", ""))
        try:
            return Shell(cwd, scratch).destroys(command)
        except Exception:  # Something it cannot follow: fall back to the wider net used for voice.
            return consent.destructive("Run a command", command)
    if tool == "Write":
        return Shell(cwd, scratch).overwrites(str(arguments.get("file_path") or UNKNOWN))
    if tool.startswith("mcp__") and not tool.startswith("mcp__jarvis__"):
        words = re.sub(r"([a-z])([A-Z])", r"\1 \2", tool.split("__", 2)[-1]).lower()
        words = re.split(r"[^a-z]+", words)
        if TOOL_REMOVES & set(words) and words[0] not in TOOL_READS:
            return True
        return any(CLOUD_CODE.search(str(arguments.get(field, ""))) for field in ("code", "command", "script"))
    return False


def settings():
    """For ``claude --settings``: added to your own hooks, for the one process Jarvis starts."""
    command = f"{shlex.quote(sys.executable)} -I {shlex.quote(str(Path(__file__).resolve()))}"
    hook = {"type": "command", "command": command, "timeout": 20, "onFailure": "block"}
    return json.dumps({"hooks": {"PreToolUse": [{"matcher": MATCHER, "hooks": [hook]}]}})


def main():
    call = json.load(sys.stdin)
    if destroys(call.get("tool_name", ""), call.get("tool_input"), call.get("cwd"), call.get("scratchpad_dir")):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": REASON}}))


if __name__ == "__main__":
    main()
