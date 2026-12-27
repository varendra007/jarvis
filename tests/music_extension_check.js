// The extension's rules with a stand-in player, then its worker against a real Jarvis server.
//   node tests/music_extension_check.js            rules only
//   node tests/music_extension_check.js <port>     worker: prints each order a page receives
const assert = require("assert");
const path = require("path");
const fs = require("fs");
const vm = require("vm");
const folder = path.join(__dirname, "..", "extension", "jarvis");
const { createController } = require(path.join(folder, "features", "youtube-music", "controller.js"));

function page({ paused = true, time = 0, song = "blob:one" } = {}) {
  const waiting = [];
  const events = [];
  const player = {
    paused, ended: false, currentTime: time, currentSrc: song, volume: 0.8,
    play() { this.paused = false; events.push("played"); },
    pause() { this.paused = true; events.push("paused"); },
  };
  const controller = createController({ video: () => player, later: (run) => waiting.push(run) });
  const deliver = () => { while (events.length) controller[events.shift()](); };
  return {
    player, controller,
    order(mode, extra = {}) {
      controller.apply({ mode, mayStart: true, allow: 0, volume: null, ...extra });
      deliver();
    },
    press() { player.paused ? player.play() : player.pause(); deliver(); },
    settle() { while (waiting.length) waiting.shift()(); },
  };
}

const rules = {
  "starts a queued song while thinking and stops it after"() {
    const it = page();
    it.order("thinking", { volume: 0.3 });
    assert(!it.player.paused && it.player.volume === 0.3);
    it.order("quiet");
    assert(it.player.paused && it.player.volume === 0.8, "your volume comes back");
    it.order("thinking", { volume: 0.3 });
    assert(!it.player.paused);
    it.order("idle");
    assert(it.player.paused);
  },
  "gives back music you were playing"() {
    const it = page({ paused: false, time: 30 });
    it.order("idle");
    it.order("quiet");
    assert(it.player.paused);
    it.order("thinking", { volume: 0.3 });
    assert(!it.player.paused && it.player.volume === 0.8, "your music keeps your volume");
    it.order("quiet");
    it.order("idle");
    assert(!it.player.paused);
  },
  "never undoes your pause"() {
    const it = page({ paused: false, time: 30 });
    it.order("idle");
    it.press();
    it.settle();
    for (const mode of ["thinking", "quiet", "idle", "thinking", "off", "thinking"]) {
      it.order(mode);
      assert(it.player.paused, mode);
    }
    it.order("idle");
    it.order("thinking", { allow: 1 });
    assert(!it.player.paused, "/music on lifts it");
  },
  "does not override a pause made a moment ago"() {
    const it = page({ paused: false, time: 30 });
    it.order("idle");
    it.press();
    it.order("thinking");
    assert(it.player.paused);
  },
  "leaves a song that was already paused part way"() {
    const it = page({ time: 42 });
    it.order("thinking");
    assert(it.player.paused);
  },
  "respects your pause of music it started"() {
    const it = page();
    it.order("thinking");
    it.press();
    it.settle();
    it.order("quiet");
    it.order("thinking");
    assert(it.player.paused);
  },
  "is not fooled by the next song loading"() {
    const it = page();
    it.order("thinking");
    it.press();                    // The player pauses to change songs…
    it.player.currentSrc = "blob:two";
    it.press();                    // …and carries on.
    it.settle();
    it.order("idle");
    assert(it.player.paused, "still Jarvis's music, so still stopped after thinking");
  },
  "keeps your choice to play during a reply"() {
    const it = page();
    it.order("thinking");
    it.order("quiet");
    it.press();
    it.order("idle");
    assert(!it.player.paused, "you pressed play, so it is yours");
  },
  "starts nothing without a queued song or permission to"() {
    const empty = page({ song: "" });
    empty.order("thinking");
    assert(empty.player.paused);
    const busy = page();
    busy.order("thinking", { mayStart: false });
    assert(busy.player.paused);
  },
};

// Stands in for the browser's fetch. Node's own one can crash when the server it was using goes away.
function send(port, options) {
  return new Promise((done, failed) => {
    const request = require("http").request({
      host: "127.0.0.1", port, path: "/music", method: options.method, agent: false,
      headers: { Origin: "chrome-extension://gngflcjofnhfbbimbgpggelngjejbpdi" },
    }, (response) => {
      let text = "";
      response.on("data", (chunk) => { text += chunk; });
      response.on("end", () => done({
        ok: response.statusCode === 200, status: response.statusCode, json: async () => JSON.parse(text),
      }));
    });
    request.on("error", failed);
    request.end(options.body);
  });
}

async function worker(port) {
  const listeners = [];
  const context = {
    setTimeout, console, Map, JSON, Promise, Error,
    fetch: (url, options) => send(Number(port), options),
    chrome: {
      tabs: { query: async () => [], onUpdated: { addListener: () => {} } },
      runtime: { onConnect: { addListener: (run) => listeners.push(run) } },
    },
  };
  const load = (file) => vm.runInContext(fs.readFileSync(path.join(folder, file), "utf8"), context);
  vm.createContext(context);
  context.importScripts = (...files) => files.forEach(load);
  load("background.js");
  // A page of some other feature. It must never be taken for a music page and sent orders.
  listeners.forEach((listen) => listen({
    name: "another-feature",
    postMessage: () => console.log(JSON.stringify({ mode: "sent to the wrong feature" })),
    onMessage: { addListener: () => {} },
    onDisconnect: { addListener: () => {} },
  }));
  let report;
  const connection = {
    name: "youtube-music",
    postMessage: (order) => console.log(JSON.stringify(order)),
    onMessage: { addListener: (run) => { report = run; } },
    onDisconnect: { addListener: () => {} },
  };
  listeners.forEach((listen) => listen(connection));
  report({ playing: false, userPaused: false, track: true, app: true });
}

if (process.argv[2]) {
  worker(process.argv[2]);
} else {
  for (const [name, rule] of Object.entries(rules)) {
    rule();
    console.log("PASS", name);
  }
}
