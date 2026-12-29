// The extension's rules with a stand-in player, then its worker against a real Jarvis server.
//   node tests/music_extension_check.js            rules only
//   node tests/music_extension_check.js <port>     worker: prints each order a page receives
const assert = require("assert");
const path = require("path");
const fs = require("fs");
const vm = require("vm");
const folder = path.join(__dirname, "..", "extension", "jarvis");
const { createController } = require(path.join(folder, "features", "youtube-music", "controller.js"));
const { createStarter } = require(path.join(folder, "features", "youtube-music", "starter.js"));

function page({ paused = true, time = 0, song = "blob:one" } = {}) {
  const waiting = [];
  const events = [];
  const player = {
    paused, ended: false, currentTime: time, currentSrc: song, volume: 0.8,
    play() { this.paused = false; events.push("played"); },
    pause() { this.paused = true; events.push("paused"); },
  };
  let clock = 1000000;
  const skips = [];
  const controller = createController({ video: () => player, later: (run) => waiting.push(run), now: () => clock,
                                        skip: () => skips.push(player.paused) });
  const deliver = () => { while (events.length) controller[events.shift()](); };
  return {
    player, controller, skips,
    now: () => clock,
    order(mode, extra = {}) {
      controller.apply({ mode, volume: null, stop: 0, ...extra });
      deliver();
    },
    press() { player.paused ? player.play() : player.pause(); deliver(); },
    start(volume) { player.play(); deliver(); controller.adopt(volume); deliver(); },
    settle() { while (waiting.length) waiting.shift()(); },
  };
}

// A stand-in for YouTube Music: which buttons each address has, and what pressing one does.
function site({ song = "", bar = !!song, buttons = {}, message = false, job = null, at = "/" } = {}) {
  const state = { at, job, clock: 1000000, results: [], gone: [], begun: 0 };
  const player = {
    paused: true, ended: false, currentSrc: song,
    play() { this.paused = false; },
  };
  const press = (next) => () => { player.currentSrc = next; player.paused = false; };
  const stand = {
    video: () => player,
    path: () => state.at,
    go: (to) => { state.at = to; state.gone.push(to); },
    button: (kind) => (buttons[kind] ? { click: press(buttons[kind]) } : null),
    message: () => message,
    barShown: () => bar,
    pressBar: press("blob:shown"),
  };
  const starter = createStarter({
    page: stand,
    store: { get: () => state.job, set: (value) => { state.job = value; } },
    done: (result) => state.results.push(result),
    begun: () => { state.begun += 1; },
    now: () => state.clock,
  });
  return {
    state, player, starter,
    ask(query = "") { starter.begin({ id: state.clock, query }); },
    wait(milliseconds) { state.clock += milliseconds; starter.step(); },
  };
}

const rules = {
  "starts nothing by itself"() {
    const it = page();
    for (const mode of ["idle", "play", "quiet", "play", "off"]) it.order(mode);
    assert(it.player.paused);
  },
  "pauses while there is talking and gives back what you were playing"() {
    const it = page({ paused: false, time: 30 });
    it.order("idle");
    it.order("quiet");
    assert(it.player.paused);
    it.order("idle");
    assert(!it.player.paused && it.player.volume === 0.8);
  },
  "goes to the next song once, and only for a fresh request"() {
    const it = page({ paused: false });
    it.order("idle", { skip: it.now() });
    it.order("idle", { skip: it.now() });
    assert.deepStrictEqual(it.skips, [false]);
    it.order("idle", { skip: it.now() - 40000 });
    assert(it.skips.length === 1);
  },
  "keeps a skip until the talking is over"() {
    const it = page({ paused: false });
    it.order("idle");
    it.order("quiet");
    it.order("quiet", { skip: it.now() });
    assert(it.skips.length === 0 && it.player.paused, "not over Jarvis");
    it.order("idle", { skip: it.now() });
    assert.deepStrictEqual(it.skips, [false], "given back, then skipped");
  },
  "drops a skip once you stop the music"() {
    const it = page({ paused: false });
    it.order("quiet");
    it.order("quiet", { skip: it.now() });
    it.order("idle", { skip: it.now(), stop: it.now() });
    assert(it.skips.length === 0 && it.player.paused);
  },
  "plays at Jarvis's volume and gives yours back"() {
    const it = page();
    it.order("play", { volume: 0.3 });
    it.start(0.3);
    assert(it.player.volume === 0.3);
    it.order("quiet");
    assert(it.player.paused && it.player.volume === 0.8, "your volume comes back");
    it.order("play", { volume: 0.3 });
    assert(!it.player.paused && it.player.volume === 0.3);
  },
  "sets its volume again when the page puts its own back, on its own music only"() {
    const it = page();
    it.order("play");
    it.start(0.3);
    it.player.volume = 1;
    it.controller.keepVolume(0.3);
    assert(it.player.volume === 0.3);
    const yours = page({ paused: false, time: 30 });
    yours.order("idle");
    yours.controller.keepVolume(0.3);
    assert(yours.player.volume === 0.8);
  },
  "waits to play when Jarvis is still talking"() {
    const it = page();
    it.order("quiet");
    it.start(0.3);
    assert(it.player.paused);
    it.order("play", { volume: 0.3 });
    assert(!it.player.paused);
  },
  "stops when told, and gives nothing back"() {
    const it = page();
    it.order("play");
    it.start(null);
    it.order("quiet");
    it.order("idle", { stop: it.now() });
    it.order("play", { stop: it.now() });
    assert(it.player.paused);
  },
  "ignores a stop from long ago"() {
    const it = page({ paused: false, time: 30 });
    it.order("idle", { stop: it.now() - 60000 });
    assert(!it.player.paused);
  },
  "never undoes your pause"() {
    const it = page({ paused: false, time: 30 });
    it.order("idle");
    it.press();
    it.settle();
    for (const mode of ["play", "quiet", "idle", "play", "off", "play"]) {
      it.order(mode);
      assert(it.player.paused, mode);
    }
    assert(it.controller.status().userPaused);
  },
  "does not take a page that loaded paused for your pause"() {
    const it = page({ time: 36 });
    it.order("idle");
    assert(!it.controller.status().userPaused);
  },
  "is not fooled by the next song loading"() {
    const it = page();
    it.order("play");
    it.start(null);
    it.press();                    // The player pauses to change songs…
    it.player.currentSrc = "blob:two";
    it.press();                    // …and carries on.
    it.settle();
    assert(!it.controller.status().userPaused);
    it.order("idle");
    assert(it.player.paused, "still Jarvis's music");
  },

  "resumes the song already there, however long it has sat paused"() {
    const it = site({ song: "blob:one" });
    it.ask();
    it.wait(100);
    assert.deepStrictEqual(it.state.results, ["playing"]);
    assert(!it.player.paused && it.state.gone.length === 0);
  },
  "presses the player's own button when a song is shown but not loaded"() {
    const it = site({ bar: true });
    it.ask();
    it.wait(100);
    assert.deepStrictEqual([it.state.results, it.player.currentSrc], [["playing"], "blob:shown"]);
  },
  "plays your Liked music when nothing is there"() {
    const it = site({ buttons: { playlist: "blob:liked" } });
    it.ask();
    it.wait(100);
    it.wait(100);
    it.wait(100);
    assert.deepStrictEqual(it.state.gone, ["/playlist?list=LM"]);
    assert.deepStrictEqual(it.state.results, ["playing"]);
  },
  "goes on to the home page when signed out"() {
    const it = site({ buttons: { home: "blob:home" }, message: true });
    it.ask();
    for (let step = 0; step < 8; step += 1) it.wait(1000);
    assert.deepStrictEqual(it.state.gone, ["/playlist?list=LM", "/"]);
    assert.deepStrictEqual(it.state.results, ["playing"]);
  },
  "searches for what you named, even over another song"() {
    const it = site({ song: "blob:one", buttons: { result: "blob:jazz" } });
    it.ask("old jazz");
    it.wait(100);
    it.wait(100);
    assert.deepStrictEqual(it.state.gone, ["/search?q=old%20jazz"]);
    assert.deepStrictEqual([it.state.results, it.player.currentSrc], [["playing"], "blob:jazz"]);
  },
  "says when there is nothing by that name, without looping"() {
    const it = site();
    it.ask("qqqq");
    it.state.at = "/search?q=qqqq&rewritten";
    for (let step = 0; step < 20; step += 1) it.wait(1000);
    assert.deepStrictEqual(it.state.results, ["notfound"]);
    assert.strictEqual(it.state.gone.length, 1);
    assert.strictEqual(it.starter.outcome().result, "notfound");
  },
  "gives up when nothing will play"() {
    const it = site();
    it.ask();
    for (let step = 0; step < 40; step += 1) it.wait(1000);
    assert.deepStrictEqual(it.state.results, ["failed"]);
  },
  "starts once for each yes, and not for an old one"() {
    const it = site({ song: "blob:one" });
    const id = it.state.clock;
    it.ask();
    it.starter.begin({ id, query: "" });
    assert.strictEqual(it.state.begun, 1);
    it.starter.begin({ id: id - 60000, query: "" });
    assert.strictEqual(it.state.begun, 1);
  },
  "drops the job when you say stop"() {
    const it = site({ buttons: { result: "blob:jazz" } });
    it.ask("jazz");
    it.starter.cancel(it.state.clock + 1);
    it.wait(100);
    assert(it.player.paused && !it.starter.pending());
    assert.deepStrictEqual(it.state.results, ["stopped"]);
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
      runtime: {
        onConnect: { addListener: (run) => listeners.push(run) },
        getPlatformInfo: () => {},
      },
    },
  };
  const load = (file) => vm.runInContext(fs.readFileSync(path.join(folder, file), "utf8"), context);
  vm.createContext(context);
  // Only the music worker is checked here; browser control is checked in a real browser (browser_control_check.py).
  context.importScripts = (...files) => files.filter((file) => file.includes("youtube-music")).forEach(load);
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
