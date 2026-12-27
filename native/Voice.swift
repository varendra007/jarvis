import AVFoundation
import Foundation

/// Render speech through an output-only graph so microphone settings cannot affect it.
final class VoiceOutput {
    private let engine = AVAudioEngine()
    private let node = AVAudioPlayerNode()
    private let eq = AVAudioUnitEQ(numberOfBands: 2)
    private let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 2)!
    private var tapping = false

    init() {
        engine.attach(node)
        engine.attach(eq)
        engine.connect(node, to: eq, format: format)
        engine.connect(eq, to: engine.mainMixerNode, format: format)
        eq.bands[0].filterType = .highPass
        eq.bands[0].frequency = 75
        eq.bands[1].filterType = .highShelf
        eq.bands[1].frequency = 5800
        eq.bands[1].gain = -1.5
    }

    func play(_ url: URL, studio: Bool, level: @escaping (Double) -> Void, finished: @escaping () -> Void) throws {
        let file = try AVAudioFile(forReading: url)
        let fileFormat = file.processingFormat
        let seconds = Double(file.length) / fileFormat.sampleRate
        guard (0.0...90.0).contains(seconds), seconds > 0,
              let converter = AVAudioConverter(from: fileFormat, to: format),
              let rendered = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(seconds * 48_000 + 64)),
              let block = AVAudioPCMBuffer(pcmFormat: fileFormat, frameCapacity: 4096) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        converter.primeMethod = .none
        var problem: NSError?
        var readError: Error?
        let status = converter.convert(to: rendered, error: &problem) { frames, flag in
            guard file.framePosition < file.length else {
                flag.pointee = .endOfStream
                return nil
            }
            do {
                try file.read(into: block, frameCount: min(frames, block.frameCapacity))
                flag.pointee = block.frameLength == 0 ? .endOfStream : .haveData
                return block.frameLength == 0 ? nil : block
            } catch {
                readError = error
                flag.pointee = .endOfStream
                return nil
            }
        }
        if let readError = readError { throw readError }
        if let problem = problem { throw problem }
        guard status != .error, rendered.frameLength > 0 else { throw CocoaError(.fileReadCorruptFile) }

        for band in eq.bands { band.bypass = !studio }
        if !engine.isRunning { try engine.start() }
        let mixer = engine.mainMixerNode
        mixer.installTap(onBus: 0, bufferSize: 1024, format: nil) { buffer, _ in
            guard let samples = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
            var power: Float = 0
            for index in 0..<Int(buffer.frameLength) {
                let sample = samples[index]
                power += sample * sample
            }
            let rms = sqrt(Double(power) / Double(buffer.frameLength))
            DispatchQueue.main.async { level(min(1, rms * 4)) }
        }
        tapping = true
        node.scheduleBuffer(rendered, completionCallbackType: .dataPlayedBack) { _ in
            DispatchQueue.main.async { finished() }
        }
        node.play()
    }

    func stop() {
        node.stop()
        if tapping {
            engine.mainMixerNode.removeTap(onBus: 0)
            tapping = false
        }
        engine.stop()
    }
}

final class DirectVoice: NSObject, AVSpeechSynthesizerDelegate {
    private let synth = AVSpeechSynthesizer()
    private let finished: (Bool) -> Void
    private var started = false

    init(finished: @escaping (Bool) -> Void) {
        self.finished = finished
        super.init()
        synth.delegate = self
    }

    func play(_ text: String, voice: AVSpeechSynthesisVoice?, studio: Bool) {
        synth.speak(VoiceRenderer.utterance(text, voice: voice, studio: studio))
    }

    func stop() {
        synth.delegate = nil
        synth.stopSpeaking(at: .immediate)
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didStart utterance: AVSpeechUtterance) {
        DispatchQueue.main.async { self.started = true }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        DispatchQueue.main.async { self.finished(self.started) }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        DispatchQueue.main.async { self.finished(false) }
    }
}

final class VoiceRenderer {
    private let synth = AVSpeechSynthesizer()
    private let lock = NSLock()
    private var file: AVAudioFile?
    private var wroteFrames = false
    private var completed = false

    static func select(_ name: String) -> AVSpeechSynthesisVoice? {
        let voices = AVSpeechSynthesisVoice.speechVoices()
        if name == "auto" {
            if let lee = voices.first(where: { $0.identifier == "com.apple.voice.premium.en-AU.Lee" }) {
                return lee
            }
            let candidates = voices.filter { $0.language == "en-GB" && $0.gender == .male }
            let ranked = candidates.sorted { left, right in
                if left.quality != right.quality { return left.quality.rawValue > right.quality.rawValue }
                return (left.name == "Reed" ? 0 : 1, left.name) < (right.name == "Reed" ? 0 : 1, right.name)
            }
            return ranked.first ?? AVSpeechSynthesisVoice(language: "en-GB")
        }
        let shortName = name.replacingOccurrences(of: " (English (UK))", with: "")
        return voices.filter {
            $0.identifier == name || ($0.name.caseInsensitiveCompare(shortName) == .orderedSame &&
                (shortName == name || $0.language == "en-GB"))
        }.max { $0.quality.rawValue < $1.quality.rawValue }
    }

    static func utterance(_ text: String, voice: AVSpeechSynthesisVoice?, studio: Bool) -> AVSpeechUtterance {
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = voice
        utterance.rate = AVSpeechUtteranceDefaultSpeechRate * (studio ? 0.92 : 1)
        utterance.pitchMultiplier = studio ? 0.96 : 1
        return utterance
    }

    func render(_ text: String, voice: AVSpeechSynthesisVoice, studio: Bool, url: URL,
                finished: @escaping (Bool) -> Void) {
        synth.write(Self.utterance(text, voice: voice, studio: studio)) { buffer in
            self.lock.lock()
            defer { self.lock.unlock() }
            guard !self.completed else { return }
            guard let pcm = buffer as? AVAudioPCMBuffer, pcm.frameLength > 0 else {
                self.completed = true
                self.file = nil
                let ok = self.wroteFrames
                DispatchQueue.main.async { finished(ok) }
                return
            }
            do {
                if self.file == nil {
                    self.file = try AVAudioFile(forWriting: url, settings: pcm.format.settings,
                                                commonFormat: pcm.format.commonFormat,
                                                interleaved: pcm.format.isInterleaved)
                }
                try self.file?.write(from: pcm)
                self.wroteFrames = true
            } catch {
                self.completed = true
                self.file = nil
                DispatchQueue.main.async { finished(false) }
            }
        }
    }

    func stop() {
        lock.lock()
        completed = true
        file = nil
        lock.unlock()
        synth.stopSpeaking(at: .immediate)
    }
}
