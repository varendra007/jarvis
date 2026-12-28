// One agent: what it is on, how full its conversation is, what it uses, and what it is doing right now.
import SwiftUI

struct AgentView: View {
    let model: Model
    let actions: Actions
    let id: Int
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        Group {
            if let agent = model.agents.first(where: { $0.id == id }) {
                detail(agent)
            } else {
                VStack(spacing: 14) {
                    Text("This agent is no longer running.").mono(13).foregroundStyle(Color.core)
                    Button("Back") { dismiss() }.mono(13, .bold)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .background(Backdrop())
        .toolbar(.hidden, for: .navigationBar)
        .onAppear { actions.watch(id) }
        .onDisappear { actions.watch(nil) }
    }

    private func detail(_ agent: AgentInfo) -> some View {
        let color = stateColor(agent.state)
        let full = agent.limit > 0 ? Double(agent.context) / Double(agent.limit) : 0
        return ScrollView {
            VStack(spacing: 16) {
                header(agent, color)
                core(agent, color, full)
                UnsureCard(model: model, actions: actions)
                ForEach(model.requests.filter { $0.agent == agent.name }) { RequestCard(request: $0, model: model, actions: actions) }
                Panel(title: "Task") {
                    Text(agent.task.isEmpty ? "Nothing assigned." : agent.task).mono(12).foregroundStyle(Color.core)
                    Text(agent.folder).mono(11).foregroundStyle(Color.ash).lineLimit(1).truncationMode(.head)
                }
                usage(agent)
                activity(agent, color)
                conversation(agent)
            }
            .padding(.horizontal, 16).padding(.bottom, 16)
        }
        .scrollIndicators(.hidden)
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .bottom) { TalkButton(model: model, label: agent.name) { actions.talk(agent.id) } }
    }

    private func header(_ agent: AgentInfo, _ color: Color) -> some View {
        HStack(spacing: 12) {
            Button { dismiss() } label: {
                Image(systemName: "chevron.left").font(.system(size: 17, weight: .bold)).foregroundStyle(Color.teal2)
                    .frame(width: 36, height: 36).overlay(Brackets(length: 9).stroke(Color.teal2, lineWidth: 1.2))
            }
            .accessibilityLabel("Back")
            VStack(alignment: .leading, spacing: 2) {
                Text(agent.name.uppercased()).mono(22, .bold).kerning(4).foregroundStyle(Color.core).glow(color, 8)
                Caption(text: "\(agent.engine) · \(agent.workspace)", color: .ash)
            }
            Spacer()
            HStack(spacing: 6) {
                Circle().fill(color).frame(width: 7, height: 7).glow(color, 5)
                Caption(text: agent.state, color: color)
            }
        }
        .padding(.top, 6)
    }

    private func core(_ agent: AgentInfo, _ color: Color, _ full: Double) -> some View {
        VStack(spacing: 8) {
            ZStack {
                Orb(level: agent.state == "working" ? 0.12 : 0, tint: color,
                    speed: agent.state == "working" ? 2.6 : 0.7, dim: agent.state == "offline")
                    .frame(width: 212, height: 212)
                Circle().stroke(Color.teal2.opacity(0.16), lineWidth: 9).frame(width: 216, height: 216)
                Circle().trim(from: 0, to: min(1, full))
                    .stroke(AngularGradient(colors: [.azure, .mint, .lime], center: .center),
                            style: StrokeStyle(lineWidth: 9, dash: [5, 3]))
                    .rotationEffect(.degrees(-90)).glow(.mint, 6)
                    .frame(width: 216, height: 216)
            }
            .frame(height: 236)
            Text("\(Int(full * 100))%").mono(26, .bold).foregroundStyle(Color.core).glow(.mint, 8)
            Caption(text: "context \(short(agent.context)) of \(short(agent.limit))")
            Text(agent.doing ?? (agent.state == "ready" ? "Waiting for work" : ""))
                .mono(13).foregroundStyle(color).glow(color, 4).multilineTextAlignment(.center)
            if let elapsed = agent.elapsed {
                Text(agent.usual.map { "\(clock(elapsed)) in · usually \(clock($0))" } ?? "\(clock(elapsed)) in")
                    .mono(11).foregroundStyle(Color.ash)
            }
        }
    }

    private func usage(_ agent: AgentInfo) -> some View {
        Panel(title: "Utilization", trailing: "this run", color: .azure) {
            HStack(spacing: 8) {
                Stat(label: "new", value: short(agent.fresh), color: .azure)
                Stat(label: "cached", value: short(agent.cached), color: .azure)
                Stat(label: "out", value: short(agent.output), color: .azure)
            }
            HStack(spacing: 8) {
                Stat(label: "cpu", value: "\(agent.cpu)%", color: .mint)
                Stat(label: "memory", value: agent.memory >= 1024
                        ? String(format: "%.1f GB", Double(agent.memory) / 1024) : "\(agent.memory) MB", color: .mint)
                Stat(label: "compacted", value: "\(agent.compactions)×", color: .mint)
            }
        }
    }

    @ViewBuilder private func activity(_ agent: AgentInfo, _ color: Color) -> some View {
        let lines = Array((agent.activity ?? []).suffix(8).enumerated())
        if !lines.isEmpty {
            Panel(title: "Live activity", color: color) {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(lines, id: \.offset) { index, line in
                        let newest = index == lines.count - 1
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Text(newest ? "▶" : "·").mono(10).foregroundStyle(color)
                            Text(line).mono(11).foregroundStyle(newest ? Color.core : Color.teal2)
                                .lineLimit(2)
                        }
                        .opacity(0.35 + 0.65 * Double(index + 1) / Double(lines.count))
                    }
                }
            }
        }
    }

    @ViewBuilder private func conversation(_ agent: AgentInfo) -> some View {
        let notes = Array((agent.notes ?? []).suffix(6).enumerated())
        if !notes.isEmpty {
            Panel(title: "Conversation") {
                ForEach(notes, id: \.offset) { _, note in
                    VStack(alignment: .leading, spacing: 3) {
                        Caption(text: note.role, color: note.role == "You" ? .azure : .mint)
                        Text(note.text).mono(12).foregroundStyle(Color.core.opacity(0.92))
                    }
                }
            }
        }
    }
}
