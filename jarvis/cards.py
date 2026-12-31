"""Job cards: one for each thing you want done, from the asking to the end.

A card is made when an agent is given a job, or when you ask for something to be kept or queued. It moves by
itself: Inbox → Up next → Running → Needs you → Review → Done, or Dropped. A card that is up next starts when an
agent is free and what it waits for is done. One whose session is lost for good is tried once more, then put to
you. Review means the work sits in a copy of its own that has not been merged.

They are kept in ``cards.json`` in the folder of the mode they belong to. The steps, tokens and answers of each
attempt are in the trail; a card only says which attempts were its own."""

import time
from contextlib import contextmanager

from .conductor import Refusal
from .memory import redact
from .pair import Step
from .toolkit import clip
from .workspaces import GitError, overlaps

FILE = "cards.json"
STATES = ("inbox", "next", "running", "needs", "review", "done", "dropped")
LABELS = {"inbox": "Inbox", "next": "Up next", "running": "Running", "needs": "Needs you", "review": "Review",
          "done": "Done", "dropped": "Dropped"}
CLOSED = ("done", "dropped")
YOURS = ("inbox", "next", "done", "dropped")  # Where you may put a card. The others say what is happening.
PRIORITY = {"low": -1, "normal": 0, "high": 1, "urgent": 2}
KEPT = 400  # Finished cards kept. Open ones are never let go.
NOTES, RUNS = 40, 60
LOOK = 1.0  # Seconds between looks for work to start.
TITLE = 120


def urgency(priority):
    if priority in PRIORITY:
        return PRIORITY[priority]
    raise Refusal(f"Priority is {', '.join(PRIORITY)}.")


def titled(text):
    lines = redact(str(text or "")).strip().splitlines()
    return clip(lines[0] if lines else "Untitled", TITLE)


class Cards:
    def __init__(self, session):
        self.session = session
        self.links = {}  # Agent id: (mode, number) of the card it works on.
        self.ours = set()  # Agents started for a queued card. Only these are closed to make room.
        self.claim = None  # (mode, number) that the agent being started or given work now is for.
        self.looked = float("-inf")
        self.synced = None

    # Reading ---------------------------------------------------------------------

    def all(self, mode=""):
        return self.session.memory_for(mode or self.session.mode).read(FILE, [])

    def get(self, number, mode=""):
        return next((card for card in self.all(mode) if str(card["number"]) == str(number).lstrip("#")), None)

    def find(self, number, mode=""):
        card = self.get(number, mode)
        if not card:
            raise Refusal(f"There is no card {number}.")
        return card

    def agent_of(self, number, mode=""):
        wanted = (mode or self.session.mode, number)
        for key, link in self.links.items():
            if link == wanted:
                agent = self.session.fleet.get(key)
                if agent:
                    return agent
        return None

    def waits_for(self, card, mode=""):
        """The card that has to be done first, while it is not."""
        first = self.get(card["after"], mode) if card["after"] else None
        return first if first and first["state"] != "done" else None

    def queue_on(self):
        return self.session.config.read("config.json", {}).get("queue", True) is not False

    def set_queue(self, on):
        config = self.session.config.read("config.json", {})
        self.session.config.write("config.json", {**config, "queue": bool(on)})

    def counts(self, mode=""):
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        found = dict.fromkeys(STATES, 0)
        for card in self.all(mode):
            if card["state"] not in CLOSED or card["finished"] >= midnight:  # Finished ones: today's.
                found[card["state"]] += 1
        return found

    def summary(self):
        """One line for a screen: what is queued, running and waiting."""
        found = self.counts()
        parts = [f"{found[state]} {words}" for state, words in (
            ("next", "up next"), ("running", "running"), ("needs", "waiting on you"), ("review", "to review"),
            ("done", "done today")) if found[state]]
        if found["next"] and not self.queue_on():
            parts.append("queue paused")
        return " · ".join(parts)

    def number_of(self, agent):
        link = self.links.get(agent.id)
        return link[1] if link else 0

    def doing(self, card):
        """What is going on with it now, in a few words."""
        if card["state"] == "running":
            agent = self.agent_of(card["number"])
            job = self.session.progress.jobs.get(agent.id) if agent else None
            return self.session.progress.doing(job) if job else ""
        first = self.waits_for(card)
        if first and card["state"] in ("inbox", "next"):
            return f"after card {first['number']}"
        return card["why"]

    def glance(self, most=12):
        """The cards to show on a small screen: what needs you first, then what runs and what is next."""
        order = ("needs", "review", "running", "next")
        found = [card for card in self.all() if card["state"] in order]
        found.sort(key=lambda card: (order.index(card["state"]), -card["priority"], card["number"]))
        return [{"number": card["number"], "title": card["title"], "state": card["state"],
                 "workspace": card["workspace"], "doing": self.doing(card)} for card in found[:most]]

    def line(self, card):
        extra = [card["workspace"], "urgent" if card["priority"] == 2 else "high" if card["priority"] == 1
                 else "low" if card["priority"] < 0 else ""]
        first = self.waits_for(card)
        if first and card["state"] in ("inbox", "next"):
            extra.append(f"after card {first['number']}")
        if card["state"] in ("needs", "inbox") and card["why"]:
            extra.append(card["why"])
        extra = ", ".join(filter(None, extra))
        return f"{card['number']}. {card['title']}" + (f" ({extra})" if extra else "")

    def listing(self, state="", words=""):
        cards = [card for card in self.all()
                 if (card["state"] == state if state else card["state"] not in CLOSED)
                 and all(word in f"{card['title']} {card['details']} {card['workspace']}".lower()
                         for word in words.lower().split())]
        if not cards:
            return "No such cards." if state or words else "No open cards."
        lines = []
        for name in STATES:
            found = [card for card in self.ordered(cards) if card["state"] == name]
            if found:
                lines.append(f"{LABELS[name]}: " + "; ".join(self.line(card) for card in found[:12]))
        if not self.queue_on():
            lines.append("The queue is paused: nothing starts by itself.")
        return "\n".join(lines)

    @staticmethod
    def ordered(cards):
        return sorted(cards, key=lambda card: (-card["priority"], card["number"]))

    # Writing -----------------------------------------------------------------------

    def keep(self, card, mode=""):
        """Save one card, in place of its older self."""
        mode = mode or self.session.mode
        card["updated"] = time.time()
        rest = [other for other in self.all(mode) if other["number"] != card["number"]]
        everything = sorted([*rest, card], key=lambda item: item["number"])
        closed = sorted((item for item in everything if item["state"] in CLOSED), key=lambda item: item["finished"])
        gone = {item["number"] for item in closed[:-KEPT]}
        self.session.memory_for(mode).write(FILE, [item for item in everything if item["number"] not in gone])
        self.session.trail.touch()
        return card

    @staticmethod
    def noted(card, text, who="Jarvis"):
        if text:
            card["notes"] = [*card["notes"], {"at": time.time(), "who": who, "text": clip(redact(text), 600)}][-NOTES:]

    def move(self, card, state, why="", mode="", who="Jarvis"):
        if state != card["state"]:
            now = time.time()
            if card["state"] == "needs":
                card["waited"] = card.get("waited", 0) + now - card.get("entered", now)
            card["entered"] = now
            self.noted(card, f"{LABELS[state]}. {why}".strip(), who)
            card["finished"] = time.time() if state in CLOSED else 0
        card["state"], card["why"] = state, clip(redact(why), 300)
        card["waiting"] = False
        return self.keep(card, mode)

    def add(self, title, details="", workspace="", *, priority="normal", after=0, queue=False, task=0, mode="",
            who="you"):
        title = titled(title) if str(title).strip() else ""
        if not title:
            raise Refusal("A card needs a title.")
        number = max((card["number"] for card in self.all(mode)), default=0) + 1
        if after:
            self.find(after, mode)
        now = time.time()
        card = {"number": number, "title": title, "details": clip(redact(str(details or "")), 8000),
                "workspace": workspace or "", "state": "inbox", "priority": urgency(priority), "after": int(after or 0),
                "created": now, "updated": now, "finished": 0, "tries": 0, "why": "", "waiting": False, "runs": [],
                "notes": [], "task": task, "record": "", "agent": ""}
        self.noted(card, "Added.", who)
        if queue:
            card["state"] = "next"
            self.noted(card, "Queued.", who)
        return self.keep(card, mode)

    def edit(self, number, *, state="", priority="", after=None, title="", details="", workspace="", note="",
             who="you"):
        """A change you asked for, by voice or with a button."""
        card = dict(self.find(number))
        if state and state not in YOURS:
            raise Refusal(f"You can put a card in {', '.join(LABELS[name] for name in YOURS)}. The rest follow "
                          "from what is happening.")
        if after is not None:
            after = int(after or 0)
            seen, step = {card["number"]}, after
            while step:
                if step in seen:
                    raise Refusal("Those cards would wait for each other.")
                seen.add(step)
                step = self.find(step)["after"]
            card["after"] = after
            self.noted(card, f"Waits for card {after}." if after else "Waits for nothing now.", who)
        if priority:
            card["priority"] = urgency(priority)
            self.noted(card, f"Priority {priority}.", who)
        if title.strip():
            card["title"] = titled(title)
        if details.strip():
            card["details"] = clip(redact(details), 8000)
        if workspace.strip():
            card["workspace"] = self.session.conductor.folder(workspace)[1]
        self.noted(card, note, who)
        if not state or state == card["state"]:
            return self.keep(card)
        self.let_go(card["number"])
        if card["state"] in CLOSED and state not in CLOSED:
            card["task"], card["tries"] = 0, 0  # Reopened: it is a job now, not the task that was ticked off.
        if state == "next":
            card["tries"] = 0
        return self.move(card, state, who=who)

    def let_go(self, number):
        """Stop whoever works on this card: it is being put somewhere else."""
        agent = self.agent_of(number)
        if not agent:
            return
        self.links.pop(agent.id, None)
        if self.working(agent):
            self.session.conductor.interrupt(agent)

    # What happens to agents -----------------------------------------------------------

    def working(self, agent):
        session = self.session
        return bool(agent.busy or agent.pending_prompts or session.pairs.of(agent) or session.talks.involves(agent)
                    or agent.id in session.steady.held or not (agent.ready or agent.failed))

    @contextmanager
    def working_on(self, number, agent=None):
        """What is started or sent inside is the work of card ``number``. Without one, nothing changes."""
        if not number:
            yield
            return
        card = self.find(number)
        claim = (self.session.mode, card["number"])
        if agent and agent.role == "worker":
            self.links[agent.id] = claim  # Also when the message is only queued for it.
        previous, self.claim = self.claim, claim
        try:
            yield
        finally:
            self.claim = previous

    def began(self, agent, text):
        """An agent was given something to do."""
        if agent.role != "worker":
            return
        mode = agent.mode or self.session.mode
        internal = isinstance(text, Step)
        if self.claim and agent.id not in self.links:
            self.links[agent.id] = self.claim
        link = self.links.get(agent.id)
        card = self.get(link[1], link[0]) if link else None
        if not card:
            # A conversation taken up again goes on with its unfinished card.
            card = next((item for item in self.all(mode) if item["record"] == agent.record
                         and item["state"] in ("inbox", "needs", "review")), None)
            if not card:
                task = agent.task or (text.shown if internal else str(text))
                if not task:
                    return
                card = self.add(task, str(task), agent.workspace, mode=mode)
            self.links[agent.id] = (mode, card["number"])
            link = self.links[agent.id]
        card = self.ran(agent, dict(card))
        card.update(agent=agent.label, record=agent.record, workspace=card["workspace"] or agent.workspace)
        if not internal and card["state"] in ("done", "review", "needs") and card["runs"]:
            self.noted(card, f"Follow-up: {clip(str(text), 300)}", "you")
        self.move(card, "running", mode=link[0])

    def ran(self, agent, card):
        """``card`` with the piece of work its agent is on now counted as one of its attempts."""
        run = self.session.trail.open.get(agent.id)
        if not run or run in card["runs"]:
            return card
        return dict(card, runs=[*card["runs"], run][-RUNS:])

    def follow(self, agent, fresh):
        """Another agent goes on with this one's work."""
        if agent.id in self.links:
            self.links[fresh.id] = self.links.pop(agent.id)
            if agent.id in self.ours:
                self.ours.add(fresh.id)

    def released(self, record, merged):
        """An agent's copy was merged or thrown away."""
        card = next((item for item in self.all() if item["record"] == record and item["state"] not in CLOSED), None)
        if card:
            self.links = {key: link for key, link in self.links.items() if link != (self.session.mode, card["number"])}
            self.move(dict(card), "done" if merged else "dropped",
                      "Merged." if merged else "You discarded its copy.")

    def restore(self):
        """What was under way when Jarvis last ended did not go on."""
        for card in self.all():
            if card["state"] == "running" or card["waiting"]:
                self.move(dict(card), "needs", "Jarvis was closed while this was under way.")

    # Going on by itself ------------------------------------------------------------------

    def update(self):
        session = self.session
        for key, (mode, number) in list(self.links.items()):
            card, agent = self.get(number, mode), session.fleet.get(key)
            if not card:
                del self.links[key]
            elif not agent:  # It was closed.
                del self.links[key]
                if card["state"] == "running" or card["waiting"]:
                    self.move(dict(card), "inbox", "Its agent was closed before it finished.", mode)
            else:
                self.look(agent, card, mode)
        now = time.monotonic()
        if now - self.looked < LOOK:
            return
        self.looked = now
        self.ours = {key for key in self.ours if session.fleet.get(key)}
        self.sync_tasks()
        self.start_next()

    def look(self, agent, card, mode):
        """Move a card to where its agent's work stands."""
        counted = self.ran(agent, card)
        if counted is not card:
            card = self.keep(counted, mode)
        if card["state"] in CLOSED or card["state"] in ("inbox", "next"):
            return
        asking = next((request for request in self.session.requests if request.owner == agent.id), None)
        if asking:
            why = f"Waiting for your answer: {getattr(asking, 'title', '') or 'a question'}"
            if card["state"] != "needs" or card["why"] != clip(why, 300):
                card = self.move(dict(card), "needs", why, mode)
                card["waiting"] = True
                self.keep(card, mode)
        elif self.working(agent):
            if card["state"] != "running":
                self.move(dict(card), "running", mode=mode)
        elif card["state"] == "running" or card["waiting"]:
            self.settle(agent, dict(card), mode)

    def settle(self, agent, card, mode):
        """Its turn is over, or it is gone for good."""
        if agent.failed:
            self.links.pop(agent.id, None)
            if agent.id in self.ours and card["tries"] < 1:  # One Jarvis started for you, it starts once more.
                card["tries"] += 1
                self.move(card, "next", "Its session stopped, so it is being tried once more.", mode)
                self.session.conductor.stop(agent)
            else:
                self.needs(card, "Its session stopped unexpectedly.", mode)
        elif agent.silence_output:
            self.move(card, "inbox", "You stopped it.", mode)
        elif agent.reply_failed:
            self.needs(card, f"It failed. {agent.activity[-1] if agent.activity else ''}".strip(), mode)
        else:
            self.move(card, "review" if self.unmerged(agent) else "done", mode=mode)

    def needs(self, card, why, mode=""):
        self.move(card, "needs", why, mode)
        session = self.session
        text = f"Card {card['number']}, {clip(card['title'], 70)}, needs you. {why}"
        session.fleet.primary.log("Jarvis", text)
        session.notice("A card needs you.")  # Never its words: it can show on a locked screen.
        if not session.mind.hushed():
            session.announce(text)

    @staticmethod
    def unmerged(agent):
        if not agent.worktree:
            return False
        try:
            return bool(agent.worktree.summary())
        except (GitError, OSError):
            return True  # Better looked at than ticked off.

    def sync_tasks(self):
        """Your open tasks are on the board too, and ticking off either ticks off both."""
        memory = self.session.memory
        tasks = memory.read("tasks.json", [])
        cards = self.all()
        seen = (self.session.mode, tuple((task["number"], task["done"]) for task in tasks),
                tuple((card["task"], card["state"]) for card in cards if card["task"]))
        if seen == self.synced:
            return
        self.synced = seen
        linked = {card["task"]: card for card in cards if card["task"]}
        for task in tasks:
            card = linked.get(task["number"])
            if not card and not task["done"]:
                self.add(task["text"], "", task["workspace"], task=task["number"])
            elif card and task["done"] and card["state"] not in CLOSED:
                self.move(dict(card), "done", "Ticked off.")
            elif card and not task["done"] and card["state"] in CLOSED:
                memory.finish_task(task["number"])

    def ready(self):
        """Queued cards that could start now, the most pressing first."""
        found = []
        for card in self.ordered([card for card in self.all() if card["state"] == "next"]):
            first = self.waits_for(card)
            if first and first["state"] == "dropped":
                self.needs(dict(card), f"It waits for card {first['number']}, which was dropped.")
            elif not first:
                found.append(card)
        return found

    def start_next(self):
        session = self.session
        brain = session.fleet.primary
        if session.args.demo or not self.queue_on() or brain.role != "brain" or not brain.ready:
            return
        for card in self.ready():
            if session.goals.nearly_used("claude"):
                return  # Your plan is nearly used up: it waits rather than spending the rest unasked.
            try:
                if self.start(card):
                    session.announce(f"Starting the next one: {clip(card['title'], 80)}.")
                    return  # One at a time.
            except Refusal as refusal:
                self.needs(dict(card), str(refusal))

    def start(self, card, *, now=False):
        """Put an agent on a card. False when it has to wait its turn; ``now`` says why instead."""
        session, conductor = self.session, self.session.conductor

        def later(why):
            if now:
                raise Refusal(why)
            return False

        card = dict(card)
        if not card["workspace"]:
            raise Refusal("Which project is it for?")
        directory, place = conductor.folder(card["workspace"])
        there = [agent for agent in session.fleet.workers()
                 if overlaps(conductor.checkout(agent), directory) and not agent.failed]
        # One that is done there takes it, with a new conversation: left open it would push the work into a copy.
        reuse = next((agent for agent in there if not agent.worktree and self.spent(agent)), None)
        if not now and (any(self.working(agent) for agent in there) or (there and not reuse)):
            return False  # Someone is writing there. It goes after, not into a copy that must be merged.
        spent = [agent for agent in session.fleet.workers() if agent.id in self.ours and self.spent(agent)]
        full = len(session.fleet.workers()) >= session.fleet.limit
        if full and not reuse and not spent:
            return later(f"{session.fleet.limit} agents are already running. Stop one first.")
        task = card["details"] if card["details"].startswith(card["title"].rstrip("…")) else \
            f"{card['title']}\n\n{card['details']}".strip()
        if card["runs"]:
            task += f"\n\nThis was tried before and did not finish. Look at what is already changed before going on."
        previous, self.claim = self.claim, (session.mode, card["number"])
        try:
            if reuse:
                self.links.pop(reuse.id, None)
                agent = conductor.renew(reuse, task)
            else:
                if full:
                    conductor.stop(spent[0])
                agent = conductor.spawn(directory, task, workspace=place)
        finally:
            self.claim = previous
        self.ours.add(agent.id)
        self.links[agent.id] = (session.mode, card["number"])
        latest = dict(self.find(card["number"]))
        latest.update(agent=agent.label, record=agent.record)
        self.move(latest, "running")
        return True

    def spent(self, agent):
        """Whether its card is finished with and it has nothing else to do."""
        link = self.links.get(agent.id)
        card = self.get(link[1], link[0]) if link else None
        return not self.working(agent) and (not card or card["state"] in CLOSED)
