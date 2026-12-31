// Deep control, through Chrome's debugger: real mouse and keyboard input, pop-ups, and what the console says.
// Chrome shows a "being debugged" bar while attached, so it attaches only for a step that needs it and lets go.
(() => {
  const IDLE = 15000;
  const attached = new Map();  // tabId → { timer, logs }

  const send = (tabId, method, params) => chrome.debugger.sendCommand({ tabId }, method, params);

  async function attach(tabId) {
    let state = attached.get(tabId);
    if (!state) {
      await chrome.debugger.attach({ tabId }, "1.3");
      state = { logs: [] };
      attached.set(tabId, state);
    }
    clearTimeout(state.timer);
    state.timer = setTimeout(() => detach(tabId), IDLE);
    return state;
  }

  async function detach(tabId) {
    const state = attached.get(tabId);
    if (!state) return;
    clearTimeout(state.timer);
    attached.delete(tabId);
    await chrome.debugger.detach({ tabId }).catch(() => {});
  }

  chrome.debugger.onDetach.addListener(({ tabId }) => {
    clearTimeout(attached.get(tabId)?.timer);
    attached.delete(tabId);
  });

  chrome.debugger.onEvent.addListener(({ tabId }, method, params) => {
    const state = attached.get(tabId);
    if (!state) return;
    const keep = (level, text, url = "") => {
      state.logs.push({ level, text: String(text).slice(0, 400), url: String(url).slice(0, 200) });
      if (state.logs.length > 200) state.logs.shift();
    };
    if (method === "Log.entryAdded") {
      keep(params.entry.level, params.entry.text, params.entry.url);
    } else if (method === "Runtime.consoleAPICalled") {
      keep(params.type, params.args.map((arg) => arg.value ?? arg.description ?? arg.type).join(" "));
    } else if (method === "Runtime.exceptionThrown") {
      const details = params.exceptionDetails;
      keep("error", details.exception?.description || details.text, details.url);
    } else if (method === "Network.responseReceived" && params.response.status >= 400) {
      keep("error", `${params.response.status} ${params.response.statusText}`, params.response.url);
    } else if (method === "Network.loadingFailed" && !params.canceled) {
      keep("error", `Request failed: ${params.errorText}`);
    }
  });

  const move = (tabId, type, x, y, more = {}) =>
    send(tabId, "Input.dispatchMouseEvent", { type, x, y, button: "left", ...more });

  async function click(tabId, { x, y }, count = 1) {
    await attach(tabId);
    await move(tabId, "mouseMoved", x, y, { button: "none" });
    for (let number = 1; number <= count; number++) {
      await move(tabId, "mousePressed", x, y, { clickCount: number });
      await move(tabId, "mouseReleased", x, y, { clickCount: number });
    }
  }

  async function drag(tabId, from, to) {
    await attach(tabId);
    await move(tabId, "mouseMoved", from.x, from.y, { button: "none" });
    await move(tabId, "mousePressed", from.x, from.y, { clickCount: 1 });
    for (let step = 1; step <= 8; step++) {
      await move(tabId, "mouseMoved", from.x + ((to.x - from.x) * step) / 8, from.y + ((to.y - from.y) * step) / 8,
                 { buttons: 1 });
    }
    await move(tabId, "mouseReleased", to.x, to.y, { clickCount: 1 });
  }

  const CODES = { return: ["Enter", 13, "\r"], enter: ["Enter", 13, "\r"], escape: ["Escape", 27], tab: ["Tab", 9],
                  space: [" ", 32, " "], delete: ["Backspace", 8], forwarddelete: ["Delete", 46], up: ["ArrowUp", 38],
                  down: ["ArrowDown", 40], left: ["ArrowLeft", 37], right: ["ArrowRight", 39], pageup: ["PageUp", 33],
                  pagedown: ["PageDown", 34], home: ["Home", 36], end: ["End", 35] };
  const BITS = { option: 1, ctrl: 2, cmd: 4, shift: 8 };
  const EDITING = { a: "selectAll", c: "copy", v: "paste", x: "cut", z: "undo" };

  async function press(tabId, keys) {
    await attach(tabId);
    const parts = keys.split("+");
    const name = parts.pop();
    const modifiers = parts.reduce((bits, part) => bits | (BITS[part] || 0), 0);
    const [key, code, text] = CODES[name] || [name, name.toUpperCase().charCodeAt(0), name];
    const command = modifiers & 4 ? EDITING[name] : undefined;
    await send(tabId, "Input.dispatchKeyEvent", {
      type: "keyDown", key, modifiers, windowsVirtualKeyCode: code,
      ...(modifiers & 7 ? {} : { text }), ...(command ? { commands: [command] } : {}),
    });
    await send(tabId, "Input.dispatchKeyEvent", { type: "keyUp", key, modifiers, windowsVirtualKeyCode: code });
  }

  // Text as the keyboard would send it, into whatever has the keyboard.
  async function type(tabId, text, { replace = false } = {}) {
    if (replace) {
      await press(tabId, "cmd+a");
      await press(tabId, "delete");
    }
    await attach(tabId);
    const lines = text.split("\n");
    for (const [index, line] of lines.entries()) {
      if (index) await press(tabId, "return");
      if (line) await send(tabId, "Input.insertText", { text: line });
    }
  }

  // What the page said to the console and which requests failed: what is already there, and what comes while
  // it watches, loading the page again first if asked.
  async function logs(tabId, { reload = false, seconds = 2 } = {}) {
    const state = await attach(tabId);
    state.logs.length = 0;
    await send(tabId, "Runtime.enable");
    await send(tabId, "Log.enable");
    await send(tabId, "Network.enable");
    if (reload) await chrome.tabs.reload(tabId);
    await new Promise((done) => setTimeout(done, Math.min(seconds, 10) * 1000));
    const kept = state.logs.slice(-60);
    await detach(tabId);
    return { logs: kept };
  }

  async function dialog(tabId, { accept = false, text = "" }) {
    await attach(tabId);
    await send(tabId, "Page.handleJavaScriptDialog", { accept, promptText: text });
  }

  async function screenshot(tabId) {
    await attach(tabId);
    const { data } = await send(tabId, "Page.captureScreenshot", { format: "jpeg", quality: 60 });
    return data;
  }

  self.jarvisDeep = { click, drag, press, type, logs, dialog, screenshot, detach,
                      detachAll: () => Promise.all([...attached.keys()].map(detach)) };
})();
