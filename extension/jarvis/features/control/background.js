// Lets Jarvis work this browser. Chrome starts a small relay on this Mac (native messaging) that only this
// extension can use, so no web page or other program can give these orders. Nothing runs until Jarvis asks.
(() => {
  const HOST = "local.jarvis.browser";  // Also in setup-browser.
  const FILES = ["features/control/page.js"];
  const ANSWER = 8000;  // A page that does not answer in this long is likely showing a pop-up.
  let port = null;

  const sleep = (milliseconds) => new Promise((done) => setTimeout(done, milliseconds));
  const within = (promise, milliseconds, message) => Promise.race([
    promise, new Promise((_, fail) => setTimeout(() => fail(new Error(message)), milliseconds))]);

  // Tabs ---------------------------------------------------------------------

  const brief = (tab) => ({ tab: tab.id, window: tab.windowId, url: tab.url || tab.pendingUrl || "",
                            title: tab.title || "", active: tab.active, pinned: tab.pinned, audible: !!tab.audible });

  async function current() {
    const window = await chrome.windows.getLastFocused({ windowTypes: ["normal", "app"] }).catch(() => null);
    const [tab] = await chrome.tabs.query(window ? { active: true, windowId: window.id }
                                                 : { active: true, lastFocusedWindow: true });
    if (!tab) throw new Error("No tab is open.");
    return tab;
  }

  async function chosen(id) {
    const tab = id ? await chrome.tabs.get(Number(id)).catch(() => null) : await current();
    if (!tab) throw new Error("That tab is no longer open. See tabs for those that are.");
    if (!tab.discarded) return tab;
    await chrome.tabs.reload(tab.id);  // Chrome put it to sleep to save memory: nothing in it answers until it is back.
    await sleep(100);
    await loaded(tab.id);
    return chrome.tabs.get(tab.id);
  }

  // Why a page cannot be worked, in words that say what to do about it.
  async function unreachable(tabId, error) {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    if (!tab) return new Error("That tab is no longer open. See tabs for those that are.");
    const url = tab.url || tab.pendingUrl || "";
    if (/error page/i.test(error.message)) {
      return new Error(`${url} did not load: the site is down, the address is wrong, or this Mac is offline.`);
    }
    if (/^(chrome|chrome-extension|devtools|about|edge|brave):/.test(url) || /chromewebstore\.google\.com|chrome\.google\.com\/webstore/.test(url)
        || !url) {
      return new Error("This is one of Chrome's own pages or an empty tab, which extensions cannot work. Open a web address.");
    }
    if (url.startsWith("file:")) {
      return new Error("This is a file on the Mac. The user can turn on “Allow access to file URLs” for Jarvis in chrome://extensions.");
    }
    return error;
  }

  async function loaded(tabId, most = 12000) {
    const until = Date.now() + most;
    while (Date.now() < until) {
      const tab = await chrome.tabs.get(tabId);
      if (tab.status === "complete") return;
      await sleep(50);
    }
  }

  // Back and forward. Chrome's own skips pages left without a person's click, as after one of Jarvis's, so the
  // page's history is used when it refuses.
  async function travel(tabId, how) {
    try {
      await (how === "back" ? chrome.tabs.goBack(tabId) : chrome.tabs.goForward(tabId));
    } catch {
      const before = (await chrome.tabs.get(tabId)).url;
      await chrome.scripting.executeScript({ target: { tabId }, args: [how], func: (way) => history[way]() });
      await sleep(400);
      if ((await chrome.tabs.get(tabId)).url === before) throw new Error(`There is nothing to go ${how} to.`);
    }
  }

  // Frames -------------------------------------------------------------------

  // Runs one of page.js's functions, putting page.js there first if it is not.
  async function run(tabId, frame, name, args = {}, most = ANSWER) {
    const target = frame === "all" ? { tabId, allFrames: true } : { tabId, frameIds: [frame] };
    const results = await within((async () => {
      // At once: a page that is still waiting for some picture or script can be worked already.
      await chrome.scripting.executeScript({ target, files: FILES, injectImmediately: true });
      return chrome.scripting.executeScript({
        target, injectImmediately: true,
        func: async (name, args) => {
          try {
            return { ok: true, value: await window.__jarvis[name](args) };
          } catch (error) {
            return { ok: false, error: String(error.message || error) };
          }
        },
        args: [name, args],
      });
    })(), most, "The page did not answer. A pop-up may be open: see dialog.").catch(async (error) => {
      throw await unreachable(tabId, error);
    });
    if (frame === "all") {
      return results.filter((item) => item.result?.ok).map((item) => ({ frame: item.frameId, ...item.result.value }));
    }
    const answer = results[0]?.result;
    if (!answer) throw new Error("The page changed before that could be done. Look again.");
    if (!answer.ok) throw new Error(answer.error);
    return answer.value;
  }

  // "e4" is in the page itself, "f12:e4" in its frame 12.
  function split(ref) {
    const match = /^(?:f(\d+):)?(e\d+)$/.exec(String(ref || ""));
    if (!match) throw new Error("There is no such element. Look first.");
    return { frame: Number(match[1] || 0), target: match[2] };
  }

  async function snapshot({ tab, fresh }) {
    const at = await chosen(tab);
    if (at.status !== "complete") await loaded(at.id, 5000);
    if (fresh) await run(at.id, 0, "ready", {});  // Many pages draw themselves only after they have loaded.
    const frames = await run(at.id, "all", "snapshot");
    frames.sort((a, b) => a.frame - b.frame);
    const main = frames.find((item) => item.frame === 0);
    if (!main) throw new Error("This page cannot be read.");
    const elements = frames.flatMap((item) => item.elements.map(
      (element) => item.frame ? { ...element, ref: `f${item.frame}:${element.ref}` } : element));
    const { frame, ...page } = main;
    return { ...page, tab: at.id, elements, more: frames.reduce((sum, item) => sum + item.more, 0) };
  }

  async function probe({ tab, ref }) {
    const at = await chosen(tab);
    const { frame, target } = ref ? split(ref) : { frame: 0, target: "" };
    let found = await run(at.id, frame, "probe", { target });
    // The keyboard is in a frame: ask that one.
    if (!ref && !found.label && !found.role) {
      const all = await run(at.id, "all", "probe", {});
      found = all.find((item) => item.role) || found;
    }
    return { ...found, tab: at.id, url: found.url, page: at.url, title: at.title };
  }

  // Pop-ups ------------------------------------------------------------------

  // In the page's own world, for the length of one step: a pop-up is answered and remembered, not shown.
  function arm(accept, reply) {
    const saved = window.__jarvisSaved || { alert: window.alert, confirm: window.confirm, prompt: window.prompt };
    window.__jarvisSaved = saved;
    window.__jarvisSeen = null;
    const note = (type, message) => {
      window.__jarvisSeen = { type, message: String(message ?? "").slice(0, 300), accepted: accept };
    };
    window.alert = (message) => note("alert", message);
    window.confirm = (message) => { note("confirm", message); return accept; };
    window.prompt = (message) => { note("prompt", message); return accept ? reply : null; };
    clearTimeout(window.__jarvisTimer);
    window.__jarvisTimer = setTimeout(() => Object.assign(window, saved), 4000);
  }

  function disarm() {
    if (window.__jarvisSaved) Object.assign(window, window.__jarvisSaved);
    const seen = window.__jarvisSeen || null;
    window.__jarvisSeen = null;
    return seen;
  }

  const inPage = (tabId, frame, func, args = []) =>
    chrome.scripting.executeScript({ target: { tabId, frameIds: [frame] }, world: "MAIN", func, args })
      .then((results) => results[0]?.result).catch(() => null);

  // Acting -------------------------------------------------------------------

  const PRESSING = ["click", "press", "check", "type"];

  async function act(step) {
    const at = await chosen(step.tab);
    const { frame, target } = step.ref ? split(step.ref) : { frame: 0, target: "" };
    if (step.expect) {  // What was judged must still be what is there.
      const now = await run(at.id, frame, "probe", { target });
      if (now.url.split("#")[0] !== step.expect.url.split("#")[0] || (target && now.label !== step.expect.label)) {
        throw new Error("The page changed. Look again.");
      }
    }
    const opened = [];
    const watch = (tab) => { if (tab.openerTabId === at.id) opened.push(tab.id); };
    chrome.tabs.onCreated.addListener(watch);
    const armed = PRESSING.includes(step.do);
    let done = {};
    let dialog = null;
    try {
      if (armed) await inPage(at.id, frame, arm, [!!step.accept, step.reply || ""]);
      if (step.real && (step.do === "click" || step.do === "press" || step.do === "drag")) {
        if (step.do === "press") {
          await self.jarvisDeep.press(at.id, step.keys);
        } else {
          const from = await run(at.id, frame, "box", { target });
          if (step.do === "drag") {
            const to = split(step.to);
            await self.jarvisDeep.drag(at.id, from, await run(at.id, to.frame, "box", { target: to.target }));
          } else {
            await self.jarvisDeep.click(at.id, from, step.double ? 2 : 1);
          }
        }
      } else if (step.do === "wait") {
        const seconds = Math.min(Number(step.seconds) || 10, 60);
        done = await run(at.id, frame, "waitFor", { text: step.text, gone: step.gone, seconds },
                         seconds * 1000 + 3000);
      } else if (step.do === "type" && step.real) {
        // Editors that draw their own text, such as online documents, take only what the keyboard sends.
        if (target) {
          await self.jarvisDeep.click(at.id, await run(at.id, frame, "box", { target }));
          await sleep(80);  // Such editors move the keyboard to a hidden field of theirs, a moment after the click.
        }
        const now = await run(at.id, frame, "probe", {});
        if (now.secure) throw new Error("That is a password field. Jarvis does not type passwords.");
        await self.jarvisDeep.type(at.id, String(step.text ?? ""), { replace: !step.append && !!step.replace });
      } else {
        done = await run(at.id, frame, step.do, { target, text: step.text, option: step.option, on: step.on,
                                                  append: step.append, keys: step.keys, double: step.double,
                                                  direction: step.direction, amount: step.amount });
      }
      await sleep(step.do === "scroll" || step.do === "hover" ? 0 : 40);
      await loaded(at.id);
      // Only a press is likely to have the site's server answer. The page gets a moment for that.
      await run(at.id, 0, "settle", { first: step.do === "click" || step.do === "press" ? 700 : 0 }).catch(() => loaded(at.id));
    } finally {
      chrome.tabs.onCreated.removeListener(watch);
      if (armed) dialog = await inPage(at.id, frame, disarm);
    }
    if (opened.length) await loaded(opened[opened.length - 1]);
    return { ...done, tab: opened[opened.length - 1] || at.id, opened: opened.length > 0, dialog };
  }

  async function media({ tab, action, value }) {
    let tabs;
    if (tab) {
      tabs = [await chrome.tabs.get(Number(tab))];
    } else {
      const sounding = action === "pause" || action === "toggle" || action === "volume"
        ? await chrome.tabs.query({ audible: true }) : [];
      tabs = sounding.length ? sounding : [await current()];
    }
    let answer = { none: true };
    for (const item of tabs) {
      const found = await run(item.id, "all", "media", { action, value }).catch(() => []);
      const player = found.find((entry) => !entry.none);
      if (player) answer = { ...player, frame: undefined, tab: item.id, url: item.url };
    }
    return answer;
  }

  async function screenshot({ tab }) {
    const at = await chosen(tab);
    if (at.active) {
      const address = await chrome.tabs.captureVisibleTab(at.windowId, { format: "jpeg", quality: 60 })
        .catch(() => "");
      if (address) return { image: address.split(",")[1], url: at.url };
    }
    return { image: await self.jarvisDeep.screenshot(at.id), url: at.url };
  }

  // Whether what is watched for has happened. Cheap: no model sees the page.
  async function watched({ tab, text = "", reload = false }) {
    const at = await chrome.tabs.get(Number(tab)).catch(() => null);
    if (!at) return { closed: true };
    if (reload) {
      await chrome.tabs.reload(at.id);
      await sleep(100);
    }
    await loaded(at.id);
    const frames = await run(at.id, "all", "text", {});
    const all = frames.map((item) => item.text).join("\n");
    let digest = 0;
    for (let index = 0; index < all.length; index++) digest = (digest * 31 + all.charCodeAt(index)) | 0;
    return { url: at.url, title: at.title, digest,
             contains: !!text && all.replace(/\s+/g, " ").toLowerCase().includes(text.toLowerCase()) };
  }

  // Orders -------------------------------------------------------------------

  const OPS = {
    async tabs() {
      return { tabs: (await chrome.tabs.query({})).map(brief), current: (await current().catch(() => null))?.id };
    },
    info: async ({ tab }) => brief(await chosen(tab)),
    async open({ url, tab, active = true }) {
      let at;
      if (tab) {
        at = await chrome.tabs.update(Number(tab), { url, active });
      } else if (url) {
        at = await chrome.tabs.create({ url, active });
      } else {
        at = await chrome.tabs.create({ active });
      }
      if (url) {
        await sleep(30);
        await loaded(at.id);
      }
      return brief(await chrome.tabs.get(at.id));
    },
    async switch({ tab }) {
      const at = await chrome.tabs.update(Number(tab), { active: true });
      await chrome.windows.update(at.windowId, { focused: true });
      return brief(at);
    },
    async step({ by }) {  // The next tab along, or the one before.
      const at = await current();
      const all = await chrome.tabs.query({ windowId: at.windowId });
      const next = all[(at.index + by + all.length) % all.length];
      return brief(await chrome.tabs.update(next.id, { active: true }));
    },
    async close({ tab }) {
      const at = await chosen(tab);
      await chrome.tabs.remove(at.id);
      return brief(at);
    },
    async reopen() {
      const restored = await chrome.sessions.restore();
      return brief(restored.tab || restored.window.tabs[0]);
    },
    async nav({ tab, how }) {
      const at = await chosen(tab);
      if (how === "reload") await chrome.tabs.reload(at.id);
      else await travel(at.id, how);
      await sleep(60);
      await loaded(at.id);
      return brief(await chrome.tabs.get(at.id));
    },
    async move({ tab, index, newWindow }) {
      const at = await chosen(tab);
      if (newWindow) await chrome.windows.create({ tabId: at.id });
      else await chrome.tabs.move(at.id, { index: Number(index) });
      return brief(await chrome.tabs.get(at.id));
    },
    async pin({ tab, on = true }) {
      const at = await chosen(tab);
      return brief(await chrome.tabs.update(at.id, { pinned: on }));
    },
    async group({ tabs, title }) {
      const group = await chrome.tabs.group({ tabIds: tabs.map(Number) });
      if (title) await chrome.tabGroups.update(group, { title });
      return {};
    },
    async scroll({ direction, amount }) {
      const at = await current();
      return run(at.id, 0, "scroll", { direction, amount });
    },
    snapshot,
    async text({ tab, offset }) {
      const at = await chosen(tab);
      const frames = await run(at.id, "all", "text", { offset });
      frames.sort((a, b) => a.frame - b.frame);
      const inner = frames.filter((item) => item.frame && item.text).map((item) => item.text).join("\n");
      const main = frames.find((item) => item.frame === 0);
      if (!main) throw new Error("This page cannot be read.");
      return { ...main, tab: at.id, frames: inner.slice(0, 3000) };
    },
    probe,
    act,
    media,
    screenshot,
    async upload({ tab, ref, ...piece }) {
      const at = await chosen(tab);
      const { frame, target } = split(ref);
      return run(at.id, frame, "upload", { target, ...piece }, 30000);
    },
    check: watched,
    async logs({ tab, reload, seconds }) {
      return self.jarvisDeep.logs((await chosen(tab)).id, { reload, seconds });
    },
    async dialog({ tab, accept, reply }) {
      const at = await chosen(tab);
      await self.jarvisDeep.dialog(at.id, { accept, text: reply });
      return {};
    },
    async halt() {
      await self.jarvisDeep.detachAll();
      return {};
    },
    history: (args) => self.jarvisLibrary.history(args),
    bookmarks: (args) => self.jarvisLibrary.bookmarks(args),
    bookmark: (args) => self.jarvisLibrary.bookmark(args),
    downloads: (args) => self.jarvisLibrary.downloads(args),
    download: (args) => self.jarvisLibrary.download(args),
    remove: (args) => self.jarvisLibrary.remove(args),
  };

  // The connection -----------------------------------------------------------

  function post(message) {
    try {
      if (port) port.postMessage(message);
    } catch {
      port = null;
    }
  }

  async function receive(message) {
    if (message.type === "connected") {
      const window = await chrome.windows.getLastFocused().catch(() => null);
      post({ type: "hello", version: chrome.runtime.getManifest().version, focused: !!window?.focused });
      return;
    }
    if (message.id === undefined) return;
    const operation = OPS[message.op];
    try {
      if (!operation) throw new Error(`This extension cannot ${message.op}. Reload it in chrome://extensions.`);
      post({ id: message.id, ok: true, result: await operation(message.args || {}) });
    } catch (error) {
      post({ id: message.id, ok: false, error: String(error.message || error) });
    }
  }

  function connect() {
    if (port) return;
    const since = Date.now();
    port = chrome.runtime.connectNative(HOST);
    port.onMessage.addListener(receive);
    port.onDisconnect.addListener(() => {
      void chrome.runtime.lastError;  // Not set up on this Mac: the alarm tries again.
      port = null;
      if (Date.now() - since > 5000) setTimeout(connect, 1000);  // It worked until now, so do not wait for the alarm.
    });
  }

  chrome.windows.onFocusChanged.addListener((id) => {
    if (id !== chrome.windows.WINDOW_ID_NONE) post({ type: "focused" });
  });
  chrome.alarms.create("jarvis-connect", { periodInMinutes: 0.5 });
  chrome.alarms.onAlarm.addListener(connect);
  chrome.runtime.onStartup.addListener(connect);
  chrome.runtime.onInstalled.addListener(connect);
  connect();
})();
