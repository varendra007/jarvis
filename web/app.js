// Jarvis on your phone: it shows what the Mac says and sends what you say, and only while it is on screen.
// Nothing about your agents is stored. The one thing kept is this phone's own key.
"use strict";

// Elements ----------------------------------------------------------------------

// Text from the Mac only ever goes in as text, never as markup.
function h(tag, attributes, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) {
    if (name === "onclick") element.addEventListener("click", value);
    else if (value !== false && value !== null && value !== undefined) element.setAttribute(name, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined && child !== false) element.append(child);
  }
  return element;
}

function s(tag, attributes, ...children) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes || {})) element.setAttribute(name, value);
  element.append(...children);
  return element;
}

// Rebuild a part of the screen only when what it shows has changed, so that taps and scrolling are not lost.
function slot(element, key, build) {
  const signature = JSON.stringify(key);
  if (element.dataset.signature === signature) return;
  element.dataset.signature = signature;
  element.replaceChildren(...[build()].flat(Infinity).filter(Boolean));
}

const short = (n) => n < 1000 ? `${n}` : n < 1e6 ? `${Math.round(n / 1000)}k` : `${(n / 1e6).toFixed(1)}M`;

function clock(seconds) {
  const two = (n) => String(n).padStart(2, "0");
  return seconds < 3600 ? `${Math.floor(seconds / 60)}:${two(seconds % 60)}`
    : `${Math.floor(seconds / 3600)}:${two(Math.floor(seconds / 60) % 60)}:${two(seconds % 60)}`;
}

const STATE_COLOUR = { working: "mint", waiting: "amber", starting: "azure", offline: "ash", ready: "teal" };
const colourOf = (state) => STATE_COLOUR[state] || "teal";
const CARD_COLOUR = { needs: "amber", review: "azure", running: "mint", next: "teal" };
const CARD_WORDS = { needs: "needs you", review: "review", running: "running", next: "up next" };

// What the phone knows ------------------------------------------------------------

const model = {
  paired: false, // This phone holds a key that a Mac accepted.
  link: "offline", // offline, connecting or online.
  macName: "Mac", mac: {}, mode: "", agents: [], requests: [], later: [], board: null,
  talk: "idle", // idle, listening, thinking or speaking.
  said: "", heard: "", notice: "", unsure: null,
  open: null, // The agent whose screen is up.
  problem: "", // On the pairing screen.
  forgetting: false,
  pushKey: "", // The Mac's key for notifications.
  notifying: false, // This phone has told the Mac where to send them.
};

const running = () => model.link === "online" && Boolean(model.mac.running) && model.mac.linked === true;

function clearState() {
  Object.assign(model, { mac: {}, agents: [], requests: [], later: [], board: null, talk: "idle", said: "", heard: "", unsure: null });
}

let noticeTimer;
function tell(text) {
  model.notice = text;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { model.notice = ""; render(); }, 6000);
  render();
}

// This phone's key -----------------------------------------------------------------
// The private half cannot be read out, not even by this page: it can only sign.

function store(mode, run) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open("jarvis", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("keys");
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const transaction = open.result.transaction("keys", mode);
      const request = run(transaction.objectStore("keys"));
      transaction.oncomplete = () => { open.result.close(); resolve(request.result); };
      transaction.onerror = () => { open.result.close(); reject(transaction.error); };
    };
  });
}

const loadKey = () => store("readonly", (keys) => keys.get("device")).catch(() => undefined);
const saveKey = (pair) => store("readwrite", (keys) => keys.put(pair, "device"));
const dropKey = () => store("readwrite", (keys) => keys.delete("device")).catch(() => undefined);

const base64 = (buffer) => {
  const bytes = new Uint8Array(buffer);
  let text = "";
  for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(text);
};
const bytesOf = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

// Notifications ---------------------------------------------------------------------
// Offered only where the browser can take them: on an iPhone, in the page added to the Home Screen.
// The Mac sends them empty, and sw.js holds the only words they ever show.

const canNotify = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

async function alertYou(text) {
  if (!canNotify() || Notification.permission !== "granted") return;
  try {
    const registration = await navigator.serviceWorker.ready;
    await registration.showNotification("Jarvis", { body: text, tag: "reminder", renotify: true, icon: "/icon.png" });
  } catch {
    // It is on screen and spoken all the same.
  }
}

async function subscribe() {
  if (!model.pushKey || model.notifying || !canNotify() || Notification.permission !== "granted") return;
  const wanted = bytesOf(model.pushKey.replace(/-/g, "+").replace(/_/g, "/"));
  const registration = await navigator.serviceWorker.ready;
  let subscription = await registration.pushManager.getSubscription();
  if (subscription && base64(subscription.options.applicationServerKey) !== base64(wanted)) {
    await subscription.unsubscribe(); // It was made for another Mac.
    subscription = null;
  }
  if (!subscription) {
    subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: wanted });
  }
  send({ type: "push", endpoint: subscription.endpoint });
  model.notifying = true;
  render();
}

// Called straight from a tap: a phone only asks you then.
async function askToNotify() {
  try {
    if (await Notification.requestPermission() === "granted") await subscribe();
  } catch (error) {
    tell("Notifications could not be turned on.");
  }
  render();
}

// The line to the Mac ------------------------------------------------------------

let socket = null;
let key = null;
let entering = null; // {code, key} while a pairing code is being tried.
let heardAt = 0;
let retry = null;
let attempt = 0;

function send(message) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
}

// What you said must not be lost when the line drops as you speak. It is kept until the Mac says it has it, and
// sent again on the next line. The Mac takes each only once. An answer is never sent twice by itself: what waits
// there may be something else by then.
const KEEP = 120000;
const outbox = new Map(); // key → {message, at, words}

function deliver(message, words) {
  const key = Array.from(crypto.getRandomValues(new Uint8Array(12)), (n) => n.toString(16).padStart(2, "0")).join("");
  const entry = { message: { ...message, key }, at: Date.now(), words };
  outbox.set(key, entry);
  if (running()) send(entry.message);
  else tell("The line to your Mac is down. I'll send that as soon as it is back.");
  setTimeout(() => {
    if (outbox.get(key) !== entry || !model.mac.receipts) return;
    if (message.type === "answer") {
      outbox.delete(key);
      tell("That answer did not reach your Mac. Look again and answer once more.");
    } else if (running() && socket) socket.close(); // It is open but nothing gets through: a new one is made.
  }, 6000);
}

function sendAgain() {
  for (const [key, { message, at, words }] of [...outbox]) {
    if (message.type === "answer") outbox.delete(key);
    else if (Date.now() - at > KEEP) {
      outbox.delete(key);
      tell(words ? `Your Mac was out of reach too long, so this was not sent: “${words}”` : "That recording did not reach your Mac.");
    } else send(message);
  }
}

function connect() {
  clearTimeout(retry);
  if (document.hidden || socket || !(model.paired || entering)) return;
  const line = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  socket = line;
  model.link = "connecting";
  heardAt = Date.now();
  line.onmessage = (event) => {
    if (socket !== line) return;
    heardAt = Date.now();
    received(JSON.parse(event.data)).catch(() => line.close());
  };
  line.onclose = () => { if (socket === line) lost(); };
  render();
}

function lost() {
  socket = null;
  recorder.cancel();
  speaker.stop(); // What the Mac was saying here, it now says itself.
  clearState();
  model.link = "offline";
  if (entering) {
    entering = null;
    model.problem = model.problem || "Cannot reach your Mac. Is Tailscale on?";
  } else if (model.paired && !document.hidden) {
    attempt += 1;
    retry = setTimeout(connect, Math.min(5000, 500 * attempt));
  }
  render();
}

function hang() {
  clearTimeout(retry);
  const line = socket;
  socket = null;
  if (line) line.close();
}

async function prove(nonce) {
  const data = new TextEncoder().encode(`jarvis-phone\n${location.origin}\n${nonce}`);
  return base64(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key.privateKey, data));
}

async function received(message) {
  switch (message.type) {
    case "hello":
      model.macName = message.name || "Mac";
      if (entering) {
        send({ type: "pair", code: entering.code, key: entering.key.publicText });
      } else if (message.paired && key) {
        send({ type: "auth", signature: await prove(message.nonce) });
      } else { // The Mac has forgotten this phone.
        unpair("Your Mac is not paired with this phone. Type /phone pair on the Mac.");
      }
      return;
    case "ready":
      if (entering) {
        key = entering.key;
        entering = null;
        model.paired = true;
        model.problem = "";
        await saveKey(key).catch(() => tell("The phone could not keep the pairing."));
        if (navigator.storage && navigator.storage.persist) navigator.storage.persist();
      }
      attempt = 0;
      model.notifying = false; // The Mac is told again on every new line.
      speaker.told = false;
      model.link = "online";
      if (model.open !== null) send({ type: "watch", agent: model.open });
      break;
    case "denied":
      if (entering) {
        model.problem = message.reason;
        entering = null;
        hang();
        model.link = "offline";
      } else {
        unpair("Your Mac no longer accepts this phone. Type /phone pair on the Mac.");
      }
      break;
    case "got":
      outbox.delete(message.key);
      return;
    case "mac":
      message.receipts = model.mac.receipts; // Whether Jarvis there says what it has got.
      model.mac = message;
      if (!message.running || message.linked !== true) Object.assign(model, { agents: [], requests: [], later: [], board: null });
      break;
    case "state":
      Object.assign(model, {
        mode: message.mode, agents: message.agents, requests: message.requests, later: message.later || [],
        board: message.board || null,
        pushKey: message.push_key || "",
      });
      if (message.receipts && !model.mac.receipts) {
        model.mac.receipts = true;
        sendAgain();
      } else if (!message.receipts) outbox.clear(); // An older Jarvis takes things as they come.
      subscribe().catch(() => undefined); // Already allowed: nothing is asked.
      break;
    case "speech":
      if (!message.audio) report("a reply came without sound");
      if (message.audio && !recorder.active) {
        model.talk = "speaking";
        speaker.play(bytesOf(message.audio), message.text || "", message.id);
      } else {
        model.said = message.text || "";
        if (model.talk === "thinking") model.talk = "idle";
        spoken(message.id); // Nothing to hear, so the Mac can go on.
      }
      break;
    case "heard":
      if (model.talk === "thinking") model.talk = "idle";
      if (!message.text) tell("I didn't catch that.");
      else if (message.sure === true) model.heard = message.text;
      else model.unsure = { text: message.text, agent: message.agent };
      break;
    case "hush":
      speaker.stop();
      if (model.talk === "speaking") model.talk = "idle";
      break;
    case "notice":
      tell(message.text || "");
      if (message.alert) alertYou(message.text || "");
      break;
    case "error":
      model.mac.starting = false;
      tell(message.message || "");
      break;
  }
  render();
}

function unpair(problem) {
  key = null;
  entering = null;
  model.paired = false;
  model.problem = problem;
  model.open = null;
  dropKey();
  hang();
  clearState();
  model.link = "offline";
  render();
}

async function enterCode(typed) {
  const code = typed.toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (code.length !== 8) {
    model.problem = "The code is eight letters and numbers.";
    render();
    return;
  }
  const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
  pair.publicText = base64(await crypto.subtle.exportKey("raw", pair.publicKey));
  hang();
  model.problem = "";
  entering = { code, key: { privateKey: pair.privateKey, publicText: pair.publicText } };
  connect();
}

// Sound --------------------------------------------------------------------------
// Replies are played by an audio element. On an iPhone, Web Audio can fall silent after the microphone has been
// used, or with the ringer off; it is only used here to measure voices.

let audio = null;
const player = new Audio();
let blessed = false; // The player has been started by a tap, so it may now start by itself.
let silence = null;

// A phone only lets a page make sound once you have touched it.
function unlock() {
  if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
  if (audio.state !== "running") audio.resume().catch(() => undefined);
  if (speaker.refused) {
    speaker.refused = false;
    speaker.next();
  } else if (!blessed && !speaker.busy) {
    silence = silence || URL.createObjectURL(new Blob([wavBytes(new Float32Array(800))], { type: "audio/wav" }));
    player.onended = player.onerror = null;
    player.src = silence;
    player.play().then(() => { blessed = true; }, () => undefined);
  }
}

function session(type) {
  // Where the phone has it: play even with the ringer off, and use the loud speaker.
  if (navigator.audioSession) navigator.audioSession.type = type;
}

// "ended" only when it played to the end: a yes by voice needs the question to have been heard.
function spoken(id, ended) {
  if (id !== undefined) send({ type: "spoken", id, ...(ended ? { ended: true } : {}) });
}

// Said to the Mac's log, so that a silent phone can be explained. Never anything that was said.
function report(problem) {
  send({ type: "report", problem });
}

function meterOf(node) {
  const analyser = audio.createAnalyser();
  analyser.fftSize = 512;
  node.connect(analyser);
  const samples = new Uint8Array(analyser.fftSize);
  return {
    read() {
      analyser.getByteTimeDomainData(samples);
      let sum = 0;
      for (const value of samples) sum += ((value - 128) / 128) ** 2;
      return Math.min(1, Math.sqrt(sum / samples.length) * 4);
    },
  };
}

// How loud a reply is, twenty times a second, for the sphere to beat to.
async function loudness(bytes) {
  const buffer = await audio.decodeAudioData(bytes.slice().buffer);
  const samples = buffer.getChannelData(0), step = Math.floor(buffer.sampleRate / 20);
  const levels = [];
  for (let at = 0; at + step <= samples.length; at += step) {
    let sum = 0;
    for (let i = at; i < at + step; i++) sum += samples[i] ** 2;
    levels.push(Math.min(1, Math.sqrt(sum / step) * 4));
  }
  return levels;
}

const speaker = {
  waiting: [], busy: false, refused: false, url: "", levels: [], generation: 0, told: false,
  play(bytes, text, id) {
    this.waiting.push({ bytes, text, id });
    if (!this.busy && !this.refused) this.next();
  },
  async next() {
    const piece = this.waiting.shift();
    if (!piece) {
      this.busy = false;
      this.levels = [];
      if (model.talk === "speaking") { model.talk = "idle"; render(); }
      return;
    }
    this.busy = true;
    const { bytes, text, id } = piece;
    const generation = this.generation;
    session("playback");
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = URL.createObjectURL(new Blob([bytes], { type: "audio/mp4" }));
    player.onended = () => {
      if (generation !== this.generation) return;
      spoken(id, true); // The Mac says one thing at a time, and waits to hear that this one is over.
      this.next();
    };
    player.onerror = () => {
      if (generation !== this.generation) return;
      report(`the reply could not be read (${player.error ? player.error.code : "?"})`);
      spoken(id);
      this.next();
    };
    player.src = this.url;
    try {
      await player.play();
    } catch (error) {
      if (generation !== this.generation) return;
      report(`playing was refused: ${error.name}`);
      if (error.name !== "NotAllowedError") return; // onerror has moved on.
      this.waiting.unshift(piece); // It plays at your next tap.
      model.said = text;
      this.busy = false;
      this.refused = true;
      tell("Tap to hear Jarvis.");
      return;
    }
    blessed = true;
    model.said = text;
    render();
    if (!this.told) { this.told = true; report("a reply is playing"); }
    if (audio) {
      loudness(bytes).then((levels) => { if (generation === this.generation) this.levels = levels; },
        () => undefined);
    }
  },
  level() {
    return this.busy ? this.levels[Math.floor(player.currentTime * 20)] || 0 : 0;
  },
  stop() {
    this.generation += 1;
    this.waiting = [];
    this.busy = this.refused = false;
    this.levels = [];
    player.onended = player.onerror = null;
    player.pause();
  },
};

// One channel, 16 bit WAV.
function wavBytes(samples) {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (at, value) => [...value].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 16000, true);
  view.setUint32(28, 32000, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((value, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, value)) * 32767, true));
  return view.buffer;
}

// 16 kHz: what the Mac's Whisper reads.
async function wavOf(blob) {
  const decoded = await audio.decodeAudioData(await blob.arrayBuffer());
  const offline = new OfflineAudioContext(1, Math.max(1, Math.ceil(decoded.duration * 16000)), 16000);
  const source = offline.createBufferSource();
  source.buffer = decoded;
  source.connect(offline.destination);
  source.start();
  const samples = (await offline.startRendering()).getChannelData(0);
  return { bytes: wavBytes(samples), seconds: decoded.duration };
}

const recorder = {
  active: false, asking: false, taking: null, count: 0,
  async start(agent) {
    if (this.active || this.asking) return;
    this.asking = true;
    const id = ++this.count;
    send({ type: "recording", id }); // A yes in it answers only what had been said by now.
    unlock();
    try {
      session("play-and-record");
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (document.hidden || !running()) {
        stream.getTracks().forEach((track) => track.stop());
        send({ type: "recorded", id });
        return;
      }
      const media = new MediaRecorder(stream);
      const chunks = [];
      media.ondataavailable = (event) => chunks.push(event.data);
      const input = audio.createMediaStreamSource(stream);
      this.taking = {
        id, media, stream, chunks, agent, input, meter: meterOf(input),
        limit: setTimeout(() => this.finish(), 120000),
      };
      media.start();
      this.active = true;
      Object.assign(model, { talk: "listening", unsure: null, heard: "", said: "" });
    } catch (error) {
      send({ type: "recorded", id });
      session("playback");
      tell(error && error.name === "NotAllowedError" ? "Allow the microphone for this page."
        : "The microphone could not be started.");
    } finally {
      this.asking = false;
      render();
    }
  },
  // Stop listening. The microphone is off from here on.
  release() {
    const taking = this.taking;
    this.taking = null;
    this.active = false;
    if (!taking) return null;
    clearTimeout(taking.limit);
    taking.input.disconnect();
    taking.media.onstop = () => taking.stream.getTracks().forEach((track) => track.stop());
    return taking;
  },
  cancel() {
    const taking = this.release();
    if (!taking) return;
    if (taking.media.state !== "inactive") taking.media.stop();
    send({ type: "recorded", id: taking.id });
  },
  async finish() {
    const taking = this.release();
    if (!taking) return;
    model.talk = "idle";
    const stopped = new Promise((resolve) => taking.media.addEventListener("stop", resolve, { once: true }));
    taking.media.stop();
    await stopped;
    session("playback");
    let sound;
    try {
      sound = await wavOf(new Blob(taking.chunks, { type: taking.media.mimeType }));
    } catch (error) {
      send({ type: "recorded", id: taking.id });
      tell("That recording could not be read.");
      return;
    }
    if (sound.seconds < 0.25) { send({ type: "recorded", id: taking.id }); render(); return; } // A slip.
    model.talk = "thinking";
    deliver({
      type: "audio", id: taking.id, data: base64(sound.bytes),
      ...(taking.agent === null ? {} : { agent: taking.agent }),
    });
    setTimeout(() => { if (model.talk === "thinking") { model.talk = "idle"; render(); } }, 30000);
    render();
  },
};

// What you do ----------------------------------------------------------------------

function talk(agent) {
  if (recorder.active) { recorder.finish(); return; }
  if (!running()) return;
  if (speaker.busy) { // You start to speak, so it stops.
    speaker.stop();
    send({ type: "hush" });
  }
  recorder.start(agent);
}

function start() {
  model.mac.starting = true;
  send({ type: "start" });
  render();
}

function answer(request, allow, text) {
  deliver({ type: "answer", request: request.id, ...(allow === null ? {} : { allow }), ...(text ? { text } : {}) });
}

function write(text, agent) {
  deliver({ type: "say", text, ...(typeof agent === "number" ? { agent } : {}) }, text);
  model.heard = text;
  model.said = "";
}

function confirmHeard(yes) {
  const unsure = model.unsure;
  if (yes && unsure) {
    write(unsure.text, unsure.agent);
  }
  model.unsure = null;
  render();
}

function watch(agent) {
  model.open = agent;
  send({ type: "watch", agent });
  render();
  window.scrollTo(0, 0);
}

// Parts of the screens ------------------------------------------------------------------

function panel(title, trailing, colour, ...content) {
  return h("section", { class: `panel ${colour}` },
    h("div", { class: "panel-head" },
      h("i"), h("span", { class: "caption" }, title), h("b"),
      trailing ? h("span", { class: "caption" }, trailing) : null),
    content);
}

let front = { id: null, at: 0 }; // The request on the card, and since when.

function allow(request) {
  // A new card can slide under a thumb that was aimed at the one before it.
  if (Date.now() - front.at > 600) answer(request, true);
}

// What you are writing on a question stays here, so that a redraw or a dropped line does not lose it.
let draft = { key: "", text: "", picked: new Set() };

// Tap a choice, write your own answer or another instruction, or both.
function questionParts(request) {
  if (!request.custom) { // A Mac that has not been restarted takes a choice and nothing more.
    return request.options.map((option) =>
      h("button", { class: "choice", onclick: () => answer(request, null, option) }, option));
  }
  const key = JSON.stringify([request.id, request.title]);
  if (draft.key !== key) draft = { key, text: "", picked: new Set() };
  const mine = draft;
  const reply = (choices) => deliver({ type: "answer", request: request.id, choices, text: mine.text.trim() });
  const options = request.options.map((option) => {
    if (!request.multi) return h("button", { class: "choice", onclick: () => reply([option]) }, option);
    const button = h("button", {
      class: `choice${mine.picked.has(option) ? " filled" : ""}`, "aria-pressed": String(mine.picked.has(option)),
      onclick: () => {
        if (!mine.picked.delete(option)) mine.picked.add(option);
        button.classList.toggle("filled", mine.picked.has(option));
        button.setAttribute("aria-pressed", String(mine.picked.has(option)));
      },
    }, option);
    return button;
  });
  const box = h("textarea", {
    class: "own", rows: 2, "aria-label": "Your own answer or another instruction",
    placeholder: request.options.length ? "Or answer in your own words" : "Your answer",
  });
  box.value = mine.text;
  box.addEventListener("input", () => { mine.text = box.value; });
  return [options, box, h("button", {
    class: "choice filled",
    onclick: () => { if (mine.picked.size || mine.text.trim()) reply([...mine.picked]); },
  }, "Send")];
}

function requestCard(request) {
  const question = request.kind === "question";
  if (front.id !== request.id) front = { id: request.id, at: Date.now() };
  return panel(question ? `${request.agent} asks` : `${request.agent} needs a decision`, "", "amber",
    h("p", { class: "strong" }, request.title),
    request.details ? h("p", { class: "details" }, request.details) : null,
    question
      ? questionParts(request)
      : [
        request.warning ? h("p", { class: "warn" }, `⚠ ${request.warning}`) : null,
        h("div", { class: "row" },
          h("button", { class: "choice", onclick: () => answer(request, false) }, "Decline"),
          request.mac_only ? null : h("button", { class: "choice filled", onclick: () => allow(request) }, "Allow")),
        request.mac_only ? h("p", { class: "details" }, "🔒 This one can only be declined") : null,
      ]);
}

function unsureCard() {
  if (!model.unsure) return null;
  return panel("Did I hear that right?", "", "azure",
    h("p", { class: "strong" }, model.unsure.text),
    h("div", { class: "row" },
      h("button", { class: "choice", onclick: () => confirmHeard(false) }, "No, drop it"),
      h("button", { class: "choice filled", onclick: () => confirmHeard(true) }, "Yes, send")));
}

function noteOf([role, text]) {
  const colour = role === "You" ? "azure" : role === "System" ? "ash" : "mint";
  return h("div", { class: "note" }, h("span", { class: `caption ${colour}` }, role), h("p", null, text));
}

function gauge(label, value, colour) {
  const circle = (extra) => s("circle", { cx: 40, cy: 40, r: 30, fill: "none", ...extra });
  const percent = Math.max(0, Math.min(100, value || 0));
  return h("div", { class: `gauge ${colour}`, role: "img", "aria-label": `${label} ${value ?? "unknown"} percent` },
    s("svg", { viewBox: "0 0 80 80" },
      circle({ class: "ticks", r: 36 }),
      circle({ class: "track" }),
      percent ? circle({
        class: "fill", "stroke-dasharray": `${percent * 1.885} 189`, transform: "rotate(-90 40 40)",
      }) : "",
      s("text", { x: 40, y: 46, "text-anchor": "middle" }, value === undefined || value === null ? "–" : `${value}`)),
    h("span", { class: "caption" }, label));
}

function bar(fraction, colour) {
  const fill = h("i");
  fill.style.width = `${Math.max(0, Math.min(1, fraction)) * 100}%`;
  return h("div", { class: `bar ${colour}` }, fill);
}

function stat(label, value, colour) {
  return h("div", { class: `stat ${colour}` }, h("span", { class: "caption" }, label), h("b", null, value));
}

function talkBar(label, agent) {
  const element = h("div", { class: "talk" });
  const notice = h("p", { class: "notice" });
  const icon = h("span", { class: "icon" });
  const button = h("button", { class: "mic", onclick: () => talk(agent) }, h("i"), icon);
  const hint = h("span", { class: "caption" });
  // Where you cannot speak, you write.
  const input = h("input", { class: "typed", type: "text", maxlength: 2000, "aria-label": `Write to ${label}`,
    placeholder: "or write it", enterkeyhint: "send", autocomplete: "off" });
  const form = h("form", { class: "write" }, input);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    unlock();
    input.value = "";
    input.blur();
    write(text, agent);
    render();
  });
  element.append(notice, button, hint, form);
  element.update = () => {
    const live = model.talk === "listening";
    element.classList.toggle("live", live);
    notice.textContent = model.notice;
    icon.textContent = live ? "↑" : "";
    button.setAttribute("aria-label", live ? "Send" : `Talk to ${label}`);
    hint.textContent = live ? "tap to send" : model.talk === "thinking" ? "sending to your mac" : `tap to talk to ${label}`;
  };
  return element;
}

// Screens -----------------------------------------------------------------------------

const orbs = new Set();
let screen = null; // {name, root, update}

function orbIn(parent, settings) {
  const canvas = h("canvas", { "aria-hidden": "true" });
  parent.append(canvas);
  const orb = Object.assign(makeOrb(canvas), settings);
  orbs.add(orb);
  return orb;
}

function pairScreen() {
  const art = h("div", { class: "hero small" });
  orbIn(art, { speed: 0.7 });
  const input = h("input", {
    class: "code", type: "text", maxlength: 9, placeholder: "XXXX-XXXX", "aria-label": "Pairing code",
    autocapitalize: "characters", autocomplete: "off", autocorrect: "off", spellcheck: "false",
  });
  const form = h("form", null, input, h("button", { class: "start", type: "submit" }, "Link"));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    unlock();
    enterCode(input.value).catch(() => { model.problem = "This browser cannot make a key."; render(); });
  });
  const home = window.navigator.standalone || window.matchMedia("(display-mode: standalone)").matches;
  const problem = h("p", { class: "warn" });
  const root = h("main", { class: "pair" },
    h("h1", null, "J·A·R·V·I·S"),
    h("span", { class: "caption ash" }, "link to your Mac"),
    art,
    panel("On your Mac", "", "teal",
      h("p", { class: "ash" }, "In Jarvis, type"),
      h("p", { class: "command" }, "/phone pair"),
      h("p", { class: "ash" }, "then enter the code it shows.")),
    home ? null : h("p", { class: "warn" },
      "First add this page to your Home Screen (Share, then Add to Home Screen) and open it from there. "
      + "A code typed in the browser links the browser only."),
    form, problem);
  return {
    name: "pair", root,
    update() {
      problem.textContent = entering ? "Linking…" : model.problem;
    },
  };
}

const PLACES = [[-0.36, -0.37], [0.36, -0.33], [-0.36, 0.35], [0.36, 0.39], [0, -0.45], [0, 0.45]];

function homeScreen() {
  const under = h("span", { class: "caption ash" });
  const dot = h("span", { class: "link" }, h("i"), h("span", { class: "caption" }));
  const hero = h("div", { class: "hero" });
  const orb = orbIn(hero, {});
  const threads = s("svg", { class: "threads", viewBox: "0 0 100 100", preserveAspectRatio: "none" });
  const nodes = h("div", { class: "nodes" });
  const word = h("div", { class: "word" });
  hero.append(threads, nodes, word);
  const spoken = h("div", { class: "spoken" });
  const unsure = h("div", { class: "stack" });
  const decisions = h("div", { class: "stack" });
  const later = h("div", { class: "stack" });
  const agents = h("div", { class: "stack" });
  const board = h("div", { class: "stack" });
  const talked = h("div", { class: "stack" });
  const offline = h("div", { class: "offline" });
  const system = h("div", { class: "stack" });
  const foot = h("div", { class: "foot" });
  const bottom = talkBar("Jarvis", null);
  const root = h("main", { class: "home" },
    h("header", null, h("div", null, h("h1", null, "J·A·R·V·I·S"), under), dot),
    hero, unsure, decisions, later, spoken, talked, agents, board, offline, system, foot, bottom); // What waits on you is first.

  return {
    name: "home", root,
    update() {
      const live = running();
      root.classList.toggle("talking", live);
      under.textContent = model.mode ? `${model.macName} · ${model.mode} mode` : model.macName;
      dot.className = `link ${model.link === "online" ? "mint" : model.link === "connecting" ? "azure" : "ash"}`;
      dot.lastChild.textContent = model.link === "online" ? "linked" : model.link === "connecting" ? "linking" : "no link";

      const jarvis = model.agents.find((agent) => agent.primary);
      const others = model.agents.filter((agent) => !agent.primary);
      Object.assign(orb, {
        tint: model.requests.length ? "amber" : "mint", speed: jarvis && jarvis.state === "working" ? 2.2 : 1,
        dim: !live, wave: model.talk === "listening" || model.talk === "speaking",
      });
      word.textContent = !live ? "" : model.talk === "listening" ? "LISTENING" : model.talk === "thinking" ? "SENDING"
        : model.talk === "speaking" ? "SPEAKING" : model.requests.length ? "DECIDE"
          : jarvis && jarvis.state === "working" ? "WORKING" : "ONLINE";
      word.classList.toggle("below", model.talk !== "idle");

      const shown = live ? others.slice(0, PLACES.length) : [];
      slot(nodes, shown.map((a) => [a.id, a.name, a.state]), () => shown.map((agent, i) => {
        const node = h("button", {
          class: `node ${colourOf(agent.state)}${agent.state === "working" ? " busy" : ""}`,
          "aria-label": `${agent.name}, ${agent.state}`, onclick: () => watch(agent.id),
        }, h("span", { class: "ring" }, h("i")), h("b", null, agent.name));
        node.style.left = `${50 + PLACES[i][0] * 100}%`;
        node.style.top = `${50 + PLACES[i][1] * 100}%`;
        return node;
      }));
      // The agents sit around the sphere, joined to it by a thread of light.
      const lines = shown.map((agent, i) => [colourOf(agent.state), 50 + PLACES[i][0] * 100, 50 + PLACES[i][1] * 100]);
      const signature = JSON.stringify(lines);
      if (threads.dataset.signature !== signature) {
        threads.dataset.signature = signature;
        threads.replaceChildren(...lines.map(([colour, x, y]) => s("line", {
          class: colour, x1: 50 + (x - 50) * 0.45, y1: 50 + (y - 50) * 0.45, x2: x, y2: y,
          "vector-effect": "non-scaling-stroke",
        })));
      }

      slot(spoken, [model.heard, model.said], () => [
        model.heard ? h("p", { class: "heard" }, `› ${model.heard}`) : null,
        model.said ? h("p", { class: "said" }, model.said) : null,
      ]);
      const notes = ((jarvis && jarvis.notes) || []).slice(-12).reverse();
      slot(talked, [live, notes], () => live && notes.length
        ? panel("Conversation", "newest first", "teal", h("div", { class: "log" }, notes.map(noteOf)))
        : []);
      slot(unsure, [live, model.unsure], () => live ? unsureCard() : []);
      slot(decisions, [live, model.requests], () => live ? model.requests.map(requestCard) : []);
      slot(later, [live, model.requests.length, model.later], () => live && model.requests.length && model.later.length
        ? h("p", { class: "caption amber centre" }, `then ${model.later.join(", ")}`) : []);
      slot(agents, [live, others.map((a) => [a.id, a.name, a.state, a.workspace, a.elapsed, a.usual, a.doing, a.task])], () => live
        ? panel("Agents", `${others.filter((a) => a.state === "working").length} active`, "teal",
          others.length ? null : h("p", { class: "ash" }, "No agents are running. Ask Jarvis to start one."),
          others.map((agent) => h("button", { class: `agent ${colourOf(agent.state)}`, onclick: () => watch(agent.id) },
            h("span", { class: "top" },
              h("b", null, agent.name), h("span", { class: "where" }, agent.workspace),
              agent.elapsed === undefined ? null : h("span", { class: "time" }, clock(agent.elapsed)),
              h("span", { class: "caption" }, agent.state), h("span", { class: "go" }, "›")),
            h("span", { class: "doing" }, agent.doing || agent.task),
            agent.elapsed !== undefined && agent.usual ? bar(agent.elapsed / agent.usual, colourOf(agent.state)) : null)))
        : []);

      const cards = (model.board && model.board.cards) || [];
      slot(board, [live, model.board], () => live && model.board && model.board.line
        ? panel("Board", model.board.line, "azure", cards.map((card) => h("div", { class: `card ${CARD_COLOUR[card.state] || "teal"}` },
          h("span", { class: "top" }, h("b", null, `#${card.number}`), h("span", { class: "where" }, card.workspace),
            h("span", { class: "caption" }, CARD_WORDS[card.state] || card.state)),
          h("span", { class: "title" }, card.title),
          card.doing ? h("span", { class: "doing" }, card.doing) : null)))
        : []);

      const headline = model.link === "connecting" ? "Reaching your Mac…" : model.link !== "online" ? "Cannot reach your Mac"
        : model.mac.running ? "Waiting for Jarvis to answer" : "Jarvis is not running on your Mac";
      slot(offline, [live, headline, model.mac.starting, model.mac.problem, model.notice], () => live ? [] : [
        h("p", { class: "strong" }, headline),
        model.link === "online" && model.mac.running
          ? h("p", { class: "ash" }, "If this stays, quit Jarvis on the Mac and start it again.")
          : model.link === "online"
            ? h("button", { class: "start", onclick: start, disabled: model.mac.starting ? "" : null },
              model.mac.starting ? "STARTING…" : "⏻ START JARVIS")
            : h("p", { class: "ash" }, "It has to be on and awake, with Tailscale on here and on the Mac."),
        model.mac.problem ? h("p", { class: "warn" }, model.mac.problem) : null,
        model.notice ? h("p", { class: "warn" }, model.notice) : null,
      ]);
      const mac = model.mac;
      slot(system, [model.link === "online", mac.cpu, mac.memory, mac.battery, mac.charging, mac.disk, mac.disk_free_gb],
        () => model.link === "online"
          ? panel("Mac", mac.disk_free_gb === undefined ? "" : `${mac.disk_free_gb} GB free`, "azure",
            h("div", { class: "gauges" },
              gauge("CPU", mac.cpu, "azure"), gauge("Memory", mac.memory, "azure"),
              gauge(mac.charging ? "Charging" : "Battery", mac.battery, "mint"), gauge("Disk", mac.disk, "azure")))
          : []);
      const offer = live && model.pushKey && !model.notifying && canNotify() && Notification.permission !== "denied";
      slot(foot, [model.forgetting, Boolean(offer)], () => [offer && h("button", {
        class: "forget", onclick: askToNotify,
      }, "Notify me when an agent waits"), h("button", {
        class: "forget",
        onclick: () => {
          if (model.forgetting) { model.forgetting = false; unpair(""); return; }
          model.forgetting = true;
          setTimeout(() => { model.forgetting = false; render(); }, 4000);
          render();
        },
      }, model.forgetting ? "Tap again to forget this Mac" : "Forget this Mac")]);
      bottom.hidden = !live;
      bottom.update();
    },
  };
}

function agentScreen(id) {
  const name = h("h1");
  const under = h("span", { class: "caption ash" });
  const state = h("span", { class: "link" }, h("i"), h("span", { class: "caption" }));
  const core = h("div", { class: "hero core" });
  const orb = orbIn(core, {});
  const ring = s("circle", { class: "context", cx: 100, cy: 100, r: 92, fill: "none", transform: "rotate(-90 100 100)" });
  core.append(s("svg", { class: "dial", viewBox: "0 0 200 200" },
    s("circle", { class: "track", cx: 100, cy: 100, r: 92, fill: "none" }), ring));
  const figures = h("div", { class: "figures" });
  const unsure = h("div", { class: "stack" });
  const decisions = h("div", { class: "stack" });
  const task = h("div", { class: "stack" });
  const usage = h("div", { class: "stack" });
  const activity = h("div", { class: "stack" });
  const conversation = h("div", { class: "stack" });
  const found = model.agents.find((agent) => agent.id === id);
  const bottom = talkBar(found ? found.name : "it", id);
  const gone = h("p", { class: "strong centre" }, "This agent is no longer running.");
  const body = h("div", { class: "stack" }, core, figures, unsure, decisions, task, usage, activity, conversation);
  const root = h("main", { class: "one talking" },
    h("header", null,
      h("button", { class: "back", "aria-label": "Back", onclick: () => watch(null) }, "‹"),
      h("div", { class: "grow" }, name, under), state),
    gone, body, bottom);

  return {
    name: `agent ${id}`, root,
    update() {
      const agent = model.agents.find((item) => item.id === id);
      gone.hidden = Boolean(agent);
      gone.textContent = running() ? "This agent is no longer running." : "Reaching your Mac…";
      body.hidden = !agent;
      bottom.hidden = !agent || !running();
      bottom.update();
      if (!agent) return;
      const colour = colourOf(agent.state);
      const full = agent.limit > 0 ? Math.min(1, agent.context / agent.limit) : 0;
      name.textContent = agent.name.toUpperCase();
      under.textContent = `${agent.engine} · ${agent.workspace}`;
      state.className = `link ${colour}`;
      state.lastChild.textContent = agent.state;
      Object.assign(orb, {
        tint: colour, level: agent.state === "working" ? 0.12 : 0, speed: agent.state === "working" ? 2.6 : 0.7,
        dim: agent.state === "offline",
      });
      ring.setAttribute("stroke-dasharray", `${full * 578} 578`);
      slot(figures, [agent.context, agent.limit, agent.doing, agent.state, agent.elapsed, agent.usual], () => [
        h("b", { class: "percent" }, `${Math.round(full * 100)}%`),
        h("span", { class: "caption" }, `context ${short(agent.context)} of ${short(agent.limit)}`),
        h("p", { class: `now ${colour}` }, agent.doing || (agent.state === "ready" ? "Waiting for work" : "")),
        agent.elapsed === undefined ? null : h("p", { class: "ash" },
          agent.usual ? `${clock(agent.elapsed)} in · usually ${clock(agent.usual)}` : `${clock(agent.elapsed)} in`),
      ]);
      const mine = model.requests.filter((request) => request.agent === agent.name);
      slot(unsure, [model.unsure], () => unsureCard());
      slot(decisions, mine, () => mine.map(requestCard));
      slot(task, [agent.task, agent.folder], () => panel("Task", "", "teal",
        h("p", null, agent.task || "Nothing assigned."), h("p", { class: "ash" }, agent.folder)));
      slot(usage, [agent.fresh, agent.cached, agent.output, agent.cpu, agent.memory, agent.compactions], () =>
        panel("Utilization", "this run", "azure",
          h("div", { class: "stats" }, stat("new", short(agent.fresh), "azure"), stat("cached", short(agent.cached), "azure"),
            stat("out", short(agent.output), "azure")),
          h("div", { class: "stats" }, stat("cpu", `${agent.cpu}%`, "mint"),
            stat("memory", agent.memory >= 1024 ? `${(agent.memory / 1024).toFixed(1)} GB` : `${agent.memory} MB`, "mint"),
            stat("compacted", `${agent.compactions}×`, "mint"))));
      const lines = (agent.activity || []).slice(-8);
      slot(activity, [lines, colour], () => lines.length
        ? panel("Live activity", "", colour, h("ol", null, lines.map((line, i) => {
          const item = h("li", { class: i === lines.length - 1 ? "newest" : "" }, line);
          item.style.opacity = 0.35 + 0.65 * (i + 1) / lines.length;
          return item;
        })))
        : []);
      const notes = (agent.notes || []).slice(-6);
      slot(conversation, notes, () => notes.length
        ? panel("Conversation", "", "teal", notes.map(noteOf))
        : []);
    },
  };
}

function render() {
  const wanted = !model.paired ? "pair" : model.open === null ? "home" : `agent ${model.open}`;
  if (!screen || screen.name !== wanted) {
    orbs.clear();
    screen = !model.paired ? pairScreen() : model.open === null ? homeScreen() : agentScreen(model.open);
    document.getElementById("app").replaceChildren(screen.root);
  }
  screen.update();
}

// Life ---------------------------------------------------------------------------------

let drawn = 0;
function frame(now) {
  requestAnimationFrame(frame);
  if (now - drawn < 32 || document.hidden) return; // Half the frames are plenty, and kinder to the battery.
  drawn = now;
  const level = recorder.active ? recorder.taking.meter.read() : speaker.level();
  for (const orb of orbs) {
    if (screen.name === "home") orb.level = level;
    orb.draw(now / 1000);
  }
}

// Put away: the line is dropped, the microphone and voice stop, and what was on screen is cleared.
function leave() {
  recorder.cancel();
  speaker.stop();
  hang();
  clearState();
  model.link = "offline";
  attempt = 0;
  render();
}

setInterval(() => {
  if (!socket) return;
  // The Mac says something every two seconds; silence means the line is dead.
  if (model.link === "online") {
    if (Date.now() - heardAt > 9000) { socket.close(); lost(); } else send({ type: "alive" });
  } else if (Date.now() - heardAt > 10000) {
    socket.close();
    lost();
  }
}, 3000);

// Not "pointerdown": a finger touching the screen does not count as a tap until it lifts.
document.addEventListener("touchend", unlock, { capture: true });
document.addEventListener("click", unlock, { capture: true });
document.addEventListener("visibilitychange", () => (document.hidden ? leave() : connect()));
window.addEventListener("pagehide", leave);
window.addEventListener("pageshow", connect);

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => undefined);

loadKey().then((saved) => {
  key = saved || null;
  model.paired = Boolean(key);
  render();
  connect();
  requestAnimationFrame(frame);
});
