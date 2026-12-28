import Combine
import SwiftUI

@main
struct JarvisApp: App {
    var body: some Scene {
        WindowGroup {
            Group {
                if let screen = Demo.screen {
                    DemoView(screen: screen)
                } else {
                    LiveView()
                }
            }
            .preferredColorScheme(.dark)
        }
    }
}

/// Home and the agent screens above it.
struct Screens: View {
    let model: Model
    let actions: Actions
    @Binding var path: [Int]

    var body: some View {
        NavigationStack(path: $path) {
            HomeView(model: model, actions: actions, path: $path)
                .toolbar(.hidden, for: .navigationBar)
                .navigationDestination(for: Int.self) { AgentView(model: model, actions: actions, id: $0) }
        }
        .tint(.mint)
    }
}

struct LiveView: View {
    @State private var live = Live()
    @State private var path: [Int] = []
    @Environment(\.scenePhase) private var phase

    var body: some View {
        ZStack {
            if live.model.link == .unpaired {
                PairView(problem: live.model.notice) { Scanner { live.scanned($0) } }
            } else {
                Screens(model: live.model, actions: live.actions, path: $path)
            }
            // iOS keeps a picture of an app it puts away; this is what it gets.
            if phase != .active {
                ZStack {
                    Backdrop()
                    Text("J·A·R·V·I·S").mono(28, .bold).kerning(4).foregroundStyle(Color.core).glow(.mint, 10)
                }
            }
        }
        .onAppear { live.appear() }
        .onChange(of: phase) { _, now in
            if now == .background {
                path = []
                live.leave()
            } else if now == .active {
                live.appear()
            }
        }
    }
}

struct DemoView: View {
    let screen: String
    @State private var model: Model
    @State private var path: [Int]
    private let pulse = Timer.publish(every: 1.0 / 20, on: .main, in: .common).autoconnect()

    init(screen: String) {
        self.screen = screen
        _model = State(initialValue: Demo.model(screen))
        _path = State(initialValue: screen == "agent" ? [2] : [])
    }

    var body: some View {
        if screen == "pair" {
            PairView { Color.black.opacity(0.35) }
        } else {
            Screens(model: model, actions: actions, path: $path)
                .onReceive(pulse) { _ in breathe() }
        }
    }

    private var actions: Actions {
        var actions = Actions()
        actions.talk = { _ in model.talk = model.talk == .listening ? .speaking : .listening }
        actions.start = { model.mac.starting = true }
        actions.answer = { request, _, _ in model.requests.removeAll { $0.id == request.id } }
        actions.reply = { request, _, _ in model.requests.removeAll { $0.id == request.id } }
        return actions
    }

    /// Stands in for a voice in the demo.
    private func breathe() {
        guard model.talk == .listening || model.talk == .speaking else {
            model.level = 0
            return
        }
        let time = Date().timeIntervalSinceReferenceDate
        model.level = max(0, 0.45 + 0.35 * sin(time * 9) * sin(time * 2.3) + Double.random(in: -0.12...0.12))
    }
}
