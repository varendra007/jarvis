// The microphone, only between your two taps, and Jarvis's voice coming back.
import AVFoundation

/// Decibels as 0 to 1, for the sphere.
private func loudness(_ decibels: Float) -> Double {
    Double(max(0, min(1, (decibels + 50) / 45)))
}

final class Recorder {
    static let longest = 120.0
    private var recorder: AVAudioRecorder?
    private var file: URL { FileManager.default.temporaryDirectory.appendingPathComponent("speech.wav") }

    var recording: Bool { recorder != nil }
    /// False once it has stopped by itself at the longest length.
    var running: Bool { recorder?.isRecording == true }

    static func allowed() async -> Bool {
        await AVAudioApplication.requestRecordPermission()
    }

    func start() throws {
        cancel()
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP])
        try session.setActive(true)
        let recorder = try AVAudioRecorder(url: file, settings: [
            AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16_000, AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
        ])
        recorder.isMeteringEnabled = true
        guard recorder.record(forDuration: Self.longest) else {
            throw NSError(domain: "jarvis", code: 1)
        }
        self.recorder = recorder
    }

    var level: Double {
        guard let recorder = recorder else { return 0 }
        recorder.updateMeters()
        return loudness(recorder.averagePower(forChannel: 0))
    }

    /// The recording, which is not kept on the phone.
    func stop() -> Data? {
        guard let recorder = recorder else { return nil }
        recorder.stop()
        self.recorder = nil
        defer { try? FileManager.default.removeItem(at: file) }
        return try? Data(contentsOf: file)
    }

    func cancel() {
        _ = stop()
    }
}

final class Speaker: NSObject, AVAudioPlayerDelegate {
    var finished: () -> Void = {}
    // The Mac waits for this before it says the next thing. True only if it played to the end.
    var spoken: (Int, Bool) -> Void = { _, _ in }
    private var player: AVAudioPlayer?
    private var waiting: [(Data, Int)] = []
    private var number = 0

    var speaking: Bool { player != nil }

    func play(_ sound: Data, number: Int) {
        waiting.append((sound, number))
        next()
    }

    var level: Double {
        guard let player = player else { return 0 }
        player.updateMeters()
        return loudness(player.averagePower(forChannel: 0))
    }

    func stop() {
        waiting = []
        player?.stop()
        player = nil
    }

    private func next() {
        guard player == nil, !waiting.isEmpty else { return }
        // Heard even with the ringer off: you have the app open to hear it.
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
        try? AVAudioSession.sharedInstance().setActive(true)
        let (sound, number) = waiting.removeFirst()
        self.number = number
        guard let player = try? AVAudioPlayer(data: sound) else { spoken(number, false); return next() }
        player.delegate = self
        player.isMeteringEnabled = true
        self.player = player
        if !player.play() {
            self.player = nil
            spoken(number, false)
            next()
        }
    }

    func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        DispatchQueue.main.async {
            guard self.player === player else { return }
            self.player = nil
            self.spoken(self.number, flag)
            self.next()
            if self.player == nil { self.finished() }
        }
    }
}
