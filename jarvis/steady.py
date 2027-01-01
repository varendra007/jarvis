"""Keeps what you asked for from getting lost when something underneath fails.

A session that ends by itself is started again where it was, and carries on with what it was doing. A request
the line or the service failed on is sent again. One that met the limit of a plan goes to the other engine or
waits for the limit to end. You hear about it when it takes long enough to notice, never as silence.
"""

import time

from .pair import Step
from .usage import clock

AGAIN = """\
The connection dropped while you were on what follows. Carry on from where you were: look at what is already done \
and do not repeat it. If nothing was done yet, do it now.

{text}"""
TAKEN_OVER = """\
{who} began this and cannot go on, so it is yours now. Look first at what is already changed in this folder, keep \
what is good and finish it.

{text}"""
DROPS = {"brain": (0, 2, 10, 30, 60)}  # Seconds before each new start. For Jarvis itself the last one repeats.
DROPS_ELSE = (0, 5)
FAULTS = (5, 30, 60, 120)  # The CLI has already tried for minutes when it reports one.
AFTER = 600  # Seconds without trouble after which it counts from the start again.
LIVED = 20  # Seconds after which a process that said nothing had still opened its conversation.
UNKNOWN_RESET = 900
SPARE = 30  # Seconds past a limit's end, for clocks that differ.
MOMENT = 8  # Seconds of silence after your words before one is acknowledged.
STILL = (30, 120)  # Seconds until the first word about a request a helper session works on, and between later ones.
HUNG, HUNG_IN_TOOL = 300, 1200  # Seconds without a sign of life.
SOUND = (1, 3, 10, 30, 60)  # Seconds before each new start of the audio helper.
HELPERS = {"secretary": "I'm still going through your calendar and mail.",
           "services": "I'm still working in your connected services.",
           "browser": "I'm still working in your browser.",
           "research": ""}  # progress.py speaks for that one.
NAMES = {"claude": "Claude", "codex": "Codex"}
SIGN_IN = {"claude": "Claude isn't signed in on this Mac. Run claude in a terminal, sign in, and ask me again.",
           "codex": "Codex isn't signed in on this Mac. Run codex login in a terminal, and ask me again."}
OTHER = {"claude": "codex", "codex": "claude"}


class Resent(Step):
    """A prompt sent a second time: not a new request of yours. ``of`` is the one it repeats."""

    def __new__(cls, of, wrap=AGAIN):
        of = getattr(of, "of", of)
        step = super().__new__(cls, wrap.replace("{text}", str(of)), "", getattr(of, "voiced", True))
        step.of = of
        return step


class Hold:
    def __init__(self, agent, at, act, why=""):
        self.agent, self.at, self.act, self.why = agent, at, act, why


class Steady:
    def __init__(self, session):
        self.session = session
        self.held = {}  # agent id → Hold: something to do for it later.
        self.troubles = {}  # agent id, or "brain" → (how many in a row, when the last one was)
        self.told = {}  # agent id → when you last heard that it is still at it
        self.sound = None  # When the audio helper is started again.
        self.sounds = []  # When it stopped before.
        self.wanted = (False, False)  # Whether the microphone and the voice were on.

    def key(self, agent):
        return "brain" if agent.role == "brain" else agent.id  # A new conversation of Jarvis's is still Jarvis.

    def troubled(self, agent):
        return self.key(agent) in self.troubles

    def count(self, agent):
        many, last = self.troubles.get(self.key(agent), (0, 0))
        many = many if time.time() - last < AFTER else 0
        self.troubles[self.key(agent)] = (many + 1, time.time())
        return many

    def well(self, agent):
        """A turn ended as it should."""
        self.troubles.pop(self.key(agent), None)
        self.told.pop(agent.id, None)

    def say(self, agent, text):
        self.session.log("Jarvis", text)
        self.session.trail.add("system", text, agent=agent)
        if agent.role == "brain":
            self.session.speak(text)
        else:
            self.session.announce(text)

    # A session that ended ---------------------------------------------------------

    def lost(self, agent):
        """Its process ended by itself. True when it is being started again."""
        session = self.session
        if (session.args.demo or agent.role == "partner" or session.pairs.of(agent) or session.talks.involves(agent)
                or (agent.role == "research" and session.research.deep)
                or (agent.role != "brain" and not agent.session_id) or not agent.options):
            return False
        waits = DROPS.get(agent.role, DROPS_ELSE)
        many = self.count(agent)
        if many >= len(waits) and agent.role != "brain":
            return False
        under_way = agent.busy and agent.sent
        if agent.engine:
            agent.engine.close()
            agent.engine = None
        session.remove_requests(agent)
        # One that ended before it said anything could not go on with its conversation, so it gets a new one.
        lived = agent.alive or time.monotonic() - agent.began_at > LIVED
        resumed = agent.session_id if lived else ""
        agent.options.resume, agent.options.fork, agent.options.session_id = resumed, False, ""
        agent.ready = agent.busy = agent.failed = agent.alive = False
        agent.partial = ""
        if agent.role == "brain":
            session.brain.told.clear()  # What was just sent may never have arrived.
            if not resumed:
                session.brain.recalled.clear()
                session.brain.hand_over()
        if under_way and not agent.silence_output:
            agent.pending_prompts.appendleft(Resent(agent.sent))
        agent.log("System", "The connection dropped. Picking up where it was.")
        session.trail.add("system", "The connection dropped and was opened again", agent=agent)
        if agent.role == "brain" and many == 2:
            self.say(agent, "I keep losing my connection to Claude. I've kept what you asked, and I'm still trying.")
        self.held[agent.id] = Hold(agent, time.time() + waits[min(many, len(waits) - 1)], self.relaunch, "drop")
        return True

    def relaunch(self, agent):
        if self.session.launch(agent):
            agent.heard_at = time.monotonic()
        elif not self.lost(agent):
            self.session.conductor.unsent(agent, "stopped unexpectedly")

    # A turn that failed -------------------------------------------------------------

    def fault(self, agent, error):
        """An engine reported an error. True when it is dealt with here and is not news yet."""
        kind = getattr(error, "kind", "")
        session = self.session
        if not kind or agent.silence_output or agent.reply_failed or not agent.busy or not agent.sent:
            return False
        alone = agent.role != "partner" and not session.pairs.of(agent) and not session.talks.involves(agent)
        if kind == "auth":
            if agent.role == "partner":
                return False
            agent.reply_failed = True
            agent.log("Engine", str(error))
            self.say(agent, SIGN_IN[agent.engine_key])
            return True
        if kind == "limit":
            return alone and self.limited(agent, str(error))
        many = self.count(agent)
        if many >= (len(FAULTS) if alone else 1):
            return False
        self.forget_sent(agent)
        agent.log("Engine", f"{error} Trying again.")
        if many == 0 and alone:
            self.say(agent, f"I can't reach {NAMES[agent.engine_key]} right now. I've kept your request and will try again."
                     if agent.role == "brain" else
                     f"{agent.label} can't reach {NAMES[agent.engine_key]} right now. I'll have it try again.")
        self.held[agent.id] = Hold(agent, time.time() + FAULTS[many], self.resend, "fault")
        return True

    def forget_sent(self, agent):
        if agent.role == "brain":
            self.session.brain.told.clear()

    def limited(self, agent, error):
        session, engine = self.session, agent.engine_key
        self.forget_sent(agent)
        agent.log("Engine", error)
        ends = session.ledger.ends(engine)
        until = (ends or time.time() + UNKNOWN_RESET) + SPARE
        other = OTHER[engine]
        if (agent.role == "worker" and session.config.read("config.json", {}).get("fallback", True) is not False
                and session.has_engine(other) and not session.ledger.warning(other)):
            self.say(agent, f"{NAMES[engine]}'s limit is used up, so {agent.label} carries on with {NAMES[other]}.")
            self.held[agent.id] = Hold(agent, time.time(), self.hand_over, "swap")
            return True
        when = f"until {clock(ends, time.time()).removeprefix('at ').replace(' at ', ' ')}" if ends else "for now"
        what = "I've kept what you asked and will do it then." if ends else "I've kept what you asked and will keep trying."
        if agent.role == "worker":
            what = f"{agent.label} carries on " + ("then." if ends else "as soon as it can.")
        if self.held.get(agent.id) is None or self.held[agent.id].why != "limit":
            self.say(agent, f"{NAMES[engine]}'s limit is used up {when}. {what}")
        self.held[agent.id] = Hold(agent, until, self.resend, "limit")
        return True

    def hand_over(self, agent):
        """The same work, name and folder on the other engine."""
        session, text = self.session, agent.sent
        text = getattr(text, "of", text)
        waiting = list(agent.pending_prompts)
        fresh = session.conductor.swap(agent, OTHER[agent.engine_key],
                                       Resent(text, TAKEN_OVER.replace("{who}", NAMES[agent.engine_key])))
        fresh.pending_prompts.extend(waiting)

    def resend(self, agent):
        agent.busy = False
        self.session.send_prompt(agent, Resent(agent.sent), voice=agent.voice_turn)

    def keeps(self, agent):
        """Whether the turn that just ended is not over, because it is about to be sent again."""
        return agent.id in self.held and agent.busy

    def waiting(self, agent):
        """What is said when more is asked of one that waits for a limit to end, or ""."""
        hold = self.held.get(agent.id)
        if not hold or hold.why != "limit":
            return ""
        return f"I'm waiting for {NAMES[agent.engine_key]}'s limit to end. I've kept that too."

    def cancel(self, agent):
        """You stopped it. True when it was only waiting to try again."""
        hold = self.held.get(agent.id)
        if not hold or not agent.busy:  # One that is being started again still has to be.
            return False
        self.held.pop(agent.id)
        agent.silence_output = agent.reply_failed = True
        self.session.on_engine("done", None, agent)
        return True

    # Silence ------------------------------------------------------------------------

    def retrying(self, agent, about):
        """The CLI is trying again by itself, which can take minutes."""
        if about.get("attempt") == 3 and agent.role != "partner" and not agent.silence_output:
            self.say(agent, f"{NAMES[agent.engine_key]} isn't answering yet. I'm still trying.")

    def answered(self, agent, used_tools):
        """A turn ended well without a word. Silence is not an answer to something you asked."""
        if agent.role == "brain":
            self.session.speak("I finished that without anything to report. "
                               "Ask me about it if you expected more." if used_tools else
                               "I came back with nothing on that. Could you say it again?")
        elif agent.role in HELPERS:
            self.session.announce(f"{agent.label} finished without an answer. Ask again if you still need it.")

    def watch(self, agent, now):
        session = self.session
        if not agent.busy or agent.id in self.held or any(item.owner == agent.id for item in session.requests):
            agent.heard_at = max(agent.heard_at, now - 1) if agent.busy else now
            return
        quiet = now - agent.heard_at
        if agent.role in {"brain", *HELPERS} and agent.engine and quiet > (HUNG_IN_TOOL if agent.in_tool else HUNG):
            agent.heard_at = now
            agent.log("Engine", "No sign of life for some minutes. Starting it again.")
            agent.engine.close()  # Its end is then dealt with like any other.
            return
        since = now - agent.turn_at
        if agent.role == "brain":
            if (agent.voice_turn and since > MOMENT and agent.id not in self.told
                    and not (agent.said or agent.partial or agent.silence_output or session.talking or session.transcribing)):
                self.told[agent.id] = now
                session.speak("One moment.")
        elif HELPERS.get(agent.role) and not agent.silence_output:
            last = self.told.get(agent.id, float("-inf"))  # Not 0: on a Mac that has just started that is a moment ago.
            last = last if last > agent.turn_at else float("-inf")
            if since > STILL[0] and now - last > STILL[1]:
                self.told[agent.id] = now
                if not session.mind.hushed():
                    session.announce(HELPERS[agent.role])

    # The microphone and the voice ----------------------------------------------------

    def sound_lost(self):
        """The audio helper ended. True when it is being started again."""
        session, now = self.session, time.time()
        if not session.binary:
            return False
        if self.sound is None:
            self.wanted = (session.mic, session.voice)
        self.sounds = [at for at in self.sounds if now - at < AFTER] + [now]
        if len(self.sounds) > len(SOUND):
            session.notice("I can't hear or speak.")
            return False
        self.sound = now + SOUND[min(len(self.sounds), len(SOUND)) - 1]
        return True

    def sound_again(self):
        session, self.sound = self.session, None
        try:
            session.start_audio()
        except OSError as error:
            session.log("Audio", str(error))
            self.sound_lost()
            return
        session.mic, session.voice = self.wanted
        session.log("Audio", "The microphone and the voice are back.")
        session.capture(force=True)

    # ----------------------------------------------------------------------------------

    def update(self):
        if self.sound and time.time() >= self.sound:
            self.sound_again()
        for key, hold in list(self.held.items()):
            if self.session.fleet.get(key) is not hold.agent:
                self.held.pop(key)
            elif time.time() >= hold.at:
                self.held.pop(key)
                hold.act(hold.agent)
        if not self.session.args.demo:
            now = time.monotonic()
            for agent in list(self.session.fleet):
                self.watch(agent, now)
