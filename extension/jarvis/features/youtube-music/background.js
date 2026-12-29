// Asks Jarvis, on this Mac only, what the music should be doing, and passes that to the YouTube Music pages.
(() => {
  const JARVIS = "http://127.0.0.1:47615/music";
  const pages = new Map();  // port → what that page last reported
  let order = null;
  let asking = false;
  let noise = false;  // Another tab is making sound, so a spoken "yeah" may not be yours.
  let skipSent = 0;

  const sleep = (milliseconds) => new Promise((done) => setTimeout(done, milliseconds));

  function summary() {
    const states = [...pages.values()];
    const asked = states.filter((state) => state.started).sort((a, b) => b.started - a.started)[0] || {};
    return {
      api: 2,  // What this extension understands. Jarvis asks you to reload an older one.
      skips: true,  // It can go to the next song.
      started: asked.started,
      result: asked.result,
      playing: states.some((state) => state.playing),
      userPaused: states.some((state) => state.userPaused),
      track: states.some((state) => state.track),
      noise,
    };
  }

  // Only one page is asked to start music: the installed app if it is open, and one with a song in it first.
  // Only one is asked for the next song, once: the one playing, else the one paused for talking.
  function deliver(next) {
    const ports = [...pages.keys()];
    const best = (rank) => [...ports].sort((a, b) => rank(pages.get(b)) - rank(pages.get(a)))[0];
    const starter = best((state) => (state.app ? 2 : 0) + (state.track ? 1 : 0));
    const skipper = next.skip > skipSent
      ? best((state) => (state.playing ? 4 : 0) + (state.held ? 2 : 0) + (state.track ? 1 : 0))
      : undefined;
    if (skipper) skipSent = next.skip;
    for (const port of ports) {
      port.postMessage({ ...next, start: port === starter ? next.start : null,
                         skip: port === skipper ? next.skip : 0 });
    }
  }

  async function post(body) {
    const response = await fetch(JARVIS, { method: "POST", body: JSON.stringify(body) });
    if (!response.ok) throw new Error(`Jarvis answered ${response.status}`);
    return response.json();
  }

  async function ask() {
    if (asking) return;
    asking = true;
    while (pages.size) {
      try {
        const next = await post({ seq: order ? order.seq : -1, wait: true, ...summary() });
        if (!order || next.seq !== order.seq) {
          order = next;
          deliver(order);
        }
        chrome.runtime.getPlatformInfo(() => {});  // Any call keeps this worker from being stopped as idle.
      } catch {
        // Jarvis is not running. Stop what it started and give back what it paused.
        if (order) deliver({ ...order, mode: "idle", start: null, stop: 0 });
        order = null;
        await sleep(3000);
      }
    }
    asking = false;
  }

  async function listen() {
    const audible = await chrome.tabs.query({ audible: true });
    const music = new Set([...pages.keys()].map((port) => port.sender && port.sender.tab && port.sender.tab.id));
    const heard = audible.some((tab) => !music.has(tab.id));
    if (heard === noise) return;
    noise = heard;
    if (order) post({ seq: order.seq, ...summary() }).catch(() => {});
  }

  chrome.tabs.onUpdated.addListener((_, change) => {
    if ("audible" in change) listen();
  });

  chrome.runtime.onConnect.addListener((port) => {
    if (port.name !== "youtube-music") return;  // Another feature's page.
    pages.set(port, {});
    let joined = false;
    port.onMessage.addListener((state) => {
      const before = JSON.stringify(summary());
      pages.set(port, state);
      if (!joined && order) deliver(order);  // A page opened after the last change has not heard it.
      joined = true;
      if (order && before !== JSON.stringify(summary())) post({ seq: order.seq, ...summary() }).catch(() => {});
      ask();
      listen();
    });
    port.onDisconnect.addListener(() => pages.delete(port));
  });
})();
