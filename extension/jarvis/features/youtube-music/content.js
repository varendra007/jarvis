// Runs only on music.youtube.com. It reads nothing from the page but the player's state.
(() => {
  let port = null;
  const video = () => document.querySelector("video");
  const controller = createController({ video, changed: () => report() });
  const isApp = () => window.matchMedia("(display-mode: standalone)").matches;

  function report() {
    try {
      if (port) port.postMessage({ ...controller.status(), app: isApp() });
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
      controller.apply(order);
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
  setInterval(report, 20000);  // Also keeps the extension's worker awake.
  connect();
})();
