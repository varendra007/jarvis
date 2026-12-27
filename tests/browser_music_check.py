"""The extension in a real Chrome. Run by hand.

    python3 tests/browser_music_check.py "/path/to/Google Chrome for Testing"
    python3 tests/browser_music_check.py "/path/to/Google Chrome for Testing" --real

A separate, throwaway, muted browser is used, never your own Chrome or its profile. It is told to allow
autoplay, as Chrome does for an installed web app. A temporary copy of the extension is pointed at a port of its
own, so a running Jarvis is not disturbed.

Without --real it runs headless against a stand-in player page on this Mac, and nothing outside is contacted:
this checks the worker, the connection, the order of real media events and carrying on across a page load.
With --real it opens music.youtube.com itself in a window, signed out, to check that the buttons the extension
presses are still there. Neither covers your account (Liked music) or the installed app.
"""

import fcntl
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import music  # noqa: E402

# Two "songs" made in the page, and buttons named like the ones YouTube Music has, on whichever address is asked.
PAGE = b"""<!doctype html><title>one</title><video></video>
<ytmusic-player-bar><button id="play-pause-button">play</button><button class="next-button">next</button>
</ytmusic-player-bar><script>
const song = (pitch) => {
  const rate = 8000, count = rate * 120, view = new DataView(new ArrayBuffer(44 + count * 2));
  const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); view.setUint32(4, 36 + count * 2, true); text(8, "WAVEfmt "); view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  text(36, "data"); view.setUint32(40, count * 2, true);
  for (let i = 0; i < count; i++) view.setInt16(44 + i * 2, 3000 * Math.sin(2 * Math.PI * pitch * i / rate), true);
  return URL.createObjectURL(new Blob([view], { type: "audio/wav" }));
};
const songs = { one: song(220), two: song(330) }, video = document.querySelector("video");
video.src = songs.one;
video.play();
document.querySelector("#play-pause-button").onclick = () => video.paused ? video.play() : video.pause();
document.querySelector(".next-button").onclick = () => {
  const next = document.title === "one" ? "two" : "one";
  video.pause();
  video.src = songs[next];
  video.play();
  document.title = next;
};
if (location.pathname === "/search") {
  document.body.insertAdjacentHTML("beforeend", "<ytmusic-search-page><ytmusic-card-shelf-renderer>" +
    "<ytmusic-play-button-renderer>play it</ytmusic-play-button-renderer></ytmusic-card-shelf-renderer></ytmusic-search-page>");
  document.querySelector("ytmusic-play-button-renderer").onclick = () => {
    video.src = songs.two;
    video.play();
    document.title = "searched";
  };
}
</script>"""


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *_):
        pass


def test_extension(folder, port, real):
    """A copy of the extension pointed at this check's own port and, unless real, at the stand-in page."""
    copy = Path(folder) / "extension"
    shutil.copytree(ROOT / "extension" / "jarvis", copy)
    background = copy / "features" / "youtube-music" / "background.js"
    background.write_text(background.read_text().replace("127.0.0.1:47615", f"127.0.0.1:{port}"))
    if not real:
        manifest = json.loads((copy / "manifest.json").read_text())
        for entry in manifest["content_scripts"]:
            if entry["matches"] == ["https://music.youtube.com/*"]:
                entry["matches"] = ["http://127.0.0.1/*"]
        (copy / "manifest.json").write_text(json.dumps(manifest))
    return str(copy)


class Browser:
    """Chrome driven through its debugging pipe: commands on its fd 3, answers on its fd 4."""

    def __init__(self, program, port, real):
        self.profile = tempfile.mkdtemp(prefix="jarvis-chrome-")
        theirs, ours_out = os.pipe()
        ours_in, their_out = os.pipe()
        theirs, their_out = (fcntl.fcntl(fd, fcntl.F_DUPFD, 20) for fd in (theirs, their_out))

        def wire():
            os.dup2(theirs, 3)
            os.dup2(their_out, 4)

        extension = test_extension(self.profile, port, real)
        window = "--no-startup-window" if real else "--headless=new"  # YouTube Music refuses a headless one.
        self.process = subprocess.Popen(
            [program, window, "--mute-audio", "--autoplay-policy=no-user-gesture-required",
             "--no-first-run", "--no-default-browser-check", "--use-mock-keychain", "--password-store=basic",
             f"--user-data-dir={self.profile}", f"--load-extension={extension}",
             f"--disable-extensions-except={extension}", "--remote-debugging-pipe"],
            preexec_fn=wire, close_fds=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.out, self.into, self.buffer, self.number, self.session = ours_out, ours_in, b"", 0, None

    def command(self, method, session=None, **params):
        self.number += 1
        message = {"id": self.number, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        os.write(self.out, json.dumps(message).encode() + b"\0")
        end = time.time() + 30
        while time.time() < end:
            while b"\0" in self.buffer:
                raw, self.buffer = self.buffer.split(b"\0", 1)
                reply = json.loads(raw)
                if reply.get("id") == self.number:
                    if "error" in reply:
                        raise RuntimeError(f"{method}: {reply['error']['message']}")
                    return reply["result"]
            if select.select([self.into], [], [], 0.2)[0]:
                chunk = os.read(self.into, 65536)
                if not chunk:
                    raise RuntimeError("Chrome closed")
                self.buffer += chunk
        raise RuntimeError(f"{method} timed out")

    def open(self, url):
        target = self.command("Target.createTarget", url=url, newWindow=True, background=True)["targetId"]
        self.session = self.command("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]

    def run(self, script):
        result = self.command("Runtime.evaluate", self.session, expression=script, returnByValue=True)
        return result["result"].get("value")

    def video(self):
        return self.run("(() => { const v = document.querySelector('video'); return v && "
                        "{paused: v.paused, time: v.currentTime, volume: v.volume, src: v.currentSrc, "
                        "videos: document.querySelectorAll('video').length, title: document.title}; })()") or {}

    def press(self, button):
        if not self.run(f"(() => {{ const b = document.querySelector('ytmusic-player-bar {button}'); "
                        "if (b) b.click(); return !!b; })()"):
            raise RuntimeError(f"The page has no {button}")

    def close(self):
        self.process.terminate()  # Only the browser started here.
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        shutil.rmtree(self.profile, ignore_errors=True)


def until(condition, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.2)
    return False


def main():
    real = "--real" in sys.argv[2:]
    pages = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=pages.serve_forever, daemon=True).start()
    player = music.Player(port=0)
    browser = Browser(sys.argv[1], player.port, real)
    failures = []

    def check(name, condition, seconds=15):
        passed = until(condition, seconds)
        print("PASS" if passed else "FAIL", name, "" if passed else f"· {browser.video()} · {player.report}")
        if not passed:
            failures.append(name)

    def stays_paused(name):
        time.sleep(3)
        check(name, lambda: browser.video().get("paused") is True, 1)

    def moving():
        first = browser.video()
        time.sleep(1.5)
        second = browser.video()
        return second.get("paused") is False and second.get("time") != first.get("time")

    def ask(query="", volume=None):
        """What Jarvis sends once you have said yes."""
        identifier = int(time.time() * 1000)
        player.publish("play", volume=volume, start={"id": identifier, "query": query})
        answered = until(lambda: player.report.get("started") == identifier, 60)
        print("   asked for", repr(query), "· page says", player.report.get("result") if answered else "nothing")
        return answered and player.report.get("result") == "playing"

    def talking_pauses_and_gives_back():
        player.publish("quiet")
        check("pauses when someone talks", lambda: browser.video()["paused"])
        player.publish("play")
        check("and comes back afterwards", moving, 30)

    def stop():
        player.publish("idle", stop=int(time.time() * 1000))
        check("stop pauses it", lambda: browser.video()["paused"])
        player.publish("play")
        stays_paused("and it stays stopped")

    try:
        time.sleep(2)
        browser.open("https://music.youtube.com/" if real else f"http://127.0.0.1:{pages.server_address[1]}/")
        check("the extension reaches Jarvis from the browser", player.connected, 40)
        if real:
            check("yes with nothing queued finds something to play", lambda: ask(volume=0.3), 1)
            check("and it is playing", moving, 30)
            check("at the volume set for it", lambda: abs(browser.video()["volume"] - 0.3) < 0.01)
            talking_pauses_and_gives_back()
            browser.run("document.querySelector('video').pause()")
            check("a pause that is not Jarvis's counts as yours", lambda: player.report.get("userPaused") is True)
            check("yes plays again in spite of that pause", lambda: ask() and moving(), 1)
            check("yes with a name searches and plays it", lambda: ask("lofi beats") and moving(), 1)
            check("a second search from there works too", lambda: ask("old hindi songs") and moving(), 1)
            stop()
        else:
            check("a song plays", moving, 60)
            time.sleep(3)
            talking_pauses_and_gives_back()
            browser.press("#play-pause-button")
            check("the player's own button pauses it", lambda: browser.video()["paused"])
            check("Jarvis sees that as your pause", lambda: player.report.get("userPaused") is True)
            for mode in ("play", "quiet", "idle", "play"):
                player.publish(mode)
                stays_paused(f"your pause stays through '{mode}'")
            before = browser.video()["volume"]
            check("yes plays in spite of that pause", lambda: ask(volume=0.3) and moving(), 1)
            check("at the volume set for it", lambda: abs(browser.video()["volume"] - 0.3) < 0.01)
            song = browser.video().get("title")
            browser.press(".next-button")
            check("the next song starts", lambda: browser.video().get("title") != song and moving(), 30)
            time.sleep(3)
            talking_pauses_and_gives_back()
            stop()
            check("your volume is given back", lambda: abs(browser.video()["volume"] - before) < 0.01)
            check("a named request loads a new page and plays there",
                  lambda: ask("some jazz") and browser.video().get("title") == "searched" and moving(), 1)
            player.close()
            check("music Jarvis started stops when Jarvis quits", lambda: browser.video()["paused"])
    finally:
        browser.close()
        pages.shutdown()
        if not player.closed:
            player.close()
    print("All passed." if not failures else f"{len(failures)} failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
