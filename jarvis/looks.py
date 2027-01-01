"""How the board looks: its colours, the views you keep and the charts on it. Jarvis sets them when you ask in words,
and the page has buttons for the same."""

import time

from .conductor import Refusal
from .metrics import BY, MEASURES

FILE = "looks.json"
THEMES = ("lagoon", "ocean", "forest")  # Blue-green, blue and green.
LAYOUTS = ("board", "list", "timeline")
LANES = ("", "workspace", "agent")
VIEWS, CHARTS = 20, 12
WORTH = 50  # Times as long as a chart took to count, its figures are kept.


def words(text, most):
    return " ".join(str(text or "").split())[:most]


class Looks:
    def __init__(self, session):
        self.session = session
        self.counted = {}  # Figures of charts, and until when they hold.

    def get(self):
        found = self.session.config.read(FILE, {})
        theme = found.get("theme")
        return {"theme": theme if theme in THEMES else THEMES[0],
                "views": [item for item in found.get("views", []) if isinstance(item, dict) and item.get("name")],
                "charts": [item for item in found.get("charts", [])
                           if isinstance(item, dict) and item.get("measure") in MEASURES and item.get("by") in BY]}

    def keep(self, **changed):
        self.session.config.write(FILE, {**self.get(), **changed})
        self.session.trail.touch()

    def theme(self, name):
        if name not in THEMES:
            raise Refusal(f"The colours are {', '.join(THEMES)}.")
        self.keep(theme=name)
        return f"The board is {name} now."

    def save_view(self, name, layout="board", project="", lanes="", search=""):
        name = words(name, 40)
        if not name:
            raise Refusal("A view needs a name.")
        if layout not in LAYOUTS or lanes not in LANES:
            raise Refusal(f"A view is a {', '.join(LAYOUTS)}, with lanes by workspace, agent or none.")
        others = [item for item in self.get()["views"] if item["name"].lower() != name.lower()]
        if len(others) >= VIEWS:
            raise Refusal("There are too many views. Remove one first.")
        self.keep(views=others + [{"name": name, "layout": layout, "project": words(project, 60), "lanes": lanes,
                                   "search": words(search, 80)}])
        return f"Saved the view “{name}”."

    def add_chart(self, measure, by="day", days=30, title=""):
        if measure not in MEASURES or by not in BY:
            raise Refusal(f"Chart one of {', '.join(MEASURES)}, by {', '.join(BY)}.")
        try:
            days = min(max(int(days or 30), 1), 365)
        except (TypeError, ValueError):
            days = 30
        title = words(title, 60) or f"{MEASURES[measure]} by {BY[by]}, {days} days"
        charts = [item for item in self.get()["charts"] if item["title"].lower() != title.lower()]
        if len(charts) >= CHARTS:
            raise Refusal("The board has all the charts it can hold. Remove one first.")
        number = max((item.get("id", 0) for item in self.get()["charts"]), default=0) + 1
        self.keep(charts=charts + [{"id": number, "title": title, "measure": measure, "by": by, "days": days}])
        return f"Added the chart “{title}” to the board."

    def remove(self, name):
        """A view or a chart, by its name or words from it."""
        wanted, looks = words(name, 60).lower(), self.get()
        for kind, field in (("views", "name"), ("charts", "title")):
            found = [item for item in looks[kind] if item[field].lower() == wanted] or \
                    [item for item in looks[kind] if wanted and wanted in item[field].lower()]
            if len(found) == 1:
                self.keep(**{kind: [item for item in looks[kind] if item is not found[0]]})
                return f"Removed “{found[0][field]}”."
        raise Refusal(f"No one view or chart matches “{name}”.")

    def charts(self):
        """The charts with their figures. Those that take a while to count are kept for a while."""
        return [{**chart, "points": self.points(chart["measure"], chart["by"], chart["days"])}
                for chart in self.get()["charts"]]

    def points(self, *which):
        points, until = self.counted.get(which, (None, 0))
        began = time.monotonic()
        if began >= until:
            points = self.session.metrics.measure(*which)
            now = time.monotonic()
            self.counted[which] = points, now + (now - began) * WORTH
        return points
