// Gets music playing once you have said yes: what you named; else the song already there; else your Liked
// music; else the first pick on the home page. Some of that loads a new page, so where it got to is kept in
// the tab's storage and carried on by the script in the next one.
function createStarter({ page, store, done, begun = () => {}, now = Date.now }) {
  const playing = () => {
    const player = page.video();
    return !!player && !player.paused && !player.ended;
  };
  const source = () => (page.video() || {}).currentSrc || "";

  function move(job, stage, more = {}) {
    store.set({ ...job, stage, since: now(), went: false, ...more });
  }

  function finish(job, result) {
    store.set({ id: job.id, stage: "done", result });
    done(result, job.id);
  }

  // Go to the page a stage needs, once. YouTube Music may rewrite the address, which must not loop.
  function arrive(job, path) {
    if (job.went || page.path() === path) return true;
    store.set({ ...job, went: true, since: now() });
    page.go(path);
    return false;
  }

  function press(job, button, fallback) {
    const before = source();
    button.click();
    move(job, "waiting", { before, fallback });
  }

  const stages = {
    queued(job) {
      if (playing()) return finish(job, "playing");
      if (source()) {
        const result = page.video().play();
        if (result && result.catch) result.catch(() => {});
      } else if (page.barShown()) {
        page.pressBar();  // A song is shown but not loaded yet: its own button loads it.
      } else {
        return move(job, "liked");
      }
      move(job, "waiting", { before: "", fallback: "liked" });
    },

    search(job) {
      if (!arrive(job, `/search?q=${encodeURIComponent(job.query)}`)) return;
      const button = page.button("result");
      if (button) press(job, button, null);
      else if (now() - job.since > 12000) finish(job, "notfound");
    },

    liked(job) {
      if (!arrive(job, "/playlist?list=LM")) return;
      const button = page.button("playlist");
      if (button) press(job, button, "home");
      else if (now() - job.since > (page.message() ? 2000 : 8000)) move(job, "home");  // Signed out, or none.
    },

    home(job) {
      if (!arrive(job, "/")) return;
      const button = page.button("home");
      if (button) press(job, button, null);
      else if (now() - job.since > 12000) finish(job, "failed");
    },

    waiting(job) {
      // Something else may still be playing: wait for the song to change, or a moment.
      if (playing() && (!job.before || source() !== job.before || now() - job.since > 3000)) {
        return finish(job, "playing");
      }
      if (now() - job.since < 8000) return;
      if (job.fallback) move(job, job.fallback);
      else finish(job, "failed");
    },
  };

  const pending = () => {
    const job = store.get();
    return job && job.stage !== "done" ? job : null;
  };

  return {
    begin({ id, query }) {
      const last = store.get();
      if (now() - id > 30000 || (last && last.id >= id)) return;  // Old, or already in hand.
      begun();  // Once for each time you ask, however often the order is repeated.
      store.set({ id, query, stage: query ? "search" : "queued", since: now(), went: false });
      this.step();
    },
    cancel(stop) {
      const job = pending();
      if (job && stop >= job.id) finish(job, "stopped");
    },
    step() {
      const job = pending();
      if (!job) return;
      // Left over from a page that was closed half way.
      if (now() - job.id > 60000) return finish(job, "failed");
      stages[job.stage](job);
    },
    pending: () => !!pending(),
    outcome() {
      const job = store.get();
      return job && job.stage === "done" ? { started: job.id, result: job.result } : {};
    },
  };
}

if (typeof module !== "undefined") module.exports = { createStarter };
