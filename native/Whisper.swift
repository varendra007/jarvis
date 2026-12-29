import AVFoundation
import Foundation

struct WhisperConfig {
    let binary: URL
    let model: URL
}

struct WhisperResult {
    let text: String
    let confidence: Double
}

/// A local, cancellable whisper.cpp run. The recording stays in a private temporary directory.
final class WhisperJob {
    private let lock = NSLock()
    private let config: WhisperConfig
    private let names: String  // Who and what may be mentioned, so that it is spelled right.
    private var process: Process?
    private var cancelled = false

    init(_ config: WhisperConfig, names: String = "") {
        self.config = config
        self.names = names
    }

    func start(_ buffers: [AVAudioPCMBuffer], completion: @escaping (Result<WhisperResult, Error>) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let result = Result { try self.transcribe(buffers) }
            DispatchQueue.main.async { completion(result) }
        }
    }

    func cancel() {
        lock.lock()
        defer { lock.unlock() }
        cancelled = true
        if let process = process, process.isRunning { process.terminate() }
    }

    private func transcribe(_ buffers: [AVAudioPCMBuffer]) throws -> WhisperResult {
        guard let first = buffers.first,
              let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000,
                                         channels: 1, interleaved: true) else {
            throw SpeechInputError.empty
        }
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("jarvis-whisper-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: directory) }
        let audio = directory.appendingPathComponent("speech.wav")
        let result = directory.appendingPathComponent("result")
        let adapter = try SpeechPCM(input: first.format, target: format)
        do {
            let writer = try AVAudioFile(forWriting: audio, settings: format.settings,
                                         commonFormat: .pcmFormatInt16, interleaved: true)
            for buffer in buffers {
                if let pcm = try adapter.convert(buffer) { try writer.write(from: pcm) }
            }
            guard writer.length > 0 else { throw SpeechInputError.empty }
        }
        try decode(audio: audio, result: result)
        return try Self.readResult(result.appendingPathExtension("json"))
    }

    private func decode(audio: URL, result: URL) throws {
        let job = Process()
        job.executableURL = config.binary
        job.arguments = ["-m", config.model.path, "-f", audio.path, "-l", "en",
                         "-ojf", "-of", result.path, "-np", "-t", "4"]
        if !names.isEmpty { job.arguments! += ["--prompt", names] }
        job.standardOutput = FileHandle.nullDevice
        job.standardError = FileHandle.nullDevice
        lock.lock()
        do {
            if cancelled { throw CancellationError() }
            try job.run()
            process = job
        } catch {
            lock.unlock()
            throw error
        }
        lock.unlock()
        job.waitUntilExit()
        lock.lock()
        process = nil
        let wasCancelled = cancelled
        lock.unlock()
        if wasCancelled { throw CancellationError() }
        guard job.terminationStatus == 0 else { throw WhisperError.failed }
    }

    static func readResult(_ file: URL) throws -> WhisperResult {
        let bytes = try Data(contentsOf: file)
        guard let json = try JSONSerialization.jsonObject(with: bytes) as? [String: Any],
              let segments = json["transcription"] as? [[String: Any]] else { throw WhisperError.failed }
        var words: [String] = []
        var scores: [Double] = []
        for segment in segments {
            let text = (segment["text"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty, !text.hasPrefix("["), !text.hasPrefix("(") else { continue }
            words.append(text)
            for token in segment["tokens"] as? [[String: Any]] ?? [] {
                let content = token["text"] as? String ?? ""
                guard !content.hasPrefix("["), content.rangeOfCharacter(from: .alphanumerics) != nil,
                      let score = token["p"] as? Double, score.isFinite else { continue }
                scores.append(score)
            }
        }
        return WhisperResult(text: words.joined(separator: " "),
                             confidence: scores.isEmpty ? 0 : scores.reduce(0, +) / Double(scores.count))
    }

    private enum WhisperError: LocalizedError {
        case failed
        var errorDescription: String? { "The local Whisper recognizer could not decode this recording." }
    }
}
