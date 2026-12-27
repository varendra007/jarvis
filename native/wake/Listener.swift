// Waits for a wake phrase or a double clap. Audio stays in memory on this Mac and is never written to disk.
// Reuses Jarvis's capture buffer, speech activity detector and Apple on-device recognizer.
import AVFoundation
import CoreAudio
import Speech

/// Turns microphone buffers into triggers. The recognizer only runs while something sounds like speech.
@MainActor
final class WakeEngine {
    var settings = Settings()
    var onTrigger: (String) -> Void = { _ in }
    var onProblem: (String) -> Void = { _ in }
    var audioIsPlaying: () -> Bool = { false }
    private(set) var language: Locale?
    private var clap = ClapDetector()
    private let bridge = CaptureBuffer()
    private var activity = SpeechActivity()
    private var recognition: Task<Void, Never>?
    private var finish: (() -> Void)?
    private var session = 0
    private var began = 0.0
    private var cleared = 0.0
    private var fired = false

    private static let patience = 0.9   // Silence that ends a phrase.
    private static let longest = 10.0   // Restart during continuous sound, so old words do not pile up.
    private static let lead = 1.0       // Audio kept from before the voice was noticed.

    /// Download Apple's speech model if this Mac does not have it yet.
    func prepare(progress: @escaping (String) -> Void = { _ in }) async throws {
        language = try await LocalTranscription.prepare(
            backend: .speech, language: Locale(identifier: "en-US"), progress: progress)
    }

    func start(at now: Double) {
        stop()
        fired = false
        cleared = now
        bridge.setRecording(from: now)
    }

    /// Stop recognizing and drop every sample held in memory.
    func stop() {
        session += 1
        recognition?.cancel()
        recognition = nil
        finish = nil
        bridge.setRecording(from: nil)
        _ = bridge.disconnect()
        activity.reset()
        clap.reset()
    }

    func feed(_ buffer: AVAudioPCMBuffer, rms: Float, peak: Float, at now: Double) {
        guard !fired, let samples = buffer.floatChannelData?[0] else { return }
        let clapped = clap.feed(UnsafeBufferPointer(start: samples, count: Int(buffer.frameLength)),
                                rate: buffer.format.sampleRate)
        if clapped, settings.clap, !(settings.ignoreClapsWhilePlaying && audioIsPlaying()) {
            trigger("double clap")
            return
        }
        guard settings.hey || settings.hello, let language = language else { return }
        bridge.append(buffer, at: now)
        _ = activity.observe(rms: rms, peak: peak, at: now)
        let quiet = activity.last.map { now - $0 } ?? .infinity
        if recognition == nil {
            if activity.voiced >= 0.12, quiet < 0.1 {
                listen(language, input: buffer.format, at: now)
            } else if quiet > 2, now - cleared > 5 {
                // Keep only the last moments: nothing older is ever needed.
                bridge.setRecording(from: nil)
                bridge.setRecording(from: now)
                cleared = now
            }
        } else if quiet > Self.patience || now - began > Self.longest {
            finish?()
            finish = nil
        }
    }

    /// Wait for the recognizer to finish what it was given. Used by the checks.
    func drain() async {
        finish?()
        finish = nil
        await recognition?.value
    }

    private func listen(_ language: Locale, input: AVAudioFormat, at now: Double) {
        session += 1
        let id = session
        began = now
        let from = max(cleared, (activity.start ?? now) - Self.lead)
        recognition = Task { @MainActor in
            do {
                try await LocalTranscription.listen(
                    backend: .speech, locale: language, input: input, hints: ["Hey Jarvis", "Hello Jarvis", "Jarvis"]
                ) { sink, finish in
                    guard self.session == id else { return }
                    self.finish = finish
                    self.bridge.connect(after: from, sink)
                } frames: { _ in
                } result: { text, _, _ in
                    // The text is matched and dropped: it is never stored or logged.
                    guard self.session == id else { return }
                    if let phrase = WakePhrase.heard(in: text).first(where: { self.settings.allows($0) }) {
                        self.trigger("\(phrase.rawValue) Jarvis")
                    }
                }
            } catch {
                // A cough or a door gives no words, which is not a fault.
                if self.session == id, !(error is CancellationError), (error as? SpeechInputError) == nil {
                    self.onProblem("Speech recognizer: \(error.localizedDescription)")
                }
            }
            guard self.session == id else { return }
            _ = self.bridge.disconnect()
            self.finish = nil
            self.recognition = nil
            self.activity.reset()
        }
    }

    private func trigger(_ reason: String) {
        guard !fired else { return }
        fired = true
        onTrigger(reason)
    }
}

enum AudioDevices {
    private static func read<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ value: inout T,
                                scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> Bool {
        var address = AudioObjectPropertyAddress(mSelector: selector, mScope: scope,
                                                 mElement: kAudioObjectPropertyElementMain)
        var size = UInt32(MemoryLayout<T>.size)
        return withUnsafeMutableBytes(of: &value) {
            AudioObjectGetPropertyData(object, &address, 0, nil, &size, $0.baseAddress!) == noErr
        }
    }

    private static func standard(_ selector: AudioObjectPropertySelector) -> AudioObjectID {
        var device = AudioObjectID(0)
        _ = read(AudioObjectID(kAudioObjectSystemObject), selector, &device)
        return device
    }

    private static func transport(_ device: AudioObjectID) -> UInt32 {
        var value: UInt32 = 0
        _ = read(device, kAudioDevicePropertyTransportType, &value)
        return value
    }

    /// Whether another application is playing sound, through any output. The listener's own chime does not count.
    static func outputInUse() -> Bool {
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyProcessObjectList,
                                                 mScope: kAudioObjectPropertyScopeGlobal,
                                                 mElement: kAudioObjectPropertyElementMain)
        let system = AudioObjectID(kAudioObjectSystemObject)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr else { return false }
        var processes = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
        guard AudioObjectGetPropertyData(system, &address, 0, nil, &size, &processes) == noErr else { return false }
        return processes.contains { process in
            var running: UInt32 = 0
            var pid: Int32 = 0
            _ = read(process, kAudioProcessPropertyIsRunningOutput, &running)
            _ = read(process, kAudioProcessPropertyPID, &pid)
            return running != 0 && pid != getpid()
        }
    }

    /// The Mac's own microphone, when the default input is a Bluetooth one.
    static func insteadOfBluetooth() -> AudioObjectID? {
        let current = transport(standard(kAudioHardwarePropertyDefaultInputDevice))
        guard current == kAudioDeviceTransportTypeBluetooth || current == kAudioDeviceTransportTypeBluetoothLE
        else { return nil }
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices,
                                                 mScope: kAudioObjectPropertyScopeGlobal,
                                                 mElement: kAudioObjectPropertyElementMain)
        var size: UInt32 = 0
        let system = AudioObjectID(kAudioObjectSystemObject)
        guard AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr else { return nil }
        var devices = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
        guard AudioObjectGetPropertyData(system, &address, 0, nil, &size, &devices) == noErr else { return nil }
        return devices.first { device in
            var streams = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams,
                                                     mScope: kAudioObjectPropertyScopeInput,
                                                     mElement: kAudioObjectPropertyElementMain)
            var length: UInt32 = 0
            AudioObjectGetPropertyDataSize(device, &streams, 0, nil, &length)
            return length > 0 && transport(device) == kAudioDeviceTransportTypeBuiltIn
        }
    }
}

/// The microphone, open only while the listener is waiting.
@MainActor
final class Microphone {
    private var engine: AVAudioEngine?
    private var observer: NSObjectProtocol?

    var running: Bool { engine?.isRunning == true }

    func start(builtIn: Bool, changed: @escaping @MainActor () -> Void,
               consume: @escaping @MainActor (AVAudioPCMBuffer, Float, Float, Double) -> Void) throws {
        stop()
        // A new engine each time, so it picks up whatever devices exist now.
        let engine = AVAudioEngine()
        let input = engine.inputNode
        if builtIn, let device = AudioDevices.insteadOfBluetooth() {
            try input.auAudioUnit.setDeviceID(device)
        }
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate > 0,
              let mono = AVAudioFormat(standardFormatWithSampleRate: format.sampleRate, channels: 1) else {
            throw SpeechInputError.format
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            let now = ProcessInfo.processInfo.systemUptime
            guard let capture = microphonePCM(buffer, mono: mono, voiceProcessing: false) else { return }
            DispatchQueue.main.async { consume(capture.buffer, capture.rms, capture.peak, now) }
        }
        try engine.start()
        self.engine = engine
        observer = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { _ in
                MainActor.assumeIsolated { changed() }
            }
    }

    func stop() {
        if let observer = observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        engine?.inputNode.removeTap(onBus: 0)
        engine?.stop()
        engine = nil
    }
}
