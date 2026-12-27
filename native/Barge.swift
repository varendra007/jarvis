import AVFoundation
import Foundation

/// What may be said over Jarvis while it talks. Every phrase needs the name, so that ordinary words in a
/// reply, or said by someone nearby, do nothing. Jarvis also never listens through a sentence of its own
/// that says the name, so it cannot interrupt itself.
enum Interruption: String {
    case stop, cancel, wake
    case music  // "Stop the music": more than a "stop", which only hushes it.

    private static let names: Set<String> = ["jarvis", "jervis", "javis"]
    private static let greetings: Set<String> = ["hey", "hay", "hello", "hallo"]

    private static let endsMusic = #"\b((stop|kill|(turn|switch|shut) off) ((the|this|my|that) )?(music|song)|"#
        + #"(turn|switch|shut) ((the|this|my|that) )?(music|song) off|music (off|stop))\b"#

    static func heard(in text: String) -> Interruption? {
        let words = text.lowercased().split { !$0.isLetter }.map(String.init)
        if text.lowercased().contains("wake up buddy") { return .wake }
        for (index, word) in words.enumerated() where names.contains(word) {
            let next = index + 1 < words.count ? words[index + 1] : ""
            let previous = index > 0 ? words[index - 1] : ""
            if next == "cancel" || previous == "cancel" { return .cancel }
            // "Jarvis, turn off the music" and "stop the music, Jarvis".
            let near = words[max(0, index - 6)..<min(words.count, index + 7)].joined(separator: " ")
            if near.range(of: endsMusic, options: .regularExpression) != nil { return .music }
            if ["stop", "pause", "quiet", "wait"].contains(next) || previous == "stop" { return .stop }
            if greetings.contains(previous) { return .wake }
        }
        return nil
    }
}

/// A second, on-device recognizer that runs only during playback and only looks for those phrases.
/// What it hears is matched and dropped. It needs macOS 26.
final class BargeIn {
    private let bridge = CaptureBuffer()
    private var locale: Locale?
    private var preparing = false
    private var session = 0
    private var task: Task<Void, Never>?
    private(set) var active = false

    /// Load the speech model ahead of the first reply.
    func prepare(language: String) {
        guard locale == nil, !preparing else { return }
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            preparing = true
            let requested = Locale(identifier: language.hasPrefix("en") ? language : "en-US")
            Task { @MainActor in
                self.locale = try? await LocalTranscription.prepare(backend: .speech, language: requested) { _ in }
                self.preparing = false
            }
        }
        #endif
    }

    func append(_ buffer: AVAudioPCMBuffer, at time: Double) {
        bridge.append(buffer, at: time)
    }

    /// Listen until `stop`. False when this Mac cannot. When `patient`, a "stop" waits a moment for "the music",
    /// which means something else.
    func start(input: AVAudioFormat, now: Double, patient: Bool = false,
               heard: @escaping (Interruption) -> Void) -> Bool {
        stop()
        #if compiler(>=6.2)
        if #available(macOS 26.0, *), let locale = locale {
            let current = session
            active = true
            var found = false
            var waiting = false
            let report = { (phrase: Interruption) in
                guard self.session == current, !found else { return }
                found = true
                heard(phrase)
            }
            bridge.setRecording(from: now)
            task = Task { @MainActor in
                try? await LocalTranscription.listen(
                    backend: .speech, locale: locale, input: input,
                    hints: ["Jarvis stop the music", "Jarvis stop", "Jarvis cancel", "Hey Jarvis", "Hello Jarvis"]
                ) { sink, _ in
                    guard self.session == current else { return }
                    self.bridge.connect(after: now, sink)
                } frames: { _ in
                } result: { text, _, _ in
                    guard self.session == current, let phrase = Interruption.heard(in: text) else { return }
                    guard patient && phrase == .stop else { return report(phrase) }
                    if waiting { return }
                    waiting = true
                    Task { @MainActor in
                        try? await Task.sleep(nanoseconds: 1_200_000_000)
                        report(.stop)
                    }
                }
            }
            return true
        }
        #endif
        return false
    }

    func stop() {
        session += 1
        active = false
        task?.cancel()
        task = nil
        _ = bridge.disconnect()
        bridge.setRecording(from: nil)
    }
}
