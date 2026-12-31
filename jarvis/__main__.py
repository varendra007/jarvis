"""Run with python3 -m jarvis or the run-jarvis launcher."""

import argparse
import curses
import locale
import os
import shutil
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path

from . import __version__, audio, consent, glow, handsfree, mac, music
from .engines import ENGINES
from .interface import Terminal
from .session import Session


def arguments():
    parser = argparse.ArgumentParser(description="Voice interface for Codex and Claude Code")
    parser.add_argument("workspace", nargs="?", type=Path, help="engine working directory (default: current directory)")
    parser.add_argument("--workspace", dest="workspace_option", type=Path, help="set the engine working directory")
    parser.add_argument("--engine", choices=ENGINES, help="talk to one engine directly, without the brain")
    parser.add_argument("--picker", action="store_true", help="choose a single engine at startup")
    parser.add_argument("--mode", default="", help="projects and memory to use, such as work or home (default: the last one)")
    parser.add_argument("--permission-mode", choices=("auto", "acceptEdits", "manual"), default="auto",
                        help="how Claude Code asks before acting (default: auto)")
    parser.add_argument("--brain-model", default="", help="model for the conductor session (default: your account's)")
    parser.add_argument("--max-agents", type=int, default=4, help="agents that may run at once (default: 4)")
    parser.add_argument("--voice", default=audio.DEFAULT_VOICE, help="macOS voice name or identifier (default: Lee Premium if installed, else best UK voice)")
    parser.add_argument("--voice-profile", choices=("studio", "natural"), default="natural",
                        help="voice delivery and tone (default: natural)")
    parser.add_argument("--voice-replies", choices=("summary", "verbose"), default="summary",
                        help="speak a short summary or narrate replies as they stream (default: summary)")
    parser.add_argument("--speech-locale", default="", help="speech recognition locale (default: system English)")
    parser.add_argument("--speech-backend", choices=("auto", "speech", "dictation", "legacy", "whisper"), default="auto",
                        help="on-device recognizer (auto uses local Whisper when installed)")
    parser.add_argument("--listen", action="store_true",
                        help="start ready for a request; if Jarvis is already running, bring it forward instead")
    parser.add_argument("--confirm-voice", action="store_true", help="review every dictated request before sending")
    parser.add_argument("--mic-test", action="store_true", help="open the local microphone and transcription check")
    parser.add_argument("--voice-test", action="store_true", help="play a short voice sample and exit")
    parser.add_argument("--wake-audio", type=Path, help="play a local recording when awakened")
    parser.add_argument("--no-mic", action="store_true", help="start with the microphone disabled")
    parser.add_argument("--mute", action="store_true", help="start with speech playback disabled")
    parser.add_argument("--text-only", action="store_true", help="run without the native audio helper")
    parser.add_argument("--reduced-motion", action="store_true", help="keep the orbital field still")
    parser.add_argument("--no-music", dest="music", action="store_false",
                        help="never offer or touch YouTube Music (/music changes the offer while running)")
    parser.add_argument("--no-voice-interrupt", dest="voice_interrupt", action="store_false",
                        help="close the microphone while Jarvis talks; stop it with Esc")
    parser.add_argument("--visual", choices=("glow", "classic"),
                        help="glow draws the orb as real pixels (default: glow in iTerm2, classic elsewhere)")
    parser.add_argument("--demo", action="store_true", help="preview a simulated turn without launching a CLI")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    # The brain needs Claude Code; without it Jarvis falls back to the engine picker.
    args.brain = not (args.engine or args.picker) and bool(args.demo or shutil.which("claude"))
    args.home = None if args.demo else Path(os.environ.get("JARVIS_HOME", "~/.jarvis")).expanduser().resolve()
    if (args.voice_test or args.mic_test) and args.text_only:
        parser.error("audio tests require the native audio helper")
    if args.mic_test and args.no_mic:
        parser.error("--mic-test requires the microphone")
    if args.workspace is not None and args.workspace_option is not None:
        parser.error("specify the workspace either as a path or with --workspace")
    args.cwd = (args.workspace_option or args.workspace or Path.cwd()).expanduser().resolve()
    if not args.cwd.is_dir():
        parser.error(f"workspace is not a directory: {args.cwd}")
    if args.wake_audio:
        args.wake_audio = args.wake_audio.expanduser().resolve()
        if not args.wake_audio.is_file():
            parser.error(f"wake audio file does not exist: {args.wake_audio}")
    return args


def main():
    args = arguments()
    if args.voice_test:
        try:
            audio.voice_test(audio.build(), args.voice, args.voice_profile)
        except (OSError, subprocess.TimeoutExpired) as problem:
            sys.exit(str(problem))
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.exit("Open a terminal to run Jarvis.")
    running = None  # Held open until Jarvis exits.
    if args.home and not args.mic_test:
        try:
            running = handsfree.claim(args.home)
        except OSError as problem:
            print(f"Could not mark Jarvis as running: {problem}", file=sys.stderr)
        else:
            if running is None:  # Two would share one microphone, and overwrite each other's notes.
                handsfree.call(args.home)
                if args.listen:
                    print("Jarvis is already running.", file=sys.stderr)
                    return
                sys.exit("Jarvis is already running. Use that window, or quit it first.")
    locale.setlocale(locale.LC_ALL, "")
    os.environ.setdefault("ESCDELAY", "75")
    binary = None
    error = None
    if not args.text_only:
        try:
            binary = audio.build()
        except (OSError, subprocess.TimeoutExpired) as problem:
            error = str(problem)
    try:
        session = Session(args, binary)
    except OSError as problem:
        session = Session(args, None)
        error = str(problem)
    if error:
        session.log("Audio", error)
        print(f"Audio unavailable. Keyboard controls remain available.\n{error}", file=sys.stderr)
    if shutil.which("claude") and not args.demo:
        session.judge = lambda question, details, reply: consent.judge(
            question, details, reply, session.engine_environment("claude"))
        session.screensaver.judge = lambda reply: consent.judge_music(reply, session.engine_environment("claude"))
    program = os.environ.get("TERM_PROGRAM", "")
    tty = os.ttyname(0)
    if running:  # One Jarvis answers the phone: the one that holds the running lock.
        session.phone.start(args.home)
        session.browser.start(args.home)
        session.board.start(args.home)
        session.workflows.restore()
        session.cards.restore()
    if args.music and not args.demo and not args.mic_test:
        try:
            session.player = music.Player()
        except OSError as problem:
            session.log("System", f"Music is unavailable: {problem}")
    if not args.demo and not args.mic_test:
        session.notifier = lambda text: threading.Thread(
            target=handsfree.tell, args=(text, tty, program), daemon=True).start()
        session.alerter = lambda text: threading.Thread(target=handsfree.alert, args=(text,), daemon=True).start()
    if program in handsfree.TERMINALS:

        def fill():  # It waits on the window server, so not on the thread that draws.
            problem = handsfree.fill_screen(tty, program)
            if problem:
                session.events.put(("window", None, "full screen", problem))

        session.full_screen = lambda: threading.Thread(target=fill, daemon=True).start()
        session.glimpse = mac.Glimpse(lambda seen: handsfree.in_front(seen, tty, program))

        def prepare():  # So that the first call is not held up while the screen helper compiles.
            with suppress(mac.MacError, OSError):
                mac.screen_helper()

        threading.Thread(target=prepare, daemon=True).start()
    picture = None
    # Other terminals get the classic orb without a notice unless glow was asked for.
    if args.visual == "glow" or (args.visual is None and glow.supported()):
        try:
            if not glow.supported():
                raise OSError("The glow visual needs iTerm2, outside tmux.")
            picture = glow.Glow(glow.build())
        except (OSError, subprocess.TimeoutExpired) as problem:
            session.log("System", f"Using the classic visual. {problem}")
    try:
        curses.wrapper(lambda screen: Terminal(screen, session, picture).run())
    except KeyboardInterrupt:
        pass
    finally:
        if picture:
            picture.close()
        session.close()
        if running:
            running.close()


if __name__ == "__main__":
    main()
