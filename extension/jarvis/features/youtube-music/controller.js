// Decides when to play and pause the one player on the page. The rules:
//  - Jarvis resumes only music it paused itself, or starts a queued song when you have not paused it.
//  - A pause you made stays until you press play, or tell Jarvis "/music on".
//  - Music Jarvis started is paused again when it stops thinking. Music you were playing is given back.
function createController({ video, later = (run) => setTimeout(run, 700), changed = () => {} }) {
  let held = null;          // "user" or "jarvis": music Jarvis paused and may resume.
  let started = false;      // Playing now because of Jarvis.
  let userPaused = false;
  let unsettled = false;    // A pause that may be yours or only the next song loading.
  let ours = { play: false, pause: false };
  let allowed = 0;
  let mode = null;
  let level = null;         // The volume you had, while Jarvis's is in use.
  let looked = false;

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

  function look(player) {
    // Paused part way through a song before Jarvis ever saw it: take that as your pause.
    if (looked) return;
    looked = true;
    if (player.paused && player.currentTime > 0) userPaused = true;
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

  return {
    apply(order) {
      const player = video();
      const turned = order.mode !== mode;
      if (order.allow > allowed) {
        allowed = order.allow;
        userPaused = false;
      }
      if (!player) return;
      look(player);
      // Act when the order changes, never again and again, so that what you do in between stands.
      if (!turned) return;
      mode = order.mode;
      if (order.mode === "quiet") {
        if (playing(player)) pause(player, started ? "jarvis" : "user");
      } else if (order.mode === "thinking") {
        if (held) {
          play(player, held === "jarvis", order.volume);
        } else if (!playing(player) && !userPaused && !unsettled && order.mayStart && player.currentSrc) {
          play(player, true, order.volume);
        }
      } else {  // "idle", or "off".
        if (held === "user") play(player, false);
        else if (playing(player) && started) pause(player, "jarvis");
        if (order.mode === "off") held = null;
      }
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
        unsettled = false;
        const now = video();
        if (!now || !now.paused || now.ended || now.currentSrc !== song) return;  // Only a change of song.
        userPaused = true;
        held = null;
        started = false;
        restoreVolume(now);
        changed();
      });
    },

    status() {
      const player = video();
      return { playing: !!player && playing(player), userPaused, track: !!(player && player.currentSrc) };
    },
  };
}

if (typeof module !== "undefined") module.exports = { createController };
