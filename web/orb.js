// The particle sphere at the centre: a bright rim, filaments, spokes and, with a voice, a pinched waveform.
"use strict";

const COLOURS = {
  mint: "77,255,158", teal: "61,242,214", azure: "51,168,255", lime: "184,255,77",
  core: "209,255,240", amber: "255,194,82", ash: "115,168,168",
};
const rgba = (name, alpha) => `rgba(${COLOURS[name]},${alpha})`;

// The same sphere every launch.
const DOTS = (() => {
  let seed = 7;
  const random = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  const count = 1300;
  return Array.from({ length: count }, (_, index) => {
    const y = 1 - 2 * (index + 0.5) / count;
    const ring = Math.sqrt(1 - y * y);
    const angle = index * Math.PI * (3 - Math.sqrt(5));
    // Most sit on the shell; some drift inside, which gives it depth.
    const depth = random() < 0.8 ? 0.95 + random() * 0.08 : 0.35 + random() * 0.57;
    return { x: Math.cos(angle) * ring * depth, y: y * depth, z: Math.sin(angle) * ring * depth, seed: random() };
  });
})();

function makeOrb(canvas) {
  const orb = { level: 0, tint: "mint", speed: 1, dim: false, wave: false, canvas };
  const context = canvas.getContext("2d");

  orb.draw = (time) => {
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width || !height) return;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(width * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    context.globalCompositeOperation = "lighter";
    context.globalAlpha = orb.dim ? 0.3 : 1;
    const x0 = width / 2, y0 = height / 2;
    const beat = 1 + orb.level * 0.16 + Math.sin(time * 1.6) * 0.012;
    const radius = Math.min(width, height) * 0.31 * beat; // Leaves room for the outer ring at full voice.

    // The soft heart.
    const halo = context.createRadialGradient(x0, y0, 0, x0, y0, radius * 1.25);
    halo.addColorStop(0, rgba(orb.tint, 0.3 + orb.level * 0.25));
    halo.addColorStop(0.55, rgba(orb.tint, 0.06));
    halo.addColorStop(0.76, rgba("azure", 0.1));
    halo.addColorStop(1, rgba("azure", 0));
    context.fillStyle = halo;
    context.beginPath();
    context.arc(x0, y0, radius * 1.25, 0, 2 * Math.PI);
    context.fill();

    // Particles, gathered into a few paths by how bright they are.
    const turn = time * 0.22 * orb.speed, tilt = 0.38;
    const cosTurn = Math.cos(turn), sinTurn = Math.sin(turn), cosTilt = Math.cos(tilt), sinTilt = Math.sin(tilt);
    const layers = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
    for (const dot of DOTS) {
      const shiver = 1 + Math.sin(time * 3 + dot.seed * 40) * (0.008 + orb.level * 0.06 * dot.seed);
      const x = dot.x * cosTurn + dot.z * sinTurn;
      const z0 = dot.z * cosTurn - dot.x * sinTurn;
      const y = dot.y * cosTilt - z0 * sinTilt;
      const z = dot.y * sinTilt + z0 * cosTilt;
      const flat = Math.sqrt(x * x + y * y);
      const layer = flat > 0.9 ? 3 : z > 0.45 ? 2 : z > -0.2 ? 1 : 0;
      const size = (0.7 + dot.seed * 1.2 + Math.max(0, z) * 0.9) * (flat > 0.9 ? 1.15 : 1);
      layers[layer].rect(x0 + x * radius * shiver - size / 2, y0 + y * radius * shiver - size / 2, size, size);
    }
    [["azure", 0.35], ["teal", 0.55], [orb.tint, 0.95], ["core", 0.85]].forEach(([name, alpha], index) => {
      context.fillStyle = rgba(name, alpha);
      context.fill(layers[index]);
    });

    // Filaments: tilted loops drifting around the shell.
    context.lineWidth = 0.8;
    for (let index = 0; index < 5; index++) {
      const phase = index * 1.257, lean = Math.sin(time * 0.17 * orb.speed + phase);
      context.save();
      context.translate(x0, y0);
      context.rotate(phase + time * 0.05);
      context.beginPath();
      for (let step = 0; step <= 90; step++) {
        const a = step / 90 * 2 * Math.PI;
        const wobble = 1 + 0.05 * Math.sin(a * 5 + time * 1.4 + phase) + orb.level * 0.07 * Math.sin(a * 9 - time * 6);
        const x = Math.cos(a) * radius * wobble * 0.98, y = Math.sin(a) * radius * wobble * lean * 0.9;
        if (step) context.lineTo(x, y); else context.moveTo(x, y);
      }
      context.strokeStyle = rgba(index % 2 ? "azure" : orb.tint, 0.28);
      context.stroke();
      context.restore();
    }

    // Spokes and two rings of ticks, turning against each other.
    context.beginPath();
    for (let index = 0; index < 72; index++) {
      const a = index / 72 * 2 * Math.PI + time * 0.04;
      const length = 0.05 + 0.1 * Math.abs(Math.sin(index * 2.7 + time * 0.9)) ** 3
        + orb.level * 0.18 * Math.abs(Math.sin(index * 1.3 + time * 7));
      context.moveTo(x0 + Math.cos(a) * radius * 1.07, y0 + Math.sin(a) * radius * 1.07);
      context.lineTo(x0 + Math.cos(a) * radius * (1.07 + length), y0 + Math.sin(a) * radius * (1.07 + length));
    }
    context.lineWidth = 1;
    context.strokeStyle = rgba(orb.tint, 0.45);
    context.stroke();
    for (const [distance, pace, dash, name] of [[1.25, 0.1, [1, 7], "teal"], [1.33, -0.16, [46, 30, 4, 30], "azure"]]) {
      context.save();
      context.translate(x0, y0);
      context.rotate(time * pace * orb.speed);
      context.setLineDash(dash);
      context.beginPath();
      context.arc(0, 0, radius * distance, 0, 2 * Math.PI);
      context.strokeStyle = rgba(name, 0.5);
      context.stroke();
      context.restore();
    }

    if (orb.wave) { // Many fine lines, pinched at both ends.
      for (let line = 0; line < 9; line++) {
        const offset = line - 4;
        context.beginPath();
        for (let step = 0; step <= 80; step++) {
          const u = step / 80, pinch = Math.sin(u * Math.PI) ** 2;
          const rise = radius * (0.06 + orb.level * 0.42) * pinch
            * Math.sin(u * 14 + time * 7 + offset * 0.55) * (1 - Math.abs(offset) * 0.14);
          const x = x0 + (u - 0.5) * radius * 2.5, y = y0 + rise + offset * pinch * 1.6;
          if (step) context.lineTo(x, y); else context.moveTo(x, y);
        }
        context.lineWidth = line === 4 ? 1.4 : 0.7;
        context.strokeStyle = line === 4 ? rgba("core", 0.95) : rgba("lime", 0.35);
        context.stroke();
      }
    }
  };
  return orb;
}
