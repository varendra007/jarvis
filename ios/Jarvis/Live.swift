// The real thing: connects to the Mac while the app is open, shows what it says and sends what you say.
import Foundation
import Network
import UIKit

private struct State: Decodable {
    var mode: String
    var agents: [AgentInfo]
    var requests: [WaitingRequest]
    var later: [String]?
}

private func decode<T: Decodable>(_ type: T.Type, _ message: [String: Any]) -> T? {
    guard let data = try? JSONSerialization.data(withJSONObject: message) else { return nil }
    return try? JSONDecoder().decode(type, from: data)
}

@MainActor
final class Live {
    let model = Model()
    private var pairing: Pairing?
    private var channel: Channel?
    private var attempt = 0
    private var open = false // The app is on screen.
    private var retry: Timer?
    private var meter: Timer?
    private var heardAt = Date()
    private var noticeAt = Date.distantPast
    private var watching: Int?
    private var asking = false // For the microphone.
    private var saidFromArguments = false
    private let recorder = Recorder()
    private let speaker = Speaker()

    init() {
        pairing = Keychain.load()
#if DEBUG && targetEnvironment(simulator)
        // The simulator has no camera to scan with; ./setup-phone hands it the pairing instead.
        // Kept in the preferences: an unsigned Simulator build has no Keychain.
        let defaults = UserDefaults.standard
        if let text = ProcessInfo.processInfo.environment["JARVIS_PAIRING"] { defaults.set(text, forKey: "pairing") }
        if let text = defaults.string(forKey: "pairing"), let given = Pairing.read(text) { pairing = given }
#endif
        model.link = pairing == nil ? .unpaired : .offline
        model.macName = pairing?.name ?? "Mac"
        speaker.spoken = { [weak self] number, ended in
            MainActor.assumeIsolated {
                var message: [String: Any] = ["type": "spoken", "id": number]
                if ended { message["ended"] = true } // A yes by voice needs the question to have been heard.
                self?.send(message)
            }
        }
        speaker.finished = { [weak self] in
            MainActor.assumeIsolated {
                if self?.model.talk == .speaking { self?.model.talk = .idle }
            }
        }
    }

    // MARK: Connection

    func appear() {
        open = true
        connect()
        meter?.invalidate()
        meter = Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
    }

    /// Nothing runs and nothing is kept once the app is put away.
    func leave() {
        open = false
        retry?.invalidate()
        meter?.invalidate()
        recorder.cancel()
        speaker.stop()
        channel?.close()
        channel = nil
        attempt = 0 // Next time, the local address is tried first again.
        clear()
        model.link = pairing == nil ? .unpaired : .offline
    }

    private func clear() {
        model.mac = MacInfo()
        model.agents = []
        model.requests = []
        model.later = []
        model.talk = .idle
        model.level = 0
        model.said = ""
        model.heard = ""
        model.unsure = nil
    }

    private func connect() {
        retry?.invalidate()
        guard open, channel == nil, let pairing = pairing, let secret = pairing.secret,
              let port = NWEndpoint.Port(rawValue: pairing.port) else { return }
        // The Mac's name on this network first, which needs nothing else; then the address for when you are away.
        let hosts = pairing.hosts.sorted { $0.hasSuffix(".local") && !$1.hasSuffix(".local") }
        let host = hosts[attempt % hosts.count]
        let channel = Channel(NWConnection(host: NWEndpoint.Host(host), port: port,
                                           using: Link.parameters(key: secret)))
        self.channel = channel
        model.link = .connecting
        heardAt = Date()
        channel.onReady = { [weak self] in
            MainActor.assumeIsolated {
                guard let self = self else { return }
                self.model.link = .online
                self.heardAt = Date()
                if let watching = self.watching { self.send(["type": "watch", "agent": watching]) }
            }
        }
        channel.onMessage = { [weak self] message in
            MainActor.assumeIsolated { self?.received(message) }
        }
        channel.onClose = { [weak self, weak channel] in
            MainActor.assumeIsolated {
                guard let self = self, self.channel === channel else { return }
                self.channel = nil
                self.attempt += 1
                self.recorder.cancel()
                self.speaker.stop() // What the Mac was saying here, it now says itself.
                self.clear()
                self.model.link = .offline
                // The next address at once; a pause only after every one of them has failed.
                let wait = self.attempt % hosts.count == 0 ? 2 : 0.2
                self.retry = Timer.scheduledTimer(withTimeInterval: wait, repeats: false) { [weak self] _ in
                    MainActor.assumeIsolated { self?.connect() }
                }
            }
        }
        channel.start(on: .main)
    }

    private func send(_ message: [String: Any]) {
        channel?.send(message)
    }

    private func received(_ message: [String: Any]) {
        heardAt = Date()
        switch message["type"] as? String {
        case "mac":
            guard let mac = decode(MacInfo.self, message) else { return }
            model.mac = mac
            if !mac.running || mac.linked != true {
                model.agents = []
                model.requests = []
            }
        case "state":
            guard let state = decode(State.self, message) else { return }
            model.mode = state.mode
            model.agents = state.agents
            model.requests = state.requests
            model.later = state.later ?? []
#if DEBUG && targetEnvironment(simulator)
            // To check the whole path without a voice: -say "what is everyone doing"
            if let text = UserDefaults.standard.volatileDomain(forName: UserDefaults.argumentDomain)["say"] as? String,
               !saidFromArguments {
                saidFromArguments = true
                send(["type": "say", "text": text])
            }
#endif
        case "speech":
            model.said = message["text"] as? String ?? ""
            let number = message["id"] as? Int ?? 0
            if let text = message["audio"] as? String, let sound = Data(base64Encoded: text), !sound.isEmpty,
               !recorder.recording {
                model.talk = .speaking
                speaker.play(sound, number: number)
            } else {
                if model.talk == .thinking { model.talk = .idle }
                send(["type": "spoken", "id": number])
            }
        case "heard":
            let text = message["text"] as? String ?? ""
            if model.talk == .thinking { model.talk = .idle }
            if text.isEmpty {
                tell("I didn't catch that.")
            } else if message["sure"] as? Bool == true {
                model.heard = text
            } else {
                model.unsure = Unsure(text: text, agent: message["agent"] as? Int)
            }
        case "hush":
            speaker.stop()
            if model.talk == .speaking { model.talk = .idle }
        case "notice":
            tell(message["text"] as? String ?? "")
        case "error":
            model.mac.starting = false
            tell(message["message"] as? String ?? "")
        default:
            break
        }
    }

    private func tell(_ text: String) {
        model.notice = text
        noticeAt = Date()
    }

    private func tick() {
        // The Mac says something every two seconds; silence means the line is dead.
        if model.link == .online, Date().timeIntervalSince(heardAt) > 9 { channel?.close() }
        // Looking up a name that is not on this network can hang; do not wait long for it.
        if model.link == .connecting, Date().timeIntervalSince(heardAt) > 5 { channel?.close() }
        if !model.notice.isEmpty, Date().timeIntervalSince(noticeAt) > 6 { model.notice = "" }
        if recorder.recording, !recorder.running { send(recording: recorder.stop()) }
        let level = recorder.recording ? recorder.level : speaker.level
        if level != model.level { model.level = level }
    }

    // MARK: What you do

    var actions: Actions {
        var actions = Actions()
        actions.talk = { [weak self] agent in MainActor.assumeIsolated { self?.talk(agent) } }
        actions.start = { [weak self] in
            MainActor.assumeIsolated {
                self?.model.mac.starting = true
                self?.send(["type": "start"])
            }
        }
        actions.answer = { [weak self] request, allow, text in
            MainActor.assumeIsolated {
                var message: [String: Any] = ["type": "answer", "request": request.id]
                if let allow = allow { message["allow"] = allow }
                if let text = text { message["text"] = text }
                self?.send(message)
            }
        }
        actions.reply = { [weak self] request, choices, text in
            MainActor.assumeIsolated {
                self?.send(["type": "answer", "request": request.id, "choices": choices, "text": text])
            }
        }
        actions.watch = { [weak self] agent in
            MainActor.assumeIsolated {
                self?.watching = agent
                self?.send(["type": "watch", "agent": agent.map { $0 as Any } ?? NSNull()])
            }
        }
        actions.confirm = { [weak self] send in
            MainActor.assumeIsolated {
                if send, let unsure = self?.model.unsure {
                    var message: [String: Any] = ["type": "say", "text": unsure.text]
                    if let agent = unsure.agent { message["agent"] = agent }
                    self?.model.heard = unsure.text
                    self?.send(message)
                }
                self?.model.unsure = nil
            }
        }
        actions.forget = { [weak self] in MainActor.assumeIsolated { self?.forget() } }
        return actions
    }

    private var talkingTo: Int?
    private var takes = 0 // Which recording is which, for the Mac.

    private func talk(_ agent: Int?) {
        if recorder.recording {
            send(recording: recorder.stop())
            return
        }
        guard model.running, !asking else { return }
        if speaker.speaking { // You start to speak, so it stops.
            speaker.stop()
            send(["type": "hush"])
        }
        takes += 1
        let take = takes
        send(["type": "recording", "id": take]) // A yes in it answers only what had been said by now.
        asking = true
        Task { @MainActor in
            defer { self.asking = false }
            guard await Recorder.allowed() else {
                self.tell("Allow the microphone for Jarvis in Settings.")
                self.send(["type": "recorded", "id": take])
                return
            }
            guard self.open else {
                self.send(["type": "recorded", "id": take])
                return
            }
            do {
                try self.recorder.start()
                self.talkingTo = agent
                self.model.unsure = nil
                self.model.heard = ""
                self.model.said = ""
                self.model.talk = .listening
                UIImpactFeedbackGenerator(style: .medium).impactOccurred()
            } catch {
                self.send(["type": "recorded", "id": take])
                self.tell("The microphone could not be started.")
            }
        }
    }

    private func send(recording: Data?) {
        model.talk = .idle
        guard let sound = recording, sound.count > 8000 else { // Under a quarter of a second is a slip.
            send(["type": "recorded", "id": takes])
            return
        }
        var message: [String: Any] = ["type": "audio", "id": takes, "data": sound.base64EncodedString()]
        if let agent = talkingTo { message["agent"] = agent }
        model.talk = .thinking
        send(message)
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { [weak self] in
            if self?.model.talk == .thinking { self?.model.talk = .idle }
        }
    }

    // MARK: Pairing

    func scanned(_ text: String) {
        guard pairing == nil, let found = Pairing.read(text) else { return }
        guard Keychain.save(found) else {
            tell("The phone could not save the pairing.")
            return
        }
        UINotificationFeedbackGenerator().notificationOccurred(.success)
        pairing = found
        attempt = 0
        model.macName = found.name
        model.link = .offline
        connect()
    }

    private func forget() {
        UserDefaults.standard.removeObject(forKey: "pairing")
        Keychain.forget()
        pairing = nil
        channel?.close()
        channel = nil
        clear()
        model.link = .unpaired
    }
}
