// Decides when to pause and give back the one player on the page. The rules:
//  - Jarvis never starts music here. starter.js does, and only after you said yes.
//  - It pauses while Jarvis or you are talking, and gives back only what it paused itself.
//  - "Stop the music" pauses it and forgets it. A pause you make stays.
function createController({ video, later = (run) => setTimeout(run, 700), changed = () => {}, now = Date.now,
                            skip = () => {} }) {
  let held = null;          // "user" or "jarvis": music Jarvis paused and may give back.
  let started = false;      // Playing now because of Jarvis.
  let userPaused = false;
  let unsettled = false;    // A pause that may be yours or only the next song loading.
  let ours = { play: false, pause: false };
  let stopped = 0;
  let mode = null;
  let level = null;         // The volume you had, while Jarvis's is in use.
  let skipped = 0;
  let skipDue = false;      // The next song was asked for and not yet given.

  const playing = (player) => !player.paused && !player.ended;

  function ownVolume(player, volume) {
    if (typeof volume !== "number") return;
    if (level === null) level = player.volume;
    player.volume = volume;
  }

  function restoreVolume(player) {
    if (level !== null) player.volume = level;
    level = null;
  }

  function pause(player, keep) {
    held = keep;
    started = false;
    ours.pause = true;
    player.pause();
    restoreVolume(player);
    changed();
  }

  function play(player, asJarvis, volume) {
    held = null;
    started = asJarvis;
    if (asJarvis) ownVolume(player, volume);
    ours.play = true;
    const refused = () => {
      ours.play = false;
      started = false;
      restoreVolume(player);
      changed();
    };
    const result = player.play();
    if (result && result.catch) result.catch(refused);
    changed();
  }

  function follow(player, order) {
    // Act when the mode changes, never again and again, so that what you do in between stands.
    if (order.mode === mode) return;
    mode = order.mode;
    if (mode === "quiet") {
      if (playing(player)) pause(player, started ? "jarvis" : "user");
    } else if (mode === "play") {
      if (held) play(player, held === "jarvis", order.volume);
    } else {  // "idle", or "off": Jarvis has no music of its own going.
      if (held === "user") play(player, false);
      else if (playing(player) && started) pause(player, "jarvis");
      if (mode === "off") held = null;
    }
  }

  return {
    apply(order) {
      const player = video();
      if (!player) return;
      // A stop is something you said a moment ago, not a state: an old one must not pause a new page.
      if (order.stop > stopped && now() - order.stop < 30000) {
        stopped = order.stop;
        if (playing(player)) pause(player, null);
        held = null;
        started = false;
        skipDue = false;
      }
      if (order.skip > skipped && now() - order.skip < 30000) {
        skipped = order.skip;
        skipDue = true;
      }
      follow(player, order);
      // A song held back for talking is skipped when it is given back, so the next one does not start over it.
      if (skipDue && !held && mode !== "quiet") {
        skipDue = false;
        if (now() - skipped < 60000) skip();
      }
    },

    // You asked for music: whatever held it back before no longer counts.
    forget() {
      skipDue = false;
      held = null;
      userPaused = false;
    },

    // The music you asked for is playing now.
    adopt(volume) {
      const player = video();
      if (!player) return;
      held = null;
      userPaused = false;
      started = true;
      ownVolume(player, volume);
      if (mode === "quiet" && playing(player)) pause(player, "jarvis");  // Jarvis is still talking.
      else changed();
    },

    // YouTube Music puts its own volume back as songs load: set Jarvis's again, on music that is Jarvis's.
    keepVolume(volume) {
      const player = video();
      if (player && started && playing(player)) ownVolume(player, volume);
    },

    played() {
      if (ours.play) {
        ours.play = false;
        return;
      }
      if (userPaused || held) {  // You pressed play: it is yours again.
        userPaused = false;
        held = null;
        started = false;
        const player = video();
        if (player) restoreVolume(player);
        changed();
      }
      // Otherwise the next song began, and whose music it is has not changed.
    },

    paused() {
      if (ours.pause) {
        ours.pause = false;
        return;
      }
      const player = video();
      if (!player || player.ended) return;
      const song = player.currentSrc;
      unsettled = true;
      later(() => {
        const settled = unsettled;
        unsettled = false;
        const now = video();
        if (!settled || !now || !now.paused || now.ended || now.currentSrc !== song) return;  // A change of song.
        userPaused = true;
        held = null;
        started = false;
        restoreVolume(now);
        changed();
      });
    },

    status() {
      const player = video();
      return { playing: !!player && playing(player), userPaused, held: !!held,
               track: !!(player && player.currentSrc) };
    },
  };
}

if (typeof module !== "undefined") module.exports = { createController };
