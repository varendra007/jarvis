import AVFoundation
import Foundation
import Speech

enum SpeechBackend: String {
    case auto, speech, dictation, legacy, whisper

    var title: String {
        switch self {
        case .auto: return "Automatic"
        case .speech: return "Speech Transcriber"
        case .dictation: return "Dictation"
        case .legacy: return "Legacy Speech"
        case .whisper: return "Local Whisper"
        }
    }
}

/// Keep recent microphone audio in memory and deliver it to the recognizer in capture order.
final class CaptureBuffer {
    /// Longest request kept whole. Local Whisper transcribes from this buffer, so older speech is lost.
    static let retention = 180.0
    private let queue = DispatchQueue(label: "jarvis.microphone", qos: .userInitiated)
    private var recordingSince: Double?
    private var consume: ((AVAudioPCMBuffer) -> Void)?
    private var deliverAfter = 0.0
    private var recent: [(time: Double, buffer: AVAudioPCMBuffer)] = []
    private var lastDelivered: Double?

    func setRecording(from time: Double?) {
        queue.sync {
            guard (recordingSince == nil) != (time == nil) else { return }
            recordingSince = time
            recent.removeAll(keepingCapacity: true)
        }
    }

    func connect(after time: Double, _ next: @escaping (AVAudioPCMBuffer) -> Void) {
        queue.async {
            self.consume = next
            self.deliverAfter = time
            for entry in self.recent where entry.time > time {
                next(entry.buffer)
                self.lastDelivered = entry.time
            }
        }
    }

    func disconnect() -> Double? {
        queue.sync {
            consume = nil
            defer { lastDelivered = nil }
            return lastDelivered
        }
    }

    func replay(after start: Double, through end: Double) -> [AVAudioPCMBuffer] {
        queue.sync {
            recent.filter { $0.time > start && $0.time <= end }.map(\.buffer)
        }
    }

    func append(_ buffer: AVAudioPCMBuffer, at time: Double) {
        queue.async {
            guard let start = self.recordingSince, time >= start else { return }
            self.recent.append((time, buffer))
            if let first = self.recent.first, first.time < time - Self.retention - 0.5,
               let keep = self.recent.firstIndex(where: { $0.time >= time - Self.retention }), keep > 0 {
                self.recent.removeFirst(keep)
            }
            if let consume = self.consume, time > self.deliverAfter {
                consume(buffer)
                self.lastDelivered = time
            }
        }
    }
}

/// Select a microphone channel and copy it into an owned buffer for recognition and replay.
func microphonePCM(
    _ source: AVAudioPCMBuffer, mono: AVAudioFormat, voiceProcessing: Bool
) -> (buffer: AVAudioPCMBuffer, rms: Float, peak: Float)? {
    guard let input = source.floatChannelData, source.frameLength > 0,
          let buffer = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: source.frameLength),
          let output = buffer.floatChannelData?[0] else { return nil }
    let frames = Int(source.frameLength)
    let stride = source.stride
    // Voice Processing I/O can expose auxiliary channels after the processed mic on channel zero.
    let channelCount = voiceProcessing ? 1 : Int(source.format.channelCount)
    var selected = input[0]
    var maxPower: Float = -1
    var selectedPeak: Float = 0
    for channel in 0..<channelCount {
        let samples = source.format.isInterleaved ? input[0].advanced(by: channel) : input[channel]
        var power: Float = 0
        var peak: Float = 0
        for frame in 0..<frames {
            let sample = samples[frame * stride]
            power += sample * sample
            peak = max(peak, abs(sample))
        }
        if power > maxPower {
            selected = samples
            maxPower = power
            selectedPeak = peak
        }
    }
    buffer.frameLength = source.frameLength
    for frame in 0..<frames {
        output[frame] = selected[frame * stride]
    }
    return (buffer, sqrt(maxPower / Float(frames)), selectedPeak)
}

final class SpeechPCM {
    private let target: AVAudioFormat
    private let converter: AVAudioConverter?

    init(input: AVAudioFormat, target: AVAudioFormat) throws {
        self.target = target
        if input == target {
            converter = nil
        } else {
            guard let converter = AVAudioConverter(from: input, to: target) else { throw SpeechInputError.format }
            converter.primeMethod = .none
            converter.downmix = true
            self.converter = converter
        }
    }

    func convert(_ input: AVAudioPCMBuffer) throws -> AVAudioPCMBuffer? {
        guard let converter = converter else { return input }
        let frames = AVAudioFrameCount(ceil(Double(input.frameLength) * target.sampleRate / input.format.sampleRate))
        guard let output = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: frames + 64) else {
            throw SpeechInputError.format
        }
        var sent = false
        var problem: NSError?
        let status = converter.convert(to: output, error: &problem) { _, flag in
            flag.pointee = sent ? .noDataNow : .haveData
            defer { sent = true }
            return sent ? nil : input
        }
        if let problem = problem { throw problem }
        guard status != .error else { throw SpeechInputError.format }
        return output.frameLength > 0 ? output : nil
    }
}

enum SpeechInputError: LocalizedError {
    case unavailable, format, empty, backlog
    var errorDescription: String? {
        switch self {
        case .unavailable: return "This on-device recognizer is unavailable for the selected language."
        case .format: return "The microphone format could not be converted for speech recognition."
        case .empty: return "The microphone supplied no PCM frames to the recognizer."
        case .backlog: return "Speech recognition could not keep up with the microphone."
        }
    }
}

struct SpeechActivity {
    static let endPause = 2.0
    /// Start decoding during the pause. Only the full endPause can release a request.
    static let decodePause = 1.2
    /// Enough silence after a short command that only stops or refuses. A "yes" is never hurried,
    /// because "yes, but…" is not a yes.
    static let quickPause = 0.8
    /// Enough after a short sentence. Pauses to think come in longer talk, which keeps the full wait.
    static let shortPause = 1.2
    static let shortTalk = 3.0  // Seconds of voice.
    private static let unfinished: Set<String> = [
        "and", "but", "or", "so", "because", "then", "to", "the", "a", "an", "of", "for", "with", "in", "on", "at",
        "my", "your", "that", "if", "when", "um", "uh", "like", "is", "can", "you", "please",
    ]
    private static let stops: Set<String> = [
        "stop", "cancel", "be quiet", "quiet mode", "jarvis stop", "jarvis cancel", "jarvis pause",
        "hey jarvis stop", "hey jarvis cancel", "hey jarvis pause", "jarvis stop all",
        "jarvis stop everything", "jarvis stop everyone",
    ]
    private static let refusals: Set<String> = ["no", "nope", "no thanks", "deny", "decline"]

    /// How long to stay quiet before what has been heard so far counts as complete.
    static func pause(after text: String, answering: Bool, voiced: Double = .infinity) -> Double {
        let words = text.lowercased().split(whereSeparator: { !$0.isLetter }).joined(separator: " ")
        if stops.contains(words) || (answering && refusals.contains(words)) { return quickPause }
        let last = words.split(separator: " ").last.map(String.init) ?? ""
        return !answering && voiced < shortTalk && !unfinished.contains(last) ? shortPause : endPause
    }
    private(set) var start: Double?
    private(set) var last: Double?
    private(set) var voiced = 0.0
    private var previous: Double?
    private var lastReport = 0.0
    private var floor: Float = 0.0015

    mutating func reset() {
        start = nil
        last = nil
        previous = nil
        lastReport = 0
        voiced = 0
    }

    mutating func observe(rms: Float, peak: Float, at now: Double) -> Bool {
        let elapsed = min(0.08, max(0.0, now - (previous ?? now)))
        previous = now
        let active = rms > max(0.0025, floor * 2.5) && peak > 0.007
        if !active {
            floor = max(0.0005, min(0.018, floor * 0.98 + rms * 0.02))
            return false
        }
        if let last = last, now - last > Self.endPause {
            start = nil
            voiced = 0
        }
        if start == nil { start = now }
        last = now
        voiced += elapsed
        if voiced >= 0.18 && now - lastReport > 1.5 {
            lastReport = now
            return true
        }
        return false
    }

    func hasEnded(at now: Double, minimumVoiced: Double = 0.22, pause: Double = endPause) -> Bool {
        guard let last = last, voiced >= minimumVoiced else { return false }
        return now - last >= pause
    }
}

#if compiler(>=6.2)
@available(macOS 26.0, *)
enum LocalTranscription {
    private enum Module {
        case speech(SpeechTranscriber)
        case dictation(DictationTranscriber)

        init(backend: SpeechBackend, locale: Locale) {
            if backend == .dictation {
                self = .dictation(DictationTranscriber(
                    locale: locale, contentHints: [.shortForm], transcriptionOptions: [.punctuation],
                    reportingOptions: [.volatileResults], attributeOptions: [.transcriptionConfidence]))
            } else {
                self = .speech(SpeechTranscriber(
                    locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults, .fastResults],
                    attributeOptions: [.transcriptionConfidence]))
            }
        }

        var value: any SpeechModule {
            switch self {
            case .speech(let module): return module
            case .dictation(let module): return module
            }
        }

        @MainActor
        func read(_ consume: (AttributedString, Double, Bool) -> Void) async throws {
            switch self {
            case .speech(let module):
                for try await entry in module.results {
                    try Task.checkCancellation()
                    consume(entry.text, entry.range.start.seconds, entry.isFinal)
                }
            case .dictation(let module):
                for try await entry in module.results {
                    try Task.checkCancellation()
                    consume(entry.text, entry.range.start.seconds, entry.isFinal)
                }
            }
        }
    }

    @MainActor
    static func prepare(backend: SpeechBackend, language: Locale, progress: (String) -> Void) async throws -> Locale {
        func supported(_ locale: Locale) async -> Locale? {
            if backend == .dictation { return await DictationTranscriber.supportedLocale(equivalentTo: locale) }
            guard SpeechTranscriber.isAvailable else { return nil }
            return await SpeechTranscriber.supportedLocale(equivalentTo: locale)
        }
        let requested = await supported(language)
        let english = language.language.languageCode?.identifier == "en"
        let fallback = english && requested == nil ? await supported(Locale(identifier: "en-US")) : nil
        guard let locale = requested ?? fallback else { throw SpeechInputError.unavailable }
        let module = Module(backend: backend, locale: locale).value
        if await AssetInventory.status(forModules: [module]) != .installed {
            progress("Preparing Apple’s \(backend.title) model · \(locale.identifier)…")
            if let request = try await AssetInventory.assetInstallationRequest(supporting: [module]) {
                try await request.downloadAndInstall()
            }
        }
        guard await AssetInventory.status(forModules: [module]) == .installed else { throw SpeechInputError.unavailable }
        return locale
    }

    @MainActor
    static func listen(
        backend: SpeechBackend,
        locale: Locale,
        input: AVAudioFormat,
        hints: [String],
        capture: @escaping (@escaping (AVAudioPCMBuffer) -> Void, @escaping () -> Void) -> Void,
        frames: @escaping (Int) -> Void,
        result: @escaping (String, Bool, Double?) -> Void
    ) async throws {
        let module = Module(backend: backend, locale: locale)
        let modules = [module.value]
        let analyzer = SpeechAnalyzer(modules: modules,
                                     options: .init(priority: .userInitiated, modelRetention: .lingering))
        let context = AnalysisContext()
        context.contextualStrings = [.general: hints]
        try await analyzer.setContext(context)
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: modules, considering: input) else {
            throw SpeechInputError.format
        }
        try await analyzer.prepareToAnalyze(in: format)
        try Task.checkCancellation()

        let adapter = try SpeechPCM(input: input, target: format)
        let (stream, continuation) = AsyncThrowingStream<AnalyzerInput, Error>.makeStream(bufferingPolicy: .bufferingOldest(16_000))
        var samples: Int64 = 0
        var convertedFrames = 0
        var emptyBuffers = 0
        capture({ buffer in
            do {
                guard let converted = try adapter.convert(buffer) else {
                    emptyBuffers += 1
                    if emptyBuffers >= 24 { continuation.finish(throwing: SpeechInputError.empty) }
                    return
                }
                emptyBuffers = 0
                let count = Int(converted.frameLength)
                let start = CMTime(value: samples, timescale: Int32(format.sampleRate))
                samples += Int64(count)
                switch continuation.yield(AnalyzerInput(buffer: converted, bufferStartTime: start)) {
                case .enqueued:
                    break
                case .dropped:
                    continuation.finish(throwing: SpeechInputError.backlog)
                    return
                case .terminated:
                    return
                @unknown default:
                    return
                }
                if convertedFrames == 0 { frames(count) }
                convertedFrames += count
            } catch {
                continuation.finish(throwing: error)
            }
        }, { continuation.finish() })

        let analysis = Task {
            if let end = try await analyzer.analyzeSequence(stream) {
                try await analyzer.finalizeAndFinish(through: end)
            } else {
                await analyzer.cancelAndFinishNow()
                throw SpeechInputError.empty
            }
        }
        defer {
            continuation.finish()
            analysis.cancel()
            Task { await analyzer.cancelAndFinishNow() }
        }
        try await withTaskCancellationHandler {
            try await withThrowingTaskGroup(of: Void.self) { group in
                group.addTask { try await analysis.value }
                group.addTask { @MainActor in
                    var finalized: [Double: (String, Double?)] = [:]
                    try await module.read { attributed, start, isFinal in
                        let text = String(attributed.characters).trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !text.isEmpty else { return }
                        let scores = attributed.runs.compactMap { $0.transcriptionConfidence }.filter { $0 > 0 }
                        let confidence = scores.isEmpty ? nil : scores.reduce(0, +) / Double(scores.count)
                        var segments = finalized
                        let position = start.isFinite ? start : (finalized.keys.max() ?? -1) + 1
                        segments[position] = (text, confidence)
                        if isFinal { finalized = segments }
                        let ordered = segments.sorted { $0.key < $1.key }.map(\.value)
                        let joined = ordered.map(\.0).joined(separator: " ")
                        let score = ordered.compactMap(\.1).min()
                        result(joined, isFinal, score)
                    }
                }
                // If input or conversion fails, stop the result sequence as well.
                do {
                    while try await group.next() != nil {}
                } catch {
                    group.cancelAll()
                    await analyzer.cancelAndFinishNow()
                    throw error
                }
            }
        } onCancel: {
            continuation.finish()
            analysis.cancel()
            Task { await analyzer.cancelAndFinishNow() }
        }
    }
}
#endif
