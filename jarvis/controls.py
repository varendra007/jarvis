"""What the buttons on the website do.

Each goes where the same request by voice would, on the thread Jarvis itself runs on. Nothing here takes words for
Jarvis to act on: there is no way to talk to it from the page. An approval is still approved one at a time, the one
in front, and what destroys work only once the page has asked you twice."""

import itertools

from . import commands, mac, phone, skills
from .conductor import Refusal
from .engines import Questions
from .services import LEVELS

SWITCHES = ("queue", "notifications", "learning", "quiet")
GOAL_STATES = ("active", "paused", "done", "dropped")
_numbers = itertools.count(1)


def number_of(request):
    """What names a waiting request. A later question of the same set has another, so a late click misses it."""
    if not getattr(request, "board_id", None):
        request.board_id = next(_numbers)
    return f"{request.board_id}.{len(request.answers) if isinstance(request, Questions) else 0}"


def waiting(session, unlocked):
    """The request in front, with what it takes to answer it, and who is asking behind it."""
    requests = list(session.requests)
    if not requests or session.holding_back():
        return {"front": None, "later": []}
    request = requests[0]
    front = {"id": number_of(request), "who": session.asker_name(request)}
    if isinstance(request, Questions):
        question = request.current
        front.update(kind="question", title=question.get("question") or "A question",
                     multi=bool(question.get("multiSelect")),
                     options=[{"label": str(option.get("label", "")), "description": str(option.get("description", ""))}
                              for option in question.get("options") or []])
    else:
        front.update(kind="approval", title=request.title, destructive=request.destructive,
                     can_allow=request.can_allow, warning=phone.warning(request),
                     details=request.details[:4000] if unlocked else "")
    return {"front": front, "later": [session.asker_name(item) for item in requests[1:]]}


def front(session, number):
    request = session.requests[0] if session.requests else None
    if not request or number_of(request) != number:
        raise Refusal("That is no longer waiting.")
    return request


def answer(session, values):
    request = front(session, str(values.get("id", "")))
    allow = values.get("allow") is True
    if isinstance(request, Questions):
        choices = values.get("choices")
        if not allow or not isinstance(choices, list):
            session.decide(False)
            return "Declined the question."
        value = phone.combined(request.current, [str(item) for item in choices], "")
        if not value:
            raise Refusal("Pick from the choices shown.")
        session.answered(value)
        return "Answered."
    title = request.title
    if allow and not request.can_allow:
        raise Refusal("This one can only be declined here.")
    if allow and request.destructive and values.get("sure") is not True:
        raise Refusal("This can destroy work. Press it again to confirm.")
    session.decide(allow, written=True)  # A click is as deliberate as a key press.
    if session.requests and session.requests[0] is request:
        raise Refusal(session.approval_feedback or "Check it, then press again.")
    return f"{'Allowed' if allow else 'Declined'}: {title}"


def card(session, values):
    cards, number = session.cards, values.get("number")
    found = cards.find(number)
    if values.get("start"):
        if session.args.demo:
            raise Refusal("Nothing is started in the demo.")
        if cards.waits_for(found):
            raise Refusal(f"It waits for card {found['after']}.")
        agent = cards.agent_of(found["number"])
        if agent and cards.working(agent):
            raise Refusal(f"{agent.label} is already on it.")
        cards.start(found, now=True)
        return f"Started card {found['number']}."
    changed = cards.edit(found["number"], state=str(values.get("state") or ""),
                         priority=str(values.get("priority") or ""), after=values.get("after"), who="button")
    return f"Card {changed['number']} changed."


def copy(session, values):
    """Merge or delete the separate copy a card's work is in. Either is then put to you like any other request."""
    found = session.cards.find(values.get("number"))
    label, _worktree, _agent, record = session.conductor.copy_of(found["agent"])
    if record != found["record"]:
        raise Refusal(f"{label}'s copy now belongs to other work. Ask Jarvis about it.")
    if values.get("what") == "discard":
        session.conductor.discard(label)
    else:
        session.conductor.merge(label)
    return "Now it waits for your approval, under Needs you."


def agent(session, values):
    found = next((item for item in session.fleet.visible() if item.id == values.get("agent")), None)
    if not found or found.id == session.fleet.primary_id:
        raise Refusal("That agent is not running any more.")
    if values.get("what") == "close":
        session.conductor.stop(found)
        return f"Closed {found.label}."
    session.conductor.interrupt(found)
    return f"Stopped what {found.label} was doing."


def workflow(session, values):
    name = str(values.get("name", ""))
    if values.get("what") == "delete":
        return f"Deleted {session.workflows.drop(name)}."
    given = values.get("values") if isinstance(values.get("values"), dict) else {}
    runner, flow = session.workflows.start(name, given)
    return f"{runner.label} is running {flow['name']}."


def unschedule(session, values):
    dropped = commands.unschedule(session, str(values.get("which", "")))
    if dropped is None:
        raise Refusal("That is not scheduled any more.")
    return f"Cancelled: {dropped}"


def goal(session, values):
    state = str(values.get("state", ""))
    if state not in GOAL_STATES:
        raise Refusal("Pause, continue, finish or drop it.")
    number = values.get("number")
    if state == "active":
        session.goals.go_on(number)
    else:
        session.goals.update_state(number, state, "by the user")
    return f"Goal {number} is {state}."


def skill(session, values):
    change = {"drop": skills.drop, "restore": skills.restore, "keep": skills.keep}.get(values.get("what"))
    if not change:
        raise Refusal("Drop, restore or keep it.")
    return f"Done: {change(session, str(values.get('name', '')))}"


def connect(session, values):
    name = session.connections.connect(str(values.get("title", "")), str(values.get("url", "")))
    return f"Added {name}. Looking at what it needs."


def key(session, values):
    header, prefix = values.get("header") or "Authorization", values.get("prefix")
    title = session.connections.set_key(str(values.get("name", "")), str(values.get("key", "")), header,
                                        "Bearer " if prefix is None else str(prefix))
    return f"The key for {title} is in the Keychain."


def values(session, given):
    title = session.connections.set_values(str(given.get("name", "")),
                                           given.get("values") if isinstance(given.get("values"), dict) else {})
    return f"The values for {title} are in the Keychain."


def signin(session, values):
    return session.connections.sign_in(str(values.get("name", "")), mac.open_url)


def disconnect(session, values):
    return f"Removed {session.connections.disconnect(str(values.get('name', '')))} and what was kept for it."


def level(session, values):
    wanted = str(values.get("level", ""))
    if wanted not in LEVELS:
        raise Refusal("It is full, read or off.")
    return session.services.change(str(values.get("name", "")), wanted)


def look(session, values):
    looks, what = session.looks, values.get("what")
    if what == "theme":
        return looks.theme(values.get("theme"))
    if what == "view":
        return looks.save_view(values.get("name"), str(values.get("layout") or "board"), values.get("project"),
                               str(values.get("lanes") or ""), values.get("search"))
    if what == "chart":
        return looks.add_chart(str(values.get("measure")), str(values.get("by")), values.get("days"))
    return looks.remove(values.get("name"))


def setting(session, values):
    name, on = values.get("name"), values.get("on") is True
    if name not in SWITCHES:
        raise Refusal("There is no such switch.")
    if name == "queue":
        session.cards.set_queue(on)
    elif name == "learning":
        session.learning.switch(on)
    elif name == "quiet":
        session.mind.quiet = on
    else:
        config = session.config.read("config.json", {})
        session.config.write("config.json", {**config, name: on})
    return f"{name.capitalize()} {'on' if on else 'off'}."


def settings(session):
    """Where the switches stand."""
    return {"queue": session.cards.queue_on(), "learning": session.learning.on(), "quiet": session.mind.quiet,
            "notifications": session.config.read("config.json", {}).get("notifications", True) is not False}


ACTIONS = {item.__name__: item for item in (answer, card, copy, agent, workflow, unschedule, goal, skill, setting,
                                             connect, key, values, signin, disconnect, level, look)}


def act(session, name, values):
    """Do what a button asks, and put it on the record."""
    action = ACTIONS.get(name)
    if not action:
        raise Refusal("There is no such button.")
    said = action(session, values)
    session.trail.add("board", said, "", "done")
    session.trail.touch()
    return {"said": said}
