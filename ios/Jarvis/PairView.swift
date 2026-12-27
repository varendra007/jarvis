// First run: point the camera at the code your Mac shows.
import SwiftUI

struct PairView<Camera: View>: View {
    var problem = ""
    @ViewBuilder var camera: Camera

    var body: some View {
        VStack(spacing: 22) {
            Text("J·A·R·V·I·S").mono(28, .bold).kerning(4).foregroundStyle(Color.core).glow(.mint, 10)
            Caption(text: "link to your Mac", color: .ash)
            ZStack {
                Orb(speed: 0.7).frame(width: 330, height: 330).opacity(0.45)
                camera.frame(width: 250, height: 250).clipped()
                TimelineView(.animation) { timeline in
                    let phase = timeline.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 2.4) / 2.4
                    Rectangle()
                        .fill(LinearGradient(colors: [.clear, .mint, .clear], startPoint: .leading,
                                             endPoint: .trailing))
                        .frame(width: 250, height: 2).glow(.mint, 8)
                        .offset(y: CGFloat(abs(phase * 2 - 1) * 236 - 118))
                }
                Brackets(length: 34).stroke(Color.mint, lineWidth: 2.5).glow(.mint, 8).frame(width: 262, height: 262)
            }
            .frame(height: 300)
            Panel(title: "On your Mac") {
                Text("In Jarvis, type").mono(12).foregroundStyle(Color.ash)
                Text("/phone pair app").mono(18, .bold).foregroundStyle(Color.mint).glow(.mint, 6)
                Text("then point this camera at the code it shows.").mono(12).foregroundStyle(Color.ash)
            }
            if !problem.isEmpty {
                Text(problem).mono(12).foregroundStyle(Color.amber).multilineTextAlignment(.center)
            }
            Spacer()
        }
        .padding(.horizontal, 20).padding(.top, 20)
        .background(Backdrop())
    }
}
