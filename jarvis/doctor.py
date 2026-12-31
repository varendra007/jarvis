"""Jarvis looks itself over: what works, what does not, and what you can do about it. Plain code, no tokens."""

import shutil
import subprocess
import time
from pathlib import Path

from . import phone

LOW_DISK = 5e9


def version(program):
    try:
        done = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=15)
        return done.stdout.strip().splitlines()[0][:60] if done.returncode == 0 and done.stdout.strip() else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def one(name, state, what, fix=""):
    """``state``: good, off (your choice, or not set up) or bad."""
    return {"name": name, "state": state, "what": what, "fix": fix}


def inside(session):
    """What only Jarvis itself knows. Quick, and on its own thread."""
    steady, vault, trail = session.steady, session.vault, session.trail
    primary = session.fleet.primary
    held = steady.held.get(primary.id)
    found = [
        one("Conversation", "bad" if primary.failed or held else "good",
            (held.why if held and isinstance(held.why, str) else "") or ("not running" if primary.failed else "ready" if primary.ready else "starting"),
            "It keeps trying by itself. If this stays, sign in again: type /login in Claude Code."
            if primary.failed or held else ""),
        one("Microphone and voice", "good" if session.audio else "bad" if not session.args.text_only else "off",
            "ready" if session.audio else session.audio_problem or "not running",
            "" if session.audio or session.args.text_only else "It tries again by itself. If this stays, close Jarvis and start it with ./run-jarvis. You can type meanwhile."),
        one("Chrome", "good" if session.browser.connected() else "off" if not session.browser.installed() else "bad",
            "connected" if session.browser.connected() else "not connected",
            "" if session.browser.connected() else "Open Chrome, or reload Jarvis's extension on chrome://extensions."
            if session.browser.installed() else "Run ./setup-browser, then load the folder extension/jarvis in Chrome."),
        one("Long-term memory", "off" if not vault else "bad" if vault.problem else "good",
            vault.problem or f"{vault.size()} entries" if vault else "off", "See the message above; nothing is lost." if vault and vault.problem else ""),
        one("Record of work", "good" if trail.database else "bad", "being kept" if trail.database else "not being kept",
            "" if trail.database else "Check that the disk is not full, then restart Jarvis."),
        one("Website", "good" if session.board.server else "off", session.board.address or "not running"),
    ]
    limits = [f"{engine}: {session.ledger.said(window, time.time())}" for engine in session.ledger.limits
              for window in session.ledger.windows(engine, time.time()) if window.get("reached")]
    if limits:
        found.append(one("Plan limits", "bad", "; ".join(limits), "Work goes on with the other engine where it can, or when the limit ends."))
    return found


def outside(home):
    """What has to be looked up. Not on Jarvis's own thread."""
    found = []
    for name, program, get in (("Claude Code", "claude", "npm install -g @anthropic-ai/claude-code"),
                               ("Codex", "codex", "npm install -g @openai/codex"), ("GitHub", "gh", "brew install gh")):
        said = version(program) if shutil.which(program) else ""
        found.append(one(name, "good" if said else "bad" if program == "claude" else "off", said or "not installed",
                         "" if said else f"Install it with: {get}"))
    free = shutil.disk_usage(str(Path.home())).free
    found.append(one("Disk space", "bad" if free < LOW_DISK else "good", f"{free / 1e9:.0f} GB free",
                     "Free some space: Jarvis's records and agents' copies need it." if free < LOW_DISK else ""))
    if home:
        kind = phone.pairing_kind(Path(home))
        found.append(one("Phone", "good" if kind else "off", "paired" if kind else "not paired", "" if kind else "Type /phone pair."))
    return found


def report(found):
    marks = {"good": "✓", "off": "–", "bad": "✗"}
    return "\n".join(f"{marks[item['state']]} {item['name']}: {item['what']}" + (f"\n    {item['fix']}" if item["fix"] else "")
                     for item in found)


def said(found):
    bad = [item for item in found if item["state"] == "bad"]
    if not bad:
        return "Everything I need is working."
    return "Not everything is well. " + " ".join(f"{item['name']}: {item['what'].rstrip('.')}." for item in bad[:3])


def check(session, *, voice=False):
    """/doctor, or “are you all right?”: the list goes on the screen, the trouble is said."""
    first = inside(session)

    def run():
        found = first + outside(session.saved_to)

        def tell():
            session.log("Jarvis", report(found))
            session.trail.add("system", "Self-check", report(found), "failed" if any(i["state"] == "bad" for i in found) else "done")
            if voice:
                session.heads_up(said(found))

        session.events.put(("later", None, "call", tell))

    session.in_background(run)
