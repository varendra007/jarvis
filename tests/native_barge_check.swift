// Checks what can be said over Jarvis. No microphone or speaker is used: phrases are spoken into
// temporary files by the macOS voices and fed through the same recognizer that listens during playback.
//
//   swiftc -parse-as-library tests/native_barge_check.swift native/Transcription.swift native/Barge.swift \
//       -o .build/native-barge-check
//   .build/native-barge-check
import AVFoundation
import Foundation

let rate = 48_000.0

func spoken(_ text: String, voice: String, folder: URL) throws -> [Float] {
    let file = folder.appendingPathComponent("\(UUID().uuidString).wav")
    let say = Process()
    say.executableURL = URL(fileURLWithPath: "/usr/bin/say")
    say.arguments = ["-v", voice, "--file-format=WAVE", "--data-format=LEI16@48000", "-o", file.path, text]
    try say.run()
    say.waitUntilExit()
    let audio = try AVAudioFile(forReading: file)
    let buffer = AVAudioPCMBuffer(pcmFormat: audio.processingFormat, frameCapacity: AVAudioFrameCount(audio.length))!
    try audio.read(into: buffer)
    return Array(UnsafeBufferPointer(start: buffer.floatChannelData![0], count: Int(buffer.frameLength)))
}

@MainActor
func hear(_ speech: [Float], with barge: BargeIn) async throws -> [Interruption] {
    var heard: [Interruption] = []
    let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!
    var now = 1000.0
    precondition(barge.start(input: format, now: now) { heard.append($0) }, "The recognizer did not start")
    let audio = [Float](repeating: 0, count: 24_000) + speech + [Float](repeating: 0, count: 96_000)
    for start in stride(from: 0, to: audio.count, by: 4800) {
        let count = min(4800, audio.count - start)
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(count))!
        buffer.frameLength = AVAudioFrameCount(count)
        for index in 0..<count { buffer.floatChannelData![0][index] = audio[start + index] }
        now += Double(count) / rate
        barge.append(buffer, at: now)
        try await Task.sleep(nanoseconds: 40_000_000)
    }
    try await Task.sleep(nanoseconds: 700_000_000)
    barge.stop()
    return heard
}

@main
struct NativeBargeCheck {
    @MainActor
    static func main() async throws {
        setbuf(stdout, nil)
        for (text, expected) in [("Jarvis stop", Interruption.stop), ("Jarvis, pause.", .stop), ("stop Jarvis", .stop),
                                 ("Jarvis cancel", .cancel), ("Hey Jarvis", .wake), ("Hello, Javis", .wake),
                                 ("um hey Jarvis what about the other one", .wake)] {
            precondition(Interruption.heard(in: text) == expected, "\(text) should be \(expected)")
        }
        for text in ["stop", "please stop the server", "Jarvis", "I asked Jarvis yesterday", "hey Travis stop",
                     "the tests stopped", "cancel the meeting", "hey there", "Java stop"] {
            precondition(Interruption.heard(in: text) == nil, "\(text) must not interrupt")
        }
        print("PASS interrupt phrases")

        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("jarvis-barge-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let barge = BargeIn()
        barge.prepare(language: "en-US")
        try await Task.sleep(nanoseconds: 5_000_000_000)
        var failures: [String] = []
        for voice in ["Samantha", "Daniel"] {
            for phrase in ["Jarvis, stop.", "Hey Jarvis"] {
                let heard = try await hear(spoken(phrase, voice: voice, folder: folder), with: barge)
                print("  \(voice) says '\(phrase)': \(heard)")
                if heard.isEmpty { failures.append("\(voice) \(phrase)") }
            }
            for sentence in ["I have stopped the server and cancelled the last build, so you can try it again now.",
                             "The tests are still running. Please wait, or tell me to stop."] {
                let heard = try await hear(spoken(sentence, voice: voice, folder: folder), with: barge)
                print("  \(voice) says an ordinary reply: \(heard)")
                if !heard.isEmpty { failures.append("\(voice) interrupted by: \(sentence)") }
            }
        }
        precondition(failures.isEmpty, "\(failures)")
        print("PASS phrases through the on-device recognizer")
    }
}
