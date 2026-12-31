// Your board and everything Jarvis does, on one page. What happens is asked of the Mac again and again while you
// look. Its buttons (cards.js) work in a browser that was unlocked; nothing here can talk to Jarvis.
"use strict";

const $ = (id) => document.getElementById(id);

function h(tag, attributes, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (value === true) element.setAttribute(name, "");
    else if (value !== false && value !== null && value !== undefined) element.setAttribute(name, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined && child !== false && child !== "") element.append(child);
  }
  return element;
}

function s(tag, attributes, ...children) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes || {})) element.setAttribute(name, value);
  element.append(...children);
  return element;
}

// Rebuild a part only when what it shows has changed, so that scrolling, typing and what you opened are not lost.
function slot(element, key, build) {
  const signature = JSON.stringify(key);
  if (element.dataset.signature === signature) return;
  element.dataset.signature = signature;
  element.replaceChildren(...[build()].flat(Infinity).filter(Boolean));
}

// The key ---------------------------------------------------------------------------

const store = { // Private windows can refuse to keep anything.
  get: (name) => { try { return localStorage.getItem(name); } catch { return null; } },
  set: (name, value) => { try { localStorage.setItem(name, value); } catch { /* Only for this visit, then. */ } },
};
let key = store.get("jarvis-key") || "";

function takeKey() { // It arrives behind the #, which is never sent anywhere, and does not stay in the address.
  const given = /^([\w-]{32,})(?:\.([\w-]{16,}))?$/.exec(location.hash.slice(1));
  if (!given) return;
  key = given[1];
  store.set("jarvis-key", key);
  history.replaceState(null, "", "#board");
  // The second part works once, and makes the buttons work in this browser.
  if (given[2]) send("unlock", { code: given[2] }).then(pressed, (error) => say(error.message, true));
}

async function ask(path, values = {}) {
  const query = new URLSearchParams(Object.entries(values).filter(([, value]) => value !== "" && value !== undefined));
  const answer = await fetch(`/api/${path}${String(query) ? `?${query}` : ""}`, { headers: { Authorization: `Bearer ${key}` } });
  const found = await answer.json().catch(() => ({}));
  if (!answer.ok) throw Object.assign(new Error(found.error || "Jarvis did not answer."), { status: answer.status });
  return found;
}

// Words and figures -------------------------------------------------------------------

const compact = (n) => (n || 0) < 1000 ? `${n || 0}` : n < 999500 ? `${(n / 1000).toFixed(n < 9950 ? 1 : 0)}K` : `${(n / 1e6).toFixed(1)}M`;
const full = (n) => (n || 0).toLocaleString("en");
const count = (n, word) => `${full(n)} ${word}${n === 1 ? "" : "s"}`;

function lasted(seconds) {
  seconds = Math.max(0, Math.round(seconds || 0));
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor(seconds / 60) % 60}m`;
}

function dayName(at) {
  const day = new Date(at * 1000), today = new Date();
  const apart = Math.round((new Date(today).setHours(0, 0, 0, 0) - new Date(day).setHours(0, 0, 0, 0)) / 864e5);
  if (apart === 0) return "Today";
  if (apart === 1) return "Yesterday";
  if (apart === -1) return "Tomorrow";
  return day.toLocaleDateString("en", { weekday: "short", day: "numeric", month: "short",
    year: day.getFullYear() === today.getFullYear() ? undefined : "numeric" });
}
const time = (at) => new Date(at * 1000).toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit", hour12: false });
const moment = (at) => dayName(at) === "Today" ? time(at) : `${dayName(at)} ${time(at)}`;

const STATES = {
  running: ["●", "mint", "Running"], done: ["✓", "teal", "Done"], failed: ["✗", "bad", "Failed"], stopped: ["■", "ash", "Stopped"],
  allowed: ["✓", "teal", "Allowed"], declined: ["✗", "amber", "Declined"], started: ["▸", "azure", "Started"],
  missed: ["!", "amber", "Missed"], active: ["▸", "mint", "Active"], blocked: ["!", "amber", "Needs you"],
  waiting: ["!", "amber", "Needs you"], dropped: ["■", "ash", "Dropped"], learned: ["+", "mint", "Learned"], saved: ["+", "mint", "Saved"],
  good: ["✓", "teal", "Working"], off: ["–", "ash", "Off"], bad: ["✗", "bad", "Problem"],
  inbox: ["·", "ash", "Inbox"], next: ["▸", "teal", "Up next"], review: ["◆", "azure", "Review"], paused: ["‖", "ash", "Paused"],
};
function state(name) {
  if (!name) return null;
  const [mark, colour, label] = STATES[name] || ["·", /fail|refus|error/i.test(name) ? "bad" : "teal", name];
  return h("span", { class: `state ${colour}${name === "running" ? " live" : ""}` }, h("i", { "aria-hidden": "true" }, mark), label);
}
const colourOf = (name) => (STATES[name] || ["", "teal"])[1];

const WORK = { talk: "Conversation", work: "Agent", research: "Research", secretary: "Calendar and mail", services: "Services", browser: "Chrome", auto: "On its own" };
const STEPS = { command: "Command", edit: "Edit", web: "Web", helper: "Helper", tool: "Tool", approval: "Approval", action: "On your Mac",
  note: "Note", error: "Error", automation: "Automation", goal: "Goal", workflow: "Workflow", skill: "Skill", system: "Jarvis" };

function panel(title, trailing, colour, ...content) {
  return h("section", { class: `panel ${colour}` },
    h("div", { class: "panel-head" }, h("i"), h("span", { class: "caption" }, title), h("b"),
      trailing ? h("span", { class: "caption" }, trailing) : null), content);
}
const stat = (label, value, colour) => h("div", { class: `stat ${colour}` }, h("span", { class: "caption" }, label), h("b", null, value));
const empty = (words) => h("p", { class: "empty" }, words);
const title = (words, trailing) => h("header", null, h("h1", null, words), trailing || null);

function workCard(work) {
  return h("a", { class: "item", href: `#work/${work.id}` },
    h("div", { class: "top" }, h("b", null, work.kind === "talk" ? "You" : work.who), h("span", { class: "grow" },
      [work.workspace, WORK[work.kind]].filter(Boolean).join(" · ")), h("span", { class: "when" }, moment(work.began))),
    h("p", { class: "title" }, work.asked || "—"),
    h("div", { class: "top small" }, state(work.state), h("span", { class: "grow" }, [
      work.ended ? lasted(work.ended - work.began) : lasted(Date.now() / 1000 - work.began),
      work.steps ? count(work.steps, "step") + (work.failed ? `, ${work.failed} failed` : "") : "",
      work.fresh + work.output ? `${compact(work.fresh + work.output)} tokens` : ""].filter(Boolean).join(" · "))));
}

function eventRow(event) {
  const head = [h("div", { class: "top" }, h("b", null, STEPS[event.kind] || event.kind),
    h("span", { class: "grow" }, [event.who, event.workspace].filter(Boolean).join(" · ")), h("span", { class: "when" }, moment(event.at))),
  h("p", { class: "title" }, event.title),
  h("div", { class: "top small" }, state(event.state), event.seconds ? h("span", null, lasted(event.seconds)) : null)];
  return h(event.work ? "a" : "div", { class: "item", href: event.work ? `#work/${event.work}` : null }, head);
}

// The pages -------------------------------------------------------------------------------

// The steps of one piece of work, down a line.
function steps(events, opened) {
  return h("ol", { class: "line" }, events.map((event) => {
    const meta = h("div", { class: "meta" }, h("span", null, STEPS[event.kind] || event.kind), state(event.state), h("span", null, time(event.at)),
      event.seconds ? h("span", null, lasted(event.seconds)) : null);
    const detail = event.detail && event.detail.trim() !== event.title.trim() ? event.detail : "";
    const row = detail ? h("details", { open: opened.has(event.id), ontoggle: (toggled) => opened[toggled.target.open ? "add" : "delete"](event.id) },
      h("summary", null, event.title), h("div", { class: "code-like" }, detail)) : h("p", null, event.title);
    return h("li", { class: colourOf(event.state) }, row, meta);
  }));
}

const PAGES = { board: "Board", now: "Now", work: "Work", trail: "Trail", plans: "Plans", mind: "Mind", usage: "Usage", setup: "Setup" };
let live = null; // The last look at what is going on.
let page = null; // {name, detail, element, refresh, tick}

function nowPage() {
  const canvas = h("canvas", { "aria-hidden": "true" });
  const orb = makeOrb(canvas);
  const word = h("p", { class: "word" }), status = h("p", { class: "status" }), links = h("div", { class: "links" });
  const waiting = h("div", { class: "stack" }), running = h("div", { class: "stack" }), today = h("div"), plan = h("div"), recent = h("div");
  const element = h("div", { class: "stack" }, title("JARVIS", h("span", { class: "link mint", id: "link" }, h("i"), h("span", { class: "caption" }, "live"))),
    h("div", { class: "now stack" },
      h("div", { class: "stack" }, h("div", { class: "hero" }, canvas, word), status, links, today, plan),
      h("div", { class: "stack" }, waiting, running, recent)));
  let seen = -1;
  return {
    element, orb,
    show(now) {
      const busy = now.running.length;
      orb.tint = now.waiting.length ? "amber" : "mint";
      orb.speed = busy ? 2.6 : 1;
      orb.level = busy ? 0.35 : 0.05;
      word.textContent = now.waiting.length ? "NEEDS YOU" : busy ? "WORKING" : "READY";
      status.textContent = now.waiting.length ? `${count(now.waiting.length, "question")} waiting for you`
        : busy ? `${count(busy, "thing")} under way${now.queued ? `, ${now.queued} queued` : ""}` : "Nothing under way";
      slot(links, now.links, () => Object.entries({ microphone: "Microphone", voice: "Voice", browser: "Chrome", phone: "Phone" }).map(([name, label]) =>
        h("span", { class: now.links[name] ? "on mint" : "ash" }, h("i"), `${label} ${now.links[name] ? "on" : "off"}`)));
      slot(waiting, [now.request, now.unlocked, now.needs], () => [requestPanel(now), needsPanel(now.needs)]);
      slot(running, [now.running.map(({ steps, ...one }) => [one, steps.map((step) => [step.what, Math.floor(step.since / 5)])]), now.idle, now.unlocked], () => [
        panel("Under way", `${busy}`, "mint", busy ? now.running.map((one) => h("a", { class: "item", href: `#work/${one.id}` },
          h("div", { class: "top" }, h("b", null, one.who), h("span", { class: "grow" }, [one.workspace, one.engine].filter(Boolean).join(" · ")),
            h("span", { class: "when" }, one.state)),
          one.doing ? h("p", { class: "title" }, one.doing) : null,
          one.steps.map((step) => h("p", { class: "code-like" }, `${step.what}\n${lasted(step.since)}${step.background ? " in the background" : ""}`)),
          one.role === "worker" ? acts(act("Stop", () => press("agent", { agent: one.agent, what: "stop" }), { colour: "amber", twice: `stop now ${one.agent}` })) : null))
          : empty("Nothing right now.")),
        now.idle.length ? panel("Standing by", `${now.idle.length}`, "ash", now.idle.map((one) => h("div", { class: "row-line" },
          h("span", { class: "small grow" }, `${one.who}${one.workspace ? ` in ${one.workspace}` : ""}`),
          one.role === "worker" ? acts(act("Close", () => press("agent", { agent: one.agent, what: "close" }), { colour: "ash", twice: `close now ${one.agent}` })) : null))) : null]);
      slot(plan, now.plan, () => now.plan.length ? panel("Your plans", null, "azure", now.plan.map((one) => h("div", { class: "stack-small" },
        h("div", { class: "top small" }, `${one.engine === "codex" ? "Codex" : "Claude"} · ${one.window}: ${one.used ?? "?"}% used`,
          one.resets ? ` · resets ${moment(one.resets)}` : ""), meter(one.used || 0)))) : null);
      if (now.changed !== seen) { seen = now.changed; this.refresh().catch(trouble); }
    },
    async refresh() {
      const midnight = new Date().setHours(0, 0, 0, 0) / 1000;
      const [all, latest] = await Promise.all([ask("works", { since: midnight, limit: 200 }), ask("works", { limit: 8 })]);
      const works = all.works, sum = (name) => works.reduce((total, work) => total + (work[name] || 0), 0);
      slot(today, [works.length, sum("steps"), sum("fresh"), sum("output"), works.filter((work) => work.state === "failed").length], () => panel("Today", null, "teal",
        h("div", { class: "stats" }, stat("Asked", full(works.length) + (works.length === 200 ? "+" : ""), "mint"), stat("Steps", full(sum("steps")), "teal"),
          stat("New tokens", compact(sum("fresh") + sum("output")), "azure"), stat("Failed", full(works.filter((work) => work.state === "failed").length), "ash"))));
      slot(recent, latest.works, () => panel("Latest", null, "teal", latest.works.length ? latest.works.map(workCard)
        : empty("Nothing yet. Ask Jarvis for something and it shows here.")));
    },
  };
}

function meter(percent) {
  const fill = h("i");
  fill.style.width = `${Math.max(0, Math.min(100, percent))}%`;
  return h("div", { class: `bar ${percent >= 90 ? "bad" : percent >= 75 ? "amber" : "azure"}`, role: "img", "aria-label": `${percent}% used` }, fill);
}

function select(label, options, value, change) {
  return h("select", { "aria-label": label, onchange: (event) => change(event.target.value) },
    options.map(([name, text]) => h("option", { value: name, selected: name === value }, text)));
}

function chips(options, value, change) {
  const row = h("div", { class: "chips" });
  row.append(...options.map(([name, text]) => h("button", { class: "chip", type: "button", "aria-pressed": String(name === value), onclick: (event) => {
    for (const chip of row.children) chip.setAttribute("aria-pressed", String(chip === event.currentTarget));
    change(name);
  } }, text)));
  return row;
}

// A list with a search, filters and more below. Both the work and the trail are one.
function finder({ heading, path, name, filters, card, cursor, none, days = true }) {
  const chosen = { words: "", workspace: "" };
  const list = h("div", { class: "stack" }), more = h("button", { class: "more", type: "button", onclick: () => load(true) }, "Earlier");
  const places = h("span");
  let found = [], asked = 0, timer = 0;
  const search = h("input", { type: "search", placeholder: "search", "aria-label": `Search ${heading.toLowerCase()}`, oninput: (event) => {
    chosen.words = event.target.value;
    clearTimeout(timer);
    timer = setTimeout(() => load(), 250);
  } });
  async function load(onward = false) {
    const mine = ++asked, size = 50;
    list.classList.toggle("stale", !onward);
    try {
      const answer = await ask(path, { ...chosen, limit: onward ? size : Math.max(size, Math.min(found.length, 200)),
        before: onward && found.length ? found[found.length - 1][cursor] : "" });
      if (mine !== asked) return; // You typed on.
      const fresh = answer[name];
      found = onward ? [...found, ...fresh] : fresh;
      more.hidden = fresh.length < size;
      slot(places, answer.workspaces, () => answer.workspaces.length ? select("Project", [["", "every project"], ...answer.workspaces.map((one) => [one, one])],
        chosen.workspace, (value) => { chosen.workspace = value; load(); }) : null);
      slot(list, found, () => {
        if (!found.length) return empty(none);
        if (!days) return card(found);
        const groups = new Map();
        for (const one of found) { const day = dayName(one.at ?? one.began); groups.set(day, [...(groups.get(day) || []), one]); }
        return [...groups].map(([day, ones]) => panel(day, null, "teal", ones.map(card)));
      });
    } finally { if (mine === asked) list.classList.remove("stale"); }
  }
  return { element: h("div", { class: "stack" }, title(heading.toUpperCase()), h("div", { class: "filters" }, search, places), filters(chosen, () => load()), list, more), refresh: () => load(),
    more, isNew: () => found.length <= 200 };
}

// One turn of the conversation with Jarvis, as it was said.
function turn(work) {
  return h("a", { class: "item turn", href: `#work/${work.id}` },
    h("div", { class: "top small" }, h("span", { class: "grow" }, work.workspace), h("span", { class: "when" }, moment(work.began))),
    work.asked ? h("p", { class: "words said-you" }, work.asked) : null,
    work.answer ? h("p", { class: "words said-it" }, work.answer) : h("p", { class: "small" }, work.state === "running" ? "Answering…" : "No answer on record."));
}

function workPage() {
  let thread = false;
  return finder({ heading: "Work", path: "works", name: "works", cursor: "began", none: "Nothing like that.", days: true,
    card: (work) => thread ? turn(work) : workCard(work),
    filters: (chosen, load) => h("div", { class: "stack" },
      chips([["", "All"], ["running", "Running"], ["done", "Done"], ["failed", "Failed"], ["stopped", "Stopped"]], "", (value) => { chosen.state = value; load(); }),
      chips([["", "Everything"], ["work", "Agents"], ["talk", "Conversation"], ["auto", "On its own"], ["research", "Research"], ["browser", "Chrome"],
        ["secretary,services", "Mail and services"]], "", (value) => { chosen.kind = value; thread = value === "talk"; load(); })) });
}

function trailPage() {
  return finder({ heading: "Trail", path: "events", name: "events", cursor: "id", none: "Nothing like that.", card: eventRow,
    filters: (chosen, load) => h("div", { class: "stack" },
      chips([["", "Everything"], ["command", "Commands"], ["edit", "Edits"], ["approval", "Approvals"], ["web", "Web"], ["tool,helper", "Tools"], ["action", "On your Mac"],
        ["automation,goal,workflow", "Automations"], ["note", "Notes"], ["skill", "Skills"], ["error,system", "Errors and Jarvis"]], "",
      (value) => { chosen.kind = value; load(); }),
      chips([["", "Any end"], ["failed", "Failed"], ["running", "Running"], ["declined", "Declined"]], "", (value) => { chosen.state = value; load(); })) });
}

function onePage(id) {
  const body = h("div", { class: "stack" });
  const opened = new Set();
  return {
    element: h("div", { class: "stack" }, h("header", null, h("button", { class: "back", type: "button", "aria-label": "Back", onclick: () => {
      if (history.length > 1 && cameFrom) history.back(); else location.hash = "#work"; } }, "‹"), h("h1", { class: "grow centre" }, "WORK"), h("span", { class: "back", hidden: true })), body),
    async refresh() {
      const work = await ask(`work/${encodeURIComponent(id)}`);
      slot(body, work, () => [
        panel(WORK[work.kind], null, colourOf(work.state),
          h("div", { class: "top item" }, h("div", { class: "top" }, h("b", null, work.who), h("span", { class: "grow" }, [work.workspace, work.engine === "codex" ? "Codex" : "Claude"].filter(Boolean).join(" · ")), state(work.state))),
          h("p", { class: "words" }, work.asked),
          h("p", { class: "small" }, `${moment(work.began)}${work.ended ? ` to ${moment(work.ended)}` : ", still going"}`)),
        h("div", { class: "stats" }, stat("Took", lasted((work.ended || Date.now() / 1000) - work.began), "mint"), stat("Steps", full(work.steps), "teal"),
          stat("New tokens", compact(work.fresh + work.output), "azure"), stat("Reused", compact(work.cached), "ash")),
        h("div", { class: "wide stack" },
          panel("Steps", work.failed ? `${work.failed} failed` : null, "teal", work.events.length ? steps(work.events, opened)
            : empty("It needed no steps.")),
          panel(work.state === "running" ? "So far" : "Answer", null, "mint", work.answer ? h("p", { class: "words long" }, work.answer)
            : empty(work.state === "running" ? "Still working on it." : "There is no answer on record.")))]);
    },
  };
}

function plansPage() {
  const body = h("div", { class: "wide stack" });
  const given = new Map(); // What is typed for a workflow's blanks, kept while the page is rebuilt.
  const filling = (flow) => flow.inputs.map((name) => h("input", { class: "own", type: "text", "aria-label": name, placeholder: name,
    value: given.get(`${flow.name}/${name}`) || null, oninput: (event) => given.set(`${flow.name}/${name}`, event.target.value) }));
  const run = (flow) => press("workflow", { name: flow.name, what: "run",
    values: Object.fromEntries(flow.inputs.map((name) => [name, given.get(`${flow.name}/${name}`) || ""])) });
  const goalActs = (goal) => ["done", "dropped"].includes(goal.state) ? null : acts(
    act(goal.state === "active" ? "Pause" : "Carry on", () => press("goal", { number: goal.number, state: goal.state === "active" ? "paused" : "active" })),
    act("Done", () => press("goal", { number: goal.number, state: "done" })),
    act("Drop", () => press("goal", { number: goal.number, state: "dropped" }), { colour: "ash", twice: `goal ${goal.number}` }));
  const cancel = (item) => acts(act("Cancel", () => press("unschedule", { which: item.number }), { colour: "ash", twice: `cancel ${item.number}` }));
  return {
    element: h("div", { class: "stack" }, title("PLANS"), body),
    async refresh() {
      const plans = await ask("plans");
      if (body.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;
      slot(body, [plans, unlocked()], () => [
        panel("Goals", `${plans.goals.filter((goal) => ["active", "blocked"].includes(goal.state)).length} open`, "mint", plans.goals.length ? plans.goals.map((goal) => h("div", { class: "item" },
          h("div", { class: "top" }, h("b", null, `${goal.number}`), h("span", { class: "grow" }, goal.workspace), state(goal.state)),
          h("p", { class: "title whole" }, goal.goal), h("p", { class: "small" }, `Done when: ${goal.done_when}`),
          h("p", { class: "small" }, `Round ${goal.rounds} of ${goal.limit}`), goal.notes.length ? h("p", { class: "code-like" }, goal.notes.join("\n")) : null,
          goalActs(goal)))
          : empty("No goals yet. Say “keep at this until…”.")),
        panel("Workflows", `${plans.workflows.length}`, "azure", plans.workflows.length ? plans.workflows.map((flow) => h("div", { class: "item" },
          h("div", { class: "top" }, h("b", null, flow.name), h("span", { class: "grow" }, flow.workspace), state(flow.at ? "running" : (flow.runs[0] || {}).state)),
          h("ol", { class: "graph" }, flow.steps.map((step, index) => h("li", {
            class: flow.at === index + 1 ? "mint now" : flow.at > index + 1 || (!flow.at && (flow.runs[0] || {}).state === "done") ? "teal" : "ash",
            "aria-current": flow.at === index + 1 ? "step" : null }, step))),
          flow.inputs.length ? h("p", { class: "small" }, `Needs ${flow.inputs.join(", ")}`) : null,
          unlocked() ? filling(flow) : null,
          acts(flow.at ? null : act("Run", () => run(flow), { colour: "mint" }),
            act("Delete", () => press("workflow", { name: flow.name, what: "delete" }), { colour: "ash", twice: `flow ${flow.name}` })),
          flow.runs.slice(0, 5).map((run) => h("p", { class: "small" }, `${moment(run.began)} · ${(STATES[run.state] || [])[2] || run.state}`,
            run.ended ? ` · ${lasted(run.ended - run.began)}` : "", run.note ? ` · ${run.note}` : "")))) : empty("None yet. Say “make a workflow for our release”.")),
        panel("Coming up", `${plans.schedule.length}`, "teal", plans.schedule.length ? plans.schedule.map((item) => h("div", { class: "item" },
          h("div", { class: "top" }, h("b", null, item.after ? `When ${item.after} finishes` : moment(item.due)), h("span", { class: "grow" }, item.repeat)), h("p", { class: "title whole" }, item.what), cancel(item)))
          : empty("Nothing is scheduled.")),
        panel("When this, then that", `${plans.triggers.length}`, "teal", plans.triggers.length ? plans.triggers.map((item) => h("div", { class: "item" },
          h("p", { class: "small" }, `When ${item.when}${item.once ? ", once" : ""}`), h("p", { class: "title whole" }, item.what), cancel(item))) : empty("Nothing is being watched for.")),
        h("div", { class: "both" }, panel("Your tasks", `${plans.tasks.length}`, "ash", plans.tasks.length ? h("ol", null, plans.tasks.map((task) => h("li", null, `${task.text}${task.workspace ? ` · ${task.workspace}` : ""}`)))
          : empty("No open tasks.")))]);
    },
  };
}

function mindPage() {
  const skills = h("div", { class: "stack" }), health = h("div"), result = h("div");
  const change = (name, what) => press("skill", { name, what });
  let timer = 0;
  const search = h("input", { type: "search", placeholder: "search what Jarvis remembers", "aria-label": "Search memory", oninput: (event) => {
    const words = event.target.value;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (!words.trim()) return slot(result, "", () => null);
      const { found } = await ask("memory", { words });
      if (search.value === words) slot(result, [words, found], () => found ? h("p", { class: "words long" }, found) : empty("Nothing on that."));
    }, 350);
  } });
  let checked = 0;
  return {
    element: h("div", { class: "stack" }, title("MIND"), h("div", { class: "wide stack" }, h("div", { class: "stack" }, panel("Memory", null, "mint", h("div", { class: "filters" }, search), result), skills), health)),
    async refresh() {
      const known = await ask("known");
      slot(skills, [known, unlocked()], () => [panel("Switches", null, "azure", switches(known.settings)), panel("Skills", `${known.skills.length}`, "teal", known.skills.length ? known.skills.map((skill) => h("div", { class: "item" },
        h("div", { class: "top" }, h("b", null, skill.name), h("span", { class: "grow" }), h("span", { class: "when" }, skill.used ? `used ${count(skill.used, "time")}` : "")),
        h("p", { class: "title whole" }, skill.when), skill.why ? h("p", { class: "small" }, `Learned from ${skill.why}`) : null,
        acts(skill.why ? act("Keep as mine", () => change(skill.name, "keep")) : null,
          act("Stop using", () => change(skill.name, "drop"), { colour: "ash", twice: `skill ${skill.name}` })))) : empty("None yet. Jarvis picks them up from how you work together."),
      known.retired.length ? h("p", { class: "small" }, "Put away") : null,
      known.retired.map((name) => h("div", { class: "row-line" }, h("span", { class: "small grow" }, name), acts(act("Restore", () => change(name, "restore"))))),
      h("p", { class: "small" }, `${full(known.entries)} memories`))]);
      if (Date.now() - checked < 60000) return;
      checked = Date.now();
      const { found } = await ask("doctor");
      slot(health, found, () => panel("Health", null, found.some((one) => one.state === "bad") ? "bad" : "teal", found.map((one) => h("div", { class: "item" },
        h("div", { class: "top" }, h("b", null, one.name), h("span", { class: "grow" }, one.what), state(one.state)), one.fix ? h("p", { class: "small" }, one.fix) : null))));
    },
  };
}

// Charts ------------------------------------------------------------------------------------

function ticks(most) { // Three clean steps up to a round number.
  if (!most) return [0, 1];
  const rough = most / 3, power = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(1, [1, 2, 2.5, 5, 10].map((one) => one * power).find((one) => one >= rough));
  return Array.from({ length: Math.ceil(most / step) + 1 }, (_, index) => index * step);
}

function rounded(x, y, width, height, radius) { // Round at the data's end, square on the line.
  const r = Math.min(radius, height, width / 2);
  return `M${x},${y + height}V${y + r}Q${x},${y} ${x + r},${y}H${x + width - r}Q${x + width},${y} ${x + width},${y + r}V${y + height}Z`;
}

function columns(rows, series, wide, name) {
  const box = h("div", { class: "chart" }), tip = h("div", { class: "tip", hidden: true, role: "status" });
  const W = wide ? 1000 : 520, H = wide ? 220 : 190, left = 42, bottom = 22, top = 8;
  const marks = ticks(Math.max(...rows.map((row) => series.reduce((sum, one) => sum + row[one.key], 0))));
  const most = marks[marks.length - 1], y = (value) => top + (H - top - bottom) * (1 - value / most);
  const slotWidth = (W - left) / rows.length, width = Math.min(24, Math.max(2, slotWidth - 2 - Math.min(6, slotWidth * 0.25)));
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": name });
  for (const mark of marks) {
    svg.append(s("line", { class: "grid", x1: left, x2: W, y1: y(mark), y2: y(mark) }), s("text", { x: left - 8, y: y(mark) + 3, "text-anchor": "end" }, compact(mark)));
  }
  const every = Math.ceil(rows.length / (wide ? 12 : 6));
  rows.forEach((row, index) => {
    const x = left + slotWidth * index + (slotWidth - width) / 2;
    const total = series.reduce((sum, one) => sum + row[one.key], 0);
    const band = s("g", { class: "band", tabindex: total ? 0 : -1, role: "img",
      "aria-label": `${row.label}: ${series.map((one) => `${one.label} ${full(row[one.key])}`).join(", ")}` });
    band.append(s("rect", { class: "hit", x: left + slotWidth * index, y: top, width: slotWidth, height: H - top - bottom }));
    let base = 0;
    const shown = series.filter((one) => row[one.key] > 0);
    shown.forEach((one, order) => {
      const high = y(base + row[one.key]), low = y(base) - (order ? 2 : 0), tall = Math.max(1, low - high);
      band.append(s("path", { class: `mark ${one.colour}`, d: rounded(x, low - tall, width, tall, order === shown.length - 1 ? 4 : 0) }));
      base += row[one.key];
    });
    const show = () => {
      tip.replaceChildren(h("div", null, h("span", null, row.label)), ...series.map((one) => h("div", null, h("i", { class: one.colour }), h("b", null, full(row[one.key])), h("span", null, one.label))));
      tip.hidden = false;
      const at = (left + slotWidth * (index + 0.5)) / W * box.clientWidth;
      tip.style.left = `${Math.max(0, Math.min(box.clientWidth - tip.offsetWidth, at > box.clientWidth / 2 ? at - tip.offsetWidth - 14 : at + 14))}px`;
      tip.style.top = "6px";
    };
    band.addEventListener("pointerenter", show);
    band.addEventListener("focus", show);
    band.addEventListener("pointerleave", () => { tip.hidden = true; });
    band.addEventListener("blur", () => { tip.hidden = true; });
    svg.append(band);
    if (index % every === 0 && index * slotWidth < W - left - 30) svg.append(s("text", { x: left + slotWidth * (index + 0.5), y: H - 6, "text-anchor": index ? "middle" : "start" }, row.tick));
  });
  box.append(svg, tip);
  return box;
}

const legend = (series) => h("div", { class: "legend" }, series.map((one) => h("span", null, h("i", { class: one.colour }), one.label)));

function burnChart(samples) { // How used each plan window has been, as one line each.
  const windows = new Map();
  for (const one of samples) {
    const name = `${one.engine === "codex" ? "Codex" : "Claude"} · ${one.window}`;
    windows.set(name, [...(windows.get(name) || []), one]);
  }
  return [...windows].map(([name, points]) => {
    const W = 520, H = 60, first = points[0].at, span = Math.max(1, Date.now() / 1000 - first);
    const x = (at) => W * (at - first) / span, y = (used) => H - 2 - (H - 4) * Math.min(100, used) / 100;
    let path = `M0,${y(points[0].used)}`;
    for (const point of points.slice(1)) path += `H${x(point.at)}V${y(point.used)}`;
    const latest = points[points.length - 1].used;
    return h("div", { class: "stack" }, h("div", { class: "top small" }, `${name}: ${latest}% used, since ${moment(first)}`),
      h("div", { class: "chart" }, s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${name}: ${latest}% used` },
        s("path", { class: "burn", d: `${path}H${W}` }))), meter(latest));
  });
}

function cardNumbers(report) {
  const total = report.summary;
  return [panel("Cards", null, "mint",
    h("div", { class: "stats" }, stat("Finished", full(total.finished), "mint"), stat("Success", total.success === null ? "–" : `${total.success}%`, "teal"),
      stat("Typical", total.typical === null ? "–" : lasted(total.typical), "azure"), stat("Waited on you", lasted(total.waited), "amber"),
      stat("Failed", full(total.failed), "ash"), stat("Retried", full(total.retries), "ash")),
    report.cards.length ? h("div", { class: "scroll" }, h("table", null,
      h("thead", null, h("tr", null, ["Card", "Goes", "Worked", "Waited", "Tokens"].map((name) => h("th", { scope: "col" }, name)))),
      h("tbody", null, report.cards.slice(0, 15).map((card) => h("tr", null,
        h("td", { class: "clipped" }, h("a", { href: `#board/${card.number}` }, `#${card.number} ${card.title}`)),
        h("td", null, full(card.goes)), h("td", null, lasted(card.worked)), h("td", null, lasted(card.waited)), h("td", null, compact(card.tokens)))))))
      : empty("No cards in this time.")),
  report.burn.length ? panel("Plan limits", null, "azure", burnChart(report.burn)) : null];
}

function usagePage() {
  let days = 30, table = false, data = null, numbers = null;
  const body = h("div", { class: "stack" }), cards = h("div", { class: "stack" });
  const ENGINES = [{ key: "claude", label: "Claude", colour: "one" }, { key: "codex", label: "Codex", colour: "two" }];
  const ENDS = [{ key: "good", label: "Done", colour: "fine" }, { key: "rest", label: "Failed or stopped", colour: "wrong" }];
  function weekly(rows) { // A year of days is too fine to read, so it is shown week by week.
    const weeks = [];
    rows.forEach((row, index) => {
      const week = Math.floor((index + (7 - rows.length % 7) % 7) / 7);
      if (!weeks[week]) weeks[week] = { ...row, label: `Week of ${row.label}` };
      else for (const [name, value] of Object.entries(row)) if (typeof value === "number") weeks[week][name] += value;
    });
    return weeks;
  }
  function draw() {
    let rows = [];
    const from = new Date();
    from.setHours(12, 0, 0, 0);
    from.setDate(from.getDate() - days + 1);
    const known = new Map();
    for (const row of data.days) known.set(row.day, [...(known.get(row.day) || []), row]);
    for (let index = 0; index < days; index++) {
      const day = new Date(from);
      day.setDate(from.getDate() + index);
      const name = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
      const parts = known.get(name) || [], sum = (key, engine) => parts.filter((part) => !engine || (part.engine === "codex") === (engine === "codex"))
        .reduce((total, part) => total + (part[key] || 0), 0);
      rows.push({ label: day.toLocaleDateString("en", { weekday: "short", day: "numeric", month: "short" }), tick: day.toLocaleDateString("en", { day: "numeric", month: "short" }),
        works: sum("works"), good: sum("done"), rest: sum("works") - sum("done") - sum("running"), steps: sum("steps"), cached: sum("cached"), seconds: sum("seconds"),
        claude: sum("fresh", "claude") + sum("output", "claude"), codex: sum("fresh", "codex") + sum("output", "codex") });
    }
    if (days > 90) rows = weekly(rows);
    const each = days > 90 ? "week" : "day";
    const all = (key) => rows.reduce((sum, row) => sum + row[key], 0), wide = innerWidth >= 940;
    const fresh = all("claude") + all("codex"), read = data.days.reduce((sum, row) => sum + row.fresh, 0);
    const most = Math.max(1, ...data.places.map((place) => place.fresh + place.output));
    return [
      h("div", { class: "stats" }, stat("Asked", full(all("works")), "mint"), stat("Finished", all("works") ? `${Math.round(100 * all("good") / all("works"))}%` : "–", "teal"),
        stat("New tokens", compact(fresh), "azure"), stat("Reused", all("cached") + read ? `${Math.round(100 * all("cached") / (all("cached") + read))}%` : "–", "ash"),
        stat("Time worked", lasted(all("seconds")), "teal"), stat("Commands", full(data.commands.ran), "ash")),
      h("div", { class: "wide stack" },
        h("div", { class: "both" }, panel(`New tokens each ${each}`, null, "teal", legend(ENGINES), columns(rows, ENGINES, wide, `New tokens each ${each}, by engine`),
          h("p", { class: "small" }, "Text read for the first time and text written. What was reused from the cache costs far less and is left out."))),
        panel(`Work each ${each}`, null, "teal", legend(ENDS), columns(rows, ENDS, false, `Pieces of work each ${each}, by how they ended`)),
        panel("Where new tokens went", null, "teal", data.places.length ? h("div", { class: "across" }, data.places.map((place) => {
          const fill = h("i"), amount = place.fresh + place.output, label = WORK[place.name] || place.name;
          fill.style.width = `${100 * amount / most}%`;
          return [h("span", { class: "name", title: label }, label), h("div", { class: "rail", title: `${label}: ${full(amount)} new tokens in ${count(place.works, "piece")} of work` }, fill), h("span", { class: "value" }, compact(amount))];
        })) : empty("Nothing yet.")),
        h("div", { class: "both stack" }, h("button", { class: "textual", type: "button", "aria-expanded": String(table), onclick: () => { table = !table; paint(); } }, table ? "Hide the table" : "Show it as a table"),
          table ? panel(`Every ${each}`, null, "ash", h("div", { class: "scroll" }, h("table", null, h("thead", null, h("tr", null, [each === "day" ? "Day" : "Week", "Asked", "Done", "Steps", "Claude", "Codex", "Reused", "Time"].map((name) => h("th", { scope: "col" }, name)))),
            h("tbody", null, [...rows].reverse().filter((row) => row.works).map((row) => h("tr", null, h("td", null, row.label), [row.works, row.good, row.steps, row.claude, row.codex, row.cached].map((value) => h("td", null, full(value))), h("td", null, lasted(row.seconds)))))))) : null))];
  }
  async function load() {
    const asked = days, [answer, report] = await Promise.all([ask("days", { days: asked }), ask("metrics", { days: asked })]);
    if (asked !== days) return;
    data = answer;
    numbers = report;
    paint();
    slot(cards, numbers, () => cardNumbers(numbers));
  }
  const paint = () => slot(body, [data, days, table, innerWidth >= 940], draw);
  addEventListener("resize", () => { if (data && page && page.name === "usage") paint(); });
  return {
    element: h("div", { class: "stack" }, title("USAGE"), chips([[7, "7 days"], [30, "30 days"], [90, "90 days"], [365, "A year"]], 30, async (value) => {
      days = value;
      body.classList.add("stale");
      try { await load(); } catch (error) { trouble(error); } finally { body.classList.remove("stale"); }
    }), cards, body),
    refresh: load,
  };
}

// Going round ------------------------------------------------------------------------------

const BUILD = { setup: setupPage, board: boardPage, now: nowPage, work: workPage, trail: trailPage, plans: plansPage, mind: mindPage, usage: usagePage };
let cameFrom = "";

function go() {
  takeKey();
  const [name, detail] = location.hash.slice(1).split("/");
  const wanted = BUILD[name] ? name : "board";
  if (page && page.name === wanted && page.made.open) { page.made.open(detail); return; } // A card opens over the board.
  if (page && page.name === wanted && page.detail === detail) return;
  cameFrom = page ? page.name : "";
  if (page && page.made.leave) page.made.leave();
  if (page) kept[page.detail && !page.made.open ? "" : page.name] = { made: page.made, top: scrollY };
  const back = (!detail || wanted === "board") && kept[wanted];
  const made = back ? back.made : wanted === "work" && detail ? onePage(detail) : BUILD[wanted]();
  page = { name: wanted, detail: made.open ? undefined : detail, made };
  slotTabs(wanted);
  $("page").replaceChildren(notice, made.element);
  scrollTo(0, back && detail === undefined ? back.top : 0);
  if (live && made.show) made.show(live);
  else refresh();
  if (made.open) made.open(detail);
}
const kept = {}; // The pages you were on, as you left them.
const notice = h("p", { class: "notice", role: "status", hidden: true });

function slotTabs(current) {
  $("tabs").replaceChildren(...Object.entries(PAGES).map(([name, label]) =>
    h("a", { href: `#${name}`, "aria-current": name === current ? "page" : null }, h("i", { "aria-hidden": "true" }), label)));
}

function trouble(error) {
  const lost = error instanceof TypeError; // Nothing answered at all.
  notice.textContent = error.status === 401 ? "This page needs its key. Say “show me your website” or type /board on the Mac."
    : lost ? "Jarvis can't be reached. It may be closed. Trying again." : error.message;
  notice.hidden = false;
  const link = $("link");
  if (link) { link.className = "link amber"; link.lastChild.textContent = "away"; }
}

// After a button: whatever it changed is shown at once.
async function pressed() {
  seen = -1;
  last = 0;
  await look();
  await refresh();
}

async function refresh() {
  const mine = page;
  try { await mine.made.refresh(); } catch (error) { if (mine === page) trouble(error); }
}

let looking = false, seen = -1, last = 0, open = false;
async function look() {
  if (looking || document.hidden) return;
  looking = true;
  try {
    live = await ask("now");
    notice.hidden = true;
    document.documentElement.dataset.theme = live.theme;
    const link = $("link");
    if (link) { link.className = "link mint"; link.lastChild.textContent = "live"; }
    const turned = live.unlocked !== open; // Its buttons just began or stopped working: draw the page again.
    open = live.unlocked;
    if (page.made.show) {
      page.made.show(live);
      if (turned) await refresh();
    }
    // Anything new, or once in a while, since plans and health are not on the trail.
    else if (turned || ((live.changed !== seen || Date.now() - last > 15000) && Date.now() - last > 1500)) {
      seen = live.changed;
      last = Date.now();
      const list = page.made;
      if (!(list.more && scrollY > 600)) await refresh(); // Not under your eyes while you read further down.
    }
  } catch (error) { trouble(error); } finally { looking = false; }
}

const still = matchMedia("(prefers-reduced-motion: reduce)");
let drawn = 0;
function frame(at) {
  if (page && page.made.orb && !document.hidden && at - drawn > (still.matches ? 1000 : 33)) {
    drawn = at;
    page.made.orb.draw(still.matches ? 1 : at / 1000);
  }
  requestAnimationFrame(frame);
}

addEventListener("hashchange", go);
addEventListener("keydown", (event) => { if (event.key === "Escape" && page.made.open && location.hash.includes("/")) location.hash = "#board"; });
document.addEventListener("visibilitychange", look);
go();
look();
setInterval(look, 1500);
requestAnimationFrame(frame);
