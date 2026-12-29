"""Browser control in a real Chrome. Run by hand.

    python3 tests/browser_control_check.py "/path/to/Google Chrome for Testing"

A separate, headless, throwaway browser is used, never your own Chrome or its profile, and a Jarvis home of its
own, so a running Jarvis is not disturbed. It goes the whole way: setup-browser, Chrome starting the relay, the
extension, and Jarvis's browser tools and gate, against a page served on this Mac. No model is run. Downloads go
to a temporary folder.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from jarvis.bridge import Call  # noqa: E402
from support import FakeSession, arguments  # noqa: E402

PAGE = b"""<!doctype html><title>Practice page</title><h1>Practice</h1>
<form id="form"><label for="name">Your name</label><input id="name" name="name">
<label>Colour <select id="colour"><option>Red</option><option>Blue</option></select></label>
<label><input type="checkbox" id="news"> Send me news</label>
<label>Password <input type="password" id="secret" value="do-not-show"></label>
<button>Greet</button></form>
<p id="out">Nothing yet</p>
<button id="remove">Remove all items</button><ul id="items"><li>milk</li></ul>
<button id="trusted">Check the click</button><p id="truth"></p>
<div id="host"></div><iframe src="/frame" title="inner"></iframe>
<input type="file" id="file"><p id="picked">No file</p>
<button id="later">Start the build</button><p id="status">Idle</p>
<button id="noisy">Make an error</button>
<a href="/second" target="_blank">Open the second page</a> <a href="/second">Go to the second page</a>
<video id="video" controls width="200"></video>
<div style="height: 3000px"></div><button>At the bottom</button>
<script>
const at = (id) => document.getElementById(id);
at("form").onsubmit = (event) => {
  event.preventDefault();
  at("out").textContent = `Hello ${at("name").value}, ${at("colour").value}, news ${at("news").checked}`;
};
at("remove").onclick = () => { if (confirm("Delete everything on the list?")) at("items").innerHTML = ""; };
at("trusted").onclick = (event) => at("truth").textContent = event.isTrusted ? "A real click" : "A script click";
const shadow = at("host").attachShadow({ mode: "closed" });
shadow.innerHTML = "<button>Inside the shadow</button><span></span>";
shadow.querySelector("button").onclick = () => shadow.querySelector("span").textContent = at("truth").textContent = "Shadow pressed";
at("file").onchange = async () => at("picked").textContent = `${at("file").files[0].name}: ${await at("file").files[0].text()}`;
at("later").onclick = () => { at("status").textContent = "Building"; setTimeout(() => at("status").textContent = "Passed", 1500); };
at("noisy").onclick = () => { console.error("the practice error"); fetch("/missing"); };
const rate = 8000, count = rate * 60, view = new DataView(new ArrayBuffer(44 + count * 2));
const put = (where, s) => [...s].forEach((c, i) => view.setUint8(where + i, c.charCodeAt(0)));
put(0, "RIFF"); view.setUint32(4, 36 + count * 2, true); put(8, "WAVEfmt "); view.setUint32(16, 16, true);
view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true);
view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
put(36, "data"); view.setUint32(40, count * 2, true);
at("video").src = URL.createObjectURL(new Blob([view], { type: "audio/wav" }));
</script>"""
FRAME = b"""<!doctype html><button onclick="document.querySelector('p').textContent='Frame pressed'">Inside the frame</button><p></p>"""
SECOND = b"""<!doctype html><title>Second page</title><p>You are on the second page.</p>"""


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        body = {"/": PAGE, "/frame": FRAME, "/second": SECOND, "/file.txt": b"downloaded words"}.get(self.path)
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Type", "text/plain" if self.path == "/file.txt" else "text/html")
        if self.path == "/file.txt":
            self.send_header("Content-Disposition", "attachment; filename=file.txt")
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *_):
        pass


class Check:
    def __init__(self, session):
        self.session = session
        self.browser = session.browser
        self.failures = []
        self.times = []

    def use(self, tool, approve=None, **values):
        """One tool call, as the model would make it. ``approve`` answers what the gate asks."""
        call = Call(tool, values)
        started = time.monotonic()
        self.browser.handle(call)
        asked = []
        deadline = time.monotonic() + 60
        while not call.done.is_set() and time.monotonic() < deadline:
            self.session.update()
            if self.session.requests and approve is not None:
                asked.append(self.session.requests[0].question)
                self.session.finish_speaking()
                self.session.front_changed_at = float("-inf")
                self.session.decide(approve, written=True)
            time.sleep(0.005)
        self.times.append((tool, int((time.monotonic() - started) * 1000)))
        if not call.done.is_set():
            return "NO ANSWER", asked
        first = call.content[0]
        return first.get("text") or f"image {len(first.get('data', ''))}", asked

    def said(self, tool, **values):
        return self.use(tool, **values)[0]

    def expect(self, what, condition, shown=""):
        print(("  ok    " if condition else "  FAIL  ") + what)
        if not condition:
            self.failures.append(what)
            print("        " + str(shown).replace("\n", "\n        ")[:1800])


def ref(listing, label, role=""):
    for line in listing.splitlines():
        if f"“{label}”" in line and (not role or f" {role} " in line):
            return line.split()[0]
    raise AssertionError(f"Nothing called {label} in:\n{listing}")


def run(chrome):
    folder = Path(tempfile.mkdtemp(prefix="jbc-", dir="/tmp")).resolve()
    home, profile, downloads = folder / "home", folder / "profile", folder / "downloads"
    (profile / "Default").mkdir(parents=True)
    downloads.mkdir()
    (profile / "Default" / "Preferences").write_text(json.dumps(
        {"download": {"default_directory": str(downloads), "prompt_for_download": False}}))
    subprocess.run([str(ROOT / "setup-browser")], check=True, capture_output=True,
                   env={**os.environ, "JARVIS_HOME": str(home), "JARVIS_NATIVE_HOSTS": str(profile / "NativeMessagingHosts")})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_address[1]}"

    session = FakeSession(arguments(engine=None, brain=True, cwd=folder, home=home))
    session.few = True
    session.gate.own = {"com.example.host"}
    browser = session.browser
    browser.start(home)
    check = Check(session)
    process = subprocess.Popen(
        [chrome, "--headless=new", f"--user-data-dir={profile}", f"--load-extension={ROOT / 'extension' / 'jarvis'}",
         "--no-first-run", "--no-default-browser-check", "--mute-audio", "--autoplay-policy=no-user-gesture-required",
         "--window-size=1200,900", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=(folder / "chrome.log").open("w"))
    try:
        deadline = time.monotonic() + 30
        while not browser.connected() and time.monotonic() < deadline:
            session.update()
            time.sleep(0.05)
        check.expect("Chrome starts the relay and the extension joins", browser.connected())
        if not browser.connected():
            print((folder / "chrome.log").read_text()[-3000:])
            return 1
        steps(check, session, browser, site, downloads, folder)
    finally:
        process.terminate()
        process.wait(timeout=10)
        session.close()
        server.shutdown()
        shutil.rmtree(folder, ignore_errors=True)
    print("\nTime for each tool call, in milliseconds:")
    by_tool = {}
    for tool, taken in check.times:
        by_tool.setdefault(tool, []).append(taken)
    for tool, taken in by_tool.items():
        print(f"  {tool:10} {len(taken):2} calls, middle {sorted(taken)[len(taken) // 2]:5}, longest {max(taken):5}")
    print(f"\n{len(check.failures)} failed." if check.failures else "\nEverything passed.")
    return 1 if check.failures else 0


def steps(check, session, browser, site, downloads, folder):
    agent = browser.agent()
    agent.words = ["fill in the practice form"]

    page = check.said("open", url=site + "/")
    check.expect("a page opens and is listed", "“Greet”" in page, page)
    check.expect("a frame's controls are listed", "“Inside the frame”" in page, page)
    check.expect("a closed shadow tree's controls are listed", "“Inside the shadow”" in page, page)
    check.expect("a password is never shown", "do-not-show" not in page and "password field" in page, page)

    result = check.said("act", steps=[
        {"do": "type", "ref": ref(page, "Your name"), "text": "Ada"},
        {"do": "select", "ref": ref(page, "Colour", "list"), "option": "Blue"},
        {"do": "check", "ref": ref(page, "Send me news")},
        {"do": "click", "ref": ref(page, "Greet")}])
    check.expect("a whole form goes in one call", "Hello Ada, Blue, news true" in result, result)

    result = check.said("act", steps=[{"do": "type", "ref": ref(page, "Password"), "text": "hunter2"}])
    check.expect("typing a password is refused", "password field" in result, result)

    result = check.said("act", steps=[{"do": "click", "ref": ref(page, "Inside the frame")},
                                      {"do": "click", "ref": ref(page, "Inside the shadow")}])
    check.expect("it clicks in a frame and in a shadow tree",
                 "done" in result and "failed" not in result and "Shadow pressed" in result, result)
    read = check.said("read")
    check.expect("the text is read, frames included", "Frame pressed" in read, read)

    remove = ref(page, "Remove all items")
    result, asked = check.use("act", approve=True, steps=[{"do": "click", "ref": remove}])
    check.expect("a button that removes is asked about first", len(asked) == 1, (asked, result))
    check.expect("its pop-up is cancelled and read", "Delete everything on the list?" in result
                 and "cancelled" in result, result)
    check.expect("so nothing was removed", "milk" in check.said("read"))
    result, asked = check.use("act", approve=True, steps=[{"do": "click", "ref": remove, "accept": True}])
    check.expect("accepting it is asked about, then done", asked and "accepted" in result, (asked, result))
    check.expect("and then it is removed", "milk" not in check.said("read"))

    result = check.said("act", steps=[{"do": "click", "ref": ref(page, "Check the click")}])
    check.expect("an ordinary click is a script's", "A script click" in result, result)
    result = check.said("act", steps=[{"do": "click", "ref": ref(page, "Check the click"), "real": True}])
    check.expect("a real click counts as yours", "A real click" in result, result)
    result = check.said("act", steps=[{"do": "press", "keys": "escape", "real": True}])
    check.expect("a real key press is sent", "done" in result, result)

    note = folder / "note.txt"
    note.write_text("hello from the Mac")
    agent.words = ["attach the note"]
    file_ref = next(line.split()[0] for line in check.said("look").splitlines() if " file " in line)
    result = check.said("upload", ref=file_ref, path=str(note))
    check.expect("a file is attached", "note.txt: hello from the Mac" in result + check.said("read"), result)

    result = check.said("act", steps=[{"do": "click", "ref": ref(page, "Start the build")},
                                      {"do": "wait", "text": "Passed", "seconds": 10}])
    check.expect("it waits for words to appear", "failed" not in result and "Passed" in result, result)
    check.said("act", steps=[{"do": "reload"}])
    watch = check.said("watch", until="appears", text="Passed", about="The build passed.", every=5)
    check.expect("a watch starts", "Watching" in watch, watch)
    fresh = check.said("look")
    check.said("act", steps=[{"do": "click", "ref": ref(fresh, "Start the build")}])
    deadline = time.monotonic() + 12
    while browser.watching and time.monotonic() < deadline:
        session.update()
        time.sleep(0.05)
    check.expect("and tells you when it happens",
                 any("The build passed." in text for _, text in session.fleet.primary.notes))

    picture = check.said("screenshot")
    check.expect("a picture of the page", picture.startswith("image ") and int(picture.split()[1]) > 2000, picture)

    check.said("act", steps=[{"do": "scroll", "direction": "bottom"}])
    result = check.said("look")
    check.expect("it scrolls", "Scrolled 0 of" not in result and "Scrolled" in result, result[:400])

    listed = check.said("look")
    result = check.said("act", steps=[{"do": "media", "media": "play"}])
    check.expect("it plays the video", "Playing" in result, result)
    result = check.said("act", steps=[{"do": "media", "media": "pause"}])
    check.expect("and pauses it", "Paused" in result, result)

    result = check.said("act", steps=[{"do": "click", "ref": ref(listed, "Open the second page")}])
    check.expect("a link that opens a tab is followed", "second page" in result and "opened tab" in result, result)
    result = check.said("tabs")
    check.expect("tabs are listed", "Second page" in result and "Practice page" in result, result)
    result = check.said("act", steps=[{"do": "close"}, {"do": "reopen"}])
    check.expect("a tab closes and comes back", "Second page" in check.said("tabs"), result)
    result = check.said("act", steps=[{"do": "close"}])

    page = check.said("open", url=site + "/")
    check.said("act", steps=[{"do": "click", "ref": ref(page, "Go to the second page")}])
    result = check.said("act", steps=[{"do": "back"}])
    check.expect("it goes back", "Practice page" in result, result[:400])

    page = check.said("look")
    errors = []

    def noisy():
        time.sleep(0.8)
        errors.append(browser.link.request("act", {"do": "click", "ref": ref(page, "Make an error")}))

    threading.Thread(target=noisy, daemon=True).start()
    result = check.said("console", seconds=3)
    check.expect("console errors and failed requests are reported",
                 "the practice error" in result and "404" in result, result)

    result = check.said("bookmark", url=site + "/second", title="Practice bookmark", folder="Jarvis check")
    found = check.said("bookmarks", query="Practice bookmark")
    check.expect("a bookmark is saved and found", "Practice bookmark" in found, (result, found))
    result, asked = check.use("delete", approve=True, what="bookmark", id=found.split()[0])
    check.expect("deleting it is asked about", asked and result == "Deleted.", (asked, result))

    found = check.said("history", query="Second page")
    check.expect("history is searched", "Second page" in found, found)

    result = check.said("download", url=site + "/file.txt")
    check.expect("a file is downloaded", "Downloaded to" in result and (downloads / "file.txt").exists(), result)
    listed = check.said("downloads")
    result, asked = check.use("delete", approve=True, what="download", id=listed.split()[0])
    check.expect("deleting the download is asked about, and removes the file",
                 asked and not (downloads / "file.txt").exists(), (asked, result))

    for words, change in (("new tab", 1), ("close tab", -1)):
        count = lambda: len(browser.link.request("tabs")["tabs"])
        before, started = count(), time.monotonic()
        browser.instant(words, words, print)  # Returns at once; the browser does it in the background.
        while count() - before != change and time.monotonic() - started < 5:
            time.sleep(0.005)
        check.times.append((words, int((time.monotonic() - started) * 1000)))
        check.expect(f"“{words}” works without a model", count() - before == change, (before, count()))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(run(sys.argv[1]))
