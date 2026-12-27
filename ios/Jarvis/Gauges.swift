// Radial gauges and thin bars.
import SwiftUI

struct Gauge2: View {
    let label: String
    let value: Int? // Percent.
    var text: String?
    var color = Color.teal2
    var size: CGFloat = 66

    var body: some View {
        VStack(spacing: 6) {
            ZStack {
                Circle().stroke(color.opacity(0.35), style: StrokeStyle(lineWidth: 3, dash: [1, 4]))
                    .padding(-5)
                Circle().stroke(color.opacity(0.14), lineWidth: 5)
                Circle().trim(from: 0, to: CGFloat(min(100, max(0, value ?? 0))) / 100)
                    // Begins a little early, so that the rounded start is not painted in the last colour.
                    .stroke(AngularGradient(colors: [.azure, color, .lime], center: .center,
                                            startAngle: .degrees(-12), endAngle: .degrees(348)),
                            style: StrokeStyle(lineWidth: 5, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                    .glow(color, 5)
                Text(text ?? value.map { "\($0)" } ?? "–")
                    .mono(size * 0.24, .semibold).foregroundStyle(Color.core)
            }
            .frame(width: size, height: size)
            Caption(text: label, color: color)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(label) \(value.map { "\($0) percent" } ?? "unknown")")
    }
}

struct Bar: View {
    let fraction: Double
    var color = Color.mint

    var body: some View {
        GeometryReader { space in
            ZStack(alignment: .leading) {
                Rectangle().fill(color.opacity(0.14))
                Rectangle()
                    .fill(LinearGradient(colors: [.azure, color], startPoint: .leading, endPoint: .trailing))
                    .frame(width: space.size.width * min(1, max(0, fraction)))
                    .glow(color, 4)
            }
        }
        .frame(height: 3)
    }
}

struct Stat: View {
    let label: String
    let value: String
    var color = Color.teal2

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Caption(text: label, color: color)
            Text(value).mono(19, .semibold).foregroundStyle(Color.core).glow(color, 5)
                .lineLimit(1).minimumScaleFactor(0.6)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10).padding(.vertical, 9)
        .background(color.opacity(0.06))
        .overlay(alignment: .leading) { Rectangle().fill(color.opacity(0.8)).frame(width: 2) }
    }
}
