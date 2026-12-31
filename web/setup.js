// What only you can give: keys and sign-ins for connected services, and the services there are to connect.
// A key goes to the Mac once, into its Keychain, and is never sent back. It uses what board.js and cards.js define.
"use strict";

const WANTS = { key: "needs a key", signin: "needs you to sign in", values: "needs values", looking: "being looked at", ready: "ready" };

// What waits for you beyond the request in front: shown on the board.
function needsPanel(needs) {
  if (!needs || !needs.length) return null;
  return panel("Also needs you", `${needs.length}`, "amber", needs.map((one) => one.wants === "fix"
    ? h("div", { class: "item" }, h("b", null, one.title), h("p", { class: "small" }, one.what), one.fix ? h("p", { class: "small" }, one.fix) : null)
    : h("a", { class: "item", href: "#setup" }, h("div", { class: "top" }, h("b", null, one.title), h("span", { class: "grow" }, WANTS[one.wants])))));
}

function setupPage() {
  const waiting = h("div", { class: "stack" }), connected = h("div", { class: "stack" }), results = h("div", { class: "stack" });
  const note = h("p", { class: "small notice-line", hidden: true });
  let words = "", timer = 0, data = null;

  // A box for something secret. What is typed stays in the box until it is sent, then it is emptied.
  const secret = (label) => h("input", { class: "own", type: "password", autocomplete: "off", "aria-label": label, placeholder: label, spellcheck: "false" });

  function keyForm(one, label = "Save the key") {
    const box = secret(`key or token for ${one.title}`);
    const header = h("input", { class: "own", type: "text", "aria-label": "Header", placeholder: "header (Authorization)" });
    const prefix = h("input", { class: "own", type: "text", "aria-label": "Written before the key", placeholder: "before the key (Bearer )" });
    const save = () => {
      if (!box.value.trim()) return say("Paste the key first.", true);
      const values = { name: one.name, key: box.value.trim() };
      if (header.value.trim()) { values.header = header.value.trim(); values.prefix = prefix.value; }
      box.value = "";
      press("key", values);
    };
    box.addEventListener("keydown", (event) => { if (event.key === "Enter") save(); });
    return h("div", { class: "stack" }, box,
      h("details", null, h("summary", { class: "textual" }, "It wants another header"), h("div", { class: "filters" }, header, prefix)),
      acts(act(label, save, { colour: "mint" })));
  }

  function valuesForm(one) {
    const boxes = one.secrets.map((name) => [name, secret(name)]);
    return h("div", { class: "stack" }, boxes.map(([, box]) => box), acts(act("Save", () => {
      const values = Object.fromEntries(boxes.map(([name, box]) => [name, box.value.trim()]));
      for (const [, box] of boxes) box.value = "";
      press("values", { name: one.name, values });
    }, { colour: "mint" })));
  }

  const signIn = (one, label = "Sign in", filled = true) => act(label, () => press("signin", { name: one.name }), { colour: "mint", filled });
  const remove = (one) => act("Remove", () => press("disconnect", { name: one.name }), { colour: "ash", twice: `remove ${one.name}` });

  function wanting(one) {
    return h("div", { class: "item" },
      h("div", { class: "top" }, h("b", null, one.title), h("span", { class: "grow" }, one.where), h("span", { class: "when" }, WANTS[one.state])),
      one.problem ? h("p", { class: "small notice-line" }, one.problem) : null,
      !unlocked() ? null : one.state === "values" ? valuesForm(one)
        : one.state === "signin" ? [acts(signIn(one), remove(one)), h("details", null, h("summary", { class: "textual" }, "Use a key instead"), keyForm(one))]
          : one.state === "key" ? [keyForm(one), acts(signIn(one, "Try signing in", false), remove(one))] : acts(remove(one)));
  }

  function had(one) {
    const level = select("What may be done", data.levels.map((name) => [name, name === "full" ? "full use" : name === "read" ? "read only" : "off"]),
      one.level, (value) => press("level", { name: one.name, level: value }));
    return h("div", { class: "item" },
      h("div", { class: "top" }, h("b", null, one.title), h("span", { class: "grow" }, one.where), h("span", { class: "when" }, one.seen || "not used yet")),
      one.problem ? h("p", { class: "small notice-line" }, one.problem) : null,
      one.held ? h("p", { class: "small" }, one.auth === "signin" ? "Signed in. It is in the Keychain." : "Its key is in the Keychain.") : null,
      unlocked() ? [h("div", { class: "filters" }, level, remove(one)),
        one.held && one.auth === "signin" ? acts(signIn(one, "Sign in again")) : null,
        one.held && one.auth === "key" ? h("details", null, h("summary", { class: "textual" }, "Replace the key"), keyForm(one, "Replace it")) : null,
        one.held && one.secrets.length ? h("details", null, h("summary", { class: "textual" }, "Replace the values"), valuesForm(one)) : null] : null);
  }

  function paint() {
    if (!data) return;
    note.hidden = unlocked();
    note.textContent = "Say “show me your website” on the Mac to add keys or change anything here.";
    const need = data.connections.filter((one) => one.state !== "ready"), ready = data.connections.filter((one) => one.state === "ready");
    // Never rebuilt under your fingers.
    const busy = (part) => part.contains(document.activeElement) && ["INPUT", "SELECT"].includes(document.activeElement.tagName)
      || [...part.querySelectorAll("input[type=password]")].some((box) => box.value);
    if (!busy(waiting)) slot(waiting, [need, unlocked()], () => need.length ? panel("Waiting for you", `${need.length}`, "amber", need.map(wanting)) : null);
    if (!busy(connected)) slot(connected, [ready, unlocked()], () => panel("Connected here", `${ready.length}`, "mint",
      ready.length ? ready.map(had) : empty("Nothing yet. Ask Jarvis to connect something, or pick it below."),
      h("p", { class: "small" }, "Your Claude account's own connectors are used too, and are managed on claude.ai.")));
    slot(results, [data.found, words, unlocked()], () => {
      if (!words) return null;
      if (!data.found.length) return empty("Not in the catalogue. Add it by its address.");
      return data.found.map((one) => h("div", { class: "row-line" }, h("span", { class: "grow small" }, `${one.title} · ${one.host}`),
        one.added ? h("span", { class: "small" }, "added") : acts(act("Connect", () => press("connect", { title: one.title }), { colour: "mint" }))));
    });
  }

  const search = h("input", { class: "own", type: "search", "aria-label": "Search services", placeholder: "search the catalogue: GitHub, Linear…",
    oninput: (event) => {
      words = event.target.value.trim();
      clearTimeout(timer);
      timer = setTimeout(() => refresh(), 250);
    } });
  const custom = h("input", { class: "own", type: "text", "aria-label": "Name", placeholder: "name" });
  const address = h("input", { class: "own", type: "url", "aria-label": "Address", placeholder: "https://…/mcp" });
  const adding = h("div", { class: "stack" }, h("details", null, h("summary", { class: "textual" }, "One that is not listed, by its address"),
    h("div", { class: "stack" }, custom, address, h("div", { class: "acts" }, act("Add", () => {
      if (!address.value.trim()) return say("Give its address.", true);
      press("connect", { title: custom.value.trim(), url: address.value.trim() });
      custom.value = address.value = "";
    }, { colour: "mint" })))));

  return {
    element: h("div", { class: "stack" }, title("SETUP"), note,
      h("div", { class: "wide stack" }, h("div", { class: "stack" }, waiting, connected),
        panel("Add a service", null, "azure", search, results, adding))),
    async refresh() {
      adding.hidden = !unlocked();
      data = await ask("setup", { words });
      paint();
    },
  };
}
