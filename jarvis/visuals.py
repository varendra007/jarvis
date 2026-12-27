"""Rasterize the audio field with Braille dots at sub-cell resolution.

The orb is a turning sphere of linked particles that swells with the voice.
Shades 1-6 run from faint to brightest. Shades 7-10 and 11-14 are two glow
hues, each from deep to bright.
"""

import heapq
import math
import random
from functools import lru_cache

TAU = math.tau
DOTS = ((1, 2, 4, 64), (8, 16, 32, 128))
SWEEP_SPEED = {"idle": 0.34, "listen": 0.47, "voice": 0.68, "work": 1.05, "review": 0.24}
GLOW, ACCENT = 7, 11
# Where two layers share a cell, the higher rank decides its color.
RANK = (0, 1, 2, 3, 4, 5, 7, 1.5, 2.5, 3.5, 4.5, 1.6, 2.6, 4.1, 4.6)
TEXTURE = 128
DENSITY_STEPS = 24


class Raster:
    def __init__(self, width, height):
        self.width, self.height = width * 2, height * 4
        self.ink = {}

    def dot(self, x, y, shade):
        x, y = round(x), round(y)
        if 0 <= x < self.width and 0 <= y < self.height:
            key = (y // 4, x // 2)
            bits, previous = self.ink.get(key, (0, 0))
            self.ink[key] = bits | DOTS[x % 2][y % 4], shade if RANK[shade] > RANK[previous] else previous

    def line(self, x1, y1, x2, y2, shade, gap=1):
        steps = max(1, math.ceil(max(abs(x2 - x1), abs(y2 - y1))))
        for i in range(0, steps + 1, gap):
            fraction = i / steps
            self.dot(x1 + (x2 - x1) * fraction, y1 + (y2 - y1) * fraction, shade)

    def backdrop(self, cells):
        """Fill in behind what is already drawn, without blurring its lines."""
        ink = self.ink
        for key, (bits, shade) in cells.items():
            if key not in ink:
                ink[key] = bits, shade
                continue
            front, color = ink[key]
            # A lone speck would punch a hole in the glow; a line should stay crisp.
            if bin(front).count("1") <= 2:
                ink[key] = front | bits, color if color >= 4 else shade

    def runs(self):
        """Group adjacent cells of the same color into terminal writes."""
        row, column, shade = -1, -1, -1
        text = []
        for (y, x), (bits, color) in sorted(self.ink.items()):
            if (y, x, color) != (row, column + len(text), shade):
                if text:
                    yield row, column, "".join(text), shade
                row, column, shade = y, x, color
                text = []
            text.append(chr(0x2800 + bits))
        if text:
            yield row, column, "".join(text), shade


@lru_cache(maxsize=12)
def circle(samples):
    return tuple((angle, math.cos(angle), math.sin(angle)) for angle in
                 (TAU * step / samples for step in range(samples)))


@lru_cache(maxsize=1)
def texture():
    """Seamlessly tiling fractal noise in 0..1, the grain of the clouds."""
    rng = random.Random(7)
    total = [0.0] * (TEXTURE * TEXTURE)
    for period, weight in ((8, 0.55), (16, 0.30), (32, 0.15)):
        lattice = [[rng.random() for _ in range(period)] for _ in range(period)]
        step = TEXTURE // period
        for y in range(TEXTURE):
            top, fy = divmod(y, step)
            fy = (fy / step) ** 2 * (3 - 2 * fy / step)
            upper, lower = lattice[top], lattice[(top + 1) % period]
            for x in range(TEXTURE):
                left, fx = divmod(x, step)
                fx = (fx / step) ** 2 * (3 - 2 * fx / step)
                right = (left + 1) % period
                above = upper[left] + (upper[right] - upper[left]) * fx
                below = lower[left] + (lower[right] - lower[left]) * fx
                total[y * TEXTURE + x] += weight * (above + (below - above) * fy)
    low, high = min(total), max(total)
    return tuple((value - low) / (high - low) for value in total)


def grain(x, y):
    """A fixed, evenly scattered threshold for dithering one sub-pixel."""
    return (52.9829189 * ((0.06711056 * x + 0.00583715 * y) % 1)) % 1


@lru_cache(maxsize=8)
def web(count):
    """Particles spread through a unit sphere, each linked to its two nearest."""
    rng = random.Random(5)
    nodes = []
    for i in range(count):
        y = 1 - 2 * (i + 0.5) / count
        around, ring = i * 2.39996, math.sqrt(1 - y * y)
        depth = rng.uniform(0.45, 0.88) if i % 3 == 0 else rng.uniform(0.92, 1.0)
        nodes.append((math.cos(around) * ring * depth, y * depth, math.sin(around) * ring * depth))
    links = set()
    for i, node in enumerate(nodes):
        near = heapq.nsmallest(3, range(count), key=lambda j: math.dist(node, nodes[j]))
        links.update((min(i, j), max(i, j)) for j in near if j != i)
    return tuple(nodes), tuple(sorted(links))


@lru_cache(maxsize=8)
def halo(width, height):
    """Per-cell geometry of the glow, which only changes when the window does."""
    w, h = width * 2, height * 4
    cx, cy = (w - 1) / 2, (h - 1) / 2
    radius = max(1.0, min(w / 3.08, h / 2.63))
    cells = []
    for row in range(height):
        for column in range(width):
            x, y = column * 2 + 0.5 - cx, row * 4 + 1.5 - cy
            distance = math.hypot(x, y) / radius
            if distance > 1.7:
                continue
            dither = tuple((grain(column * 2 + dx, row * 4 + dy), DOTS[dx][dy])
                           for dx in range(2) for dy in range(4))
            patterns = tuple(sum(mask for threshold, mask in dither if threshold < step / DENSITY_STEPS)
                             for step in range(DENSITY_STEPS + 1))
            turn = math.atan2(y, x) / TAU * TEXTURE
            cells.append(((row, column), turn, distance, patterns))
    return tuple(cells)


@lru_cache(maxsize=2)
def glow(width, height, tick, surge):
    """A soft light around the core and the rim. Cached, as it drifts slowly."""
    noise = texture()
    size, mask = TEXTURE, TEXTURE - 1
    t = tick / 15
    breath = 1.0 + 0.03 * surge
    drift = t * 6.0
    cells = {}
    for key, turn, distance, patterns in halo(width, height):
        r = distance / breath
        light = 1.05 * math.exp(-(r / 0.46) ** 2) + 0.38 * math.exp(-((r - 1.02) / 0.13) ** 2)
        gas = noise[(int(r * 58 - drift) & mask) * size + (int(turn * 2 + drift) & mask)]
        density = light * (0.55 + 0.9 * gas) * (1.0 + 0.06 * surge)
        step = min(DENSITY_STEPS - 6, int(density * DENSITY_STEPS))
        bits = patterns[step]
        if not bits:
            continue
        hue = noise[(int(r * 24 + 57) & mask) * size + (int(turn - drift * 0.4 + 41) & mask)]
        base = ACCENT if hue > 0.56 else GLOW
        cells[key] = bits, base + min(3, int(density * 4.5))
    return cells


class Orb:
    def __init__(self):
        rng = random.Random(19)
        # Loose particles circling the sphere, thickest just outside its surface.
        self.dust = [(rng.random() * TAU, 1.11 + abs(rng.gauss(0, 0.15)), rng.random()) for _ in range(900)]
        self.swell = 0.0

    def frame(self, width, height, t, level, state, reduced=False):
        raster = Raster(width, height)
        w, h = raster.width, raster.height
        cx, cy = (w - 1) / 2, (h - 1) / 2
        if reduced:
            t, level, self.swell = 1.7, 0.0, 0.0
        # Lift ordinary speech into view, jump on a syllable and settle slowly.
        heard = min(1.0, max(0.0, level - 0.02)) ** 0.6
        self.swell += (heard - self.swell) * (0.65 if heard > self.swell else 0.2)
        swell = self.swell
        moment = t % 1.5
        rest = math.exp(-((moment - 0.12) / 0.07) ** 2) + 0.6 * math.exp(-((moment - 0.38) / 0.07) ** 2)
        if reduced:
            rest = 0.0
        speed = SWEEP_SPEED[state]
        radius = min(w / 3.08, h / 2.63)
        unit = radius * (1 + 0.045 * rest + 0.24 * swell)

        nodes, links = web(max(60, min(270, int(radius * radius * 0.17) // 15 * 15)))
        yaw, pitch = t * (0.2 + speed * 0.35), 0.35 + 0.18 * math.sin(t * 0.23)
        cos_yaw, sin_yaw = math.cos(yaw), math.sin(yaw)
        cos_pitch, sin_pitch = math.cos(pitch), math.sin(pitch)
        points = []
        for x, y, z in nodes:
            x, z = x * cos_yaw - z * sin_yaw, x * sin_yaw + z * cos_yaw
            y, z = y * cos_pitch - z * sin_pitch, y * sin_pitch + z * cos_pitch
            points.append((cx + x * unit * 0.96, cy + y * unit * 0.96, z))

        for n, (i, j) in enumerate(links):
            (ax, ay, az), (bx, by, bz) = points[i], points[j]
            depth = az + bz
            # Links stay deeper than the particles, and the far side is only hinted at.
            shade = (GLOW if n % 3 else ACCENT) + (depth > 0.1) + (depth > 1.1)
            raster.line(ax, ay, bx, by, shade, 1 if depth > 0.1 else 3)
            # Signals run along the links, more quickly while someone is talking.
            phase = (t * (0.6 + speed + swell) + n * 0.137) % 2.4
            if phase < 1 and depth > -0.3 and n % 2 == 0:
                raster.dot(ax + (bx - ax) * phase, ay + (by - ay) * phase, 6)

        for i, (x, y, z) in enumerate(points):
            firing = (i * 0.618 + t * 2.3) % 1 < swell * 0.3
            shade = 6 if firing or z > 0.72 else 5 if z > 0.2 else 4 if z > -0.4 else 3
            raster.dot(x, y, shade)
            if z > -0.1 or firing:
                raster.dot(x + 1, y, shade)
            if z > 0.35 or firing:
                raster.dot(x, y + 1, shade)
                raster.dot(x + 1, y + 1, shade)

        for angle, distance, phase in self.dust[:max(180, min(900, int(radius * 15)))]:
            angle += t * (0.04 + 0.16 * phase) * (1 if phase < 0.7 else -1)
            distance += 0.035 * math.sin(phase * TAU + t * 1.7) + swell * 0.16 * phase
            x, y = cx + math.cos(angle) * distance * unit, cy + math.sin(angle) * distance * unit
            twinkle = math.sin(t * 2.1 + phase * 40)
            raster.dot(x, y, 6 if twinkle > 0.97 else 5 if twinkle > 0.86 else 3 + (phase > 0.45) + (phase > 0.85))

        # Each loud syllable throws a ring outward.
        if swell > 0.18:
            out = unit * (1.08 + ((t * 1.9) % 1) * 0.42)
            for i, (_, x, y) in enumerate(circle(240)):
                if i % 3 == 0:
                    raster.dot(cx + x * out, cy + y * out, 4 + (swell > 0.55))

        core = unit * (0.07 + 0.07 * swell)
        for _, x, y in circle(28):
            for step in range(int(core) + 1):
                raster.dot(cx + x * step, cy + y * step, 6)

        raster.backdrop(glow(width, height, int(t * 15), round(swell * 8)))
        return raster.runs()


def waveform(width, height, samples, reduced=False):
    """A mirrored equalizer whose color runs from one glow hue into the other."""
    raster = Raster(width, height)
    history = list(samples)
    center = (raster.height - 1) / 2
    if not history or width <= 0:
        return raster.runs()

    for x in range(raster.width):
        sample_index = x * (len(history) - 1) / max(1, raster.width - 1)
        left = int(sample_index)
        fraction = sample_index - left
        level = (1 - fraction) * history[left] + fraction * history[min(left + 1, len(history) - 1)]
        level = 0.0 if reduced else min(1, max(0, level))
        base = ACCENT if x > raster.width * (0.5 + 0.08 * math.sin(x * 0.19)) else GLOW
        extent = level * center * (1.0 if x % 3 else 0.55)
        if extent < 0.5:
            if x % 2 == 0:
                raster.dot(x, center, base + 1)
            continue
        shade = base + 1 + (level > 0.25) + (level > 0.6)
        raster.line(x, center - extent, x, center + extent, shade)
    return raster.runs()
