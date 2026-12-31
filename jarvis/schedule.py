"""Things to say or do later: at a time, again and again, or once an agent finishes.

Kept in ``schedule.json`` under Jarvis's own folder, so they survive a restart. They only happen while
Jarvis is running. A reminder that was missed is still given; something to *do* that is more than an hour
late is reported instead of done, because what made sense then may not now.
"""

import time
from datetime import datetime, timedelta

from .conductor import Refusal
from .pair import Step

FILE = "schedule.json"
ACTIONS = ("remind", "do", "brief")
LATE = 3600  # Seconds after which something to do is no longer done on its own.
SHORTEST = 5  # Minutes between repeats.
CLOCK = "%Y-%m-%d %H:%M"


def spoken_time(moment):
    return datetime.fromtimestamp(moment).strftime("%A %d %B at %H:%M")


def when(at="", in_minutes=None, now=None):
    """The moment meant by "2026-03-01 09:00", "09:00" or a number of minutes from now."""
    now = now or datetime.now()
    if in_minutes is not None:
        if in_minutes <= 0:
            raise Refusal("Give a time in the future.")
        return (now + timedelta(minutes=in_minutes)).timestamp()
    at = at.strip().replace("T", " ")
    try:
        if len(at) <= 5:  # A time of day alone is its next occurrence.
            clock = datetime.strptime(at, "%H:%M")
            moment = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
            return (moment + timedelta(days=moment <= now)).timestamp()
        moment = datetime.strptime(at, CLOCK)
    except ValueError as error:
        raise Refusal("Give the time as YYYY-MM-DD HH:MM or HH:MM, or give in_minutes.") from error
    if moment <= now:
        raise Refusal(f"{at} has passed. It is {now.strftime(CLOCK)} now.")
    return moment.timestamp()


def interval(repeat):
    """Minutes for "every 30", or None."""
    head, _, number = repeat.partition(" ")
    return int(number) if head == "every" and number.isdigit() else None


def following(due, repeat, now):
    """The next time after ``now`` that a repeating item is due."""
    moment = datetime.fromtimestamp(due)
    minutes = interval(repeat)
    if minutes:
        step = timedelta(minutes=minutes)
        moment += step * (int((now - due) // step.total_seconds()) + 1)
        return moment.timestamp()
    step = timedelta(days=7 if repeat == "weekly" else 1)
    while moment.timestamp() <= now or (repeat == "weekdays" and moment.weekday() > 4):
        moment += step
    return moment.timestamp()


def reminder(item, late):
    """What is said for a reminder, ``late`` seconds after it was due."""
    return f"From earlier, a reminder: {item['what']}" if late > 120 else f"Reminder: {item['what']}"


class Schedule:
    def __init__(self, session):
        self.session = session
        self.checked = 0.0
        self.unsaid = []  # Reminders waiting for a moment to be said.

    def items(self):
        return self.session.config.read(FILE, [])

    def save(self, items):
        self.session.config.write(FILE, items)

    def add(self, what, *, action="remind", at="", in_minutes=None, repeat="", after=""):
        what = " ".join(what.split())
        repeat = " ".join(repeat.lower().split())
        if not what and action != "brief":
            raise Refusal("What should happen?")
        if action not in ACTIONS:
            raise Refusal("The action is remind, do or brief.")
        if repeat and repeat not in {"daily", "weekdays", "weekly"} and (interval(repeat) or 0) < SHORTEST:
            raise Refusal(f"Repeat is daily, weekdays, weekly or 'every N' minutes, N at least {SHORTEST}.")
        items = self.items()
        item = {"id": max((entry["id"] for entry in items), default=0) + 1, "what": what or "Brief me",
                "action": action, "repeat": repeat, "after": after.strip().lower(), "due": None}
        if item["after"]:
            if repeat or at or in_minutes is not None:
                raise Refusal("Something that waits for an agent has no time or repeat.")
        else:
            item["due"] = when(at, in_minutes)
            if repeat == "weekdays" and datetime.fromtimestamp(item["due"]).weekday() > 4:
                item["due"] = following(item["due"], repeat, item["due"])
        self.save([*items, item])
        return item

    def describe(self, item):
        timing = f"when {item['after']} finishes" if item["after"] else spoken_time(item["due"])
        again = f", repeating {item['repeat']}" if item["repeat"] else ""
        return f"{item['id']}. {item['action']}: {item['what']} ({timing}{again})"

    def listing(self):
        return "\n".join(map(self.describe, self.items())) or "Nothing is scheduled."

    def cancel(self, which):
        """Drop one by its number or by words from it. Returns what was dropped, or None."""
        which = str(which).strip().lower()
        items = self.items()
        matches = [item for item in items if str(item["id"]) == which
                   or (which and not which.isdigit() and which in item["what"].lower())]
        if len(matches) != 1:
            return None
        self.save([item for item in items if item is not matches[0]])
        return matches[0]["what"]

    # When things happen --------------------------------------------------------

    def agent_finished(self, agent, failed):
        """Release, or give up on, whatever was waiting for this agent."""
        name = agent.name.lower()
        kept = []
        for item in self.items():
            if not name or item["after"] != name:
                kept.append(item)
            elif failed:
                self.tell(f"{agent.label} did not finish, so I have not done this: {item['what']}")
            else:
                kept.append({**item, "after": "", "due": time.time(), "because": f"{agent.label} has finished."})
        self.save(kept)

    def tell(self, text):
        session = self.session
        session.fleet.primary.log("Jarvis", text)
        session.notice("A reminder is due.")  # Never the words: it can show on a locked screen.
        if not session.mind.hushed():
            session.announce(text)

    def remind(self, text):
        """Out loud and as a notification: on the phone when it is connected, otherwise on the Mac."""
        session = self.session
        session.fleet.primary.log("Jarvis", text)
        if session.phone.connected:
            session.phone.alert(text)
        else:
            session.alert(text)
            session.phone.nudge()  # In case it can still be woken. That carries no words.
        if not session.mind.hushed():
            self.unsaid.append(text)
            self.say()
        if not session.args.demo:
            session.memory.journal(f"Reminder given: {text}")

    def say(self):
        """Say what is due, without waiting for a pending approval, but never over you or into a call."""
        session = self.session
        if self.unsaid and not (session.busy_hearing() or session.mic_in_use):
            session.heads_up(" ".join(self.unsaid))
            self.unsaid.clear()

    def free(self):
        """Whether Jarvis itself can take on something now."""
        session = self.session
        primary = session.fleet.primary
        return (primary.ready and not primary.busy and not session.requests and not session.awaiting()
                and not session.talking and not session.transcribing and not session.review)

    def update(self):
        now = time.time()
        if now - self.checked < 1:
            return
        self.checked = now
        session = self.session
        self.say()
        items = self.items()
        for item in list(items):
            if item["after"]:
                if not session.fleet.find(item["after"]):
                    items.remove(item)
                    self.save(items)
                    self.tell(f"{item['after'].title()} is no longer running, so I have not done this: {item['what']}")
                continue
            if item["due"] > now:
                continue
            late = now - item["due"]
            brain = session.fleet.primary.role == "brain" and not session.args.demo
            if item["action"] == "do" and brain and late <= LATE and not self.free():
                continue  # As soon as Jarvis is free.
            # Settled before it happens, so that nothing can happen twice.
            items.remove(item)
            if item["repeat"]:
                items.append({**item, "due": following(item["due"], item["repeat"], now)})
            self.save(items)
            self.happen(item, late, brain)
            if item["action"] == "do":
                return  # One thing at a time.

    def happen(self, item, late, brain):
        session = self.session
        what = item["what"]
        session.trail.add("automation", what, f"Scheduled, {item['repeat']}" if item["repeat"] else "Scheduled",
                          "missed" if late > LATE and item["action"] != "remind" else "started")
        if item["action"] == "brief":
            if late <= LATE:
                self.tell(session.mind.briefing())
        elif item["action"] == "remind":
            self.remind(reminder(item, late))
        elif late > LATE:
            self.tell(f"I did not do this, due {spoken_time(item['due'])}, because I was not running: {what}")
        elif not brain:
            self.tell(f"It is time for this, which needs me back in charge to do: {what}")
        else:
            because = item.get("because", "It is time.")
            session.dispatch(session.fleet.primary,
                             Step(f"{because} Now do what the user scheduled earlier: {what}", shown=f"Scheduled: {what}"),
                             voice=True)
