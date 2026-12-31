"""Requests Jarvis handles itself: slash commands, agent names and short spoken phrases."""

import re
import shlex
import time
from pathlib import Path

from . import doctor, mac, projects, quick, skills
from .agents import NAMES
from .conductor import Refusal
from .engines import Questions

HELP = ("/spawn <workspace> <task> [--codex] [--pair|--review|--solo] · /focus <name> · /stop <name|all> · /agents · Tab switches agent\n"
        "/fork <name> [task] · /resume [name] · /merge <name> · /discard <name>\n"
        "/workspaces · /workspace add <name> [path] · /workspace remove <name> · /projects [folder]\n"
        "/mode <name> · /remember <fact> · /memory [words] · /tasks [add <task> | done <number>]\n"
        "/brief · /quiet · /thoughts · /usage · /workspace test <name> <command>\n"
        "/heard, or “did you hear me?”, lists what Jarvis heard and did with it\n"
        "“What did I approve today?” lists what you allowed and refused, kept for a week\n"
        "/commands [name], or “what's running?”, lists every command your agents run and how it ended\n"
        "/undo [name] takes back an agent's last change · /check [name] has the other model read it\n"
        "/actions shows what Jarvis did with the keyboard and mouse · /hands off takes them back\n"
        "/goals [pause|drop <number>] · /skills [drop|restore|keep <name>|on|off] · /schedule [cancel <number>] · /talk · /phone [pair|forget]\n"
        "/mcp lists connected services · /mcp add <name> <url or command> · /mcp full|read|off <name>\n"
        "/doctor, or “are you all right?”, checks everything Jarvis needs and says how to fix what is wrong\n"
        "/board opens the website that shows everything Jarvis does · /board [link|share|private]\n"
        "/workflows [run \"<name>\" input=value | drop <name>] · “Make a workflow for our release”\n"
        "/browser shows the Chrome link and what it watches · /browser unwatch [number]\n"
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
CHECKUP = {"are you all right", "are you ok", "are you okay", "check yourself", "run a self check", "self check",
           "is everything working", "are all your systems working", "run diagnostics", "system check"}
HANDS_OFF = {"hands off", "take your hands off", "give it back", "give me back control", "release control",
             "stop controlling", "let go", "stop the conversation", "end the conversation now", "stop chatting",
             "stop replying", "end the chat"}
USAGE = {"usage", "token usage", "how many tokens", "how many tokens have we used", "plan usage",
         "how much of my plan have i used", "how much of my plan is left"}
HEARD = {"what did you hear", "did you hear me", "did you get that", "what did you hear me say"}
BRIEF = {"brief me", "give me a briefing", "what did i miss", "briefing"}
REPORT = {"what was done", "what got done", "what has been done", "give me the report", "read me the report",
          "tell me the report", "read the report to me", "what did you find"}
APPROVALS = re.compile(r"^(?:what (?:did i|have i) (?:approve|approved|allow|allowed|decline|declined)"
                       r"|approval history|show (?:me )?my approvals)(?: (?P<when>today|yesterday|this week))?$")
AGAIN = {"say that again", "repeat that", "say it again", "come again", "can you repeat that"}
ABOUT = re.compile(r"^(?:brief me on|report from|what did|what has) (?P<name>(?:%s)(?: \d+)?|the research)"
                   r"(?: (?:do|find|done|say|found))?$" % "|".join(NAMES).lower())
AGENT = r"(?:%s)(?: \d+)?" % "|".join(NAMES).lower()
UNDO = re.compile(
    rf"^(?:undo|revert|roll back) (?:what (?P<did>{AGENT}|you|it) (?:just )?(?:did|changed)|"
    rf"(?P<whose>{AGENT}) s (?:last )?(?:change|changes|turn|work)|that|that change|the last (?:change|turn))$")
CHECK = re.compile(
    rf"^(?:have|let|get|ask) (?P<engine>codex|claude)(?: code)? (?:to )?(?:check|review|double check) "
    rf"(?:it|that|this|the (?:change|changes|work)|(?P<name>{AGENT})(?: s (?:work|change|changes|code))?)$")
RUNNING = re.compile(
    r"^(?:(?:show|tell) me )?(?:what|which)(?: s| is| are)?(?: the)?(?: (?:commands?|tasks?|jobs?|processes))?(?: (?:is|are))?"
    rf"(?: (?P<name>{AGENT}|you|they|(?:the |your |my )?agents?|claude|codex))?(?: (?:is|are))?(?: (?:currently|still))?"
    r" (?:running|executing)(?: (?:now|right now|at the moment|currently|there|in the background))*$")
HUSH = {"be quiet", "quiet mode", "stop interrupting", "do not disturb"}
SPEAK_UP = {"you can speak", "you can talk", "speak up", "end quiet mode"}
WARN_ME = {"warn me before meetings", "warn me before my meetings", "turn on meeting warnings",
           "meeting warnings on"}
NO_WARNINGS = {"stop warning me before meetings", "stop warning me before my meetings",
               "turn off meeting warnings", "meeting warnings off"}
SECRETARY = re.compile(r"^(?:(?:ask|tell)\s+)?(?:(?:the|my)\s+)?secretary\b[\s,:]*(?:to\s+)?(?P<rest>\S.*)$", re.I | re.S)
# “Services” is an ordinary word too, so it is only taken as a name when you plainly address it.
TO_SERVICES = re.compile(r"^(?:(?:ask|tell)\s+services\b|services\s*[,:])", re.I)
TO_BROWSER = re.compile(r"^(?:(?:ask|tell)\s+browser\b|browser\s*[,:])", re.I)
MODE = re.compile(r"^(?:(?:switch|change|go) (?:to|into) )?(?P<mode>[a-z]+) mode$")


def normalize(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def report(session, text, *, voice):
    session.log("Jarvis", text)
    if voice:
        session.tell(text)


def approval_history(memory, when):
    """(for the screen, for speaking) what you approved and declined."""
    midnight = time.mktime((*time.localtime()[:3], 0, 0, 0, 0, 0, -1))
    since, until = {"today": (midnight, None), "yesterday": (midnight - 86400, midnight),
                    "this week": (midnight - 6 * 86400, None)}[when]
    entries = [entry for entry in memory.decisions(since) if until is None or entry["at"] < until]
    if not entries:
        nothing = f"I have no record of you approving or declining anything {when}."
        return nothing, nothing
    allowed = [entry for entry in entries if entry["allowed"]]
    count = f"{when.capitalize()} you approved {len(allowed)} and declined {len(entries) - len(allowed)}."
    lines = [f"{time.strftime('%a %H:%M', time.localtime(entry['at']))} · "
             f"{'approved' if entry['allowed'] else 'declined'} · {entry['who']} · {entry['what']}"
             for entry in entries]
    latest = [f"You {'approved' if entry['allowed'] else 'declined'} {entry['who']}: {entry['what'][:80]}."
              for entry in entries[-3:]]
    earlier = f"The {len(entries) - 3} before that are on screen." if len(entries) > 3 else ""
    return "\n".join([count, *lines]), " ".join(filter(None, [count, *latest, earlier]))


def retell(session, records, *, voice, then=""):
    """Say what finished work came to, naming who did it."""
    parts = [f"From {record['who']}: {record['said']}" for record in records]
    text = " ".join([*parts, then]).strip()
    session.briefings.expect(records, text)
    session.last_said = text
    report(session, text, voice=voice)


def heard(session, *, voice):
    """What Jarvis heard lately and what it did with it: all of it on screen, the last two aloud."""
    entries = session.heardlog.entries()
    session.log("Jarvis", "\n".join(session.heardlog.lines(20)) or "I have no record of hearing anything yet.")
    if voice:
        latest = [f"I heard: {entry['heard'][:120]}. Then: {', '.join(entry['did']) or 'nothing was sent or answered'}."
                  for entry in entries[-2:]]
        session.tell(" ".join(latest) or "I have no record of hearing anything yet.")


def route(session, text, *, voice=False):
    taken = carry_out(session, text, voice=voice)
    if taken:
        session.heardlog.did("carried out here")
    return taken


def carry_out(session, text, *, voice=False):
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
        if phrase.removeprefix("jarvis ") in CHECKUP and not (session.requests and voice):
            doctor.check(session, voice=voice)
            session.listening = False
            session.capture()
            return True
        if phrase.removeprefix("jarvis ") in HANDS_OFF and session.take_back():
            return True
        if phrase.removeprefix("jarvis ") in HEARD:
            heard(session, voice=voice)
            session.listening = False
            session.capture()
            return True
        running = None if session.requests and voice else RUNNING.match(phrase.removeprefix("jarvis "))
        if running:
            named = fleet.find(running["name"] or "")
            one = named if named and named.role == "worker" else None
            said = session.deeds.said(one)
            session.log("Jarvis", f"{said}\n\n{session.deeds.history(one)}")
            if voice:
                session.tell(said)
            session.listening = False
            session.capture()
            return True
        if phrase in USAGE:
            report(session, session.ledger.report(), voice=voice)
            return True
        warnings = phrase.removeprefix("jarvis ")
        if warnings in WARN_ME | NO_WARNINGS:
            session.meetings.turn(warnings in WARN_ME, say=lambda line: report(session, line, voice=voice))
            session.listening = False
            session.capture()
            return True
        approved = APPROVALS.match(phrase.removeprefix("jarvis "))
        if approved:
            shown, said = approval_history(session.memory, approved["when"] or "today")
            session.log("Jarvis", shown)
            if voice:
                session.tell(said)
            return True
        # While something waits on you, these may be about the question, so they are left to it.
        plea = phrase.removeprefix("jarvis ")
        if plea in AGAIN and not session.requests and session.last_said:
            report(session, session.last_said, voice=voice)
            session.listening = False
            session.capture()
            return True
        about = ABOUT.match(plea)
        if (plea in REPORT or about) and not session.requests:
            who = about["name"].removeprefix("the ") if about else ""
            latest = session.briefings.latest(who)
            unheard = [] if who else session.briefings.unheard()[-3:]
            if unheard or latest:  # With nothing finished to tell, it is a question for Jarvis.
                retell(session, unheard or [latest], voice=voice)
                session.listening = False
                session.capture()
                return True
        if phrase in BRIEF:
            unheard = session.briefings.unheard()[-3:]
            retell(session, unheard, voice=voice, then=session.mind.briefing())
            session.listening = False
            session.capture()
            return True
        asked = None if session.requests else UNDO.match(plea) or CHECK.match(plea)
        if asked:
            name = asked.groupdict().get("did") or asked.groupdict().get("whose") or asked.groupdict().get("name")
            name = "" if name in {None, "it", "you"} else name
            session.listening = False
            if asked.re is UNDO:
                session.undo.ask(name)
            else:
                session.undo.check(name, asked["engine"])
                report(session, f"{asked['engine'].title()} is checking it.", voice=voice)
            session.capture()
            return True
        if phrase in HUSH | SPEAK_UP:
            session.mind.quiet = phrase in HUSH
            report(session, "I'll keep my thoughts to myself." if session.mind.quiet else "I'll speak up again.",
                   voice=voice)
            session.listening = False
            session.capture()
            return True
        if not session.requests and quick.take(session, text, phrase, lambda line: report(session, line, voice=voice)):
            session.listening = False
            session.capture()
            return True
        # A short browser request is done here, without waiting for a model.
        if not (session.requests or session.hands.granted) and session.browser.instant(
                text, phrase.removeprefix("jarvis "), lambda problem: report(session, problem, voice=voice)):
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
            # “Close browser” is not about the hidden session that works it; only stopping its work is.
            if agent and not (agent.role == "browser" and pattern is not INTERRUPT):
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
        if agent and ((agent.role == "services" and not TO_SERVICES.match(text))
                      or (agent.role == "browser" and not TO_BROWSER.match(text))):
            agent = None
        if agent and not asking and not (request and agent is fleet.primary):
            session.dispatch(agent, match["rest"], voice=voice)
            return True
    except Refusal as error:
        report(session, str(error), voice=voice)
        return True
    return False


def actions(session, rest):
    report(session, session.gate.recent(), voice=False)


def hands(session, arguments):
    if arguments[:1] == ["off"]:
        if not session.hands.release():
            report(session, "I don't have them.", voice=False)
    else:
        report(session, "I have your keyboard and mouse." if session.hands.granted
               else "Your keyboard and mouse are yours. I ask before using them.", voice=False)


def scheduled(session):
    return "\n".join(filter(None, [session.schedule.listing() if session.schedule.items() else "",
                                   session.triggers.listing()])) or "Nothing is scheduled."


def unschedule(session, which):
    return session.schedule.cancel(which) or session.triggers.cancel(which)


def goals(session, arguments):
    verb = {"pause": "paused", "drop": "dropped"}.get(arguments[0].lower()) if arguments else None
    if arguments and (not verb or len(arguments) != 2):
        raise Refusal("Use /goals, /goals pause <number> or /goals drop <number>.")
    if verb:
        session.goals.update_state(arguments[1], verb, "by the user")
    session.log("Jarvis", session.goals.listing())


def known_skills(session, arguments):
    verb, name = (arguments[0].lower() if arguments else ""), " ".join(arguments[1:])
    if verb in ("on", "off") and not name:
        session.learning.switch(verb == "on")
        session.log("Jarvis", "I'll learn from how you like things done." if verb == "on" else
                    "I won't learn skills by myself. You can still teach me.")
        return
    change = {"drop": skills.drop, "restore": skills.restore, "keep": skills.keep}.get(verb)
    if arguments and not (change and name):
        raise Refusal("Use /skills, /skills drop|restore|keep <name>, or /skills on|off.")
    if change:
        done = change(session, name)
        session.log("Jarvis", {"drop": f"I won't use “{done}” again, and I won't relearn it. /skills restore brings it back.",
                               "restore": f"“{done}” is back.", "keep": f"“{done}” is yours now: only you change it."}[verb])
        return
    lines = []
    for skill in skills.every(session):
        about = skill["learned"]
        used = about.get("used", 0) if about else 0
        lines.append(f"{skill['name']}: {skill['when']}" + (
            f"\n    learned from {about['why']}, used {used} time{'' if used == 1 else 's'}" if about else ""))
    learning = "" if session.learning.on() else " I don't learn new ones by myself: /skills on."
    session.log("Jarvis", "\n".join([*lines, f"They are files in {skills.folder(session)}, yours to edit.{learning}"])
                if lines else "No skills yet. Tell me how you like something done, or just work with me: I pick them up "
                              f"from how you correct me.{learning}")


def schedule(session, arguments):
    if arguments[:1] == ["cancel"]:
        which = " ".join(arguments[1:])
        dropped = unschedule(session, which)
        report(session, f"Cancelled: {dropped}" if dropped else "That does not match exactly one.", voice=False)
    else:
        report(session, scheduled(session), voice=False)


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


def ran(session, arguments):
    session.log("Jarvis", session.deeds.history(session.conductor.agent(" ".join(arguments)) if arguments else None, limit=30))


def undo(session, arguments):
    session.undo.ask(" ".join(arguments))


def check(session, arguments):
    session.undo.check(" ".join(arguments))


def spawn(session, arguments):
    engine, pair = "claude", None
    words = []
    for argument in arguments:
        if argument in {"--codex", "--claude"}:
            engine = argument[2:]
        elif argument in {"--pair", "--solo", "--review"}:
            pair = {"--pair": True, "--solo": False, "--review": "review"}[argument]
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
        session.log("System", f"The work folder is {path}. Every folder in it is a project, and new ones go there.")
    else:
        searched = ", ".join(str(root) for root in projects.search_roots(session)) or "none yet"
        found = [f"{path.name}{'' if (path / '.git').exists() else '  (no git yet)'}"
                 for path in projects.in_work_folder(session)]
        session.log("Jarvis", "\n".join([f"Work folder: {projects.default_folder(session)}",
                                         *(found or ["No projects in it yet."]),
                                         f"Folders searched by name: {searched}."]))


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


def memory(session, arguments):
    """Where long-term memory is and how much it holds, or what it holds on something."""
    vault = session.vault
    if not vault:
        session.log("Jarvis", "Long-term memory is off.")
    elif arguments:
        session.log("Jarvis", session.recollect(" ".join(arguments), 4000, limit=10)[0] or "Nothing found.")
    else:
        kind = {"letters": "by words and spelling", "apple": "by words and meaning (Apple)"}.get(
            vault.embedder.name, f"by words and meaning ({vault.embedder.name})") if vault.embedder else "getting ready"
        session.log("Jarvis", f"{vault.size()} entries in {vault.root}, searched {kind}. Put files in its notes folder "
                              "for me to learn, and edit profile.md to tell me who you are."
                              + (f"\nLast problem: {vault.problem}" if vault.problem else ""))


def tasks(session, arguments):
    if len(arguments) > 1 and arguments[0] == "add":
        session.memory.add_task(" ".join(arguments[1:]))
    elif len(arguments) > 1 and arguments[0] == "done":
        if session.memory.finish_task(" ".join(arguments[1:])) is None:
            raise Refusal("That does not match exactly one open task.")
    lines = [f"{task['number']}. {task['text']} {task['workspace']}".rstrip() for task in session.memory.tasks()]
    session.log("Jarvis", "\n".join(lines) or "No open tasks.")


def brief(session, arguments):
    retell(session, session.briefings.unheard()[-3:], voice=True, then=session.mind.briefing())


def usage(session, arguments):
    session.log("Jarvis", session.ledger.report())


def measures(session, arguments):
    session.log("Jarvis", session.progress.measured())


def mcp(session, arguments):
    session.log("Jarvis", session.services.command(arguments))


def browser(session, arguments):
    session.log("Jarvis", session.browser.command(arguments))


def phone(session, arguments):
    session.phone.command(" ".join(arguments).lower())


def checkup(session, arguments):
    session.log("System", "Looking myself over…")
    doctor.check(session)


def board(session, arguments):
    session.board.command(" ".join(arguments).lower(), open_page=mac.open_url)


def workflows(session, arguments):
    verb = arguments[0].lower() if arguments else ""
    if verb == "run" and len(arguments) > 1:
        given = [word for word in arguments[2:] if "=" in word]
        agent, flow = session.workflows.start(
            arguments[1], dict(word.split("=", 1) for word in given))
        session.log("System", f"{agent.label} is running “{flow['name']}”.")
    elif verb == "drop" and len(arguments) > 1:
        session.log("System", f"“{session.workflows.drop(' '.join(arguments[1:]))}” is gone.")
    elif arguments:
        raise Refusal('Use /workflows, /workflows run "<name>" input=value or /workflows drop <name>.')
    else:
        session.log("Jarvis", session.workflows.listing())


def quiet(session, arguments):
    session.mind.quiet = not session.mind.quiet
    session.log("System", "Quiet: Jarvis won't speak up on its own." if session.mind.quiet
                else "Jarvis may speak up again.")


def heard_list(session, arguments):
    heard(session, voice=False)


def thoughts(session, arguments):
    lines = [f"{when}  {what}" for when, what in list(session.mind.thoughts)[-20:]]
    session.log("Jarvis", "\n".join(lines) or "Nothing noticed yet.")


COMMANDS = {
    "/undo": undo, "/check": check, "/usage": usage, "/measures": measures, "/actions": actions, "/schedule": schedule, "/hands": hands, "/brief": brief, "/quiet": quiet, "/thoughts": thoughts, "/heard": heard_list,
    "/mode": mode, "/remember": remember, "/memory": memory, "/tasks": tasks,
    "/spawn": spawn, "/focus": focus, "/stop": stop, "/agents": agents, "/status": agents,
    "/fork": fork, "/resume": resume, "/merge": merge, "/discard": discard,
    "/workspace": workspace, "/workspaces": workspace, "/projects": projects_folder, "/phone": phone,
    "/commands": ran, "/goals": goals, "/skills": known_skills, "/mcp": mcp, "/browser": browser, "/board": board, "/doctor": checkup, "/workflows": workflows,
}
