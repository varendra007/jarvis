// Asks Jarvis, on this Mac only, what the music should be doing, and passes that to the YouTube Music pages.
(() => {
  const JARVIS = "http://127.0.0.1:47615/music";
  const pages = new Map();  // port → what that page last reported
  let order = null;
  let asking = false;
  let noise = false;  // Another tab is making sound, so a spoken "yeah" may not be yours.

  const sleep = (milliseconds) => new Promise((done) => setTimeout(done, milliseconds));

  function summary() {
    const states = [...pages.values()];
    return {
      playing: states.some((state) => state.playing),
      userPaused: states.some((state) => state.userPaused),
      track: states.some((state) => state.track),
      noise,
    };
  }

  // Only one page may start music, and none while anything is already making sound.
  async function deliver(next) {
    const audible = await chrome.tabs.query({ audible: true });  // Needs no permission.
    const ports = [...pages.keys()];
    const ready = ports.filter((port) => pages.get(port).track);
    const starter = ready.find((port) => pages.get(port).app) || ready[0];
    const free = !audible.length && !summary().playing;
    for (const port of ports) port.postMessage({ ...next, mayStart: next.mayStart !== false && free && port === starter });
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
          await deliver(order);
        }
      } catch {
        // Jarvis is not running. Stop what it started and give back what it paused.
        if (order) await deliver({ ...order, mode: "idle" });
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
    port.onMessage.addListener((state) => {
      const before = JSON.stringify(summary());
      pages.set(port, state);
      if (order && before !== JSON.stringify(summary())) post({ seq: order.seq, ...summary() }).catch(() => {});
      ask();
      listen();
    });
    port.onDisconnect.addListener(() => pages.delete(port));
  });
})();
