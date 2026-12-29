"""Jarvis's side of hands-free start: saying it is running, and asking to be brought forward.

The Jarvis Wake app (native/wake) watches the same files in the Jarvis home folder.
"""

import fcntl
import json
import os
import time
from contextlib import suppress

from . import mac
from .audio import ROOT

WINDOW_SOURCE = ROOT / "native" / "window" / "FullScreen.swift"
TERMINALS = {"iTerm.app": "com.googlecode.iterm2", "Apple_Terminal": "com.apple.Terminal"}
# Each takes a tty, brings its window and tab forward, and answers "<window id> <shares the window>".
# Everything is read first and then addressed by id: selecting reorders the windows.
FIND = {
    "com.googlecode.iterm2": """
on run argv
  tell application id "com.googlecode.iterm2"
    repeat with aWindow in windows
      set tabNumber to 0
      repeat with aTab in tabs of aWindow
        set tabNumber to tabNumber + 1
        set paneNumber to 0
        repeat with aSession in sessions of aTab
          set paneNumber to paneNumber + 1
          if tty of aSession is (item 1 of argv) then
            set windowNumber to id of aWindow
            set crowded to (count of tabs of aWindow) > 1 or (count of sessions of aTab) > 1
            try
              set miniaturized of window id windowNumber to false
            end try
            select window id windowNumber
            select tab tabNumber of window id windowNumber
            select session paneNumber of tab tabNumber of window id windowNumber
            activate
            return (windowNumber as text) & " " & (crowded as text)
          end if
        end repeat
      end repeat
    end repeat
  end tell
  return ""
end run
""",
    "com.apple.Terminal": """
on run argv
  tell application id "com.apple.Terminal"
    repeat with aWindow in windows
      set tabNumber to 0
      repeat with aTab in tabs of aWindow
        set tabNumber to tabNumber + 1
        if tty of aTab is (item 1 of argv) then
          set windowNumber to id of aWindow
          set crowded to (count of tabs of aWindow) > 1
          set miniaturized of window id windowNumber to false
          set selected of tab tabNumber of window id windowNumber to true
          set index of window id windowNumber to 1
          activate
          return (windowNumber as text) & " " & (crowded as text)
        end if
      end repeat
    end repeat
  end tell
  return ""
end run
""",
}


def claim(home):
    """Hold the lock that says Jarvis is running. None when another copy already holds it.

    The lock lasts as long as the returned file stays open.
    """
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = open(home / "running", "a+", encoding="utf-8")
    for attempt in range(2):
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if attempt:
                handle.close()
                return None
            time.sleep(0.05)  # The listener looks at the lock for an instant.
    handle.truncate(0)
    handle.write(f"{os.getpid()} {os.ttyname(0) if os.isatty(0) else '??'}\n")
    handle.flush()
    return handle


def call(home):
    """Ask Jarvis Wake to bring the running Jarvis forward."""
    with suppress(OSError):
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        (home / "show").touch()


def full_screen_asked(home):
    """When Jarvis Wake last brought this window forward and asked for full screen."""
    try:
        return (home / "fullscreen").stat().st_mtime
    except OSError:
        return 0.0


def fill_screen(tty, program):
    """Put the window Jarvis runs in into full screen. Returns something to tell the user, or "".

    Only ever that window, and not when it also holds other tabs or panes.
    """
    application = TERMINALS.get(program)
    if not application or not tty:
        return ""
    try:
        found = mac.run(["osascript", "-e", FIND[application], tty]).split()
        if len(found) != 2:
            return "Could not find the Jarvis window to make it full screen."
        if found[1] == "true":
            return "Left the window size alone, because it also has other tabs or panes."
        result = mac.run([str(mac.helper(WINDOW_SOURCE, "JarvisWindow")), application, found[0]])
    except (mac.MacError, OSError) as error:
        return f"Could not make the window full screen: {error}"
    if result == "untrusted":
        return ("Full screen needs Accessibility for your terminal. Turn it on in System Settings → "
                "Privacy & Security → Accessibility.")
    return "" if result in ("full", "already") else "Could not make the window full screen."


def in_front(seen, tty, program):
    """Whether the front window the screen helper saw is the one Jarvis runs in."""
    application = TERMINALS.get(program)
    if not application or seen.get("bundle") != application:
        return False
    current = "current session of current window" if program == "iTerm.app" else "selected tab of front window"
    try:
        return mac.run(["osascript", "-e", f'tell application id "{application}" to return tty of {current}']) == tty
    except mac.MacError:
        return False


def tell(text, tty, program):
    """Post a notification, unless you are already looking at Jarvis."""
    try:
        if in_front(mac.front_window(), tty, program):
            return
    except (mac.MacError, OSError):
        pass  # Not knowing is no reason to stay quiet.
    with suppress(mac.MacError, OSError):
        mac.notify(text)


def alert(text):
    with suppress(mac.MacError, OSError):
        mac.notify(text)


def clap_enabled(home):
    """Whether the double clap is on. Read each time, because the menu bar app changes it."""
    if not home:
        return True
    try:
        return json.loads((home / "wake.json").read_text(encoding="utf-8")).get("clap", True) is not False
    except (OSError, ValueError, AttributeError):
        return True
