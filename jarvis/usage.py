"""How many tokens the agents have used in this run, and how large each conversation has grown.

The short one-shot calls that read a reply or think of a remark are not counted."""

from dataclasses import dataclass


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


class Ledger:
    def __init__(self):
        self.counts = {}  # By agent id, so that a closed agent stays counted.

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

    def report(self):
        if not self.counts:
            return "No tokens used yet in this run."
        lines = []
        for count in self.counts.values():
            compacted = f", compacted {count.compactions}×" if count.compactions else ""
            lines.append(f"{count.label} ({count.engine}): context {short(count.context)}{compacted} · "
                         f"{short(count.fresh)} new · {short(count.cached)} cached · {short(count.output)} out")
        totals = [sum(getattr(count, name) for count in self.counts.values()) for name in ("fresh", "cached", "output")]
        lines.append(f"This run: {short(totals[0])} new · {short(totals[1])} cached · {short(totals[2])} out")
        return "\n".join(lines)
