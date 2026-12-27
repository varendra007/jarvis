// The look: the Mac's glow colours, terminal type, and holographic panels. Greens and blues, amber for decisions.
import SwiftUI

extension Color {
    static let void = Color(red: 0.004, green: 0.027, blue: 0.033)
    static let mint = Color(red: 0.30, green: 1.0, blue: 0.62)
    static let teal2 = Color(red: 0.24, green: 0.95, blue: 0.84)
    static let azure = Color(red: 0.20, green: 0.66, blue: 1.0)
    static let lime = Color(red: 0.72, green: 1.0, blue: 0.30)
    static let core = Color(red: 0.82, green: 1.0, blue: 0.94)
    static let amber = Color(red: 1.0, green: 0.76, blue: 0.32)
    static let ash = Color(red: 0.45, green: 0.66, blue: 0.66)
}

func stateColor(_ state: String) -> Color {
    switch state {
    case "working": return .mint
    case "waiting": return .amber
    case "starting": return .azure
    case "offline": return .ash
    default: return .teal2
    }
}

extension View {
    func glow(_ color: Color, _ radius: CGFloat = 6) -> some View {
        shadow(color: color.opacity(0.75), radius: radius)
    }

    func mono(_ size: CGFloat, _ weight: Font.Weight = .regular) -> some View {
        font(.system(size: size, weight: weight, design: .monospaced))
    }
}

/// Short capital headings, spaced out.
struct Caption: View {
    let text: String
    var color = Color.teal2

    var body: some View {
        Text(text.uppercased()).mono(10, .semibold).kerning(2.4).foregroundStyle(color.opacity(0.85))
    }
}

/// Bright corners over a faint frame.
struct Brackets: Shape {
    var length: CGFloat = 14

    func path(in rect: CGRect) -> Path {
        var path = Path()
        for (x, y, dx, dy) in [(rect.minX, rect.minY, 1.0, 1.0), (rect.maxX, rect.minY, -1.0, 1.0),
                               (rect.minX, rect.maxY, 1.0, -1.0), (rect.maxX, rect.maxY, -1.0, -1.0)] {
            path.move(to: CGPoint(x: x, y: y + dy * length))
            path.addLine(to: CGPoint(x: x, y: y))
            path.addLine(to: CGPoint(x: x + dx * length, y: y))
        }
        return path
    }
}

struct Panel<Content: View>: View {
    let title: String
    var trailing = ""
    var color = Color.teal2
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Rectangle().fill(color).frame(width: 3, height: 10).glow(color, 4)
                Caption(text: title, color: color).lineLimit(1).layoutPriority(1)
                LinearGradient(colors: [color.opacity(0.5), .clear], startPoint: .leading, endPoint: .trailing)
                    .frame(height: 1)
                if !trailing.isEmpty { Caption(text: trailing, color: color) }
            }
            content
        }
        .padding(14)
        .background(LinearGradient(colors: [color.opacity(0.09), color.opacity(0.025)], startPoint: .top,
                                   endPoint: .bottom))
        .overlay(Rectangle().stroke(color.opacity(0.16), lineWidth: 1))
        .overlay(Brackets().stroke(color.opacity(0.9), lineWidth: 1.5).glow(color, 4))
    }
}

/// The dreamy dark behind everything: soft light in the middle, nothing at the edges.
struct Backdrop: View {
    var body: some View {
        ZStack {
            Color.void
            RadialGradient(colors: [Color(red: 0.02, green: 0.16, blue: 0.13).opacity(0.75), .clear],
                           center: UnitPoint(x: 0.42, y: 0.26), startRadius: 0, endRadius: 300)
            RadialGradient(colors: [Color(red: 0.01, green: 0.09, blue: 0.19).opacity(0.65), .clear],
                           center: UnitPoint(x: 0.68, y: 0.44), startRadius: 0, endRadius: 320)
        }
        .ignoresSafeArea()
    }
}
