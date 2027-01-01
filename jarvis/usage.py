"""How many tokens the agents have used in this run, how large each conversation has grown, and how
much of your plan each CLI says is used.

The short one-shot calls that read a reply or think of a remark are not counted. Plan usage is only
what a CLI has reported: with no report, or one whose window has since reset, it is unknown."""

import time
from dataclasses import dataclass

NEARLY = 80  # Percent of a window at which new work comes with a warning.
UNDATED = 3600  # A figure without a reset time is trusted this long.
NAMES = {"claude": "Claude", "codex": "Codex"}
# A conversation is read whole at every step, cheaply only while the service still holds it, which is an hour at most.
# So after a pause a long one is not worth going on with: seconds of pause, and tokens past which that holds.
PAUSES = ((900, 50_000), (3600, 30_000))
WORN = (3600, 100_000)  # The same for an agent, which has more to lose: it has to look at the project again.


def spent(context, idle):
    """Whether beginning again costs less than going on with a conversation of this size after this pause."""
    return any(idle >= pause and context > size for pause, size in PAUSES)


@dataclass
class Count:
    label: str
    engine: str
    fresh: int = 0  # Input read for the first time, including what was written to the cache.
    cached: int = 0  # Input read again from the cache.
    output: int = 0
    context: int = 0  # Size of the conversation at the last model call.
    compactions: int = 0


def short(number):
    if number < 1000:
        return str(number)
    if number < 1_000_000:
        return f"{number / 1000:.0f}k"
    return f"{number / 1_000_000:.1f}M"


def clock(moment, now):
    day = "" if time.localtime(moment)[:3] == time.localtime(now)[:3] else time.strftime("%A ", time.localtime(moment))
    return day + "at " + time.strftime("%H:%M", time.localtime(moment))


class Ledger:
    def __init__(self):
        self.counts = {}  # By agent id, so that a closed agent stays counted.
        self.limits = {}  # Plan windows by engine, then by the window's name.

    def limit(self, engine, windows, now=None):
        """Take in what a CLI just reported. An update may name only some fields."""
        now = now or time.time()
        known = self.limits.setdefault(engine, {})
        for window in windows or []:
            before = known.get(window["window"], {})
            if window.get("resets") and window["resets"] != before.get("resets"):
                before = {}  # A new window: the old figure says nothing about it.
            given = {name: value for name, value in window.items() if value is not None}
            known[window["window"]] = {**before, **given, "seen": now}

    def windows(self, engine, now):
        def holds(window):
            resets = window.get("resets")
            return resets > now if resets else now - window["seen"] < UNDATED

        return [window for window in self.limits.get(engine, {}).values()
                if holds(window) and (window.get("used") is not None or window.get("reached"))]

    def said(self, window, now):
        used = window.get("used")
        of = f"the {window['window']}"
        text = f"{of} is used up" if window.get("reached") else f"{used}% of {of} used"
        return text + (f", resets {clock(window['resets'], now)}" if window.get("resets") else "")

    def plan(self, engine, now=None):
        now = now or time.time()
        name = NAMES.get(engine, engine)
        found = [self.said(window, now) for window in self.windows(engine, now)]
        return f"{name} plan: {'; '.join(found)}." if found else f"{name} plan usage: unknown."

    def warning(self, engine, now=None):
        """A sentence to say before more work, or "" when nothing reported is close to a limit."""
        now = now or time.time()
        close = [self.said(window, now) for window in self.windows(engine, now)
                 if window.get("reached") or (window.get("used") or 0) >= NEARLY]
        return f"Heads up on your {NAMES.get(engine, engine)} plan: {'; '.join(close)}." if close else ""

    def ends(self, engine, now=None):
        """When what is used up can be used again, or None when that was not said."""
        now = now or time.time()
        return max((window["resets"] for window in self.windows(engine, now)
                    if window.get("reached") and window.get("resets")), default=None)

    def of(self, agent):
        if agent.id not in self.counts:
            self.counts[agent.id] = Count(agent.label, agent.engine_key)
        return self.counts[agent.id]

    def context(self, agent, size):
        agent.context = self.of(agent).context = size

    def compacted(self, agent):
        self.of(agent).compactions += 1

    def add(self, agent, used):
        count = self.of(agent)
        for name in ("fresh", "cached", "output"):
            setattr(count, name, getattr(count, name) + used.get(name, 0))

    def report(self, now=None):
        engines = sorted({count.engine for count in self.counts.values()} | set(self.limits))
        lines = [self.plan(engine, now) for engine in engines if engine in NAMES]
        if not self.counts:
            return "\n".join([*lines, "No tokens used yet in this run."])
        for count in self.counts.values():
            compacted = f", compacted {count.compactions}×" if count.compactions else ""
            lines.append(f"{count.label} ({count.engine}): context {short(count.context)}{compacted} · "
                         f"{short(count.fresh)} new · {short(count.cached)} cached · {short(count.output)} out")
        totals = [sum(getattr(count, name) for count in self.counts.values()) for name in ("fresh", "cached", "output")]
        lines.append(f"This run: {short(totals[0])} new · {short(totals[1])} cached · {short(totals[2])} out")
        return "\n".join(lines)
