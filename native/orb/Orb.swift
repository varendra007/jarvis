// Draws the Jarvis orb as real pixels for terminals that can show images.
// One JSON request per line on stdin, one base64 PNG per line on stdout.

import CoreGraphics
import Foundation
import ImageIO

typealias RGB = SIMD3<Float>

struct Request: Decodable {
    let width: Int
    let height: Int
    let t: Double
    let level: Double
    let state: String
    var reduced: Bool?
    var wave: [Double]?
    var save: String?
}

struct Palette {
    let shell, lime, core, cool, warm, haze: RGB
    let speed: Float

    static func named(_ state: String) -> Palette {
        let white = RGB(0.82, 1.0, 0.94), gold = RGB(1.0, 0.80, 0.48)
        switch state {
        case "listen":
            return Palette(shell: RGB(0.30, 1.0, 0.62), lime: RGB(0.72, 1.0, 0.30), core: white,
                           cool: RGB(0.18, 0.80, 0.80), warm: gold, haze: RGB(0.015, 0.115, 0.085), speed: 0.55)
        case "voice":
            return Palette(shell: RGB(0.24, 0.95, 0.84), lime: RGB(0.62, 1.0, 0.45), core: white,
                           cool: RGB(0.20, 0.66, 1.0), warm: gold, haze: RGB(0.012, 0.100, 0.115), speed: 0.75)
        case "work":
            return Palette(shell: RGB(0.18, 0.88, 0.78), lime: RGB(0.55, 1.0, 0.40), core: white,
                           cool: RGB(0.16, 0.60, 0.95), warm: gold, haze: RGB(0.010, 0.090, 0.100), speed: 1.15)
        case "review":
            return Palette(shell: RGB(1.0, 0.66, 0.20), lime: RGB(1.0, 0.86, 0.36), core: RGB(1.0, 0.95, 0.80),
                           cool: RGB(0.80, 0.42, 0.12), warm: gold, haze: RGB(0.090, 0.055, 0.010), speed: 0.28)
        default:
            return Palette(shell: RGB(0.24, 0.94, 0.70), lime: RGB(0.68, 1.0, 0.34), core: white,
                           cool: RGB(0.18, 0.62, 0.86), warm: gold, haze: RGB(0.012, 0.095, 0.085), speed: 0.34)
        }
    }
}

/// A buffer of light. Everything adds, so where strands cross they glow.
struct Canvas {
    let width: Int
    let height: Int
    var light: [RGB]

    init(_ width: Int, _ height: Int) {
        self.width = width
        self.height = height
        light = [RGB](repeating: .zero, count: width * height)
    }

    mutating func point(_ x: Float, _ y: Float, _ color: RGB) {
        guard x >= 0, y >= 0, x < Float(width - 1), y < Float(height - 1) else { return }
        let column = Int(x), row = Int(y)
        let fx = x - Float(column), fy = y - Float(row)
        let index = row * width + column
        light[index] += color * ((1 - fx) * (1 - fy))
        light[index + 1] += color * (fx * (1 - fy))
        light[index + width] += color * ((1 - fx) * fy)
        light[index + width + 1] += color * (fx * fy)
    }

    mutating func blob(_ x: Float, _ y: Float, _ radius: Float, _ color: RGB, flat: Bool = false) {
        let reach = flat ? radius : radius * 2
        let left = max(0, Int(x - reach)), right = min(width - 1, Int(x + reach) + 1)
        let top = max(0, Int(y - reach)), bottom = min(height - 1, Int(y + reach) + 1)
        guard left <= right, top <= bottom else { return }
        for row in top...bottom {
            for column in left...right {
                let dx = Float(column) - x, dy = Float(row) - y
                let d = (dx * dx + dy * dy) / (radius * radius)
                // A flat blob is an out-of-focus disc; the other kind is a point of light.
                let amount = flat ? max(0, min(1, (1 - d) * 3)) : exp(-d * 1.6)
                if amount > 0.004 { light[row * width + column] += color * amount }
            }
        }
    }

    mutating func line(_ a: SIMD2<Float>, _ b: SIMD2<Float>, _ color: RGB) {
        let delta = b - a
        let steps = max(1, Int(max(abs(delta.x), abs(delta.y))))
        for step in 0..<steps {
            let p = a + delta * (Float(step) / Float(steps))
            point(p.x, p.y, color)
        }
    }
}

/// Repeatable random numbers, so every particle keeps its place between frames.
struct Seeded: RandomNumberGenerator {
    var value: UInt64
    mutating func next() -> UInt64 {
        value &+= 0x9E37_79B9_7F4A_7C15
        var z = value
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }
}

func unit(_ v: SIMD3<Float>) -> SIMD3<Float> {
    v / max(0.0001, (v * v).sum().squareRoot())
}

struct Scene {
    var shell: [(dir: SIMD3<Float>, phase: Float)] = []
    var mesh: [SIMD3<Float>] = []
    var links: [(Int, Int)] = []
    var spokes: [(dir: SIMD3<Float>, reach: Float, phase: Float)] = []
    var arcs: [(u: SIMD3<Float>, v: SIMD3<Float>, start: Float, span: Float, radius: Float, phase: Float)] = []
    var dust: [(angle: Float, radius: Float, phase: Float)] = []
    var bokeh: [(x: Float, y: Float, size: Float, phase: Float)] = []

    init() {
        var rng = Seeded(value: 19)
        func random(_ low: Float, _ high: Float) -> Float { Float.random(in: low...high, using: &rng) }
        func direction() -> SIMD3<Float> {
            let y = random(-1, 1), around = random(0, 2 * .pi), ring = (1 - y * y).squareRoot()
            return SIMD3(cos(around) * ring, y, sin(around) * ring)
        }
        for _ in 0..<6500 { shell.append((direction(), random(0, 1))) }
        for _ in 0..<230 { mesh.append(direction() * random(0.84, 1.14)) }
        for i in 0..<mesh.count {
            let near = (0..<mesh.count).filter { $0 != i }.sorted {
                let a = mesh[$0] - mesh[i], b = mesh[$1] - mesh[i]
                return (a * a).sum() < (b * b).sum()
            }
            for j in near.prefix(3) where i < j { links.append((i, j)) }
        }
        for _ in 0..<260 { spokes.append((direction(), random(0.55, 1.0), random(0, 1))) }
        for _ in 0..<22 {
            let u = direction()
            let other = direction()
            let v = unit(other - u * (u * other).sum())
            arcs.append((u, v, random(0, 2 * .pi), random(1.4, 4.2), random(0.86, 1.04), random(0, 6.28)))
        }
        for _ in 0..<2600 {
            dust.append((random(0, 2 * .pi), 1.04 + abs(random(-0.2, 0.2) + random(-0.2, 0.2)) * 1.3, random(0, 1)))
        }
        for i in 0..<34 {
            // Out-of-focus lights gather at the lower right and upper left, as a lens would show them.
            let side: Float = i % 2 == 0 ? 1 : -1
            bokeh.append((side * random(1.15, 2.0), side * random(0.15, 1.05), random(0.025, 0.085), random(0, 6.28)))
        }
    }
}

final class Renderer {
    private let scene = Scene()
    private var swell: Float = 0
    private var background: [RGB] = []
    private var backgroundKey = ""

    /// The terminal's own base colour at the edges, with a soft coloured haze around the orb.
    private func backdrop(_ width: Int, _ height: Int, _ radius: Float, _ palette: Palette, _ state: String) -> [RGB] {
        let key = "\(width)x\(height)\(state)"
        if key == backgroundKey { return background }
        let base = RGB(repeating: 8.0 / 255)
        background = [RGB](repeating: base, count: width * height)
        for row in 0..<height {
            for column in 0..<width {
                let x = Float(column) - Float(width) / 2, y = Float(row) - Float(height) / 2
                let d = (x * x + y * y).squareRoot() / radius
                let edge = min(1, min(Float(min(column, width - 1 - column)), Float(min(row, height - 1 - row)))
                    / (0.16 * Float(min(width, height))))
                let fade = edge * edge * (3 - 2 * edge)
                let left = exp(-pow((x / radius + 1.5) / 0.9, 2)) * exp(-pow(y / radius / 1.1, 2))
                var color = palette.haze * (1.3 * exp(-pow(d / 1.45, 2)))
                if state != "review" { color += RGB(0.006, 0.030, 0.085) * left }
                background[row * width + column] = base + color * fade
            }
        }
        backgroundKey = key
        return background
    }

    func render(_ request: Request) -> Canvas {
        let width = request.width, height = request.height
        var canvas = Canvas(width, height)
        let still = request.reduced ?? false
        let t = Float(still ? 1.7 : request.t)
        let palette = Palette.named(request.state)
        let heard = still ? 0 : powf(min(1, max(0, Float(request.level) - 0.02)), 0.6)
        // Jump on a syllable and settle slowly.
        swell += (heard - swell) * (heard > swell ? 0.6 : 0.18)
        if still { swell = 0 }
        let moment = fmodf(t, 1.5)
        let beat = still ? 0 : exp(-pow((moment - 0.12) / 0.07, 2)) + 0.6 * exp(-pow((moment - 0.38) / 0.07, 2))

        let cx = Float(width) / 2, cy = Float(height) / 2
        let base = min(Float(height) / 3.05, Float(width) / 3.8)
        let radius = base * (1 + 0.04 * beat + 0.18 * swell)
        let px = max(0.7, base / 190)  // One "design pixel" at this size.
        // The same particles crowd into fewer pixels in a small window, so each one gives less light.
        let gain = min(1.2, max(0.45, base / 170)) * (1.45 + 0.6 * swell + 0.15 * beat)

        let yaw = t * (0.12 + palette.speed * 0.22), pitch = 0.32 + 0.16 * sin(t * 0.21)
        let (cosYaw, sinYaw, cosPitch, sinPitch) = (cos(yaw), sin(yaw), cos(pitch), sin(pitch))
        func turn(_ p: SIMD3<Float>) -> SIMD3<Float> {
            let x = p.x * cosYaw - p.z * sinYaw, z0 = p.x * sinYaw + p.z * cosYaw
            return SIMD3(x, p.y * cosPitch - z0 * sinPitch, p.y * sinPitch + z0 * cosPitch)
        }
        func place(_ p: SIMD3<Float>) -> SIMD2<Float> {
            let depth = 1 / (1 - 0.14 * p.z)
            return SIMD2(cx + p.x * radius * depth, cy + p.y * radius * depth)
        }
        /// Folds that travel over the surface, so the shell looks like moving membranes.
        func folds(_ d: SIMD3<Float>) -> Float {
            sin(3.1 * d.x + 1.9 * d.y + t * 0.7) * sin(2.6 * d.z - t * 0.5) + 0.5 * sin(5.2 * d.y + 3.7 * d.z + t * 0.9)
        }

        // Out-of-focus lights drifting behind.
        for (i, light) in scene.bokeh.enumerated() {
            let x = cx + (light.x + 0.05 * sin(t * 0.13 + light.phase)) * base
            let y = cy + (light.y + 0.05 * cos(t * 0.17 + light.phase)) * base
            let color = light.x < 0 ? palette.cool : palette.shell
            canvas.blob(x, y, light.size * base, color * (0.035 + 0.035 * sin(t * 0.6 + light.phase + Float(i))), flat: true)
        }

        // The glowing heart.
        canvas.blob(cx, cy, radius * 0.40, palette.shell * (0.10 + 0.10 * swell))
        canvas.blob(cx, cy, radius * 0.11, palette.core * (0.20 + 0.35 * swell + 0.08 * beat))

        // Drifting fog inside, so the middle has depth instead of being empty.
        for puff in 0..<9 {
            let a = Float(puff) * 2.4 + t * (puff % 2 == 0 ? 0.11 : -0.08)
            let away = radius * (0.14 + 0.04 * Float(puff % 4))
            canvas.blob(cx + cos(a) * away, cy + sin(a) * away * 0.8, radius * 0.17,
                        (puff % 3 == 0 ? palette.core : palette.shell) * (0.022 + 0.02 * swell))
        }

        // Spokes running from the heart to the shell, with sparks travelling along them.
        for spoke in scene.spokes {
            let d = turn(spoke.dir)
            let outer = place(d * spoke.reach), inner = place(d * 0.10)
            let shade = 0.018 + 0.022 * max(0, d.z)
            canvas.line(inner, outer, palette.lime * (shade * gain))
            let along = fmodf(t * (0.12 + palette.speed * 0.25 + 0.5 * swell) + spoke.phase, 1)
            let spark = inner + (outer - inner) * along
            canvas.point(spark.x, spark.y, palette.core * (0.9 * (1 - along) * gain))
        }

        // The shell itself.
        for particle in scene.shell {
            let fold = folds(particle.dir)
            let d = turn(particle.dir * (1 + 0.075 * fold * (1 + 1.4 * swell)))
            let p = place(d)
            let crest = max(0, fold)
            let color = particle.phase < 0.18 ? palette.lime : particle.phase < 0.34 ? palette.cool : palette.shell
            let rim = powf(1 - min(1, abs(d.z)), 3)
            var shade = (0.13 + 0.22 * max(0, d.z) + 0.34 * crest * crest + 0.55 * rim) * gain
            if particle.phase > 0.97 { shade *= 2.6 }
            canvas.point(p.x, p.y, color * shade)
            if particle.phase > 0.988 { canvas.blob(p.x, p.y, 1.5 * px, palette.core * (0.55 * gain)) }
        }

        // Layered membranes: bundles of strands folded around the sphere.
        for (index, arc) in scene.arcs.prefix(7).enumerated() {
            let drift = t * palette.speed * (index % 2 == 0 ? 0.12 : -0.09)
            for strand in 0..<14 {
                let k = Float(strand) / 13
                let normal = unit(SIMD3(arc.u.y * arc.v.z - arc.u.z * arc.v.y, arc.u.z * arc.v.x - arc.u.x * arc.v.z,
                                        arc.u.x * arc.v.y - arc.u.y * arc.v.x))
                var previous = SIMD2<Float>.zero
                for step in 0...110 {
                    let angle = Float(step) / 110 * 2 * .pi + drift
                    let fan = (k - 0.5) * 0.34 * (0.35 + 0.65 * sin(angle * 2 + arc.phase + t * 0.4))
                    let around = unit(arc.u * cos(angle) + arc.v * sin(angle) + normal * fan)
                    let wobble = 1 + 0.05 * sin(3 * angle + arc.phase + t * 0.8 + k) + 0.09 * swell * sin(7 * angle - t * 3 + k * 2)
                    let d = turn(around * (arc.radius * wobble))
                    let p = place(d)
                    if step > 0 {
                        let rim = powf(1 - min(1, abs(d.z)), 2)
                        canvas.line(previous, p, (index % 3 == 0 ? palette.lime : palette.shell) * ((0.016 + 0.075 * rim) * gain))
                    }
                    previous = p
                }
            }
        }
        // The hot edge where the shell is seen side on.
        for ring in 0..<3 {
            var previous = SIMD2<Float>.zero
            for step in 0...240 {
                let a = Float(step) / 240 * 2 * .pi
                let wobble = 1 + 0.022 * sin(3 * a + t * (0.7 + Float(ring) * 0.3) + Float(ring) * 2)
                    + 0.012 * sin(7 * a - t * 1.3) + 0.05 * swell * sin(11 * a + t * 5 + Float(ring))
                let p = SIMD2(cx + cos(a) * radius * wobble, cy + sin(a) * radius * wobble)
                if step > 0 {
                    let flare = powf(max(0, cos(a - t * 0.35 - Float(ring) * 2.1)), 4)
                    let color = ring == 1 ? palette.core : palette.shell
                    canvas.line(previous, p, color * ((0.07 + 0.40 * flare) * gain))
                }
                previous = p
            }
        }

        // The web of fine triangles.
        let nodes = scene.mesh.map { turn($0 * (1 + 0.07 * folds($0) * (1 + swell))) }
        for (i, j) in scene.links {
            let depth = (nodes[i].z + nodes[j].z) / 2
            canvas.line(place(nodes[i]), place(nodes[j]), palette.shell * ((0.050 + 0.055 * max(0, depth)) * gain))
        }
        for (i, node) in nodes.enumerated() where i % 3 == 0 {
            let p = place(node)
            canvas.blob(p.x, p.y, 1.1 * px, palette.core * (0.20 + 0.25 * max(0, node.z)))
        }

        // Bright filaments sweeping around the surface.
        for (index, arc) in scene.arcs.enumerated() {
            var previous = SIMD2<Float>.zero
            let segments = 90
            let color = index % 6 == 0 ? palette.warm : index % 3 == 0 ? palette.core : palette.shell
            for step in 0...segments {
                let f = Float(step) / Float(segments)
                let angle = arc.start + arc.span * f + t * palette.speed * (index % 2 == 0 ? 0.25 : -0.18)
                let around = arc.u * cos(angle) + arc.v * sin(angle)
                let wobble = 1 + 0.055 * sin(5 * angle + arc.phase + t) + 0.10 * swell * sin(9 * angle - t * 4)
                let d = turn(around * (arc.radius * wobble))
                let p = place(d)
                if step > 0 {
                    let ends = sin(.pi * f)
                    let shade = ends * ends * (0.16 + 0.22 * max(0, d.z)) * gain
                    canvas.line(previous, p, color * shade)
                    canvas.line(previous + SIMD2(0, px), p + SIMD2(0, px), color * (shade * 0.4))
                }
                previous = p
            }
        }

        // The vertical axis and its knots of light.
        let knots: [(Float, Float)] = [(-1.02, 0.55), (-0.62, 0.85), (0.56, 0.75), (0.96, 0.45)]
        for strand in 0..<9 {
            let spread = (Float(strand) - 4) * 0.018
            let lean = sin(t * 0.8 + Float(strand)) * 0.012
            canvas.line(SIMD2(cx + (spread + lean) * radius, cy - 1.06 * radius),
                        SIMD2(cx - (spread - lean) * radius, cy + 1.02 * radius), palette.lime * (0.030 * gain))
        }
        for (at, size) in knots {
            let y = cy + (at + 0.015 * sin(t * 2 + at * 7)) * radius
            canvas.blob(cx, y, 7 * px * (0.7 + size), palette.lime * (0.34 * size * (1 + swell)))
            canvas.blob(cx, y, 2.6 * px, palette.core * (1.1 * size))
        }

        // Dust around the sphere, pushed outwards by the voice.
        for mote in scene.dust {
            let angle = mote.angle + t * (0.02 + 0.09 * mote.phase) * (mote.phase < 0.7 ? 1 : -1)
            let distance = mote.radius + 0.03 * sin(mote.phase * 6.28 + t * 1.4) + swell * 0.22 * mote.phase
            let x = cx + cos(angle) * distance * radius, y = cy + sin(angle) * distance * radius
            let near = max(0, 1.6 - distance)
            let twinkle = sin(t * 2.1 + mote.phase * 40)
            let color = mote.phase < 0.3 ? palette.lime : palette.shell
            canvas.point(x, y, color * ((0.10 + 0.55 * near + (twinkle > 0.9 ? 0.8 : 0)) * gain))
        }
        // Small squares floating just outside, like fragments of data.
        for (i, mote) in scene.dust.prefix(110).enumerated() {
            let angle = mote.angle + t * 0.05 * (i % 2 == 0 ? 1 : -1)
            let distance = 1.16 + 0.34 * mote.phase + 0.12 * swell
            let c = SIMD2(cx + cos(angle) * distance * radius, cy + sin(angle) * distance * radius)
            let s = (1.6 + 2.2 * fmodf(mote.phase * 7, 1)) * px
            let color = palette.shell * ((0.16 + 0.18 * max(0, sin(t + mote.phase * 20))) * gain)
            let corners = [c + SIMD2(-s, -s), c + SIMD2(s, -s), c + SIMD2(s, s), c + SIMD2(-s, s)]
            for k in 0..<4 { canvas.line(corners[k], corners[(k + 1) % 4], color) }
        }

        // Dotted orbits.
        for orbit in 0..<4 {
            let tilt = Float(orbit) * 0.79 + 0.35 + t * 0.03
            let flat = 0.30 + 0.12 * Float(orbit % 3)
            let size: Float = 1.17 + 0.07 * Float(orbit)
            for step in 0..<260 {
                let a = Float(step) / 260 * 2 * .pi
                let x = cos(a) * size, y = sin(a) * size * flat
                let p = SIMD2(cx + (x * cos(tilt) - y * sin(tilt)) * radius,
                              cy + (x * sin(tilt) + y * cos(tilt)) * radius)
                let lead = powf(max(0, cos(a - t * (0.5 + palette.speed) - Float(orbit) * 1.7)), 6)
                if step % 2 == 0 || lead > 0.5 { canvas.point(p.x, p.y, palette.shell * ((0.10 + 0.8 * lead) * gain)) }
            }
        }

        voiceWave(&canvas, request, palette, t: t, cx: cx, cy: cy, base: base, px: px, gain: gain)

        // Each loud syllable throws a ring outward.
        if swell > 0.2 {
            let out = radius * (1.06 + fmodf(t * 1.7, 1) * 0.45)
            let fade = (1 - fmodf(t * 1.7, 1)) * swell
            for step in 0..<720 {
                let a = Float(step) / 720 * 2 * .pi
                canvas.point(cx + cos(a) * out, cy + sin(a) * out, palette.core * (0.35 * fade))
            }
        }
        return canvas
    }

    /// Many fine lines that pinch at both ends and open out as you speak. Recent sound sits nearest the orb.
    private func voiceWave(_ canvas: inout Canvas, _ request: Request, _ palette: Palette, t: Float,
                           cx: Float, cy: Float, base: Float, px: Float, gain: Float) {
        let history = request.wave ?? []
        let span = min(base * 2.25, Float(canvas.width) * 0.47)
        let strands = 15, samples = 150
        func loudness(_ u: Float) -> Float {
            guard !history.isEmpty, !(request.reduced ?? false) else { return 0 }
            let age = abs(u) * 34
            var total: Float = 0, weights: Float = 0
            for offset in -6...6 {
                let at = min(Float(history.count - 1), max(0, age + Float(offset)))
                let low = Int(at), part = at - Float(low)
                let older = history[max(0, history.count - 2 - low)], newer = history[max(0, history.count - 1 - low)]
                let weight = exp(-Float(offset * offset) / 14)
                total += weight * (Float(newer) * (1 - part) + Float(older) * part)
                weights += weight
            }
            return powf(min(1, max(0, total / weights)), 0.6)
        }
        func bell(_ x: Float, _ middle: Float, _ spread: Float) -> Float { exp(-pow((x - middle) / spread, 2)) }
        for side in [Float(-1), 1] {
            for strand in 0..<strands {
                let k = Float(strand) / Float(strands - 1)
                var previous = SIMD2<Float>.zero
                for step in 0...samples {
                    let u = Float(step) / Float(samples) * 2 - 1
                    let reach = abs(u)
                    let pinch = min(1, (1 - reach) * 5)
                    let lobe = bell(reach, 0.56 + 0.10 * k * side + 0.03 * sin(t * 0.9 + k * 5), 0.17 + 0.07 * (1 - k))
                        + 0.35 * bell(reach, 0.20 + 0.18 * k, 0.12)
                    let open = 0.20 + 0.80 * loudness(u) + 0.35 * swell
                    let ripple = 1 + 0.14 * sin(u * 11 - t * 2.6 * (u < 0 ? -1 : 1) + k * 4)
                    let lift = base * 0.72 * open * (0.12 + 0.88 * k) * lobe * pinch * ripple
                    let p = SIMD2(cx + u * span, cy + side * lift)
                    if step > 0 {
                        // Faint where it passes through the sphere, clear in the open.
                        let clear = 0.22 + 0.78 * min(1, max(0, (reach * span / base - 0.55) * 1.8))
                        let color = strand == strands - 1 ? palette.warm : reach > 0.7 ? palette.cool : palette.core
                        let weight: Float = strand == strands - 1 ? 0.42 : 0.14 + 0.08 * k
                        canvas.line(previous, p, color * (weight * clear * min(1, gain) * min(1, (1 - reach) * 4)))
                    }
                    previous = p
                }
            }
        }
        // The dotted spine through the middle, and the sparks gathered at each tip.
        for step in 0..<64 {
            let u = Float(step) / 63 * 2 - 1
            if abs(u) * span < base * 0.5 { continue }
            let pulse = max(0, sin(abs(u) * 14 - t * 3))
            canvas.blob(cx + u * span, cy, (0.8 + 1.2 * pulse * pulse) * px, palette.core * (0.20 + 0.45 * loudness(u)))
        }
        for i in 0..<240 {
            let f = fmodf(Float(i) * 0.618 + t * 0.03, 1)
            let side: Float = i % 2 == 0 ? 1 : -1
            let x = cx + side * span * (1 - 0.22 * f * f)
            let y = cy + sin(Float(i) * 2.4 + t) * base * 0.10 * f
            canvas.point(x, y, (i % 5 == 0 ? palette.warm : palette.shell) * (0.55 * (1 - f)))
        }
    }

    func picture(_ request: Request) -> CGImage? {
        var canvas = render(request)
        bloom(&canvas)
        let width = canvas.width, height = canvas.height
        let base = min(Float(height) / 3.05, Float(width) / 3.8)
        let back = backdrop(width, height, base, Palette.named(request.state), request.state)
        var bytes = [UInt8](repeating: 255, count: width * height * 4)
        for index in 0..<(width * height) {
            let glow = canvas.light[index], under = back[index]
            var channel = RGB(1 - exp(-glow.x * 1.2), 1 - exp(-glow.y * 1.2), 1 - exp(-glow.z * 1.2))
            channel = under + (RGB(repeating: 1) - under) * channel
            // Dropping the two lowest bits hardly shows and makes the PNG much smaller.
            bytes[index * 4] = UInt8(min(255, channel.x * 255 + 0.5)) & 0xFC
            bytes[index * 4 + 1] = UInt8(min(255, channel.y * 255 + 0.5)) & 0xFC
            bytes[index * 4 + 2] = UInt8(min(255, channel.z * 255 + 0.5)) & 0xFC
        }
        guard let provider = CGDataProvider(data: Data(bytes) as CFData),
              let space = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
        return CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: width * 4,
                       space: space, bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue),
                       provider: provider, decode: nil, shouldInterpolate: true, intent: .defaultIntent)
    }

    /// Spill some of the light into its surroundings, at a tight and a wide radius.
    private func bloom(_ canvas: inout Canvas) {
        for (scale, strength) in [(3, Float(0.55)), (10, Float(0.45))] {
            let w = canvas.width / scale + 2, h = canvas.height / scale + 2
            var small = [RGB](repeating: .zero, count: w * h)
            let share = 1 / Float(scale * scale)
            for row in 0..<canvas.height {
                for column in 0..<canvas.width {
                    small[row / scale * w + column / scale] += canvas.light[row * canvas.width + column] * share
                }
            }
            for _ in 0..<2 {
                blur(&small, lines: h, length: w, across: 1, down: w)
                blur(&small, lines: w, length: h, across: w, down: 1)
            }
            for row in 0..<canvas.height {
                let fy = max(0, (Float(row) + 0.5) / Float(scale) - 0.5)
                let y = Int(fy), ty = fy - Float(y)
                for column in 0..<canvas.width {
                    let fx = max(0, (Float(column) + 0.5) / Float(scale) - 0.5)
                    let x = Int(fx), tx = fx - Float(x)
                    let top = small[y * w + x] * (1 - tx) + small[y * w + x + 1] * tx
                    let bottom = small[(y + 1) * w + x] * (1 - tx) + small[(y + 1) * w + x + 1] * tx
                    canvas.light[row * canvas.width + column] += (top * (1 - ty) + bottom * ty) * strength
                }
            }
        }
    }

    private func blur(_ pixels: inout [RGB], lines: Int, length: Int, across: Int, down: Int) {
        let reach = 2
        var line = [RGB](repeating: .zero, count: length)
        for n in 0..<lines {
            for i in 0..<length { line[i] = pixels[n * down + i * across] }
            var sum = RGB.zero
            for i in 0..<min(reach, length) { sum += line[i] }
            for i in 0..<length {
                if i + reach < length { sum += line[i + reach] }
                if i - reach - 1 >= 0 { sum -= line[i - reach - 1] }
                pixels[n * down + i * across] = sum / Float(2 * reach + 1)
            }
        }
    }
}

func png(_ image: CGImage) -> Data? {
    let data = NSMutableData()
    guard let target = CGImageDestinationCreateWithData(data, "public.png" as CFString, 1, nil) else { return nil }
    CGImageDestinationAddImage(target, image, nil)
    return CGImageDestinationFinalize(target) ? data as Data : nil
}

let renderer = Renderer()
let decoder = JSONDecoder()
while let line = readLine() {
    guard let request = try? decoder.decode(Request.self, from: Data(line.utf8)),
          (40...1600).contains(request.width), (40...1200).contains(request.height),
          let image = renderer.picture(request), let data = png(image) else {
        print("{}")
        fflush(stdout)
        continue
    }
    if let path = request.save { try? data.write(to: URL(fileURLWithPath: path)) }
    print("{\"frame\":\"\(data.base64EncodedString())\"}")
    fflush(stdout)
}
