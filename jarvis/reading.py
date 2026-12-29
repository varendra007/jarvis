"""What is clearly only reading, and so needs nobody's approval.

This is a list of what may pass, not of what may not: anything it does not recognise is asked about as before.
"Only reading" means nothing is written, deleted or run besides the reader itself, nothing secret is printed,
and nothing goes out except the question to a service you already use (your cluster, cloud account or GitHub)
or a plain web address.

A yes to a Codex command runs it outside Codex's sandbox, where a file the agent wrote earlier must not be able
to change what runs. ``outside`` marks that case: no Git, whose settings in a folder can name programs.
"""

import os
import re
import shutil
from urllib.parse import urlsplit

from .shellwords import Body, Word, tokens

SECRET = re.compile(r"secret|token|password|passwd|credential|decrypt|connection-string|(?:^|[-_ ])keys?(?:$|[-_ ])",
                    re.I)

# Readers of local files and of this Mac. None can write or run anything, except by the options below.
PLAIN = {"ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "find", "stat", "file", "du", "df",
         "pwd", "echo", "printf", "which", "type", "date", "whoami", "id", "uname", "hostname", "basename",
         "dirname", "realpath", "readlink", "sort", "uniq", "cut", "tr", "column", "comm", "diff", "cmp", "nl",
         "tac", "rev", "fold", "expand", "od", "xxd", "hexdump", "strings", "shasum", "sha256sum", "md5", "jq",
         "yq", "tree", "ps", "pgrep", "sw_vers", "uptime", "true", "false", "test", "[", "sleep", "seq", "cd",
         "sed", "awk", "base64", "lsof", "mdfind", "mdls", "system_profiler", "otool"}
# Safe whatever file names they are handed, even ones that look like options: none has an option that writes or
# runs. Only these may be fed by xargs or given wildcards.
FROM_PIPE = {"cat", "wc", "grep", "egrep", "fgrep", "head", "tail", "ls", "stat", "du"}
NOT_WITH = {  # Short options may be bundled, as in -ro.
    "rg": r"--pre|--pre-glob|--hostname-bin",
    "find": r"-exec|-execdir|-ok|-okdir|-delete|-fprint0?|-fprintf|-fls",
    "sort": r"-[a-zA-Z]*o.*|--output|--compress-program",
    "xxd": r"-[a-zA-Z]*r.*",
    "yq": r"-[a-zA-Z]*[is].*|--inplace|--in-place|--split-exp|--from-file",
    "tree": r"-[a-zA-Z]*o.*",
    "file": r"-[a-zA-Z]*C.*|--compile",
    "date": r"-[a-zA-Z]*s.*|--set",
    "base64": r"-[a-zA-Z]*o.*|--output",
    "ps": r"-[a-zA-Z]*E.*",
    "jq": r"-[a-zA-Z]*f|--from-file",
    "lsof": r"-[abClnNOPRtUvVwX]*D.*",  # It can write a device cache.
    "mdls": r"-plist",
}
# Asking one of these which version it is runs nothing else.
VERSIONED = {"python", "python3", "node", "ruby", "swift", "java", "docker", "git", "make", "terraform", "aws",
             "gcloud", "kubectl", "helm", "brew", "pip", "pip3", "gh", "curl", "jq", "rg"}
BREW = {"list", "ls", "info", "deps", "--prefix", "--cellar"}
BREW_FLAGS = {"--versions", "--formula", "--cask", "--json", "--installed", "--tree", "-1", "-l"}
PIP_FLAGS = {"--format", "-v", "--verbose", "--not-required", "-l", "--local", "--user", "--all", "-f", "--files"}
WRAPPERS = {"time", "nice", "nohup", "command", "timeout"}
ENVIRONMENT = {"AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "CLOUDSDK_CORE_PROJECT", "LC_ALL", "LANG",
               "NO_COLOR"}
PAGERS = {"AWS_PAGER", "PAGER", "GIT_PAGER", "GH_PAGER"}  # Only to switch paging off.

KUBECTL = {"get", "describe", "logs", "top", "explain", "api-resources", "api-versions", "version", "events",
           "cluster-info"}
KUBECTL_FLAGS = {"-n", "--namespace", "-A", "--all-namespaces", "-o", "--output", "-l", "--selector",
                 "--field-selector", "--context", "-c", "--container", "--tail", "--since", "--previous", "-p",
                 "--timestamps", "--show-labels", "--sort-by", "--no-headers", "--all-containers", "--prefix",
                 "--types", "--for", "--recursive", "--client", "--containers", "--show-events", "-w", "--watch"}
HELM = {"list", "ls", "status", "history", "search", "version"}
HELM_FLAGS = {"-n", "--namespace", "-A", "--all-namespaces", "-o", "--output", "--kube-context", "--revision",
              "--max", "-a", "--all", "-q", "--short", "--filter", "-l"}
DOCKER = {("ps",), ("images",), ("logs",), ("inspect",), ("version",), ("info",), ("top",), ("port",),
          ("history",), ("image", "ls"), ("image", "inspect"), ("container", "ls"), ("container", "inspect"),
          ("volume", "ls"), ("volume", "inspect"), ("network", "ls"), ("network", "inspect")}
GH = {"pr": {"view", "list", "diff", "status", "checks"}, "issue": {"view", "list", "status"},
      "run": {"view", "list"}, "repo": {"view", "list"}, "release": {"view", "list"},
      "workflow": {"view", "list"}, "label": {"list"}}
GH_NOT = r"-w|--web|-f.*|-F.*|--field|--raw-field|--input|--hostname|-H|--header|--show-token"
CLOUD_READS = {"list", "describe", "show", "get-value", "get-iam-policy"}
CLOUD_WRITES = {"create", "delete", "update", "set", "add", "remove", "deploy", "apply", "start", "stop", "reset",
                "ssh", "scp", "cp", "mv", "rm", "import", "export", "enable", "disable", "run", "submit", "call",
                "publish", "patch", "replace", "attach", "detach", "resize", "restart", "rollback", "promote",
                "sign", "login", "logout", "revoke", "activate", "rest", "invoke", "upload", "download"}
CLOUD_NOT = r"--flags-file|--api-endpoint.*|--impersonate-service-account|--access-token-file|--configuration"
AWS_TO_FILE = {"get-object", "get-object-torrent", "get-export", "get-sdk", "get-job-output"}
AWS_NOT = r"--endpoint-url|--ca-bundle|--no-verify-ssl|--cli-input-json|--cli-input-yaml|--debug|--with-decryption"
GIT = {"status", "log", "diff", "show", "blame", "shortlog", "rev-parse", "ls-files", "ls-tree", "cat-file",
       "rev-list", "describe", "grep", "branch", "tag", "remote", "stash", "worktree", "config", "reflog"}
GIT_NOT = r"--output|--ext-diff|--textconv|-[a-zA-Z]*O.*|--open-files-in-pager|--upload-pack|--exec"
CURL_ALONE = {"-s", "-S", "-f", "-L", "-I", "-i", "-v", "-k", "--silent", "--show-error", "--fail", "--location",
              "--head", "--include", "--verbose", "--compressed"}
CURL_WITH_VALUE = {"-m", "--max-time", "--connect-timeout", "-w", "--write-out", "-o", "--output", "--retry"}


def web_address(url):
    """A web page asked for by a plain address. A query string is the usual way to carry something out."""
    parts = urlsplit(url)
    return (parts.scheme in {"http", "https"} and bool(parts.hostname) and not parts.username and not parts.query
            and not parts.fragment and not parts.hostname.startswith("169.254.") and not set("[]{}$\\ ") & set(url))


def mcp(tool):
    """A connected tool that only looks something up, going by its name."""
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", tool.split("__", 2)[-1]).lower()
    words = [word for word in re.split(r"[^a-z]+", words) if word]
    changes = CLOUD_WRITES | {"send", "write", "post", "reply", "share", "move", "edit", "insert", "trash",
                              "forward", "respond", "execute", "mark", "label", "save", "merge", "close"}
    return bool(words) and words[0] in {"get", "list", "search", "read", "describe", "find", "fetch", "view"} \
        and not changes & set(words) and not SECRET.search(tool)


def expands(text):
    """Whether a shell would fill something in, so that what runs is not what is written."""
    quote, index = "", 0
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 1
        elif quote == "'":
            quote = "" if char == "'" else quote
        elif char in "$`":
            return True
        elif quote == '"':
            quote = "" if char == '"' else quote
        elif char in "\"'":
            quote = char
        elif char == "=" and (not index or text[index - 1] in " \t\n;|&") and text[index + 1:index + 2].strip():
            return True  # zsh reads =name as the path of a command.
        index += 1
    return False


def wildcards(text):
    """Whether a shell would swap part of this for file names, or multiply it out."""
    quote, index = "", 0
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 1
        elif quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in "*?{" or char == "[" and text[index + 1:index + 2] not in {" ", "["}:
            return True
        index += 1
    return False


def read_only(command, cwd=None, *, outside=False):
    """Whether every part of this command line is something known only to read."""
    try:
        parts = tokens(str(command))
        # What Codex runs is a shell given the line to run.
        if (len(parts) == 3 and all(isinstance(part, Word) for part in parts)
                and parts[0] in {"/bin/zsh", "/bin/bash", "/bin/sh", "zsh", "bash", "sh"}
                and parts[1] in {"-lc", "-c"}):
            command = str(parts[2])
            parts = tokens(command)
    except (ValueError, StopIteration):
        return False
    if expands(command) or not parts:
        return False
    globbed = wildcards(command)
    simple, piped, index = [], False, 0
    parts = parts + [";"]
    while index < len(parts):
        part = parts[index]
        if isinstance(part, Body):
            return False
        if isinstance(part, Word):
            simple.append(str(part))
        elif part in {">", ">>", ">|", "&>", "&>>", ">&", "<"}:
            target = parts[index + 1] if index + 1 < len(parts) else ""
            if not isinstance(target, Word):
                return False
            if part != "<" and not (target == "/dev/null" or part == ">&" and target in {"1", "2"}):
                return False
            index += 1
        elif part in {";", "&&", "||", "|", "|&", "\n"}:
            if simple and not one(simple, cwd, outside, globbed):
                return False
            simple, piped = [], part in {"|", "|&"}
        else:  # Subshells, background jobs, here-documents.
            return False
        index += 1
    return True


def one(words, cwd, outside, globbed):
    """One simple command."""
    words = list(words)
    while words and re.match(r"[A-Za-z_]\w*=", words[0]):
        name, value = words.pop(0).split("=", 1)
        if not (name in ENVIRONMENT and re.fullmatch(r"[\w.:-]*", value)
                or name in PAGERS and value in {"", "cat"}):
            return False
    while words and words[0] in WRAPPERS:
        wrapper = words.pop(0)
        if wrapper == "command" and words[:1] in (["-v"], ["-V"]):
            return True  # It only says where something is.
        if wrapper == "timeout" and words and re.fullmatch(r"\d+[smh]?", words[0]):
            words.pop(0)
    if not words:
        return False
    program, args = words[0], words[1:]
    if program == "xargs":
        while args and args[0] in {"-0", "-r", "-t"}:
            args = args[1:]
        return bool(args) and args[0] in FROM_PIPE and known(args[0], cwd) and plain_reader(args[0], args[1:])
    name = os.path.basename(program)
    # A file in the folder may be named like an option, and a wildcard would hand it over as one.
    if globbed and name not in FROM_PIPE:
        return False
    if "/" in program and os.path.dirname(program) not in {"/bin", "/usr/bin", "/usr/local/bin", "/opt/homebrew/bin"}:
        return False
    if not known(program, cwd):
        return False
    if args == ["--version"] and name in VERSIONED:
        return True
    if name in PLAIN:
        return plain_reader(name, args)
    if name == "git":
        return not outside and git(args)
    if name == "curl":
        return curl(args)
    check = {"kubectl": kubectl, "helm": helm, "docker": docker, "gh": gh, "aws": aws, "gcloud": cloud,
             "az": cloud, "launchctl": launchctl, "defaults": defaults, "brew": brew, "pip": pip, "pip3": pip,
             "plutil": plutil, "codesign": codesign}.get(name)
    return bool(check) and check(args)


def known(program, cwd):
    """The program found is not one that sits in the folder being worked in."""
    found = shutil.which(program)
    if not found or not cwd:
        return True  # A shell builtin, or nowhere to compare with.
    folder = os.path.join(os.path.realpath(cwd), "")
    return os.path.isabs(found) and not os.path.realpath(found).startswith(folder)


def flags(args):
    return [arg.split("=", 1)[0] for arg in args if arg.startswith("-") and arg != "-"]


def positionals(args, with_value=()):
    found, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in with_value:
            skip = True
        elif not arg.startswith("-"):
            found.append(arg)
    return found


def forbidden(args, pattern):
    """Including a long option cut short, which many programs accept."""
    names = re.findall(r"--[a-z][a-z-]+", pattern)
    return any(re.fullmatch(pattern, flag) or flag.startswith("--") and len(flag) > 2
               and any(name.startswith(flag) for name in names) for flag in flags(args))


def plain_reader(name, args):
    if name in NOT_WITH and forbidden(args, NOT_WITH[name]):
        return False
    if name == "find" and any(re.fullmatch(NOT_WITH["find"], arg) for arg in args):
        return False
    if name in {"uniq", "xxd"}:  # A second file name is where it writes.
        return len(positionals(args, {"-f", "-s", "-l", "-c", "-g"})) < 2
    if name == "ps":  # "e" without a dash, or -E, prints every process's environment, secrets and all.
        return not any("e" in arg for arg in args if not arg.startswith("-") and arg.isalpha())
    if name in {"jq", "yq"}:  # These can read the environment too.
        return not any(re.search(r"\benv\b|ENV|load", arg) for arg in positionals(args))
    if name == "hostname":
        return not positionals(args)
    if name == "date":
        return all(arg.startswith(("+", "-")) for arg in args)
    if name == "sed":  # Only printing lines: sed can also write files.
        return ("-n" in args and all(flag in {"-n", "-E"} for flag in flags(args)) and bool(positionals(args))
                and bool(re.fullmatch(r"(?:\d+(?:,(?:\d+|\$))?p)(?:;\s*\d+(?:,(?:\d+|\$))?p)*", positionals(args)[0])))
    if name == "awk":  # Only printing fields: awk can also write files and run programs.
        program = positionals(args, {"-F"})[:1]
        return ("-f" not in flags(args) and "-v" not in flags(args) and bool(program)
                and not re.search(r"system|getline|close|ENVIRON|[>|]", program[0]))
    return True


def git(args):
    args = list(args)
    while args and args[0] in {"-C", "--no-pager"}:
        if args.pop(0) == "-C" and args:
            args.pop(0)  # The folder.
    if not args or args[0] not in GIT:
        return False
    verb, rest = args[0], args[1:]
    if forbidden(rest, GIT_NOT):
        return False
    given, plain = set(flags(rest)), positionals(rest)
    if verb == "branch":
        listing = {"-a", "-r", "-v", "-vv", "--all", "--remotes", "--verbose", "--list", "--merged", "--no-merged",
                   "--contains", "--show-current", "--sort", "--format", "--no-color"}
        return given <= listing and (not plain or bool(given & {"--list", "--merged", "--no-merged", "--contains"}))
    if verb == "tag":
        return given <= {"-l", "--list", "-n", "--sort", "--contains", "--format"} and (not plain or bool(given))
    if verb == "remote":
        return given <= {"-v", "--verbose"} and (not plain or plain[0] == "get-url")
    if verb == "stash":
        return plain[:1] == ["list"] or plain[:1] == ["show"]
    if verb == "worktree":
        return plain[:1] == ["list"]
    if verb == "config":
        return bool(given & {"--get", "--get-all", "--get-regexp", "--list", "-l"}) and not (
            given & {"--add", "--unset", "--unset-all", "--replace-all", "--edit", "-e"}) and not SECRET.search(" ".join(rest))
    if verb == "reflog":
        return plain[:1] not in (["expire"], ["delete"])
    return True


def curl(args):
    urls, index = [], 0
    while index < len(args):
        arg = args[index]
        if arg in CURL_WITH_VALUE:
            value = args[index + 1] if index + 1 < len(args) else None
            if value is None or arg in {"-o", "--output"} and value != "/dev/null" \
                    or arg in {"-w", "--write-out"} and ("@" in value or "%output" in value):
                return False
            index += 1
        elif arg in CURL_ALONE or re.fullmatch(r"-[sSfLIivk]+", arg):
            pass
        elif arg.startswith("-"):
            return False
        else:
            urls.append(arg)
        index += 1
    return bool(urls) and all(web_address(url) for url in urls)


def kubectl(args):
    words = positionals(args, {"-n", "--namespace", "--context", "-o", "--output", "-l", "--selector", "-c",
                               "--container"})
    allowed = KUBECTL_FLAGS | ({"-f", "--follow"} if words[:1] == ["logs"] else set())
    if not set(flags(args)) <= allowed or SECRET.search(" ".join(args)):
        return False
    if words[:1] == ["config"]:
        return words[1:2] in (["current-context"], ["get-contexts"])
    if words[:2] == ["auth", "can-i"] or words[:2] in (["rollout", "status"], ["rollout", "history"]):
        return True
    return bool(words) and words[0] in KUBECTL and words[:2] != ["cluster-info", "dump"]


def helm(args):
    words = positionals(args, {"-n", "--namespace", "--kube-context", "-o", "--output", "--revision", "--max",
                               "--filter", "-l"})
    return set(flags(args)) <= HELM_FLAGS and bool(words) and words[0] in HELM


def docker(args):
    return (tuple(args[:1]) in DOCKER or tuple(args[:2]) in DOCKER) and not SECRET.search(" ".join(args))


def launchctl(args):
    return args[:1] in (["list"], ["print-disabled"], ["blame"])  # "print" shows a service's environment.


def defaults(args):
    """One named set of preferences, not the lot."""
    if args == ["domains"]:
        return True
    return len(args) > 1 and args[0] in {"read", "read-type"} and not SECRET.search(" ".join(args))


def brew(args):
    # A formula named by a path or a file is Ruby or data that brew loads from there, or fetches from a tap.
    return (bool(args) and args[0] in BREW and set(flags(args[1:])) <= BREW_FLAGS
            and not any("/" in arg or arg.endswith((".rb", ".json")) for arg in args[1:]))


def pip(args):
    return bool(args) and args[0] in {"list", "show", "freeze"} and set(flags(args[1:])) <= PIP_FLAGS


def plutil(args):
    return args[:1] in (["-p"], ["-lint"]) and len(args) > 1 and not flags(args[1:])


def codesign(args):
    options = [arg for arg in args if arg.startswith("-")]
    return (all(re.fullmatch(r"-[dv]+|--display|--verify|--verbose(=\d)?|--deep|--strict", arg) for arg in options)
            and any(re.match(r"-[dv]|--display|--verify", arg) for arg in options))


def gh(args):
    if args[:2] == ["auth", "status"] and set(args[2:]) <= {"-a", "--active"}:
        return True  # It hides the token unless told otherwise.
    if forbidden(args, GH_NOT) or SECRET.search(" ".join(args)):
        return False
    words = positionals(args, {"-R", "--repo", "-L", "--limit", "--json", "-q", "--jq", "-X", "--method", "-t",
                               "--template", "-s", "--state", "-S", "--search"})
    for position, arg in enumerate(args):
        repository = re.match(r"(?:--repo=|-R=?)(.+)", arg)
        value = repository[1] if repository else args[position + 1] if arg in {"-R", "--repo"} \
            and position + 1 < len(args) else None
        if value is not None and value.count("/") != 1:
            return False  # A third part names another server.
        if (arg in {"-X", "--method"} and args[position + 1:position + 2] != ["GET"]
                or arg.startswith(("-X", "--method=")) and arg not in {"-X", "-XGET", "--method=GET"}):
            return False
    named = words[2:] if words[:1] == ["api"] else words
    if any("://" in word or word.count("/") > 1 and "." in word.split("/")[0] for word in named):
        return False  # host/owner/repository names another server.
    if words[:1] == ["api"]:
        return len(words) == 2 and "://" not in words[1] and words[1].strip("/") != "graphql"
    if words[:1] in (["search"], ["status"]):
        return True
    return len(words) >= 2 and words[1] in GH.get(words[0], ())


def aws(args):
    args = list(args)
    while args[:1] and args[0] in {"--profile", "--region", "--output", "--no-cli-pager", "--no-paginate"}:
        del args[:1 if args[0].startswith("--no-") else 2]
    if len(args) < 2 or forbidden(args, AWS_NOT) or SECRET.search(" ".join(args)) \
            or any(re.match(r"(?:fileb?://|@)", arg) for arg in args):
        return False
    service, verb, rest = args[0], args[1], args[2:]
    if service == "s3":
        return verb == "ls"
    if service == "logs" and verb in {"tail", "filter-log-events"}:
        return True
    if verb in AWS_TO_FILE or not re.fullmatch(r"(?:describe|list|get)-[\w-]+", verb):
        return False
    if not rest or rest[-1].startswith("-"):
        return True
    # Some of these end with a file to write. Only a last word that is plainly an option's value passes.
    return len(rest) > 1 and rest[-2].startswith("-") and "=" not in rest[-2]


def cloud(args):
    """gcloud and az: groups, then the verb, then names."""
    if forbidden(args, CLOUD_NOT) or SECRET.search(" ".join(args)):
        return False
    words = positionals(args)
    if words[:2] == ["logging", "read"]:
        return True
    for position, word in enumerate(words):
        if word in CLOUD_WRITES and position:  # The first word is a group: "gcloud run services list".
            return False
        if word in CLOUD_READS:
            return True
    return False


def cloud_verb_reads(name, args):
    """Looser, for the destructive check only: whether a cloud command's verb is one that reads, so that a
    resource called "purge-job" does not look like an order to purge."""
    args = list(args)
    while args and args[0].startswith("-"):
        option = args.pop(0)
        if option in {"-n", "--namespace", "--context", "--cluster", "--profile", "--region", "--output",
                      "--project", "--kube-context", "-R", "--repo"} and args:
            args.pop(0)
    first = args[0] if args else ""
    second = args[1] if len(args) > 1 else ""
    if name == "kubectl":
        return first in KUBECTL
    if name in {"docker", "podman"}:
        return first in {"ps", "images", "logs", "inspect", "version", "info", "top", "port", "history"}
    if name == "helm":
        return first in HELM
    if name == "gh":
        return first == "search" or second in GH.get(first, ())
    if name == "aws":
        return bool(re.fullmatch(r"(?:describe|list|get)-[\w-]+|ls|tail|filter-log-events", second))
    if name in {"gcloud", "az"}:
        for position, word in enumerate(args):
            if word in CLOUD_WRITES and position:
                return False
            if word in CLOUD_READS:
                return True
    return False
