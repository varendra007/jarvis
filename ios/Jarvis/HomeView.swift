// Home: the sphere with your agents around it, what is waiting for you, and the Mac.
import SwiftUI

struct HomeView: View {
    let model: Model
    let actions: Actions
    @Binding var path: [Int]

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                header
                hero
                if model.running {
                    spoken
                    UnsureCard(model: model, actions: actions)
                    ForEach(model.requests) { RequestCard(request: $0, model: model, actions: actions) }
                    if !model.requests.isEmpty, !model.later.isEmpty {
                        Caption(text: "then \(model.later.joined(separator: ", "))", color: .amber)
                    }
                    agents
                } else {
                    offline
                }
                system
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 16)
        }
        .scrollIndicators(.hidden)
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .bottom) {
            if model.running { TalkButton(model: model, label: "Jarvis") { actions.talk(nil) } }
        }
        .background(Backdrop())
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 3) {
                Text("J·A·R·V·I·S").mono(22, .bold).kerning(3).foregroundStyle(Color.core).glow(.mint, 8)
                Caption(text: model.mode.isEmpty ? model.macName : "\(model.macName) · \(model.mode) mode", color: .ash)
            }
            Spacer()
            HStack(spacing: 6) {
                Circle().fill(linkColor).frame(width: 7, height: 7).glow(linkColor, 5)
                Caption(text: linkWord, color: linkColor)
            }
            .contentShape(Rectangle())
            .contextMenu { Button("Forget this Mac", role: .destructive) { actions.forget() } }
        }
        .padding(.top, 6)
    }

    private var linkColor: Color { model.link == .online ? .mint : model.link == .connecting ? .azure : .ash }

    private var linkWord: String {
        switch model.link {
        case .online: return "linked"
        case .connecting: return "linking"
        default: return "no link"
        }
    }

    private var hero: some View {
        GeometryReader { space in
            let center = CGPoint(x: space.size.width / 2, y: space.size.height / 2)
            ZStack {
                Orb(level: model.level, tint: model.requests.isEmpty ? .mint : .amber,
                    speed: model.jarvis?.state == "working" ? 2.2 : 1, dim: !model.running,
                    wave: model.talk == .listening || model.talk == .speaking)
                    .frame(width: 350, height: 350)
                    .position(center)
                if model.running {
                    orbit(center, space.size)
                    VStack(spacing: 2) {
                        Text(word).mono(11, .bold).kerning(3).foregroundStyle(Color.core).glow(.mint, 8)
                    }
                    .position(x: center.x, y: center.y + (model.talk == .idle ? 0 : 58))
                }
            }
        }
        .frame(height: 340)
    }

    private var word: String {
        switch model.talk {
        case .listening: return "LISTENING"
        case .thinking: return "SENDING"
        case .speaking: return "SPEAKING"
        case .idle: return model.requests.isEmpty ? (model.jarvis?.state == "working" ? "WORKING" : "ONLINE")
            : "DECIDE"
        }
    }

    /// The agents sit around the sphere, joined to it by a thread of light.
    private func orbit(_ center: CGPoint, _ size: CGSize) -> some View {
        let places: [(Double, Double)] = [(-0.36, -0.37), (0.36, -0.33), (-0.36, 0.35), (0.36, 0.39),
                                          (0, -0.45), (0, 0.45)]
        let shown = Array(model.others.prefix(places.count).enumerated())
        return ZStack {
            Canvas { context, _ in
                for (index, agent) in shown {
                    var line = Path()
                    let end = CGPoint(x: center.x + places[index].0 * size.width,
                                      y: center.y + places[index].1 * size.height)
                    line.move(to: CGPoint(x: center.x + (end.x - center.x) * 0.45,
                                          y: center.y + (end.y - center.y) * 0.45))
                    line.addLine(to: end)
                    context.stroke(line, with: .color(stateColor(agent.state).opacity(0.55)),
                                   style: StrokeStyle(lineWidth: 1, dash: [2, 4]))
                }
            }
            ForEach(shown, id: \.element.id) { index, agent in
                Button { path.append(agent.id) } label: { AgentNode(agent: agent) }
                    .buttonStyle(.plain)
                    .position(x: center.x + places[index].0 * size.width,
                              y: center.y + places[index].1 * size.height)
            }
        }
    }

    @ViewBuilder private var spoken: some View {
        if !model.said.isEmpty || !model.heard.isEmpty {
            VStack(spacing: 6) {
                if !model.heard.isEmpty {
                    Text("› \(model.heard)").mono(12).foregroundStyle(Color.azure)
                }
                if !model.said.isEmpty {
                    Text(model.said).mono(13).foregroundStyle(Color.core).glow(.mint, 4)
                }
            }
            .multilineTextAlignment(.center)
            .frame(maxWidth: .infinity)
        }
    }

    private var agents: some View {
        Panel(title: "Agents", trailing: "\(model.others.filter { $0.state == "working" }.count) active") {
            if model.others.isEmpty {
                Text("No agents are running. Ask Jarvis to start one.").mono(12).foregroundStyle(Color.ash)
            }
            ForEach(model.others) { agent in
                Button { path.append(agent.id) } label: { AgentRow(agent: agent) }.buttonStyle(.plain)
            }
        }
    }

    private var offline: some View {
        VStack(spacing: 14) {
            Text(headline).mono(14, .semibold).foregroundStyle(Color.core).multilineTextAlignment(.center)
            if model.link == .online && model.mac.running {
                Text("If this stays, quit Jarvis on the Mac and start it again.")
                    .mono(12).foregroundStyle(Color.ash).multilineTextAlignment(.center)
            } else if model.link == .online {
                Button(action: actions.start) {
                    Label(model.mac.starting == true ? "STARTING…" : "START JARVIS", systemImage: "power")
                        .mono(14, .bold).kerning(2)
                        .padding(.horizontal, 26).padding(.vertical, 14)
                        .foregroundStyle(Color.void)
                        .background(Color.mint)
                        .clipShape(Capsule())
                        .glow(.mint, 14)
                }
                .disabled(model.mac.starting == true)
            } else {
                Text("It has to be on and awake. Away from home, turn on Tailscale on both.")
                    .mono(12).foregroundStyle(Color.ash).multilineTextAlignment(.center)
            }
            if let problem = model.mac.problem, !problem.isEmpty {
                Text(problem).mono(12).foregroundStyle(Color.amber).multilineTextAlignment(.center)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 6)
    }

    private var headline: String {
        if model.link == .connecting { return "Reaching your Mac…" }
        if model.link != .online { return "Cannot reach your Mac" }
        return model.mac.running ? "Waiting for Jarvis to answer" : "Jarvis is not running on your Mac"
    }

    @ViewBuilder private var system: some View {
        if model.link == .online {
            Panel(title: "Mac", trailing: model.mac.disk_free_gb.map { "\($0) GB free" } ?? "", color: .azure) {
                HStack {
                    Gauge2(label: "CPU", value: model.mac.cpu, color: .azure)
                    Spacer()
                    Gauge2(label: "Memory", value: model.mac.memory, color: .azure)
                    Spacer()
                    Gauge2(label: model.mac.charging == true ? "Charging" : "Battery", value: model.mac.battery,
                           color: .mint)
                    Spacer()
                    Gauge2(label: "Disk", value: model.mac.disk, color: .azure)
                }
                .padding(.top, 4)
            }
        }
    }
}

struct AgentNode: View {
    let agent: AgentInfo

    var body: some View {
        let color = stateColor(agent.state)
        VStack(spacing: 4) {
            ZStack {
                TimelineView(.animation) { timeline in
                    Circle().trim(from: 0, to: 0.7)
                        .stroke(color, style: StrokeStyle(lineWidth: 1.4, lineCap: .round))
                        .rotationEffect(.degrees(timeline.date.timeIntervalSinceReferenceDate
                                                 * (agent.state == "working" ? 140 : 20)))
                }
                .frame(width: 36, height: 36)
                Circle().fill(color).frame(width: 12, height: 12).glow(color, 10)
            }
            Text(agent.name.uppercased()).mono(10, .bold).kerning(1.5).foregroundStyle(Color.core).glow(color, 6)
        }
        .frame(width: 74, height: 62)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(agent.name), \(agent.state)")
    }
}

struct AgentRow: View {
    let agent: AgentInfo

    var body: some View {
        let color = stateColor(agent.state)
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(agent.name).mono(14, .bold).foregroundStyle(Color.core)
                Text(agent.workspace).mono(11).foregroundStyle(Color.ash).lineLimit(1)
                Spacer()
                if let elapsed = agent.elapsed { Text(clock(elapsed)).mono(12).foregroundStyle(color) }
                Caption(text: agent.state, color: color)
                Image(systemName: "chevron.right").font(.system(size: 10, weight: .bold)).foregroundStyle(color)
            }
            Text(agent.doing ?? agent.task).mono(11).foregroundStyle(Color.teal2.opacity(0.85)).lineLimit(1)
            if let elapsed = agent.elapsed, let usual = agent.usual, usual > 0 {
                Bar(fraction: Double(elapsed) / Double(usual), color: color)
            }
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
    }
}

/// Something is waiting on you.
struct RequestCard: View {
    let request: WaitingRequest
    let model: Model
    let actions: Actions

    private var key: String { "\(request.id) \(request.title)" }
    private var draft: Draft { model.draft.key == key ? model.draft : Draft(key: key) }
    private var words: String { draft.text.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        Panel(title: request.kind == "question" ? "\(request.agent) asks" : "\(request.agent) needs a decision",
              color: .amber) {
            Text(request.title).mono(14, .semibold).foregroundStyle(Color.core)
            if !request.details.isEmpty {
                Text(request.details).mono(11).foregroundStyle(Color.amber.opacity(0.85)).lineLimit(5)
            }
            if request.kind == "question" {
                question
            } else {
                if let warning = request.warning, !warning.isEmpty {
                    Label(warning, systemImage: "exclamationmark.triangle.fill")
                        .mono(11).foregroundStyle(Color.amber)
                }
                HStack(spacing: 10) {
                    button("Decline", filled: false) { actions.answer(request, false, nil) }
                    if !request.mac_only {
                        button("Allow", filled: true) { actions.answer(request, true, nil) }
                    }
                }
                if request.mac_only {
                    Label("This one can only be declined", systemImage: "lock.fill")
                        .mono(11).foregroundStyle(Color.amber)
                }
            }
        }
    }

    /// Tap a choice, write your own answer or another instruction, or both.
    @ViewBuilder private var question: some View {
        let own = request.custom == true
        ForEach(request.options, id: \.self) { option in
            let picked = draft.picked.contains(option)
            button(option, filled: picked) {
                if !own {
                    actions.answer(request, nil, option)
                } else if request.multi == true {
                    var next = draft
                    if next.picked.remove(option) == nil { next.picked.insert(option) }
                    model.draft = next
                } else {
                    actions.reply(request, [option], words)
                }
            }
            .accessibilityAddTraits(picked ? .isSelected : [])
        }
        if own {
            TextField(request.options.isEmpty ? "Your answer" : "Or answer in your own words",
                      text: Binding(get: { draft.text }, set: { var next = draft; next.text = $0; model.draft = next }),
                      axis: .vertical)
                .lineLimit(2...6)
                .mono(14).foregroundStyle(Color.core).tint(Color.amber)
                .padding(10)
                .background(Color.amber.opacity(0.05))
                .overlay(Rectangle().stroke(Color.amber.opacity(0.45), lineWidth: 1))
            button("Send", filled: true) {
                let picked = request.options.filter { draft.picked.contains($0) }
                if !picked.isEmpty || !words.isEmpty { actions.reply(request, picked, words) }
            }
        }
    }

    private func button(_ title: String, filled: Bool, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title.uppercased()).mono(12, .bold).kerning(2)
                .frame(maxWidth: .infinity).padding(.vertical, 11)
                .foregroundStyle(filled ? Color.void : Color.amber)
                .background(filled ? Color.amber : Color.amber.opacity(0.08))
                .overlay(Rectangle().stroke(Color.amber.opacity(0.7), lineWidth: 1))
        }
        .buttonStyle(.plain)
    }
}

struct UnsureCard: View {
    let model: Model
    let actions: Actions

    var body: some View {
        if let unsure = model.unsure {
            Panel(title: "Did I hear that right?", color: .azure) {
                Text(unsure.text).mono(14, .semibold).foregroundStyle(Color.core)
                HStack(spacing: 10) {
                    button("No, drop it", filled: false) { actions.confirm(false) }
                    button("Yes, send", filled: true) { actions.confirm(true) }
                }
            }
        }
    }

    private func button(_ title: String, filled: Bool, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title.uppercased()).mono(12, .bold).kerning(1)
                .frame(maxWidth: .infinity).padding(.vertical, 11)
                .foregroundStyle(filled ? Color.void : Color.azure)
                .background(filled ? Color.azure : Color.azure.opacity(0.08))
                .overlay(Rectangle().stroke(Color.azure.opacity(0.7), lineWidth: 1))
        }
        .buttonStyle(.plain)
    }
}

/// Tap to talk, tap again to send. The microphone is off the rest of the time.
struct TalkButton: View {
    let model: Model
    let label: String
    let tap: () -> Void

    var body: some View {
        let live = model.talk == .listening
        let color: Color = live ? .lime : .mint
        VStack(spacing: 6) {
            if !model.notice.isEmpty {
                Text(model.notice).mono(12).foregroundStyle(Color.amber).multilineTextAlignment(.center)
                    .padding(.horizontal, 20)
            }
            Button(action: tap) {
                ZStack {
                    TimelineView(.animation) { timeline in
                        Circle()
                            .stroke(color.opacity(0.8), style: StrokeStyle(lineWidth: 1.5, dash: [3, 6]))
                            .rotationEffect(.degrees(timeline.date.timeIntervalSinceReferenceDate
                                                     * (live ? 90 : 18)))
                    }
                    .frame(width: 84, height: 84)
                    Circle().fill(color.opacity(live ? 0.9 : 0.16))
                        .overlay(Circle().stroke(color, lineWidth: 1.5))
                        .frame(width: 66 + (live ? model.level * 16 : 0), height: 66 + (live ? model.level * 16 : 0))
                        .glow(color, live ? 22 : 12)
                    Image(systemName: live ? "arrow.up" : "mic.fill")
                        .font(.system(size: 24, weight: .bold))
                        .foregroundStyle(live ? Color.void : Color.core)
                }
                .frame(width: 88, height: 88)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(live ? "Send" : "Talk to \(label)")
            Caption(text: live ? "tap to send" : model.talk == .thinking ? "sending to your mac" : "tap to talk to \(label)",
                    color: color)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 8).padding(.bottom, 4)
        .background(LinearGradient(stops: [.init(color: .clear, location: 0),
                                           .init(color: .void.opacity(0.95), location: 0.35),
                                           .init(color: .void, location: 1)], startPoint: .top, endPoint: .bottom))
    }
}
