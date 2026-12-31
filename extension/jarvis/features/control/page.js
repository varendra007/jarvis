// Reads one frame of a page and acts on it. Put into a tab only when Jarvis needs it, in the extension's own
// world, where the page cannot see or change it. It never gives out what is in a password field.
(() => {
  if (window.__jarvis) return;

  const refs = new WeakMap();   // element → "e12"
  const found = new Map();      // "e12" → WeakRef
  let count = 0;
  const MOST = 160;             // Controls listed for one frame.
  const PIECE = 6000;           // Characters of text read at a time.

  const CONTROLS = "a[href], button, input:not([type=hidden]), textarea, select, summary, video, audio, " +
    "[role=button], [role=link], [role=checkbox], [role=radio], [role=tab], [role=menuitem], " +
    "[role=menuitemcheckbox], [role=option], [role=switch], [role=combobox], [role=textbox], " +
    "[role=searchbox], [role=slider], [contenteditable=''], [contenteditable=true], " +
    "[contenteditable=plaintext-only], [onclick], [tabindex]:not([tabindex='-1']), h1, h2, h3, [role=heading]";
  // Pages where what is typed may be run as a command.
  const TERMINAL = ".xterm, .terminal, .ace_editor, .monaco-editor, .CodeMirror, .cm-editor, [data-terminal]";
  const SHELLS = /(^|\.)(shell\.cloud\.google\.com|console\.aws\.amazon\.com|shell\.azure\.com|github\.dev|gitpod\.io|replit\.com|codespaces\.githubusercontent\.com)$/;

  const clean = (text, most = 100) => String(text || "").replace(/\s+/g, " ").trim().slice(0, most);

  // Every element in the document, shadow trees included, closed ones too.
  function* walk(root) {
    for (const element of root.querySelectorAll("*")) {
      yield element;
      const inside = element.shadowRoot || (element instanceof HTMLElement && globalThis.chrome?.dom
        ? chrome.dom.openOrClosedShadowRoot(element) : null);
      if (inside) yield* walk(inside);
    }
  }

  function visible(element) {
    if (element.matches("input[type=file]")) return true;  // Usually hidden behind a button of the page's own.
    const style = getComputedStyle(element);
    if (style.visibility === "hidden" || style.display === "none" || style.opacity === "0") return false;
    const box = element.getBoundingClientRect();
    return box.width > 1 && box.height > 1;
  }

  const inView = (element) => {
    const box = element.getBoundingClientRect();
    return box.bottom > 0 && box.top < innerHeight && box.right > 0 && box.left < innerWidth;
  };

  function ref(element) {
    let name = refs.get(element);
    if (!name) {
      name = `e${++count}`;
      refs.set(element, name);
      found.set(name, new WeakRef(element));
    }
    return name;
  }

  function element(name) {
    const at = found.get(name)?.deref();
    if (!at || !at.isConnected) throw new Error("That is no longer on the page. Look again.");
    return at;
  }

  const secure = (at) => at.matches?.("input[type=password]") || at.autocomplete === "current-password"
    || at.autocomplete === "new-password";

  function role(at) {
    const given = at.getAttribute("role");
    if (given) return given;
    const tag = at.tagName.toLowerCase();
    if (tag === "a") return "link";
    if (tag === "input") {
      const kind = at.type;
      if (["button", "submit", "reset", "image"].includes(kind)) return "button";
      return ["checkbox", "radio", "file", "range"].includes(kind) ? kind : "field";
    }
    if (/^h[1-6]$/.test(tag)) return "heading";
    if (tag === "textarea" || at.isContentEditable) return "field";
    if (tag === "select") return "list";
    return tag === "summary" || tag === "button" ? "button" : tag === "video" || tag === "audio" ? tag : "control";
  }

  // A label's words, without those of the control it is wrapped around, such as a list's choices.
  const around = (node, at) => node === at ? ""
    : node.nodeType === Node.TEXT_NODE ? node.textContent : [...node.childNodes].map((child) => around(child, at)).join("");

  function label(at) {
    const named = at.getAttribute("aria-label")
      || (at.getAttribute("aria-labelledby") || "").split(/\s+/)
        .map((id) => at.getRootNode().getElementById?.(id)?.innerText || "").join(" ").trim()
      || (at.labels?.[0] && clean(around(at.labels[0], at)));
    if (named) return clean(named);
    if (at.matches("input[type=button], input[type=submit], input[type=reset]")) return clean(at.value || at.type);
    if (at.matches("input, textarea, select")) {
      return clean(at.placeholder || at.getAttribute("title") || at.name || at.alt || "");
    }
    return clean(at.innerText || at.getAttribute("title") || at.querySelector("img[alt]")?.alt
      || at.querySelector("svg title")?.textContent || at.querySelector("[aria-label]")?.getAttribute("aria-label")
      || at.getAttribute("data-tooltip") || at.getAttribute("data-testid") || "");
  }

  function value(at) {
    if (secure(at)) return undefined;
    if (at.matches("select")) return clean(at.selectedOptions[0]?.label, 80);
    if (at.matches("input[type=checkbox], input[type=radio]")) return at.checked ? "on" : "off";
    if (at.matches("input[type=file]")) return [...at.files].map((file) => file.name).join(", ") || undefined;
    if (at.matches("input:not([type=button]):not([type=submit]), textarea")) return clean(at.value, 80) || undefined;
    if (at.isContentEditable) return clean(at.innerText, 80) || undefined;
    const state = at.getAttribute("aria-checked") || at.getAttribute("aria-selected") || at.getAttribute("aria-expanded");
    return state || undefined;
  }

  function describe(at) {
    const item = { ref: ref(at), role: role(at), label: label(at) };
    const now = value(at);
    if (now !== undefined) item.value = now;
    if (secure(at)) item.secure = true;
    if (at.disabled || at.getAttribute("aria-disabled") === "true") item.disabled = true;
    if (at.matches("select")) item.options = [...at.options].slice(0, 30).map((option) => clean(option.label, 40));
    return item;
  }

  function snapshot() {
    const near = [];
    const far = [];
    const seen = new Set();
    for (const at of walk(document)) {
      if (!at.matches(CONTROLS) || !visible(at)) continue;
      const item = describe(at);
      // Something with no name that only holds other controls tells nothing.
      if (!item.label && item.value === undefined && ["control", "link", "heading"].includes(item.role)) continue;
      const same = `${item.role} ${item.label} ${at.getAttribute("href") || ""}`;
      if (item.role === "link" && seen.has(same)) continue;
      seen.add(same);
      (inView(at) ? near : far).push(item);
    }
    const elements = [...near, ...far].slice(0, MOST);
    return {
      url: location.href,
      title: document.title,
      elements,
      more: near.length + far.length - elements.length,
      scroll: { y: Math.round(scrollY), view: innerHeight, height: document.documentElement.scrollHeight },
      text: clean(document.body?.innerText, 1500),
    };
  }

  function text({ offset = 0 } = {}) {
    const all = String(document.body?.innerText || "").replace(/\n{3,}/g, "\n\n").trim();
    return { url: location.href, title: document.title, text: all.slice(offset, offset + PIECE),
             length: all.length, selection: String(getSelection()).slice(0, 2000) };
  }

  // What the given control, or the one with the keyboard, is. Asked just before anything is done to it.
  function probe({ target } = {}) {
    let at = target ? element(target) : document.activeElement;
    while (!target && at?.shadowRoot?.activeElement) at = at.shadowRoot.activeElement;
    const base = { url: location.href, title: document.title, label: "", role: "", secure: false, defaultButton: "",
                   terminal: SHELLS.test(location.hostname) };
    if (!at || at === document.body || at === document.documentElement) return base;
    const form = at.form || at.closest?.("form");
    const submit = form && [...form.elements, ...form.querySelectorAll("button")].find((item) =>
      item.matches("button:not([type]), button[type=submit], input[type=submit], input[type=image]"));
    const link = at.closest?.("a[href]");
    return { ...base, ref: ref(at), label: label(at), role: role(at), secure: secure(at),
             defaultButton: submit ? label(submit) : "", href: link ? link.href : "",
             terminal: base.terminal || !!at.closest?.(TERMINAL) };
  }

  // Where its middle is in this frame's window, for a real click.
  function box({ target }) {
    const at = element(target);
    at.scrollIntoView({ block: "center", inline: "center" });
    const rect = at.getBoundingClientRect();
    let x = rect.left + rect.width / 2;
    let y = rect.top + rect.height / 2;
    for (let frame = window; frame !== top; frame = frame.parent) {
      const holder = frame.frameElement;  // null when the frame belongs to another site.
      if (!holder) throw new Error("A real click is not possible inside another site's frame.");
      const outer = holder.getBoundingClientRect();
      x += outer.left;
      y += outer.top;
    }
    return { x, y };
  }

  // A press as a person's would arrive: pages listen for different parts of it.
  function mouse(at, type, more = {}) {
    const rect = at.getBoundingClientRect();
    const Kind = type.startsWith("pointer") && window.PointerEvent ? PointerEvent : MouseEvent;
    return at.dispatchEvent(new Kind(type, { bubbles: true, cancelable: true, composed: true, view: window, button: 0,
                                             clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2,
                                             pointerType: "mouse", isPrimary: true, ...more }));
  }

  // Notes a change that a step brings about before settle starts to look.
  function noting() {
    changedAt = 0;
    const watching = new MutationObserver(() => {
      changedAt = Date.now();
      watching.disconnect();
    });
    watching.observe(document.documentElement, CHANGES);
    setTimeout(() => watching.disconnect(), 1000);
  }

  function click({ target, double = false }) {
    const at = element(target);
    if (at.disabled) throw new Error("That control is switched off.");
    noting();
    at.scrollIntoView({ block: "center", inline: "center" });
    for (const type of ["pointerover", "mouseover", "pointerdown", "mousedown"]) mouse(at, type);
    at.focus?.({ preventScroll: true });
    mouse(at, "pointerup");
    mouse(at, "mouseup");
    at.click ? at.click() : mouse(at, "click");
    if (double) {
      at.click?.();
      mouse(at, "dblclick", { detail: 2 });
    }
    return {};
  }

  function hover({ target }) {
    const at = element(target);
    at.scrollIntoView({ block: "center", inline: "center" });
    for (const type of ["pointerover", "pointerenter", "mouseover", "mouseenter", "mousemove"]) mouse(at, type);
    return {};
  }

  // Frameworks keep their own copy of a field's value, so it is set the way the browser would set it.
  function set(at, text) {
    const prototype = at instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(prototype, "value").set.call(at, text);
    at.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertText", data: text }));
    at.dispatchEvent(new Event("change", { bubbles: true }));
  }

  const FORMS = { date: "a date as 2027-01-31", time: "a time as 14:30", month: "a month as 2027-01",
                  week: "a week as 2027-W05", "datetime-local": "a date and time as 2027-01-31T14:30",
                  number: "a number", color: "a colour as #ff8800" };

  function type({ target, text, append = false }) {
    let at = target ? element(target) : document.activeElement;
    if (at && secure(at)) throw new Error("That is a password field. Jarvis does not type passwords.");
    // A label or a wrapper was named: the field is inside it.
    if (at && !at.matches("input, textarea") && !at.isContentEditable) {
      at = at.querySelector("input, textarea, [contenteditable]") || at;
    }
    if (!at || !(at.matches("input, textarea") || at.isContentEditable)) throw new Error("That is not a field.");
    if (secure(at)) throw new Error("That is a password field. Jarvis does not type passwords.");
    if (at.disabled || at.readOnly) throw new Error("That field cannot be typed in.");
    at.scrollIntoView({ block: "center" });
    at.focus({ preventScroll: true });
    if (at.isContentEditable) {
      const range = document.createRange();
      range.selectNodeContents(at);
      if (append) range.collapse(false);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      // Rich editors take this as typing; setting their text would be undone or ignored.
      if (!document.execCommand("insertText", false, text)) at.textContent = append ? at.textContent + text : text;
    } else {
      const wanted = append ? at.value + text : text;
      set(at, wanted);
      if (wanted && !at.value && FORMS[at.type]) throw new Error(`That field takes ${FORMS[at.type]}, not “${clean(text, 40)}”.`);
    }
    return { value: value(at) || "" };
  }

  function select({ target, option }) {
    const at = element(target);
    if (!at.matches("select")) throw new Error("That is not a list. Click it, then click the choice.");
    const wanted = clean(option).toLowerCase();
    const options = [...at.options];
    const choice = options.find((item) => clean(item.label).toLowerCase() === wanted || item.value === option)
      || options.find((item) => clean(item.label).toLowerCase().includes(wanted));
    if (!choice) throw new Error(`There is no choice called ${option}.`);
    at.value = choice.value;
    at.dispatchEvent(new Event("input", { bubbles: true }));
    at.dispatchEvent(new Event("change", { bubbles: true }));
    return { value: clean(choice.label) };
  }

  function check({ target, on = true }) {
    const at = element(target);
    const now = () => at.matches("input") ? at.checked : at.getAttribute("aria-checked") === "true";
    if (now() !== on) click({ target });
    return { value: now() ? "on" : "off" };
  }

  const KEYS = { return: "Enter", enter: "Enter", escape: "Escape", tab: "Tab", space: " ", delete: "Backspace",
                 forwarddelete: "Delete", up: "ArrowUp", down: "ArrowDown", left: "ArrowLeft", right: "ArrowRight",
                 pageup: "PageUp", pagedown: "PageDown", home: "Home", end: "End" };

  function press({ target, keys }) {
    const parts = keys.split("+");
    const name = parts.pop();
    const key = KEYS[name] || name;
    const at = target ? element(target) : document.activeElement || document.body;
    if (target) at.focus?.();
    noting();
    const init = { key, bubbles: true, cancelable: true, composed: true,
                   metaKey: parts.includes("cmd"), ctrlKey: parts.includes("ctrl"),
                   altKey: parts.includes("option"), shiftKey: parts.includes("shift") };
    const go = at.dispatchEvent(new KeyboardEvent("keydown", init));
    at.dispatchEvent(new KeyboardEvent("keypress", init));
    // A made-up key press reaches the page's own handlers and nothing more, so do the usual thing for it here.
    if (go && !init.metaKey && !init.ctrlKey && !init.altKey) {
      if (key === "Enter") {
        if (at.matches("a[href], button, [role=button]")) at.click();
        else if (at.matches("textarea") || at.isContentEditable) document.execCommand("insertText", false, "\n");
        else at.form?.requestSubmit();
      } else if (key === " " && at.matches("button, [role=button], input[type=checkbox]")) {
        at.click();
      } else if (key === "Tab") {
        const stops = [...walk(document)].filter((item) => item.matches(CONTROLS) && item.tabIndex >= 0 && visible(item));
        const next = stops[(stops.indexOf(at) + (init.shiftKey ? -1 : 1) + stops.length) % stops.length];
        next?.focus();
      } else if (["PageUp", "PageDown", "Home", "End"].includes(key) && !at.matches("input, textarea")) {
        scroll({ direction: { PageUp: "up", PageDown: "down", Home: "top", End: "bottom" }[key] });
      }
    }
    at.dispatchEvent(new KeyboardEvent("keyup", init));
    return {};
  }

  // The part of the page that scrolls: often not the page itself.
  function scroller() {
    const page = document.scrollingElement;
    if (page && page.scrollHeight > innerHeight + 5) return page;
    let best = page;
    let area = 0;
    for (const at of walk(document)) {
      if (at.scrollHeight <= at.clientHeight + 40 || !/(auto|scroll)/.test(getComputedStyle(at).overflowY)) continue;
      const size = at.clientHeight * at.clientWidth;
      if (size > area) [best, area] = [at, size];
    }
    return best;
  }

  function scroll({ direction = "down", amount = 0.85, target } = {}) {
    if (target) {
      element(target).scrollIntoView({ block: "center" });
      return {};
    }
    const at = scroller();
    const step = (at === document.scrollingElement ? innerHeight : at.clientHeight) * amount;
    if (direction === "top") at.scrollTo({ top: 0 });
    else if (direction === "bottom") at.scrollTo({ top: at.scrollHeight });
    else at.scrollBy({ top: direction === "up" ? -step : step });
    return { y: Math.round(at.scrollTop), height: at.scrollHeight };
  }

  function media({ action, value: wanted }) {
    const players = [...walk(document)].filter((item) => item.matches("video, audio"));
    const playing = players.find((item) => !item.paused && !item.ended);
    const player = playing || players.sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0];
    if (!player) return { none: true };
    if (action === "pause" || (action === "toggle" && playing)) player.pause();
    else if (action === "play" || action === "toggle") player.play()?.catch?.(() => {});
    else if (action === "seek") player.currentTime = Math.max(0, player.currentTime + Number(wanted || 0));
    else if (action === "volume") player.volume = Math.min(1, Math.max(0, Number(wanted) / 100));
    return { playing: !player.paused, at: Math.round(player.currentTime),
             length: Math.round(player.duration) || 0, volume: Math.round(player.volume * 100) };
  }

  // What a step can change that is worth waiting for. A moving picture or a running clock's width is not.
  const CHANGES = { childList: true, subtree: true, attributes: true, characterData: true,
                    attributeFilter: ["class", "hidden", "disabled", "open", "aria-expanded", "aria-hidden",
                                      "aria-selected", "aria-checked", "aria-busy"] };

  // Wait until a page that has just loaded has something on it.
  async function ready({ most = 6000 } = {}) {
    const until = Date.now() + most;
    const bare = () => clean(document.body?.innerText, 40).length < 20 && !document.querySelector("input, button, video, img, canvas, iframe");
    while ((document.readyState === "loading" || bare()) && Date.now() < until) await new Promise((next) => setTimeout(next, 60));
    return settle({ most: 1200 });
  }

  // Wait until the page has stopped changing, so that nothing waits a fixed time. After a press, ``first`` is how long
  // to give its effect to show at all: an answer from the site's server takes a moment.
  let changedAt = 0;
  function settle({ quiet = 150, most = 2000, first = 0 } = {}) {
    if (first && Date.now() - changedAt > 1000) quiet = Math.max(quiet, first);
    return new Promise((done) => {
      let timer;
      const finish = () => {
        watching.disconnect();
        clearTimeout(timer);
        clearTimeout(limit);
        done({});
      };
      const watching = new MutationObserver(() => {
        quiet = 150;
        clearTimeout(timer);
        timer = setTimeout(finish, quiet);
      });
      watching.observe(document.documentElement, CHANGES);
      timer = setTimeout(finish, quiet);
      const limit = setTimeout(finish, most);
    });
  }

  function waitFor({ text: wanted, gone = false, seconds = 10 }) {
    const needle = clean(wanted, 500).toLowerCase();
    const there = () => clean(document.body?.innerText, 2e6).toLowerCase().includes(needle);
    return new Promise((done) => {
      const until = Date.now() + seconds * 1000;
      const look = () => {
        if (there() !== gone) done({ found: true });
        else if (Date.now() >= until) done({ found: false });
        else setTimeout(look, 150);
      };
      look();
    });
  }

  // A file given in pieces, then put into the field or dropped on the area.
  const pieces = [];
  function upload({ target, name, mime, data, index, last }) {
    if (index === 0) pieces.length = 0;
    pieces.push(Uint8Array.from(atob(data), (char) => char.charCodeAt(0)));
    if (!last) return {};
    const file = new File(pieces.splice(0), name, { type: mime });
    const at = element(target);
    const transfer = new DataTransfer();
    transfer.items.add(file);
    const input = at.matches("input[type=file]") ? at : at.querySelector("input[type=file]");
    if (input) {
      input.files = transfer.files;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      for (const event of ["dragenter", "dragover", "drop"]) {
        at.dispatchEvent(new DragEvent(event, { bubbles: true, cancelable: true, dataTransfer: transfer }));
      }
    }
    return { value: file.name };
  }

  window.__jarvis = { snapshot, text, probe, box, click, hover, type, select, check, press, scroll, media, settle, ready,
                      waitFor, upload };
})();
