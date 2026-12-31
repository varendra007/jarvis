"""The one extra question Claude Code is made to ask: "this destroys something, may I?"

Claude Code runs this before a tool (a PreToolUse hook). For what deletes, overwrites or rewrites, it answers
"ask", which sends the call to Jarvis even in auto mode, where it is approved in writing. For everything else
it says nothing, so the permission mode decides as before.

Ordinary writing and editing of files is let through (see writing.py), a script that edits included: Python
given on the command line is parsed, and asks for what it removes, empties or writes over among protected
files. It reads the command, so it has limits: what a script file or program does inside itself is not seen.
Where a shell command cannot say whether something would be lost, it asks.
"""

import ast
import glob
import json
import os
import re
import shlex
import sys
import tempfile
from functools import partial
from pathlib import Path

if __package__ in (None, ""):  # Run as a script by Claude Code. Import from Jarvis, never from the project.
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from jarvis import consent, reading, writing  # noqa: E402
from jarvis.shellwords import Body, Word, tokens  # noqa: E402

REASON = "Jarvis: this can destroy work."
MATCHER = "Bash|PowerShell|Write|Edit|mcp__.*"
# The phone's pairing and Jarvis's settings decide who may answer for you, and the server list which programs run
# and what may be done with them, so changing those is asked about like anything destructive.
PAIRING = re.compile(r"\.jarvis/+(?:(?:phone(?:-device)?|config|mcp)\.json|mcp/|browser-host|browser\.sock)"
                     r"|NativeMessagingHosts/+local\.jarvis")

# The website's buttons answer approvals, and its record of which browsers may press them says who. An agent reaching
# for either is put to you like anything destructive.
BUTTONS = re.compile(r"(?:127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\]):47623/+api/+(?:act|unlock)|\.jarvis/+board-sessions")

# Asking the Keychain, or Jarvis's helper, for the keys of connected services.
KEYCHAIN = re.compile(r"\bsecurity\s+(?:-\w+\s+)*(?:find-(?:generic|internet)-password|dump-keychain|export)\b"
                      r"|\bsecurity\s+-i\b|jarvis-services|credentials(?:\.py)?[\"']?\s+(?:header|run)\b")

FRESH = "\0fresh"  # Stands for a folder or file made by mktemp in this command: nothing of yours is in it.
UNKNOWN = "\0unknown"  # A path that cannot be worked out from the command.

ALWAYS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "truncate", "shutdown", "reboot", "eval", "remove-item"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
INTERPRETERS = re.compile(r"^(?:python[\d.]*|node|ruby|perl|deno|bun)$")
CLOUD = {"kubectl", "helm", "terraform", "aws", "gcloud", "az", "gh", "docker", "podman", "gsutil"}
DATABASES = {"psql", "mysql", "mariadb", "sqlite3", "mongo", "mongosh", "clickhouse-client"}
REMOVES = re.compile(r"^(?:delete|destroy|terminate|remove|purge|prune|deregister|uninstall)(?:-[\w-]+)?$|^(?:rm|rmi|rb)$")
PERL_IN_PLACE = re.compile(consent.PERL_IN_PLACE)
# What a substitution must not hold to be plain text: anything Perl would run while working it out.
PERL_RUNS = re.compile(r"\(\?\??\{|[$@]\{|\$\w*(?:\[|\{|->)|@\w+[\[{]|@\[")
SUBSTITUTION = r"s(?P<mark>[^\w\s\\])(?P<from>(?:\\.|(?!(?P=mark))[^\\\n])*)(?P=mark)" \
               r"(?P<to>(?:\\.|(?!(?P=mark))[^\\])*)(?P=mark)"
ADDRESS = r"(?:\d+|\$|/(?:\\.|[^/\\\n])*/)"
EVERY_LINE = {".*", "^.*", ".*$", "^.*$", ".+", "^.+$"}
SQL = re.compile(r"\b(?:drop|truncate)\s+(?:table|database|schema|index|collection)\b|\bdelete\s+from\b"
                 r"|\.(?:drop|deleteMany|deleteOne|remove)\(", re.I)
CODE_REMOVES = re.compile(r"\b(?:rmtree|os\.remove|os\.unlink|os\.rmdir|os\.replace|os\.rename|shutil\.move|"
                          r"unlinkSync|rmSync|rmdirSync|renameSync|FileUtils\.rm\w*|File\.delete)\b"
                          r"|\.(?:unlink|rmdir)\(|(?:subprocess\.\w+|os\.system|execSync)\([^\n]*\brm\b")
ARGUMENT = r"(?:[^,()\n]|\((?:[^()\n]|\([^()\n]*\))*\))+"
CODE_WRITES = re.compile(rf"(?:\bopen\(\s*(?P<open>{ARGUMENT}),\s*(?:mode\s*=\s*)?[\"'][wx]|"
                         rf"\bwriteFileSync\(\s*(?P<node>{ARGUMENT}),|"
                         r"Path\(\s*(?P<path>[^()\n]*)\)\s*\.write_(?:text|bytes)\(|"
                         r"(?<![\w.\])])(?P<name>[A-Za-z_]\w*)\.write_(?:text|bytes)\(|"
                         r"(?P<other>\.write_(?:text|bytes)\())")
CLOUD_CODE = re.compile(r"\b(?:delete|terminate|destroy|purge|deregister|remove)_\w+\s*\(")
TOOL_REMOVES = {"delete", "remove", "trash", "destroy", "drop", "purge", "terminate", "discard", "wipe"}
TOOL_READS = {"get", "list", "search", "read", "describe", "find", "fetch", "view", "show"}
REDIRECTS = {">", ">|", "&>"}
SEPARATORS = {";", "&", "&&", "||", "|", "|&", "(", ")", "\n", ";;"}


class Shell:
    """Follows one command line far enough to say whether running it would destroy something."""

    def __init__(self, cwd, scratch=None):
        self.cwd = str(cwd or ".")
        self.project = self.cwd  # Where the agent works, wherever the command then goes.
        self.scratch = os.path.join(os.path.realpath(scratch), "") if scratch else None
        self.variables = {}

    def path(self, word):
        """Where a word points, or FRESH or UNKNOWN."""
        text = str(word)
        made = getattr(word, "inner", ())
        if made and text.startswith("$()") and all(re.match(r"\s*mktemp\b", inner) for inner in made):
            text = FRESH + text[3:]
        known = {"HOME": os.path.expanduser("~"), "PWD": self.cwd, "TMPDIR": tempfile.gettempdir(),
                 **self.variables}
        text = re.sub(r"\$\{TMPDIR:?-[^}$]*\}", lambda _: known["TMPDIR"], text)
        for name, value in sorted(known.items(), key=lambda item: -len(item[0])):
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

    def disposable(self, word):
        """Whether deleting this loses nothing: made by this command, or a temporary file outside the project."""
        path = self.path(word)
        if path == FRESH:
            return True
        if path == UNKNOWN or os.path.realpath(path) in writing.temporary():
            return False
        return writing.passing(path, self.project)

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

    def clobbers(self, word, authored=False):
        """Whether redirecting into this loses something. ``authored``: the text is spelled out in the command,
        so it is a file being written, not one file being replaced by whatever a program happens to print."""
        if not self.overwrites(word):
            return False
        path = self.path(word)
        if path == UNKNOWN or not writing.ordinary(path, self.project):
            return True
        if path.lower().endswith((".log", ".out", ".err")) or writing.passing(path, self.project):
            return False
        return not authored or writing.loses(path, "text")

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
        given, authored = [], False  # Here-strings, and whether the command before this one spelled out its text.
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
                elif part == "<<<":
                    given.append(target)
                elif part == "<":
                    given.append(Word(""))  # Read from a file, so not spelled out here.
            elif part in SEPARATORS:
                # The bodies of this line's here-documents come after it, so look ahead for them.
                if part == "\n":
                    while index + 1 < len(parts) and isinstance(parts[index + 1], Body):
                        index += 1
                        bodies.append(parts[index])
                authored = spelled_out(command, bodies, given, authored and piped)
                if any(self.clobbers(target, authored) for target in redirects):
                    return True
                if command and self.run(command, bodies, piped, depth, authored):
                    return True
                command, redirects, bodies, given = [], [], [], []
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
            self.variables[name] = UNKNOWN  # Not the HOME or PWD it was before, either.

    def run(self, words, bodies, piped, depth, authored=False):
        """One simple command."""
        words = list(words)
        while words:
            first = words[0]
            if first == "command" and words[1:2] in (["-v"], ["-V"]):
                return False  # It only says where something is.
            if re.match(r"[A-Za-z_]\w*\+?=", first):
                self.assign(words.pop(0))
            elif first in {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "time", "nohup",
                           "command", "builtin", "exec", "nice", "env", "stdbuf", "timeout", "xargs", "export",
                           "sudo", "doas"}:
                words.pop(0)
                while words and (words[0].startswith("-") or first == "timeout" and words[0][:1].isdigit()):
                    option = words.pop(0)
                    if words and option in {"xargs": {"-I", "-n", "-P", "-L", "-J"}, "doas": {"-u", "-C"},
                                            "sudo": {"-u", "-g", "-h", "-p", "-C", "-U", "-D", "-R", "-T"}}.get(first, ()):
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
        if name in {"rm", "rmdir", "unlink"} and plain and all(self.disposable(arg) for arg in plain):
            return False  # Clearing up its own temporary files.
        if name in ALWAYS or name.startswith("mkfs"):
            return True
        if name == "mv":
            return self.moves_away(args, plain, flags, short)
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
            if name == "perl" and any(PERL_IN_PLACE.match(flag) for flag in flags):
                return not self.perl_edits(args)
            code = [*bodies, value("-c", "-e", "--eval") or ""]
            check = partial(self.python_destroys, depth=depth) if name.startswith("python") \
                else self.code_destroys
            return any(check(str(item)) for item in code)
        if name == "git":
            return self.git(args)
        if name in {"cp", "ditto", "rsync", "install"}:
            return self.copy(name, args, plain, flags, short)
        if name == "ln":
            return ("f" in short or "--force" in flags) and bool(plain) and os.path.lexists(self.path(plain[-1]))
        if name == "tee":
            return "a" not in short and "--append" not in flags and any(self.clobbers(arg, authored) for arg in plain)
        if name == "sed":
            if not ("i" in short or any(flag.startswith("--in-place") for flag in flags)):
                return False
            return not self.sed_edits(args)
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
            if reading.cloud_verb_reads(name, args):
                return False
            return any(REMOVES.match(arg) for arg in plain)
        if name in DATABASES:
            return any(SQL.search(item) for item in [*args, *bodies])
        if name in {"npm", "yarn", "pnpm"} and "unpublish" in plain[:1]:
            return True
        if name in {"make", "cargo", "gradle", "gradlew", "mvn", "npm", "yarn", "pnpm"}:
            return "clean" in plain
        return False

    def editable(self, words):
        """Whether changing each of these files where it is counts as ordinary editing."""
        files = []
        for word in words:
            if "{}" in word:
                return False  # Whatever find or xargs puts there.
            if any(mark in word for mark in "*?[") and "$" not in word and self.cwd not in (FRESH, UNKNOWN):
                files += glob.glob(os.path.join(self.cwd, os.path.expanduser(word))) or [word]
            else:
                files.append(word)
        for word in files:
            path = self.path(word)
            if path == FRESH:
                continue
            if path == UNKNOWN or not writing.ordinary(path, self.project):
                return False
            if os.path.isfile(path) and os.path.getsize(path) and writing.binary(path):
                return False
        return bool(files)

    def sed_edits(self, args):
        """``sed -i`` doing plain substitutions, or dropping the lines it names, on ordinary files."""
        scripts, files, spelled = [], [], False
        rest = list(args)
        while rest:
            arg = rest.pop(0)
            if arg == "-e" and rest:
                scripts.append(rest.pop(0))
                spelled = True
            elif re.fullmatch(r"-[Er]*i", arg):
                if rest and rest[0] == "":
                    rest.pop(0)  # The empty backup suffix macOS wants.
            elif re.fullmatch(r"-[Er]*i\.\w+|--in-place(?:=.*)?|-[Ers]+|--regexp-extended", arg):
                continue
            elif arg.startswith("-"):
                return False  # -n would keep only what is printed, and -f hides the script.
            elif not spelled and not scripts:
                scripts.append(arg)
            else:
                files.append(arg)
        return bool(scripts) and all(plain_sed(script) for script in scripts) and self.editable(files)

    def perl_edits(self, args):
        """``perl -pi`` doing plain substitutions on ordinary files."""
        scripts, files, printing = [], [], False
        rest = list(args)
        while rest:
            arg = rest.pop(0)
            if re.fullmatch(r"-(?:[lpw0-9]*i(?:\.\w+)?|[lpw0-9]*)e?", arg):
                switches = arg.split(".")[0]
                printing = printing or "p" in switches
                if arg.endswith("e") and "." not in arg:
                    if not rest:
                        return False
                    scripts.append(rest.pop(0))
            elif arg.startswith("-"):
                return False
            else:
                files.append(arg)
        return printing and bool(scripts) and all(plain_perl(script) for script in scripts) and self.editable(files)

    def code_destroys(self, code):
        """Code given on the command line. Writing text to an ordinary file is fine; removing or emptying one,
        or writing somewhere that cannot be told, is not."""
        if CODE_REMOVES.search(code):
            return True
        for match in CODE_WRITES.finditer(code):
            target = next((match[group] for group in ("open", "node", "path", "name") if match[group] is not None), "")
            path = named(target, code)
            if path is None or self.clobbers(path, authored=not empties(code)):
                return True
        return False

    def python_destroys(self, code, depth=0):
        """Python given on the command line, read as code so that words inside its strings count for nothing."""
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError):
            return self.code_destroys(code)
        script = Script(tree)
        for call in script.calls:
            name = script.name(call.func)
            if name in PY_REMOVES or name.rpartition(".")[2] in {"unlink", "rmdir"} and "." in name:
                return True
            if name.startswith("subprocess.") or name in {"os.system", "os.popen"}:
                command = spelled_command(call)
                if command and self.apart(command, depth + 1):
                    return True
        empty = script.writes_nothing()
        for targets in script.written():
            if targets is None:  # Where it writes is worked out as it runs.
                if empty or script.names_something_protected():
                    return True
            elif any(self.clobbers(Word(target), authored=not empty) for target in targets):
                return True
        return False

    def moves_away(self, args, plain, flags, short):
        """Moving loses something when it lands on a file, or puts things where they are thrown away."""
        folder = next((args[position + 1] for position, arg in enumerate(args[:-1]) if arg == "-t"), None)
        sources, target = (plain, folder) if folder else (plain[:-1], plain[-1] if plain else "")
        path = self.path(target)
        if path not in (FRESH, UNKNOWN) and (path.startswith("/dev/") or "/.Trash" in path):
            return True
        if (path == FRESH or path != UNKNOWN and writing.passing(path, self.project)) \
                and not all(self.disposable(source) for source in sources):
            return True
        return self.copy("mv", args, [*[item for item in sources if item != folder], target], flags, short)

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
        if verb in {"filter-branch", "filter-repo", "update-ref"}:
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
        return False


PY_REMOVES = {"os.remove", "os.unlink", "os.rmdir", "os.removedirs", "os.replace", "os.rename", "os.renames",
              "os.truncate", "shutil.rmtree", "shutil.move"}


class Script:
    """What a piece of Python calls, and which files it writes."""

    def __init__(self, tree):
        nodes = list(ast.walk(tree))
        self.calls = [node for node in nodes if isinstance(node, ast.Call)]
        self.strings = [node.value for node in nodes if isinstance(node, ast.Constant) and isinstance(node.value, str)]
        self.imported = {}
        for node in nodes:
            if isinstance(node, ast.ImportFrom):
                self.imported.update({item.asname or item.name: f"{node.module}.{item.name}" for item in node.names})
            elif isinstance(node, ast.Import):
                self.imported.update({item.asname: item.name for item in node.names if item.asname})
        # Every value a name is given; None for one that cannot be read off the page.
        self.values = {}
        plain = set()
        for node in nodes:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        plain.add(target)
                        self.values.setdefault(target.id, []).append(self.literal(node.value))
        for node in nodes:
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node not in plain:
                self.values.setdefault(node.id, []).append(None)
            elif isinstance(node, ast.arg):
                self.values.setdefault(node.arg, []).append(None)

    def name(self, node):
        """``os.remove`` for the thing called, going by the imports; "?" where it starts from an expression."""
        if isinstance(node, ast.Name):
            return self.imported.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            return f"{self.name(node.value)}.{node.attr}"
        return "?"

    def literal(self, node):
        if isinstance(node, ast.Call) and self.name(node.func) in {"Path", "pathlib.Path"} and len(node.args) == 1:
            node = node.args[0]
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    def target(self, node):
        """The files this expression can name, or None."""
        found = self.values.get(node.id) if isinstance(node, ast.Name) else [self.literal(node)]
        return found if found and None not in found else None

    def written(self):
        """For each place the code writes a whole file: the files it can be, or None when unclear."""
        for call in self.calls:
            if isinstance(call.func, ast.Attribute) and call.func.attr in {"write_text", "write_bytes"}:
                yield self.target(call.func.value)
            elif self.name(call.func) in {"open", "io.open"} and call.args:
                mode = call.args[1] if len(call.args) > 1 else \
                    next((word.value for word in call.keywords if word.arg == "mode"), None)
                if isinstance(mode, ast.Constant) and str(mode.value)[:1] in {"w", "x"}:
                    yield self.target(call.args[0])

    def writes_nothing(self):
        """Whether whatever it opens for writing is left empty."""
        wrote = False
        for call in self.calls:
            method = self.name(call.func).rpartition(".")[2]
            if method in {"write", "write_text", "write_bytes"} and len(call.args) == 1 \
                    and isinstance(call.args[0], ast.Constant) and call.args[0].value in ("", b""):
                return True
            wrote = wrote or method in {"write", "writelines", "write_text", "write_bytes", "dump"} \
                or any(word.arg == "file" for word in call.keywords)
        return not wrote

    def names_something_protected(self):
        for text in self.strings:
            if len(text) > 200 or any(mark.isspace() for mark in text):
                continue
            parts = [part for part in text.split("/") if part]
            if parts and (writing.SECRET_NAMES.fullmatch(parts[-1])
                          or any(part in writing.SECRET_FOLDERS for part in parts)):
                return True
        return False


def spelled_command(call):
    """The shell command a subprocess call is given, as far as it is written out."""
    first = call.args[0] if call.args else None
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    if isinstance(first, (ast.List, ast.Tuple)) and first.elts and isinstance(first.elts[0], ast.Constant):
        return shlex.join(str(item.value) if isinstance(item, ast.Constant) else "$X" for item in first.elts)
    return ""


def spelled_out(command, bodies, given, fed):
    """Whether what this command writes out is text written into the command itself."""
    words = list(command)
    while words and (words[0] in {"then", "else", "do", "{", "!", "time", "command", "builtin"}
                     or re.match(r"[A-Za-z_]\w*\+?=", words[0])):
        words.pop(0)
    if not words:
        return False
    name, args = os.path.basename(words[0]), words[1:]
    plain = [arg for arg in args if not arg.startswith("-")]
    if name in {"echo", "printf"}:
        return not any(arg.inner for arg in args) and any(worded(arg) for arg in plain)
    if name in {"cat", "tee"} and (name == "tee" or not plain):
        texts = [*bodies, *given]
        return all(worded(text) for text in texts) if texts else fed
    return False


def worded(text):
    """Whether something is left of this once variables, substitutions and line breaks are taken out."""
    text = re.sub(r"\$\([^)]*\)|`[^`]*`|\$\{[^}]*\}|\$\w+|\\[nrt]|%[-\d.]*[a-z]", "", str(text))
    return bool(text.strip())


def plain_sed(script):
    """Substitutions that write no other file and run nothing, or deleting only the lines named."""
    command = re.compile(rf"\s*(?:(?P<address>{ADDRESS}(?:,{ADDRESS})?)\s*)?"
                         rf"(?:{SUBSTITUTION}(?P<flags>[gpiI0-9]*)|(?P<delete>d))\s*(?:;|\n|$)")
    position = 0
    while position < len(script):
        found = command.match(script, position)
        if not found:
            return False
        address = found["address"]
        if found["delete"]:
            if address in (None, "1,$", "/.*/", "/^/", "/$/"):
                return False  # That is the whole file.
        elif not address and found["from"] in EVERY_LINE and not found["to"]:
            return False
        position = found.end()
    return position > 0


def plain_perl(script):
    command = re.compile(rf"\s*{SUBSTITUTION}(?P<flags>[gimsx]*)\s*(?:;|$)")
    position = 0
    while position < len(script):
        found = command.match(script, position)
        if not found or PERL_RUNS.search(found[0]) or (found["from"] in EVERY_LINE and not found["to"]):
            return False
        position = found.end()
    return position > 0


def named(target, code):
    """The file that code writes to: a string, or a name given one string and nothing else. None if unclear."""
    string = r"[\"']([^\"'{}]*)[\"']"
    literal = re.fullmatch(rf"\s*{string}\s*", target)
    if literal:
        return literal[1]
    name = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*", target)
    if not name:
        return None
    name = name[1]
    given = re.findall(rf"(?<![\w.]){name}\s*(?:[-+*/%|&^]?=(?!=)|in\b|,\s*\w+\s*=(?!=))", code)
    value = re.findall(rf"(?m)(?:^|;)[ \t]*(?:(?:const|let|var)[ \t]+)?{name}[ \t]*=[ \t]*(?:(?:pathlib\.)?Path\()?"
                       rf"{string}\)?(?=[ \t]*(?:;|$))", code)
    return value[0] if len(given) == 1 and len(value) == 1 else None


def empties(code):
    """Whether code that opens a file for writing puts nothing in it."""
    if re.search(r"(?:\.write(?:_text|_bytes)?\(|writeFileSync\([^,\n]*,)\s*(?:b?\"\"|b?''|``)\s*[,)]", code):
        return True
    return not re.search(r"\.write(?:lines|_text|_bytes)?\(|writeFileSync\(|\bdump\(|\bfile\s*=", code)


def destroys(tool, arguments, cwd=None, scratch=None):
    """Whether this call deletes, overwrites or rewrites something, as far as can be told from it."""
    arguments = arguments if isinstance(arguments, dict) else {}
    if tool in {"Bash", "PowerShell"}:
        command = str(arguments.get("command", ""))
        if BUTTONS.search(command) or KEYCHAIN.search(command):
            return True
        if tool == "Bash" and reading.read_only(command, cwd):
            return False
        if PAIRING.search(command):
            return True
        try:
            return Shell(cwd, scratch).destroys(command)
        except Exception:  # Something it cannot follow: fall back to the wider net used for voice.
            return consent.destructive("Run a command", command)
    if tool in {"Write", "Edit"} and (PAIRING.search(str(arguments.get("file_path", "")))
                                      or BUTTONS.search(str(arguments.get("file_path", "")))):
        return True
    if tool in {"Edit", "MultiEdit"}:
        path = str(arguments.get("file_path") or "")
        try:
            return bool(path) and writing.emptied(
                os.path.join(Shell(cwd, scratch).cwd, os.path.expanduser(path)), arguments)
        except (TypeError, AttributeError):  # Edits in a shape that cannot be followed.
            return True
    if tool == "Write":
        path, shell = str(arguments.get("file_path") or ""), Shell(cwd, scratch)
        if not path:
            return True
        path = os.path.join(shell.cwd, os.path.expanduser(path))  # Taken as it is: no shell reads it.
        if shell.scratch and os.path.realpath(path).startswith(shell.scratch):
            return False
        return writing.loses(path, arguments.get("content"))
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
