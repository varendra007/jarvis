import Combine
import SwiftUI

@main
struct JarvisApp: App {
    var body: some Scene {
        WindowGroup {
            RootView().preferredColorScheme(.dark)
        }
    }
}

struct RootView: View {
    @State private var model: Model
    @State private var path: [Int]
    private let screen = Demo.screen
    private let pulse = Timer.publish(every: 1.0 / 20, on: .main, in: .common).autoconnect()

    init() {
        let screen = Demo.screen
        _model = State(initialValue: screen.map(Demo.model) ?? Model())
        _path = State(initialValue: screen == "agent" ? [2] : [])
    }

    var body: some View {
        // Until it is wired to the Mac, anything but a demo shows the pairing screen.
        if screen == nil || screen == "pair" {
            PairView { Color.black.opacity(0.35) }
        } else {
            NavigationStack(path: $path) {
                HomeView(model: model, actions: actions, path: $path)
                    .toolbar(.hidden, for: .navigationBar)
                    .navigationDestination(for: Int.self) { AgentView(model: model, actions: actions, id: $0) }
            }
            .tint(.mint)
            .onReceive(pulse) { _ in breathe() }
        }
    }

    private var actions: Actions {
        var actions = Actions()
        actions.talk = { _ in model.talk = model.talk == .listening ? .speaking : .listening }
        actions.start = { model.mac.starting = true }
        actions.answer = { request, _, _ in model.requests.removeAll { $0.id == request.id } }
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
