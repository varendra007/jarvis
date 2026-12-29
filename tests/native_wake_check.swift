// Checks for the background listener. No microphone is used: claps are generated and phrases are
// spoken into temporary files by the macOS voices, then fed through the listener's own recognizer.
//
//   swiftc -parse-as-library tests/native_wake_check.swift native/Transcription.swift \
//       native/Clap.swift native/wake/Detect.swift native/wake/Listener.swift -o .build/native-wake-check
//   .build/native-wake-check
import AppKit
import AVFoundation

let rate = 48_000.0

/// A repeatable noise source, so a failure can be reproduced.
struct Noise {
    private var state: UInt64 = 0x2545F4914F6CDD1D
    mutating func next() -> Float {
        state ^= state << 13
        state ^= state >> 7
        state ^= state << 17
        return Float(state % 20_001) / 10_000 - 1
    }
}

func room(_ seconds: Double, level: Float = 0.001) -> [Float] {
    var noise = Noise()
    return (0..<Int(seconds * rate)).map { _ in noise.next() * level }
}

/// Add a burst of noise that dies away with the given time constant.
func hit(_ audio: inout [Float], at time: Double, loudness: Float = 0.7, tail: Double = 0.012) {
    var noise = Noise()
    let start = Int(time * rate)
    for index in 0..<Int(tail * 8 * rate) where start + index < audio.count {
        audio[start + index] += noise.next() * loudness * Float(exp(-Double(index) / rate / tail))
    }
}

func claps(in audio: [Float], chunk: Int = 4800) -> Int {
    var detector = ClapDetector()
    var count = 0
    var start = 0
    while start < audio.count {
        let part = Array(audio[start..<min(audio.count, start + chunk)])
        if part.withUnsafeBufferPointer({ detector.feed($0, rate: rate) }) { count += 1 }
        start += chunk
    }
    return count
}

func scene(_ seconds: Double, hits: [Double], loudness: Float = 0.7, tail: Double = 0.012,
           backing: Float = 0.001) -> [Float] {
    var audio = room(seconds, level: backing)
    for time in hits { hit(&audio, at: time, loudness: loudness, tail: tail) }
    return audio
}

func checkClaps() {
    for interval in [0.2, 0.3, 0.45, 0.6] {
        precondition(claps(in: scene(3, hits: [1, 1 + interval])) == 1, "Hear a double clap \(interval) s apart")
    }
    precondition(claps(in: scene(3, hits: [1, 1.3]), chunk: 1024) == 1, "The buffer size must not matter")
    precondition(claps(in: scene(3, hits: [1])) == 0, "One clap or a door is not a double clap")
    precondition(claps(in: scene(3, hits: [1, 2.2])) == 0, "Two separate bangs are not a double clap")
    precondition(claps(in: scene(3, hits: [1, 1.3, 1.6])) == 0, "Applause or knocking is ignored")
    for interval in [0.25, 0.4, 0.5, 0.65] {
        for count in [3, 4, 5, 8, 11] {
            let beat = (0..<count).map { 1 + Double($0) * interval }
            precondition(claps(in: scene(beat.last! + 2, hits: beat)) == 0,
                         "A steady beat of \(count) at \(interval) s is ignored")
        }
    }
    precondition(claps(in: scene(3, hits: [1, 1.3], backing: 0.3)) == 0, "Claps buried in loud music are ignored")
    var music = scene(12, hits: stride(from: 0.5, to: 11.5, by: 0.5).map { $0 }, loudness: 0.5, tail: 0.04)
    for index in music.indices { music[index] += 0.08 * Float(sin(Double(index) * 0.03)) }
    precondition(claps(in: music) == 0, "Drums over a held chord are ignored")
    precondition(claps(in: scene(3, hits: [1, 1.3], tail: 0.15)) == 0, "Sounds that ring on are not claps")
    precondition(claps(in: scene(3, hits: [1, 1.3], loudness: 0.08)) == 0, "Typing and taps are too quiet")
    var tone = room(6)
    for index in Int(rate)..<tone.count { tone[index] += 0.6 * Float(sin(Double(index) * 0.06)) }
    precondition(claps(in: tone) == 0, "Continuous sound is ignored")
    print("PASS double clap")
}

func checkDecisions(_ folder: URL) throws {
    precondition(WakePhrase.heard(in: "Hey Jarvis") == [.hey] && WakePhrase.heard(in: "Hello, Jarvis.") == [.hello])
    precondition(WakePhrase.heard(in: "um hey Jervis what's up") == [.hey])
    for name in ["Javis", "Javas", "Javi", "Javies", "Javez", "Javaas", "Javers", "Javavis"] {
        precondition(WakePhrase.heard(in: "Hey, \(name).") == [.hey], "Wake for hey \(name)")
        precondition(WakePhrase.heard(in: "Hello \(name)") == [.hello], "Wake for hello \(name)")
        precondition(WakePhrase.heard(in: name).isEmpty, "A bare name does not wake: \(name)")
    }
    for other in ["Jarvis", "they Jarvis", "hey there", "hello Travis", "Jarvis, hey", "heyday",
                  "hey Java", "hello Javier", "hey Harvey", "hey Javascript", "hey jav", "hello job",
                  "they Javi", "Javi, hey", "Java is great"] {
        precondition(WakePhrase.heard(in: other).isEmpty, "Do not wake for \(other)")
    }

    let list = """
      101 ??       /usr/bin/python3 /x/run-jarvis
      102 ttys001  /bin/zsh -c vim run-jarvis
      103 ttys002  /usr/bin/python3 /x/run-jarvis --version
      104 ttys003  vim /x/run-jarvis
      105 ttys004  /usr/bin/python3 -m unittest discover -s tests
      106 ttys021  /Library/Frameworks/Python.app/Contents/MacOS/Python ./run-jarvis --visual glow
    """
    precondition(RunningJarvis.find(inProcessList: list) == RunningJarvis(pid: 106, tty: "/dev/ttys021"))
    precondition(RunningJarvis.find(inProcessList: "  7 ttys000  python3 -m jarvis --mute")?.pid == 7)
    precondition(RunningJarvis.find(inProcessList: "  8 ttys000  python3 /My Code/jarvis/run-jarvis")?.pid == 8)
    precondition(RunningJarvis.find(inProcessList: "  9 ttys000  python3 /x/not-run-jarvis") == nil)

    let lock = folder.appendingPathComponent("running")
    try "4242 /dev/ttys009\n".write(to: lock, atomically: true, encoding: .utf8)
    precondition(RunningJarvis.holding(lock) == nil, "A file left by an earlier run means nothing")
    let descriptor = open(lock.path, O_RDWR)
    precondition(flock(descriptor, LOCK_EX | LOCK_NB) == 0)
    precondition(RunningJarvis.holding(lock) == RunningJarvis(pid: 4242, tty: "/dev/ttys009"))
    close(descriptor)

    let file = folder.appendingPathComponent("wake.json")
    precondition(Settings.load(file) == Settings(), "Defaults when nothing is saved")
    try #"{"clap": false, "workspace": "/w", "hey": "nonsense"}"#.write(to: file, atomically: true, encoding: .utf8)
    var settings = Settings.load(file)
    precondition(!settings.clap && settings.hey && settings.workspace == "/w" && settings.raiseOnCall)
    settings.hello = false
    try settings.save(file)
    precondition(Settings.load(file) == settings && !settings.allows(.hello) && settings.allows(.hey))
    settings.hey = false
    precondition(!settings.listensForAnything)

    let schedule = Data(#"[{"action": "do", "due": 100}, {"action": "remind", "due": 500}, {"action": "remind", "due": null}]"#.utf8)
    precondition(!reminderDue(schedule, now: Date(timeIntervalSince1970: 499)), "Not before its time, and only reminders")
    precondition(reminderDue(schedule, now: Date(timeIntervalSince1970: 500)), "A reminder that has come due")
    precondition(!reminderDue(Data("half a fi".utf8), now: Date()), "A file half written is left alone")
    precondition(RunningJarvis.find(inProcessList: "12 ttys001 /usr/bin/python3 -B -m jarvis.reminders") == nil,
                 "Giving a reminder is not Jarvis running")

    precondition(launchCommand(root: "/a b", workspace: "", arguments: []) == "cd '/a b' && '/a b/run-jarvis' '--listen'")
    precondition(launchCommand(root: "/r", workspace: "/it's", arguments: ["--mute"]) ==
                 "cd '/it'\\''s' && '/r/run-jarvis' '--listen' '--mute'")
    precondition(appleString(#"a"b\c"#) == #""a\"b\\c""#)
    print("PASS phrases, running Jarvis, settings and launch command")
}

/// Compile the AppleScripts without running them.
func checkScripts(_ folder: URL) throws {
    let awkward = launchCommand(root: "/it's \"here\"", workspace: "/a\\b", arguments: [])
    for application in [iTerm, terminal] {
        guard NSWorkspace.shared.urlForApplication(withBundleIdentifier: application) != nil else { continue }
        for script in [launchScript(application, command: awkward), raiseScript(application, tty: "/dev/ttys001")] {
            let source = folder.appendingPathComponent("\(UUID().uuidString).applescript")
            try script.write(to: source, atomically: true, encoding: .utf8)
            let compile = Process()
            compile.executableURL = URL(fileURLWithPath: "/usr/bin/osacompile")
            compile.arguments = ["-o", source.path + ".scpt", source.path]
            try compile.run()
            compile.waitUntilExit()
            precondition(compile.terminationStatus == 0, "The script for \(application) does not compile:\n\(script)")
        }
    }
    print("PASS terminal scripts compile")
}

/// Processor time for the work done while the room is quiet, not counting the microphone itself.
@MainActor
func measureIdle() async throws {
    let engine = WakeEngine()
    try await engine.prepare()
    let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!
    let audio = room(0.1)
    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(audio.count))!
    buffer.frameLength = AVAudioFrameCount(audio.count)
    for index in audio.indices { buffer.floatChannelData![0][index] = audio[index] }
    engine.start(at: 0)
    let before = clock()
    for step in 1...6000 { engine.feed(buffer, rms: 0.0006, peak: 0.001, at: Double(step) * 0.1) }
    let seconds = Double(clock() - before) / Double(CLOCKS_PER_SEC)
    engine.stop()
    print(String(format: "Idle processing: %.2f s of CPU for 10 minutes of quiet (%.2f%% of one core)", seconds, seconds / 6))
}

/// Speak text with a macOS voice and return it as microphone-like samples.
func spoken(_ text: String, voice: String, folder: URL, attempt: Int = 1) throws -> [Float] {
    let file = folder.appendingPathComponent("\(UUID().uuidString).wav")
    let say = Process()
    say.executableURL = URL(fileURLWithPath: "/usr/bin/say")
    say.arguments = ["-v", voice, "--file-format=WAVE", "--data-format=LEI16@48000", "-o", file.path, text]
    try say.run()
    say.waitUntilExit()
    let audio = try AVAudioFile(forReading: file)
    // Some voices now and then produce seconds of babble, or nothing, for a two-word phrase.
    let seconds = Double(audio.length) / audio.processingFormat.sampleRate
    let words = Double(text.split(separator: " ").count)
    if seconds < 0.3 || seconds > 1 + words * 0.6, attempt < 8 {
        return try spoken(text, voice: voice, folder: folder, attempt: attempt + 1)
    }
    let buffer = AVAudioPCMBuffer(pcmFormat: audio.processingFormat, frameCapacity: AVAudioFrameCount(audio.length))!
    try audio.read(into: buffer)
    return Array(UnsafeBufferPointer(start: buffer.floatChannelData![0], count: Int(buffer.frameLength)))
}

/// Feed samples to the listener in 100 ms buffers, the way the microphone tap delivers them.
@MainActor
func hear(_ speech: [Float], engine: WakeEngine) async throws -> [String] {
    var triggers: [String] = []
    engine.onTrigger = { triggers.append($0) }
    engine.onProblem = { print("  recognizer problem: \($0)") }
    var audio = room(1.0) + speech + room(2.5)
    var noise = Noise()
    for index in audio.indices { audio[index] += noise.next() * 0.001 }  // A little room noise under it all.
    let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!
    var now = 1000.0
    engine.start(at: now)
    for start in stride(from: 0, to: audio.count, by: 4800) {
        let count = min(4800, audio.count - start)
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(count))!
        buffer.frameLength = AVAudioFrameCount(count)
        var power: Float = 0
        var peak: Float = 0
        for index in 0..<count {
            let sample = audio[start + index]
            buffer.floatChannelData![0][index] = sample
            power += sample * sample
            peak = max(peak, abs(sample))
        }
        now += Double(count) / rate
        engine.feed(buffer, rms: (power / Float(count)).squareRoot(), peak: peak, at: now)
        try await Task.sleep(nanoseconds: 25_000_000)
    }
    await engine.drain()
    engine.stop()
    return triggers
}

@MainActor
func checkRecognition(_ folder: URL) async throws {
    let engine = WakeEngine()
    try await engine.prepare { print("  \($0)") }
    var missed: [String] = []
    var wrong: [String] = []
    for voice in ["Samantha", "Daniel", "Aman"] {
        for phrase in ["Hey Jarvis", "Hello Jarvis"] {
            let heard = try await hear(spoken(phrase, voice: voice, folder: folder), engine: engine)
            print("  \(voice) says '\(phrase)': \(heard)")
            if heard != [phrase == "Hey Jarvis" ? "hey Jarvis" : "hello Jarvis"] { missed.append("\(voice) \(phrase)") }
        }
    }
    // Only voices the recognizer can follow for these: it hears Daniel's and Aman's "Javi" as "Harvey".
    let variants = [("Samantha", "Javis"), ("Daniel", "Javis"), ("Samantha", "Javas"), ("Daniel", "Javas"),
                    ("Samantha", "Javi")]
    for (voice, name) in variants {
        for greeting in ["Hey", "Hello"] {
            let phrase = "\(greeting) \(name)"
            let heard = try await hear(spoken(phrase, voice: voice, folder: folder), engine: engine)
            print("  \(voice) says '\(phrase)': \(heard)")
            if heard != ["\(greeting.lowercased()) Jarvis"] { missed.append("\(voice) \(phrase)") }
        }
    }
    for voice in ["Samantha", "Daniel", "Aman"] {
        for text in ["Hey Java", "Hello Javier", "Hey Harvey", "Hello Travis", "Javi", "Javas", "Javis"] {
            let heard = try await hear(spoken(text, voice: voice, folder: folder), engine: engine)
            print("  \(voice) says '\(text)': \(heard)")
            if !heard.isEmpty { wrong.append("\(voice) \(text)") }
        }
    }
    let others = ["Hello there, how are you doing today?", "Hey Travis, the service is down again.",
                  "I asked my colleague about the harvest.", "Play some jazz music please."]
    for text in others {
        let heard = try await hear(spoken(text, voice: "Samantha", folder: folder), engine: engine)
        print("  '\(text)': \(heard)")
        if !heard.isEmpty { wrong.append(text) }
    }
    engine.settings.hey = false
    let off = try await hear(spoken("Hey Jarvis", voice: "Samantha", folder: folder), engine: engine)
    if !off.isEmpty { wrong.append("Hey Jarvis while switched off") }
    engine.settings = Settings()

    var clapping = scene(2, hits: [0.5, 0.8])
    var heard = try await hear(clapping, engine: engine)
    precondition(heard == ["double clap"], "Wake on a double clap: \(heard)")
    engine.audioIsPlaying = { true }
    heard = try await hear(clapping, engine: engine)
    precondition(heard.isEmpty, "Ignore claps while the Mac is playing sound")
    engine.audioIsPlaying = { false }
    engine.settings.clap = false
    clapping = scene(2, hits: [0.5, 0.8])
    heard = try await hear(clapping, engine: engine)
    precondition(heard.isEmpty, "The double clap can be switched off")

    precondition(wrong.isEmpty, "Woke when it should not have: \(wrong)")
    precondition(missed.isEmpty, "Missed: \(missed)")
    print("PASS wake phrases through the on-device recognizer")
}

@main
struct NativeWakeCheck {
    static func main() async throws {
        setbuf(stdout, nil)  // Keep what was heard even when a check stops the run.
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("jarvis-wake-check-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        checkClaps()
        try checkDecisions(folder)
        try checkScripts(folder)
        try await checkRecognition(folder)
        try await measureIdle()
    }
}
