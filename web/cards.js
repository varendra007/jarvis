// The buttons, the request that waits for you, and the board of cards. It uses what board.js defines, and is loaded
// before it.
"use strict";

// Pressing --------------------------------------------------------------------------

async function send(path, values) {
  const answer = await fetch(`/api/${path}`, { method: "POST", body: JSON.stringify(values),
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" } });
  const found = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(found.error || "Jarvis did not answer.");
  return found;
}

let toastTimer = 0;
function say(words, wrong = false) {
  const toast = $("toast");
  toast.textContent = words;
  toast.className = wrong ? "bad" : "mint";
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, wrong ? 7000 : 3500);
}

async function press(doing, values = {}) {
  try {
    say((await send("act", { do: doing, ...values })).said);
  } catch (error) {
    say(error.message, true);
  }
  await pressed(); // board.js: look again at once.
}

const unlocked = () => Boolean(live && live.unlocked);
const armed = new Map(); // Buttons pressed once that want a second press, kept while the page is rebuilt.

function act(label, action, { colour = "teal", twice = "", filled = false } = {}) {
  const name = twice; // What names a button that wants two presses.
  const isArmed = () => name && (armed.get(name) || 0) > Date.now();
  const button = h("button", { class: `act ${colour}${filled ? " filled" : ""}${isArmed() ? " armed" : ""}`, type: "button" },
    isArmed() ? `${label}: press again` : label);
  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (name && !isArmed()) {
      armed.set(name, Date.now() + 4000);
      button.classList.add("armed");
      button.textContent = `${label}: press again`;
      setTimeout(() => {
        if (isArmed()) return;
        button.classList.remove("armed");
        button.textContent = label;
      }, 4100);
      return;
    }
    armed.delete(name);
    action();
  });
  return button;
}

const acts = (...buttons) => unlocked() ? h("div", { class: "acts" }, buttons) : null;

// What waits for you ---------------------------------------------------------------

const chosen = new Map(); // What is ticked in a question that takes several.

function requestPanel(now) {
  const { front, later } = now.request;
  if (!front) return null;
  const answer = (values) => press("answer", { id: front.id, ...values });
  const behind = later.length ? h("p", { class: "small" }, `Then: ${later.join(", ")}`) : null;
  const locked = now.unlocked ? null : h("p", { class: "small" },
    "Answer by voice or on your phone. To answer here too, say “show me your website” on the Mac.");
  if (front.kind === "question") {
    const picked = chosen.get(front.id) || new Set();
    chosen.set(front.id, picked);
    const options = front.options.map((option) => {
      const button = h("button", { class: "act teal wide-act", type: "button", disabled: !now.unlocked, "aria-pressed": String(picked.has(option.label)) },
        h("b", null, option.label), option.description ? h("span", { class: "small" }, option.description) : null);
      button.addEventListener("click", () => {
        if (!front.multi) return answer({ allow: true, choices: [option.label] });
        picked.delete(option.label) || picked.add(option.label);
        button.setAttribute("aria-pressed", String(picked.has(option.label)));
      });
      return button;
    });
    return panel("Needs you", front.who, "amber", h("p", { class: "title whole" }, front.title), options,
      acts(front.multi ? act("Send", () => answer({ allow: true, choices: [...picked] }), { colour: "mint", filled: true }) : null,
        act("Skip", () => answer({ allow: false }), { colour: "ash" })), behind, locked);
  }
  return panel("Needs you", front.who, "amber",
    h("p", { class: "title whole" }, front.title),
    front.warning ? h("p", { class: "small notice-line" }, front.warning) : null,
    front.details ? h("div", { class: "code-like" }, front.details) : null,
    acts(front.can_allow ? act("Allow", () => answer({ allow: true, sure: true }),
      { colour: "amber", filled: true, twice: front.destructive ? `allow ${front.id}` : "" }) : null,
    act("Decline", () => answer({ allow: false }), { colour: "ash" })), behind, locked);
}

function switches(settings) {
  const words = { queue: "Start queued cards", learning: "Learn skills", quiet: "Keep quiet", notifications: "Notifications" };
  return h("div", { class: "chips" }, Object.entries(words).filter(([name]) => name in settings).map(([name, label]) =>
    h("button", { class: "chip", type: "button", disabled: !unlocked(), "aria-pressed": String(settings[name]),
      onclick: () => press("setting", { name, on: !settings[name] }) }, label)));
}

// The board ------------------------------------------------------------------------

const COLUMNS = [["inbox", "Inbox", "ash"], ["next", "Up next", "teal"], ["running", "Running", "mint"], ["needs", "Needs you", "amber"],
  ["review", "Review", "azure"], ["done", "Done", "teal"], ["dropped", "Dropped", "ash"]];
const COLUMN = Object.fromEntries(COLUMNS.map(([name, label, colour]) => [name, { label, colour }]));
const DRAGGED_TO = ["inbox", "next", "running", "done", "dropped"]; // The others follow what the agent does.
const RANKS = { "-1": "low", 0: "normal", 1: "high", 2: "urgent" };
const DONE_SHOWN = 12;

function boardPage() {
  const view = JSON.parse(store.get("jarvis-view") || "{}");
  const keep = () => store.set("jarvis-view", JSON.stringify(view));
  const request = h("div", { class: "stack" }), tools = h("div", { class: "stack" }), lanes = h("div", { class: "stack" });
  const drawer = h("aside", { class: "drawer", hidden: true, "aria-label": "Card" }), shade = h("div", { class: "shade", hidden: true });
  let data = { cards: [], settings: {} }, words = "", opened = "", full = null, dragging = false, last = 0, seen = -1;
  const unfolded = new Set();

  const close = () => { location.hash = "#board"; };
  shade.addEventListener("click", close);

  const search = h("input", { type: "search", placeholder: "search cards", "aria-label": "Search cards", oninput: (event) => {
    words = event.target.value.toLowerCase();
    paint();
  } });
  const element = h("div", { class: "stack" },
    title("BOARD", h("span", { class: "link mint", id: "link" }, h("i"), h("span", { class: "caption" }, "live"))),
    request, h("div", { class: "filters" }, search, tools), lanes, shade, drawer);

  function tile(card) {
    const rank = card.priority ? h("span", { class: `rank ${card.priority > 0 ? "amber" : "ash"}` }, RANKS[card.priority]) : null;
    const element = h("a", { class: `tile ${COLUMN[card.state].colour}`, href: `#board/${card.number}`,
      draggable: unlocked() ? "true" : null },
    h("div", { class: "top" }, h("b", null, `#${card.number}`), h("span", { class: "grow" }, card.workspace), rank),
    h("p", { class: "title" }, card.title),
    card.doing ? h("p", { class: "small clamp" }, card.doing) : null,
    h("div", { class: "top small" }, card.agent ? h("span", null, card.agent) : null,
      card.attempts > 1 ? h("span", null, `${card.attempts} goes`) : null,
      h("span", { class: "grow" }), h("span", { class: "when" }, moment(card.updated))));
    element.addEventListener("dragstart", (event) => { dragging = true; event.dataTransfer.setData("text/plain", String(card.number)); });
    element.addEventListener("dragend", () => { dragging = false; });
    return element;
  }

  function column(name, cards) {
    const { label, colour } = COLUMN[name];
    const all = name === "done" || name === "dropped" ? [...cards].sort((a, b) => b.updated - a.updated) : cards;
    const shown = name === "done" || name === "dropped" ? all.slice(0, view.allDone ? 200 : DONE_SHOWN) : all;
    const element = h("section", { class: `column ${colour}${cards.length ? "" : " bare"}`, "data-state": name },
      h("div", { class: "panel-head" }, h("i"), h("span", { class: "caption" }, label), h("b"), h("span", { class: "caption" }, `${cards.length}`)),
      shown.map(tile),
      all.length > shown.length ? h("button", { class: "textual", type: "button", onclick: () => { view.allDone = true; keep(); paint(); } },
        `${all.length - shown.length} more`) : null);
    if (DRAGGED_TO.includes(name)) {
      element.addEventListener("dragover", (event) => { if (unlocked()) { event.preventDefault(); element.classList.add("over"); } });
      element.addEventListener("dragleave", () => element.classList.remove("over"));
      element.addEventListener("drop", (event) => {
        event.preventDefault();
        element.classList.remove("over");
        dragging = false;
        const number = Number(event.dataTransfer.getData("text/plain"));
        const card = data.cards.find((one) => one.number === number);
        if (card && card.state !== name) press("card", name === "running" ? { number, start: true } : { number, state: name });
      });
    }
    return element;
  }

  function paint() {
    slot(tools, [data.settings, data.cards.map((card) => [card.workspace, card.agent]), view, unlocked()], () => {
      const places = [...new Set(data.cards.map((card) => card.workspace).filter(Boolean))].sort();
      return [h("div", { class: "filters" },
        select("Project", [["", "every project"], ...places.map((one) => [one, one])], view.project || "", (value) => { view.project = value; keep(); paint(); }),
        select("Lanes", [["", "no lanes"], ["workspace", "a lane per project"], ["agent", "a lane per agent"]], view.lanes || "",
          (value) => { view.lanes = value; keep(); paint(); }),
        h("button", { class: "chip", type: "button", "aria-pressed": String(Boolean(view.dropped)), onclick: () => { view.dropped = !view.dropped; keep(); paint(); } }, "Show dropped"),
        "queue" in data.settings ? switches({ queue: data.settings.queue }) : null)];
    });
    const found = data.cards.filter((card) => (!view.project || card.workspace === view.project)
      && (!words || `#${card.number} ${card.title} ${card.workspace} ${card.agent} ${card.why}`.toLowerCase().includes(words)));
    slot(lanes, [found, view, unlocked()], () => {
      if (!data.cards.length) return empty("No cards yet. Ask Jarvis for something, or to keep something for later, and it shows here.");
      if (!found.length) return empty("No card matches.");
      const groups = new Map();
      for (const card of found) {
        const lane = view.lanes ? card[view.lanes] || (view.lanes === "agent" ? "no agent" : "no project") : "";
        groups.set(lane, [...(groups.get(lane) || []), card]);
      }
      const names = COLUMNS.map(([name]) => name).filter((name) => name !== "dropped" || view.dropped);
      return [...groups].sort(([a], [b]) => a.localeCompare(b)).map(([lane, cards]) => h("div", { class: "stack" },
        lane ? h("h2", { class: "lane" }, lane) : null,
        h("div", { class: "columns" }, names.map((name) => column(name, cards.filter((card) => card.state === name))))));
    });
  }

  // One card, opened over the board ----------------------------------------------

  function runOf(run) {
    const heading = h("summary", null, h("span", { class: "grow" }, `${moment(run.began)} · ${run.who}`), state(run.state),
      h("span", { class: "when" }, run.ended ? lasted(run.ended - run.began) : "still going"));
    const details = h("details", { class: "run", open: unfolded.has(run.id), ontoggle: (event) => unfolded[event.target.open ? "add" : "delete"](run.id) },
      heading,
      h("p", { class: "words said-you" }, run.asked),
      run.events.length ? steps(run.events, unfolded) : null,
      run.answer ? h("p", { class: "words said-it" }, run.answer) : null,
      h("p", { class: "small" }, [run.steps ? count(run.steps, "step") : "", run.fresh + run.output ? `${compact(run.fresh + run.output)} tokens` : ""].filter(Boolean).join(" · ")));
    return details;
  }

  function actions(card) {
    const number = card.number, change = (values) => press("card", { number, ...values });
    const move = (label, to, options) => card.state === to ? null : act(label, () => change({ state: to }), options);
    const rank = select("Priority", Object.values(RANKS).map((name) => [name, `${name} priority`]), RANKS[card.priority], (value) => change({ priority: value }));
    const after = h("input", { type: "number", min: "0", inputmode: "numeric", "aria-label": "Start after card", placeholder: "after card #", value: card.after || null });
    return h("div", { class: "stack" },
      acts(
        !card.working && ["inbox", "next", "needs", "dropped"].includes(card.state) ? act("Start now", () => change({ start: true }), { colour: "mint", filled: true }) : null,
        !card.working && ["inbox", "needs", "review", "dropped"].includes(card.state) ? move("Queue", "next") : null,
        card.state === "next" ? move("Back to inbox", "inbox", { colour: "ash" }) : null,
        card.working ? act("Stop", () => press("agent", { agent: card.agent_id, what: "stop" }), { colour: "amber", twice: `stop ${number}` }) : null,
        card.live && !card.working ? act(`Close ${card.live}`, () => press("agent", { agent: card.agent_id, what: "close" }), { colour: "ash", twice: `close ${number}` }) : null,
        card.copy ? act("Merge its work", () => press("copy", { number, what: "merge" }), { colour: "azure" }) : null,
        card.copy ? act("Delete its copy", () => press("copy", { number, what: "discard" }), { colour: "amber", twice: `discard ${number}` }) : null,
        card.working ? null : move("Done", "done", { colour: "teal" }),
        move("Drop", "dropped", { colour: "ash", twice: `drop ${number}` })),
      unlocked() ? h("div", { class: "filters" }, rank, after,
        act("Set", () => change({ after: Number(after.value) || 0 }))) : null);
  }

  function showCard() {
    drawer.hidden = shade.hidden = !opened;
    document.body.classList.toggle("drawn", Boolean(opened));
    if (!opened) return;
    if (!full || String(full.number) !== opened) {
      return slot(drawer, ["waiting", opened], () => [h("button", { class: "back", type: "button", "aria-label": "Close", onclick: close }, "×"), empty("Looking…")]);
    }
    const card = full;
    // Typing in the drawer must not be lost to a rebuild.
    if (drawer.contains(document.activeElement) && ["INPUT", "SELECT"].includes(document.activeElement.tagName)) return;
    slot(drawer, [card, unlocked()], () => [
      h("div", { class: "drawer-head" }, h("h1", { class: "grow" }, `CARD ${card.number}`), state(card.state === "needs" ? "waiting" : card.state),
        h("button", { class: "back", type: "button", "aria-label": "Close", onclick: close }, "×")),
      h("p", { class: "words" }, card.title),
      card.details && card.details !== card.title ? h("p", { class: "words small" }, card.details) : null,
      h("p", { class: "small" }, [COLUMN[card.state].label, card.workspace || "no project", card.live, `${RANKS[card.priority]} priority`,
        card.after ? `after card ${card.after}` : "", `made ${moment(card.created)}`].filter(Boolean).join(" · ")),
      card.doing ? h("p", { class: "small notice-line" }, card.doing) : null,
      actions(card),
      card.notes.length ? panel("On this card", null, "ash", card.notes.map((note) => h("p", { class: "small" }, `${moment(note.at)} · ${note.who}: ${note.text}`))) : null,
      panel("What happened", card.runs.length ? count(card.runs.length, "go") : null, "teal",
        card.runs.length ? card.runs.map(runOf) : empty("No agent has worked on it yet."))]);
  }

  async function fetchCard() {
    const wanted = opened;
    if (!wanted) return;
    try {
      const found = await ask(`card/${encodeURIComponent(wanted)}`);
      if (wanted !== opened) return;
      if (full && full.number === found.number) { /* The same card, newer. */ } else unfolded.add(found.runs.length ? found.runs[found.runs.length - 1].id : "");
      full = found;
      showCard();
    } catch (error) {
      if (wanted !== opened) return;
      say(error.message, true);
      close();
    }
  }

  return {
    element,
    open(number) {
      if (opened !== (number || "")) full = null;
      opened = number || "";
      showCard();
      fetchCard();
    },
    show(now) {
      slot(request, [now.request, now.unlocked, now.needs], () => [requestPanel(now), needsPanel(now.needs)]);
      // What a card is doing changes without anything new on the record, so look again every few seconds.
      if (!dragging && (now.changed !== seen || Date.now() - last > 3000)) {
        seen = now.changed;
        this.refresh().catch(trouble);
      }
    },
    async refresh() {
      last = Date.now();
      data = await ask("board");
      if (!dragging) paint();
      await fetchCard();
    },
    leave() { document.body.classList.remove("drawn"); },
  };
}
