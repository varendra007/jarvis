"""Small things done on the spot, with no model: the time, timers, simple reminders, the volume, the battery and
your list. A sentence is taken only when all of it fits; anything else goes to Jarvis as usual."""

import re
import time

from . import mac

UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
AMOUNT = r"(?P<amount>an? half|half an?|\d{1,4}|an?|(?:[a-z]+)(?:[ -][a-z]+)?)"
UNIT = r"(?P<unit>second|sec|minute|min|hour|hr)s?"
POLITE = re.compile(r"^(?:(?:hey |ok |okay )?jarvis |please |can you |could you |would you |will you )+|"
                    r"(?: please| for me| jarvis)+$")
TIME = {"what time is it", "what s the time", "what is the time", "tell me the time", "time", "what time is it now"}
DATE = {"what day is it", "what s the date", "what is the date", "what s today s date", "what is today s date",
        "what day is it today", "what is the date today", "what s the date today", "what s today", "date"}
BATTERY = {"how much battery do i have", "how much battery is left", "battery", "what s my battery", "battery level",
           "how s the battery", "what s the battery level", "how s my battery"}
TIMER = (re.compile(rf"^(?:set|start) (?:a |an |the )?timer (?:for |to )?{AMOUNT} {UNIT}$"),
         re.compile(rf"^(?:(?:set|start) )?(?:a |an )?{AMOUNT} {UNIT} timer$"))
REMIND = (re.compile(rf"^remind me in {AMOUNT} {UNIT},? (?:to |that |about )?(?P<what>.+)$", re.I | re.S),
          re.compile(rf"^remind me (?:to |that |about )?(?P<what>.+?) in {AMOUNT} {UNIT}$", re.I | re.S))
# What only the conversation explains, or a condition, is for Jarvis itself.
UNCLEAR = re.compile(r"\b(?:it|this|that|these|those|them|if|unless|every)\b", re.I)
VOLUME = re.compile(r"^(?:(?:set|turn|put) )?(?:the |my )?volume (?:to |at )?(?P<level>\d{1,3})(?: percent)?$")
LOUDER = {"volume up", "turn the volume up", "turn up the volume", "louder"}
QUIETER = {"volume down", "turn the volume down", "turn down the volume"}
ADD = re.compile(r"^(?:add|put) (?P<what>.+?) (?:to|on) (?:(?:my |the )?(?:to[ -]?do(?:s| list)?|task list)|my (?:tasks|list))$", re.I | re.S)
LIST = {"what s on my to do list", "what is on my to do list", "show my to do list", "my to do list", "what are my tasks",
        "show my tasks", "list my tasks", "what s on my list", "what s on my todo list"}


def number(words):
    """The number said, or None: 25, "twenty five", "a", "half an"."""
    words = words.lower().replace("-", " ").strip()
    if words in ("a", "an"):
        return 1
    if words in ("half a", "half an", "a half", "an half"):
        return 0.5
    if words.isdigit():
        return int(words)
    first, _, second = words.partition(" ")
    if first in TENS:
        if not second:
            return 20 + 10 * TENS.index(first)
        return 20 + 10 * TENS.index(first) + UNITS.index(second) if second in UNITS[1:10] else None
    return UNITS.index(words) if words in UNITS[1:] else None


def span(match):
    """(minutes, how it is said) or None."""
    amount = number(match["amount"])
    if not amount:
        return None
    unit = {"sec": "second", "min": "minute", "hr": "hour"}.get(match["unit"].lower(), match["unit"].lower())
    minutes = amount * {"second": 1 / 60, "minute": 1, "hour": 60}[unit]
    if amount == 0.5:
        return minutes, f"half {'an hour' if unit == 'hour' else 'a ' + unit}"
    return minutes, f"{amount} {unit}{'' if amount == 1 else 's'}"


def clean(text):
    text = " ".join(text.split()).strip(" .!?,")
    text = re.sub(r"^(?:(?:hey |ok(?:ay)? )?jarvis[, ]+|please[, ]+|(?:can|could|would|will) you (?:please )?)+", "", text,
                  flags=re.I)
    return re.sub(r"(?:[, ]+(?:please|jarvis|for me))+$", "", text, flags=re.I)


def on_mac(session, action, say):
    """Off the main thread, since the Mac may take a moment. ``action`` returns what to say, or ""."""
    def run():
        try:
            line = action()
        except (mac.MacError, OSError) as error:
            line = f"That didn't work: {error}"
        if line:
            session.events.put(("later", None, "call", lambda: say(line)))

    session.in_background(run)


def take(session, text, phrase, say):
    """Do it if this is one of these. True when it was."""
    phrase = POLITE.sub("", POLITE.sub("", phrase)).strip()
    words = clean(text)
    if phrase in TIME:
        say(f"It's {time.strftime('%H:%M')}.")
        return True
    if phrase in DATE:
        now = time.localtime()
        say(f"It's {time.strftime('%A', now)}, {now.tm_mday} {time.strftime('%B %Y', now)}.")
        return True
    for pattern in TIMER:
        match = pattern.match(phrase)
        length = match and span(match)
        if length:
            session.schedule.add(f"your timer for {length[1]} is up", in_minutes=length[0])
            say(f"{length[1][:1].upper()}{length[1][1:]}, starting now.")
            return True
    for pattern in REMIND:
        match = pattern.match(words)
        length = match and not UNCLEAR.search(match["what"]) and span(match)
        if length:
            session.schedule.add(match["what"], in_minutes=length[0])
            say(f"I'll remind you in {length[1]}.")
            return True
    match = VOLUME.match(phrase)
    if (match and int(match["level"]) <= 100) or phrase in LOUDER | QUIETER:
        step = 12 if phrase in LOUDER else -12
        on_mac(session, lambda: mac.volume(int(match["level"]) if match else None, step), say)
        return True
    if phrase in BATTERY:
        on_mac(session, mac.battery, say)
        return True
    match = ADD.match(words)
    if match:
        session.memory.add_task(match["what"])
        say("It's on your list.")
        return True
    if phrase in LIST:
        tasks = session.memory.tasks()
        say("Your list: " + "; ".join(task["text"] for task in tasks[:10]) + "." if tasks else "Your list is empty.")
        return True
    return False
