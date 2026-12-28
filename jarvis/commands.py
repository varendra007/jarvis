"""Requests Jarvis handles itself: slash commands, agent names and short spoken phrases."""

import re
import shlex
from pathlib import Path

from . import projects
from .agents import NAMES
from .conductor import Refusal
from .engines import Questions

HELP = ("/spawn <workspace> <task> [--codex] [--pair|--solo] · /focus <name> · /stop <name|all> · /agents · Tab switches agent\n"
        "/fork <name> [task] · /resume [name] · /merge <name> · /discard <name>\n"
        "/workspaces · /workspace add <name> [path] · /workspace remove <name> · /projects [folder]\n"
        "/mode <name> · /remember <fact> · /tasks [add <task> | done <number>]\n"
        "/brief · /quiet · /thoughts · /usage · /workspace test <name> <command>\n"
        "/actions shows what Jarvis did with the keyboard and mouse · /hands off takes them back\n"
        "/schedule [cancel <number>] · /talk · /phone [pair|forget]\n"
        "Start with an agent's name to talk to it: “Atlas, run the tests” or “Secretary, what's today?”")
STOP_ALL = {"jarvis stop all", "hey jarvis stop all", "jarvis stop everyone", "jarvis stop everything"}

ADDRESS = re.compile(
    r"^(?:(?:tell|ask)\s+)?(?P<name>[A-Za-z]+(?:\s\d+)?)(?:\s*[,:]\s*|\s+)(?:to\s+)?(?P<rest>\S.*)$", re.I | re.S)
STATUS = {"status", "status report", "agent status", "what s the status", "what is the status",
          "what is everyone doing", "what s everyone doing", "agents"}
FOCUS = re.compile(r"^(?:focus(?: on)?|switch to|show(?: me)?|go to|back to) (?P<name>[a-z]+(?: \d+)?)$")
DISMISS = re.compile(r"^(?:dismiss|close|shut down) (?P<name>[a-z]+(?: \d+)?)$")
INTERRUPT = re.compile(r"^(?:stop|cancel|interrupt|pause) (?P<name>[a-z]+(?: \d+)?)$")
# These work on agents that may no longer be running, so they match any agent name.
SAVED = re.compile(r"^(?P<verb>fork|resume|merge|discard) (?P<name>(?:%s)(?: \d+)?)$" % "|".join(NAMES).lower())


PROGRESS = {"how s it going", "how is it going", "how long", "how long will it take", "how much longer",
            "how long is it going to take", "progress", "any progress", "are you done", "are you still working",
            "what are you up to", "what are you doing", "what s happening", "what s going on", "where are we"}
HANDS_OFF = {"hands off", "take your hands off", "give it back", "give me back control", "release control",
             "stop controlling", "let go"}
USAGE = {"usage", "token usage", "how many tokens", "how many tokens have we used"}
BRIEF = {"brief me", "give me a briefing", "what did i miss", "briefing"}
HUSH = {"be quiet", "quiet mode", "stop interrupting", "do not disturb"}
SPEAK_UP = {"you can speak", "you can talk", "speak up", "end quiet mode"}
SECRETARY = re.compile(r"^(?:(?:ask|tell)\s+)?(?:(?:the|my)\s+)?secretary\b[\s,:]*(?:to\s+)?(?P<rest>\S.*)$", re.I | re.S)
MODE = re.compile(r"^(?:(?:switch|change|go) (?:to|into) )?(?P<mode>[a-z]+) mode$")


def normalize(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def report(session, text, *, voice):
    session.log("Jarvis", text)
    if voice:
        session.speak(text)


def route(session, text, *, voice=False):
    """Handle a request meant for Jarvis or a named agent. True when it was taken."""
    conductor, fleet = session.conductor, session.fleet
    phrase = normalize(text)
    if session.names_option(text):
        return False
    try:
        if phrase in STATUS:
            report(session, conductor.status(), voice=voice)
            return True
        # While something waits on you, these words may be your answer to it.
        if phrase.removeprefix("jarvis ") in PROGRESS and not session.requests:
            answer = session.progress.report()
            if answer:  # With nothing under way, it is an ordinary question for Jarvis.
                report(session, answer, voice=voice)
                session.listening = False
                session.capture()
                return True
        if phrase.removeprefix("jarvis ") in HANDS_OFF and session.hands.release():
            return True
        if phrase in USAGE:
            report(session, session.ledger.report(), voice=voice)
            return True
        if phrase in BRIEF:
            report(session, session.mind.briefing(), voice=voice)
            session.listening = False
            session.capture()
            return True
        if phrase in HUSH | SPEAK_UP:
            session.mind.quiet = phrase in HUSH
            report(session, "I'll keep my thoughts to myself." if session.mind.quiet else "I'll speak up again.",
                   voice=voice)
            session.listening = False
            session.capture()
            return True
        match = MODE.match(phrase)
        if match and match["mode"] in session.known_modes():
            session.switch_mode(match["mode"])
            report(session, f"You're in {session.mode} mode.", voice=voice)
            session.listening = False
            session.capture()
            return True
        if phrase in {"stop all", "stop everyone", "stop everything"}:
            conductor.interrupt_all()
            report(session, "Stopped everyone.", voice=voice)
            return True
        for pattern, action in ((FOCUS, conductor.focus), (DISMISS, conductor.stop), (INTERRUPT, conductor.interrupt)):
            match = pattern.match(phrase)
            agent = match and fleet.find(match["name"])
            if agent:
                action(agent)
                session.listening = False
                session.capture()
                return True
        match = SAVED.match(phrase)
        if match:
            agent = getattr(conductor, match["verb"])(match["name"])
            if agent:
                conductor.focus(agent)
            return True
        match = SECRETARY.match(text)
        if match:
            conductor.ask_secretary(match["rest"], voice=voice)
            return True
        match = ADDRESS.match(text)
        agent = match and fleet.find(match["name"])
        request = session.requests[0] if session.requests else None
        # Named to the one who is asking, it is your answer, not a task to queue behind the question.
        asking = agent and isinstance(request, Questions) and agent.id == request.owner
        if agent and not asking and not (request and agent is fleet.primary):
            session.dispatch(agent, match["rest"], voice=voice)
            return True
    except Refusal as error:
        report(session, str(error), voice=voice)
        return True
    return False


def actions(session, rest):
    report(session, session.gate.recent(), voice=False)


def hands(session, rest):
    if rest.strip() == "off":
        if not session.hands.release():
            report(session, "I don't have them.", voice=False)
    else:
        report(session, "I have your keyboard and mouse." if session.hands.granted
               else "Your keyboard and mouse are yours. I ask before using them.", voice=False)


def schedule(session, rest):
    verb, _, which = rest.strip().partition(" ")
    if verb == "cancel":
        dropped = session.schedule.cancel(which)
        report(session, f"Cancelled: {dropped}" if dropped else "That does not match exactly one.", voice=False)
    else:
        report(session, session.schedule.listing(), voice=False)


def slash(session, text):
    """Run a fleet command. False leaves the text for the engine's own commands."""
    try:
        parts = shlex.split(text)
    except ValueError:
        parts = text.split()
    handler = COMMANDS.get(parts[0].lower()) if parts else None
    if not handler:
        return False
    try:
        handler(session, parts[1:])
    except Refusal as error:
        session.log("System", str(error))
    return True


def spawn(session, arguments):
    engine, pair = "claude", None
    words = []
    for argument in arguments:
        if argument in {"--codex", "--claude"}:
            engine = argument[2:]
        elif argument in {"--pair", "--solo"}:
            pair = argument == "--pair"
        else:
            words.append(argument)
    if not words:
        raise Refusal("Use /spawn <workspace> <task>.")
    directory, workspace = session.conductor.folder(words[0])
    agent = session.conductor.spawn(directory, " ".join(words[1:]), engine=engine, workspace=workspace, pair=pair)
    session.conductor.focus(agent)


def focus(session, arguments):
    session.conductor.focus(session.conductor.agent(" ".join(arguments)))


def stop(session, arguments):
    name = " ".join(arguments)
    if name.lower() == "all":
        session.conductor.interrupt_all()
    else:
        session.conductor.stop(session.conductor.agent(name or session.fleet.focused.name))


def agents(session, arguments):
    session.log("Jarvis", session.conductor.status())


def fork(session, arguments):
    if not arguments:
        raise Refusal("Use /fork <name> [task].")
    session.conductor.focus(session.conductor.fork(arguments[0], " ".join(arguments[1:])))


def resume(session, arguments):
    session.conductor.focus(session.conductor.resume(" ".join(arguments)))


def merge(session, arguments):
    session.conductor.merge(" ".join(arguments) or session.fleet.focused.name)


def discard(session, arguments):
    session.conductor.discard(" ".join(arguments) or session.fleet.focused.name)


def workspace(session, arguments):
    action = arguments[0].lower() if arguments else "list"
    if action == "test" and len(arguments) >= 2:
        found = session.workspaces.find(arguments[1])
        if not found:
            raise Refusal("No such workspace.")
        command = " ".join(shlex.quote(word) for word in arguments[2:])
        session.workspaces.add(found[0], found[1], test=command)
        session.log("System", f"Jarvis will run {command!r} in {found[0]} when its code changes."
                    if command else f"Automatic tests are off for {found[0]}.")
    elif action == "add" and len(arguments) >= 2:
        path = Path(" ".join(arguments[2:]) or session.args.cwd).expanduser()
        try:
            session.workspaces.add(arguments[1], path if path.is_absolute() else session.args.cwd / path)
        except (OSError, ValueError) as error:
            raise Refusal(str(error)) from error
        session.log("System", f"Workspace {arguments[1]} added.")
    elif action == "remove" and len(arguments) == 2:
        removed = session.workspaces.remove(arguments[1])
        session.log("System", f"Workspace {arguments[1]} removed." if removed else "No such workspace.")
    else:
        lines = [f"{name}  {entry['path']}" for name, entry in session.workspaces.all().items()]
        session.log("Jarvis", "\n".join(lines) or "No workspaces yet. Use /workspace add <name> <path>.")


def projects_folder(session, arguments):
    if arguments:
        path = projects.set_default_folder(session, " ".join(arguments))
        session.log("System", f"New projects go in {path}.")
    else:
        searched = ", ".join(str(root) for root in projects.search_roots(session)) or "none yet"
        session.log("Jarvis", f"New projects go in {projects.default_folder(session)}. "
                              f"Folders searched by name: {searched}.")


def mode(session, arguments):
    if arguments:
        session.switch_mode(arguments[0])
    else:
        session.log("Jarvis", f"Mode: {session.mode}. Known modes: {', '.join(sorted(session.known_modes()))}.")


def remember(session, arguments):
    if not arguments:
        raise Refusal("Use /remember <fact>.")
    session.memory.remember(" ".join(arguments))
    session.log("System", "Saved.")


def tasks(session, arguments):
    if len(arguments) > 1 and arguments[0] == "add":
        session.memory.add_task(" ".join(arguments[1:]))
    elif len(arguments) > 1 and arguments[0] == "done":
        if session.memory.finish_task(" ".join(arguments[1:])) is None:
            raise Refusal("That does not match exactly one open task.")
    lines = [f"{task['number']}. {task['text']} {task['workspace']}".rstrip() for task in session.memory.tasks()]
    session.log("Jarvis", "\n".join(lines) or "No open tasks.")


def brief(session, arguments):
    report(session, session.mind.briefing(), voice=True)


def usage(session, arguments):
    session.log("Jarvis", session.ledger.report())


def phone(session, arguments):
    session.phone.command(" ".join(arguments).lower())


def quiet(session, arguments):
    session.mind.quiet = not session.mind.quiet
    session.log("System", "Quiet: Jarvis won't speak up on its own." if session.mind.quiet
                else "Jarvis may speak up again.")


def thoughts(session, arguments):
    lines = [f"{when}  {what}" for when, what in list(session.mind.thoughts)[-20:]]
    session.log("Jarvis", "\n".join(lines) or "Nothing noticed yet.")


COMMANDS = {
    "/usage": usage, "/actions": actions, "/schedule": schedule, "/hands": hands, "/brief": brief, "/quiet": quiet, "/thoughts": thoughts,
    "/mode": mode, "/remember": remember, "/tasks": tasks,
    "/spawn": spawn, "/focus": focus, "/stop": stop, "/agents": agents, "/status": agents,
    "/fork": fork, "/resume": resume, "/merge": merge, "/discard": discard,
    "/workspace": workspace, "/workspaces": workspace, "/projects": projects_folder, "/phone": phone,
}
