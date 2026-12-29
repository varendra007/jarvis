"""Reminders while Jarvis is closed. Jarvis Wake runs this when one is due:

    python3 -m jarvis.reminders [--silent]

It only reminds. Something to do, or a briefing, waits for Jarvis itself. A running Jarvis reminds you
itself, so this gives way to it.
"""

import argparse
import os
import subprocess
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from . import handsfree, mac, push
from .memory import Memory, Store
from .mind import in_hours
from .schedule import FILE, following, reminder


def take(config, now):
    """The reminders that are due, taken off the schedule before they are given, so none is given twice."""
    kept, found = [], []
    for item in config.read(FILE, []):
        if item["action"] != "remind" or item.get("after") or item["due"] > now:
            kept.append(item)
            continue
        found.append(item)
        if item["repeat"]:
            kept.append({**item, "due": following(item["due"], item["repeat"], now)})
    if found:
        config.write(FILE, kept)
    return found


def speak(text):
    with suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(["/usr/bin/say", "--", text], timeout=120, check=False)


def deliver(home, *, silent=False, now=None):
    """Give what is due: said, unless ``silent`` or in quiet hours, and notified. Returns what was given."""
    running = handsfree.claim(home)  # Held only while the schedule is changed, as Jarvis would change it.
    if running is None:
        return []
    now = now or time.time()
    try:
        config = Store(home)
        found = take(config, now)
    finally:
        running.close()
    settings = config.read("config.json", {})
    memory = Memory(home / "modes" / settings.get("mode", "home"))
    texts = [reminder(item, now - item["due"]) for item in found]
    for text in texts:
        if settings.get("notifications", True) is not False:
            with suppress(mac.MacError, OSError):
                mac.notify(text)
            with suppress(push.PushError, OSError):
                push.send(home)  # A buzz without words, when your phone has asked for them.
        memory.journal(f"Reminder given while Jarvis was closed: {text}")
    if texts and not silent and not in_hours(settings.get("quiet_hours", ""), datetime.now().time()):
        speak(" ".join(texts))
    return texts


def main():
    parser = argparse.ArgumentParser(description="Give the reminders that are due while Jarvis is closed.")
    parser.add_argument("--silent", action="store_true", help="notify without speaking, as when audio is playing")
    deliver(Path(os.environ.get("JARVIS_HOME", "~/.jarvis")).expanduser().resolve(),
            silent=parser.parse_args().silent)


if __name__ == "__main__":
    main()
