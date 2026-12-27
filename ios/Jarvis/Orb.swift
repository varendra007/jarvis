// The particle sphere at the centre: a bright rim, filaments, spokes and, with a voice, a pinched waveform.
import SwiftUI

private struct Dot {
    let x, y, z, seed: Double
}

private let dots: [Dot] = {
    var generator = SystemSeeded(seed: 7)
    let count = 1500
    return (0..<count).map { index in
        let y = 1 - 2 * (Double(index) + 0.5) / Double(count)
        let ring = (1 - y * y).squareRoot()
        let angle = Double(index) * .pi * (3 - 5.0.squareRoot())
        // Most sit on the shell; some drift inside, which gives it depth.
        let depth = Double.random(in: 0...1, using: &generator) < 0.8
            ? Double.random(in: 0.95...1.03, using: &generator) : Double.random(in: 0.35...0.92, using: &generator)
        return Dot(x: cos(angle) * ring * depth, y: y * depth, z: sin(angle) * ring * depth,
                   seed: Double.random(in: 0...1, using: &generator))
    }
}()

/// The same sphere every launch.
private struct SystemSeeded: RandomNumberGenerator {
    var state: UInt64
    init(seed: UInt64) { state = seed }
    mutating func next() -> UInt64 {
        state = state &* 6364136223846793005 &+ 1442695040888963407
        return state ^ (state >> 29)
    }
}

struct Orb: View {
    var level = 0.0
    var tint = Color.mint
    var speed = 1.0
    var dim = false
    var wave = false

    var body: some View {
        TimelineView(.animation) { timeline in
            Canvas { context, size in
                draw(&context, size, timeline.date.timeIntervalSinceReferenceDate)
            }
        }
        .opacity(dim ? 0.3 : 1)
        .accessibilityHidden(true)
    }

    private func draw(_ context: inout GraphicsContext, _ size: CGSize, _ time: Double) {
        let center = CGPoint(x: size.width / 2, y: size.height / 2)
        let beat = 1 + level * 0.16 + sin(time * 1.6) * 0.012
        let radius = min(size.width, size.height) * 0.31 * beat // Leaves room for the outer ring at full voice.
        context.blendMode = .plusLighter

        // The soft heart.
        let halo = Path(ellipseIn: CGRect(x: center.x - radius * 1.25, y: center.y - radius * 1.25,
                                          width: radius * 2.5, height: radius * 2.5))
        context.fill(halo, with: .radialGradient(
            Gradient(stops: [.init(color: tint.opacity(0.30 + level * 0.25), location: 0),
                             .init(color: tint.opacity(0.06), location: 0.55),
                             .init(color: .azure.opacity(0.10), location: 0.76),
                             .init(color: .clear, location: 1)]),
            center: center, startRadius: 0, endRadius: radius * 1.25))

        // Particles, gathered into a few paths by how bright they are.
        let turn = time * 0.22 * speed
        let tilt = 0.38
        var layers = [Path](repeating: Path(), count: 4)
        for dot in dots {
            let shiver = 1 + sin(time * 3 + dot.seed * 40) * (0.008 + level * 0.06 * dot.seed)
            let x = dot.x * cos(turn) + dot.z * sin(turn)
            let z0 = dot.z * cos(turn) - dot.x * sin(turn)
            let y = dot.y * cos(tilt) - z0 * sin(tilt)
            let z = dot.y * sin(tilt) + z0 * cos(tilt)
            let flat = (x * x + y * y).squareRoot()
            let layer = flat > 0.9 ? 3 : z > 0.45 ? 2 : z > -0.2 ? 1 : 0
            let dotSize = (0.7 + dot.seed * 1.2 + max(0, z) * 0.9) * (flat > 0.9 ? 1.15 : 1)
            let point = CGPoint(x: center.x + x * radius * shiver, y: center.y + y * radius * shiver)
            layers[layer].addEllipse(in: CGRect(x: point.x - dotSize / 2, y: point.y - dotSize / 2,
                                                width: dotSize, height: dotSize))
        }
        context.fill(layers[0], with: .color(.azure.opacity(0.35)))
        context.fill(layers[1], with: .color(.teal2.opacity(0.55)))
        context.fill(layers[2], with: .color(tint.opacity(0.95)))
        context.fill(layers[3], with: .color(.core.opacity(0.85)))

        // Filaments: tilted loops drifting around the shell.
        for index in 0..<5 {
            let phase = Double(index) * 1.257
            var loop = Path()
            for step in 0...90 {
                let a = Double(step) / 90 * 2 * .pi
                let wobble = 1 + 0.05 * sin(a * 5 + time * 1.4 + phase) + level * 0.07 * sin(a * 9 - time * 6)
                let lean = sin(time * 0.17 * speed + phase)
                let point = CGPoint(x: center.x + cos(a) * radius * wobble * 0.98,
                                    y: center.y + sin(a) * radius * wobble * lean * 0.9)
                if step == 0 { loop.move(to: point) } else { loop.addLine(to: point) }
            }
            context.drawLayer { layer in
                layer.translateBy(x: center.x, y: center.y)
                layer.rotate(by: .radians(phase + time * 0.05))
                layer.translateBy(x: -center.x, y: -center.y)
                layer.stroke(loop, with: .color((index % 2 == 0 ? tint : .azure).opacity(0.28)), lineWidth: 0.8)
            }
        }

        // Spokes and two rings of ticks, turning against each other.
        var spokes = Path()
        for index in 0..<72 {
            let a = Double(index) / 72 * 2 * .pi + time * 0.04
            let length = 0.05 + 0.10 * pow(abs(sin(Double(index) * 2.7 + time * 0.9)), 3) + level * 0.18
                * abs(sin(Double(index) * 1.3 + time * 7))
            spokes.move(to: CGPoint(x: center.x + cos(a) * radius * 1.07, y: center.y + sin(a) * radius * 1.07))
            spokes.addLine(to: CGPoint(x: center.x + cos(a) * radius * (1.07 + length),
                                       y: center.y + sin(a) * radius * (1.07 + length)))
        }
        context.stroke(spokes, with: .color(tint.opacity(0.45)), lineWidth: 1)
        for (distance, pace, dash, color) in [(1.25, 0.10, [1.0, 7.0], Color.teal2),
                                              (1.33, -0.16, [46.0, 30.0, 4.0, 30.0], Color.azure)] {
            var arc = Path()
            arc.addArc(center: .zero, radius: radius * distance, startAngle: .zero, endAngle: .radians(2 * .pi),
                       clockwise: false)
            context.drawLayer { layer in
                layer.translateBy(x: center.x, y: center.y)
                layer.rotate(by: .radians(time * pace * speed))
                layer.stroke(arc, with: .color(color.opacity(0.5)),
                             style: StrokeStyle(lineWidth: 1, dash: dash.map { CGFloat($0) }))
            }
        }

        if wave { drawWave(&context, center, radius, time) }
    }

    /// Many fine lines, pinched at both ends.
    private func drawWave(_ context: inout GraphicsContext, _ center: CGPoint, _ radius: CGFloat, _ time: Double) {
        for line in 0..<9 {
            var path = Path()
            let offset = Double(line) - 4
            for step in 0...80 {
                let u = Double(step) / 80
                let pinch = pow(sin(u * .pi), 2)
                let height = radius * (0.06 + level * 0.42) * pinch
                    * sin(u * 14 + time * 7 + offset * 0.55) * (1 - abs(offset) * 0.14)
                let point = CGPoint(x: center.x + (u - 0.5) * radius * 2.5, y: center.y + height + offset * pinch * 1.6)
                if step == 0 { path.move(to: point) } else { path.addLine(to: point) }
            }
            context.stroke(path, with: .color((line == 4 ? Color.core : .lime).opacity(line == 4 ? 0.95 : 0.35)),
                           lineWidth: line == 4 ? 1.4 : 0.7)
        }
    }
}
