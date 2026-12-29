// Runs only on music.youtube.com. It reads the player's state, and when you asked for music it presses the
// page's own play buttons. It reads nothing else about you or your library.
(() => {
  let port = null;
  let volume = null;
  const video = () => document.querySelector("video");
  const isApp = () => window.matchMedia("(display-mode: standalone)").matches;
  const seen = (element) => element.getClientRects().length > 0;
  const first = (...selectors) => {
    for (const selector of selectors) {
      const found = [...document.querySelectorAll(selector)].find(seen);
      if (found) return found;
    }
    return null;
  };

  // What YouTube Music's own page is made of. If it changes, this is what to update.
  const BUTTONS = {
    result: ["ytmusic-search-page ytmusic-card-shelf-renderer ytmusic-play-button-renderer",
             "ytmusic-search-page ytmusic-card-shelf-renderer .actions-container button",
             "ytmusic-search-page ytmusic-responsive-list-item-renderer ytmusic-play-button-renderer",
             "ytmusic-search-page ytmusic-responsive-list-item-renderer a[href^='watch?']"],
    playlist: ["ytmusic-responsive-header-renderer ytmusic-play-button-renderer"],
    home: ["ytmusic-play-button-renderer"],
  };
  const page = {
    video,
    path: () => location.pathname + location.search,
    go: (path) => location.assign(path),
    button: (kind) => first(...BUTTONS[kind]),
    message: () => !!first("ytmusic-message-renderer"),
    barShown() {
      const bar = document.querySelector("ytmusic-player-bar");
      return !!bar && getComputedStyle(bar).visibility !== "hidden" && bar.getBoundingClientRect().height > 0;
    },
    pressBar: () => document.querySelector("ytmusic-player-bar #play-pause-button").click(),
  };
  const store = {
    get: () => JSON.parse(sessionStorage.getItem("jarvis-start") || "null"),
    set: (job) => sessionStorage.setItem("jarvis-start", JSON.stringify(job)),
  };

  const skip = () => {
    const button = document.querySelector("ytmusic-player-bar .next-button");
    if (button) button.click();
  };
  const controller = createController({ video, skip, changed: () => report() });
  const starter = createStarter({
    page,
    store,
    begun: () => controller.forget(),
    done: (result) => {
      if (result === "playing") {
        controller.adopt(volume);
        for (const wait of [1000, 3000]) setTimeout(() => controller.keepVolume(volume), wait);
      }
      report();
    },
  });

  function report() {
    try {
      if (port) port.postMessage({ ...controller.status(), ...starter.outcome(), app: isApp() });
    } catch {
      port = null;
    }
  }

  function connect() {
    try {
      port = chrome.runtime.connect({ name: "youtube-music" });
    } catch {
      return;  // The extension was reloaded or removed; a page reload brings the new one.
    }
    port.onMessage.addListener((order) => {
      volume = order.volume;
      controller.apply(order);
      if (order.stop) starter.cancel(order.stop);
      if (order.start && !(order.stop >= order.start.id)) starter.begin(order.start);
      report();
    });
    port.onDisconnect.addListener(() => {
      port = null;
      setTimeout(connect, 1000);
    });
    report();
  }

  // Media events do not bubble, so listen on the way down. The player can be replaced at any time.
  for (const [name, handle] of [["play", "played"], ["pause", "paused"]]) {
    document.addEventListener(name, (event) => {
      if (event.target !== video()) return;
      controller[handle]();
      report();
    }, true);
  }
  document.addEventListener("playing", () => {
    starter.step();
    controller.keepVolume(volume);
  }, true);
  // A hidden window's timers are slowed down, so also move on whenever the page changes.
  let due = false;
  new MutationObserver(() => {
    if (due || !starter.pending()) return;
    due = true;
    setTimeout(() => {
      due = false;
      starter.step();
    }, 200);
  }).observe(document.documentElement, { childList: true, subtree: true });
  setInterval(() => starter.step(), 500);
  setInterval(report, 20000);  // Also keeps the extension's worker awake.
  connect();
})();
