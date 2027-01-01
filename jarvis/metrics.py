"""How the work goes: time on each card and time it waited on you, how often it succeeds, what it cost, and how fast
the plan limits are being used up. Counted by plain code from the cards and the record, so it costs no tokens."""

import statistics
import time

BURN = "burn.json"  # How used each plan window was, over time.
SAMPLES, LOOK = 600, 60.0  # Readings kept, and seconds between looks.
CARDS = 40  # Cards listed, the most costly in time first.
# What can be charted, and what it can be split by.
MEASURES = {"cards": "Cards", "finished": "Cards finished", "runs": "Pieces of work", "failed": "Work that failed",
            "tokens": "New tokens", "hours": "Hours of work", "waiting": "Hours waiting on you", "retries": "Retries",
            "commands": "Commands run"}
BY = {"day": "day", "project": "project", "agent": "agent", "engine": "engine", "state": "state",
      "priority": "priority"}
RANKS = {-1: "low", 0: "normal", 1: "high", 2: "urgent"}


def day(at):
    return time.strftime("%Y-%m-%d", time.localtime(at))


def waited(card, now):
    """Seconds a card has spent needing you."""
    held = now - card.get("entered", now) if card["state"] == "needs" else 0
    return card.get("waited", 0) + held


class Metrics:
    def __init__(self, session):
        self.session = session
        self.looked = float("-inf")

    def runs(self, since):
        return self.session.trail.read(
            "SELECT id, kind, who, engine, workspace, state, began, ended, steps, failed, fresh, output FROM work "
            "WHERE began >= ?", since)

    def rows(self, days):
        """One row for every card made or changed lately, with what its work came to."""
        now = time.time()
        since = now - days * 86400
        cards = [card for card in self.session.cards.all() if card["updated"] >= since]
        keys = [key for card in cards for key in card["runs"]]
        by_id = {run["id"]: run for start in range(0, len(keys), 500)  # The record is long: only these are read.
                 for run in self.session.trail.some(keys[start:start + 500], most=500)}
        found = []
        for card in cards:
            runs = [by_id[key] for key in card["runs"] if key in by_id]
            found.append({
                "number": card["number"], "title": card["title"], "project": card["workspace"], "state": card["state"],
                "priority": RANKS.get(card["priority"], "normal"), "agent": card["agent"], "created": card["created"],
                "finished": card["finished"], "goes": len(card["runs"]), "retries": card["tries"],
                "failed": sum(run["state"] == "failed" for run in runs),
                "worked": sum((run["ended"] or now) - run["began"] for run in runs),
                "waited": waited(card, now), "tokens": sum(run["fresh"] + run["output"] for run in runs),
                "engine": runs[-1]["engine"] if runs else "",
                "spans": [{"began": run["began"], "ended": run["ended"], "state": run["state"], "who": run["who"]}
                          for run in runs]})
        return found

    def report(self, days=30):
        now = time.time()
        since = now - days * 86400
        rows = self.rows(days)
        jobs = [run for run in self.runs(since) if run["kind"] != "talk" and run["state"] != "running"]
        finished = [row for row in rows if row["state"] == "done" and row["finished"] >= since]
        elapsed = [row["finished"] - row["created"] for row in finished]
        summary = {
            "cards": len(rows), "finished": len(finished),
            "success": round(100 * sum(run["state"] == "done" for run in jobs) / len(jobs)) if jobs else None,
            "failed": sum(run["state"] == "failed" for run in jobs), "retries": sum(row["retries"] for row in rows),
            "worked": sum(row["worked"] for row in rows), "waited": sum(row["waited"] for row in rows),
            "tokens": sum(row["tokens"] for row in rows),
            "typical": statistics.median(elapsed) if elapsed else None}
        rows.sort(key=lambda row: row["worked"] + row["waited"], reverse=True)
        return {"summary": summary, "cards": [{key: value for key, value in row.items() if key != "spans"}
                                              for row in rows[:CARDS]],
                "burn": [sample for sample in self.samples() if sample["at"] >= since]}

    def measure(self, measure, by="day", days=30):
        """[{name, value}] for a chart: ``measure`` split by ``by`` over the last ``days``."""
        now = time.time()
        since = now - days * 86400
        totals = {}

        def add(key, amount):
            totals[key or "none"] = totals.get(key or "none", 0) + amount

        if measure in ("cards", "finished", "waiting", "retries"):
            for row in self.rows(days):
                if measure == "finished" and not (row["state"] == "done" and row["finished"] >= since):
                    continue
                at = row["finished"] if measure == "finished" else row["created"]
                key = {"day": day(at), "project": row["project"], "agent": row["agent"], "engine": row["engine"],
                       "state": row["state"], "priority": row["priority"]}.get(by)
                add(key, {"waiting": row["waited"] / 3600, "retries": row["retries"]}.get(measure, 1))
        elif measure == "commands":
            # Counted where they are kept, as a year of them is a lot to carry over: by the quarter of an hour for days,
            # since every time zone begins its day on one.
            column = {"day": "CAST(at / 900 AS INT)", "project": "workspace", "agent": "who",
                      "state": "state"}.get(by, "''")
            for event in self.session.trail.read(
                    f"SELECT MIN(at) AS at, {column} AS name, COUNT(*) AS number FROM event "
                    "WHERE kind = 'command' AND at >= ? GROUP BY name", since):
                add(day(event["at"]) if by == "day" else event["name"], event["number"])
        else:
            for run in self.runs(since):
                if measure == "failed" and run["state"] != "failed":
                    continue
                key = {"day": day(run["began"]), "project": run["workspace"], "agent": run["who"],
                       "engine": run["engine"], "state": run["state"]}.get(by)
                add(key, {"tokens": run["fresh"] + run["output"],
                          "hours": ((run["ended"] or now) - run["began"]) / 3600}.get(measure, 1))
        if by == "day":  # Every day of the span, so that a quiet one shows as one.
            names = [day(now - back * 86400) for back in range(min(days, 90) - 1, -1, -1)]
            return [{"name": name, "value": round(totals.get(name, 0), 2)} for name in names]
        ordered = sorted(totals.items(), key=lambda item: item[1], reverse=True)[:12]
        return [{"name": name, "value": round(value, 2)} for name, value in ordered]

    # Plan limits -------------------------------------------------------------------

    def samples(self):
        found = self.session.config.read(BURN, {}).get("samples")
        return found if isinstance(found, list) else []

    def update(self):
        """Note how used each plan window is, when that has changed."""
        now = time.monotonic()
        if now - self.looked < LOOK:
            return
        self.looked = now
        ledger, at = self.session.ledger, time.time()
        samples = list(self.samples())
        latest = {(one["engine"], one["window"]): one["used"] for one in samples}
        fresh = []
        for engine in ledger.limits:
            for window in ledger.windows(engine, at):
                used = 100 if window.get("reached") else window.get("used")
                if used is not None and latest.get((engine, window["window"])) != used:
                    fresh.append({"at": at, "engine": engine, "window": window["window"], "used": used})
        if fresh:
            self.session.config.write(BURN, {"samples": (samples + fresh)[-SAMPLES:]})
