import AVFoundation
import Foundation
import Speech

func emit(_ fields: [String: Any]) {
    guard var data = try? JSONSerialization.data(withJSONObject: fields) else { return }
    data.append(10)
    FileHandle.standardOutput.write(data)
}

final class Audio {
    private let engine = AVAudioEngine()
    private lazy var output = VoiceOutput()
    private var playingOutput = false
    private var voiceProcessing = false
    private var renderer: VoiceRenderer?
    private var directVoice: DirectVoice?
    private var voiceNameReported = ""
    private var playbackRequest: Int?
    private var renderDeadline = 0.0
    private var renderFallback: (() -> Void)?
    private let bridge = CaptureBuffer()
    private var recognizer: SFSpeechRecognizer?
    private var modernLanguage: Locale?
    private var backend: SpeechBackend = .auto
    private var preferredBackend: SpeechBackend = .auto
    private var whisperConfig: WhisperConfig?
    private var whisperArmed = false
    private var whisperNames = ""
    private var whisperJob: WhisperJob?
    private var predecode = false
    private var earlyTranscript: WhisperResult?
    private var earlyAttempted = false
    private var replay: [AVAudioPCMBuffer] = []
    private var retryingUtterance = false
    private var didReceivePCM = false
    private var missingTranscripts = 0
    private var activity = SpeechActivity()
    private let barge = BargeIn()
    private var otherAudio = false
    private var chromeAudio = false
    private var microphoneElsewhere = false
    private var screenLocked = false
    private var otherAudioChecked = -Double.infinity
    private var spotterStarted = -Double.infinity
    private var interruptible = false  // Whether this reply may be talked over.
    private var musicGoingOn = false  // Music you asked for is paused while this is said.
    private var bargedAt: Double?
    private var bargeHandoff: Double?
    private var configuredLanguage = ""
    private var workspaceHint = ""
    private var preparation: Task<Void, Never>?
    private var modernTask: Task<Void, Never>?
    private var legacyClosed = false
    private var finalizeInput: (() -> Void)?
    private var finishRequested = false
    private var finalizingAt = 0.0
    private var finalizationLimit = 5.0
    private var finalized = false
    private var speechConfidence: Double?
    private var speechFailures = 0
    private var recognitionProblem = ""
    private var inputFormat: AVAudioFormat?
    private var audioSince = 0.0
    private var inputEndedAt: Double?
    private var wakeHandoff: Double?
    private var task: SFSpeechRecognitionTask?
    private var recognitionID = 0
    private var restartAt = 0.0
    private var recognized = ""
    private var heardAt = 0.0
    private var recognitionStarted = 0.0
    private var microphoneReady = false
    private var speechReady = false
    private var requesting = false
    private var captureRunning = false
    private var mode = "off"
    private var epoch = 0
    private var resumeAt = 0.0
    private var clap = ClapDetector(minimumPeak: 0.16)
    private var player: AVAudioPlayer?
    private var synthesizing: Process?
    private var renderedFile: URL?
    private var playbackID = 0
    private let temp = FileManager.default.temporaryDirectory
        .appendingPathComponent("jarvis-audio-\(UUID().uuidString)", isDirectory: true)
    private var clock: Double { ProcessInfo.processInfo.systemUptime }
    private var audioPlaying: Bool { player != nil || playingOutput || directVoice != nil }

    func handle(_ message: [String: Any]) {
        switch message["action"] as? String {
        case "capture":
            predecode = message["predecode"] as? Bool ?? false
            workspaceHint = String((message["workspace"] as? String ?? "").prefix(400))
            preferredBackend = SpeechBackend(rawValue: message["backend"] as? String ?? "auto") ?? .auto
            if let paths = message["whisper"] as? [String: String], let binary = paths["binary"], let model = paths["model"],
               FileManager.default.isExecutableFile(atPath: binary), FileManager.default.isReadableFile(atPath: model) {
                whisperConfig = WhisperConfig(binary: URL(fileURLWithPath: binary), model: URL(fileURLWithPath: model))
            } else {
                whisperConfig = nil
            }
            setCapture(message["mode"] as? String ?? "off", message["epoch"] as? Int ?? 0,
                       message["locale"] as? String ?? "")
        case "finish-dictation":
            if captureRunning, message["epoch"] as? Int == epoch {
                finishRequested = true
                finishUtterance()
            }
        case "speak":
            musicGoingOn = message["music"] as? Bool ?? false
            speak(message["text"] as? String ?? "",
                  voice: message["voice"] as? String ?? "auto",
                  profile: message["profile"] as? String ?? "natural", request: message["id"] as? Int,
                  interruptible: message["interrupt"] as? Bool ?? false)
        case "play":
            preparePlayback(message["id"] as? Int)
            play(URL(fileURLWithPath: message["path"] as? String ?? ""), studio: false)
        case "stop":
            finishPlayback()
        default:
            break
        }
    }

    private func setCapture(_ next: String, _ nextEpoch: Int, _ language: String) {
        let wasOff = mode == "off"
        // What you were saying when you talked over Jarvis belongs to the window it opens.
        let spokenOver = bargeHandoff.flatMap { clock - $0 < 5 ? $0 : nil }
        let handoff = next == "listen" ? spokenOver ?? (mode == "wake" ? wakeHandoff : nil) : nil
        if next == "listen" { bargeHandoff = nil }
        if next == "off" || next == "meter" || next == "test" || (next != "music" && !audioPlaying) { barge.stop() }
        spotterStarted = -.infinity
        if next != "off" { barge.prepare(language: language) }
        mode = next
        epoch = nextEpoch
        configuredLanguage = language
        clap.reset()
        replay.removeAll()
        retryingUtterance = false
        resetRecognition()
        if let handoff = handoff { audioSince = handoff }
        wakeHandoff = nil
        updatePCMRecording()
        if mode == "off" {
            preparation?.cancel()
            preparation = nil
            stopMicrophone()
            if voiceProcessing {
                try? engine.inputNode.setVoiceProcessingEnabled(false)
                voiceProcessing = false
            }
        } else if microphoneReady {
            startMicrophone()
            if wasOff && !speechReady {
                setupSpeech()
            }
        } else {
            authorize()
        }
    }

    private func updatePCMRecording() {
        let enabled = mode != "off" && mode != "meter" && (!audioPlaying || barge.active)
        bridge.setRecording(from: enabled ? max(clock, resumeAt) : nil)
    }

    private func authorize() {
        guard !requesting else { return }
        requesting = true
        emit(["event": "speech_status", "state": "checking", "message": "Waiting for microphone access…"])
        AVCaptureDevice.requestAccess(for: .audio) { allowed in
            DispatchQueue.main.async {
                self.requesting = false
                self.microphoneReady = allowed
                guard allowed else {
                    self.speechStatus("blocked", "Microphone permission is off. Check Privacy & Security → Microphone.")
                    return
                }
                guard self.mode != "off" else { return }
                self.startMicrophone()
                self.setupSpeech()
            }
        }
    }

    private func speechStatus(_ state: String, _ message: String) {
        emit(["event": "speech_status", "state": state, "message": message])
    }

    private func setupSpeech(after previous: SpeechBackend? = nil) {
        guard preparation == nil else { return }
        speechReady = false
        if preferredBackend == .whisper || (preferredBackend == .auto && previous != .whisper && whisperConfig != nil) {
            if whisperConfig != nil {
                backend = .whisper
                modernLanguage = nil
                speechReady = true
                speechStatus("checking", "Starting local Whisper…")
            } else {
                speechStatus("blocked", "Local Whisper is unavailable. Run ./setup-whisper first.")
            }
            return
        }
        speechStatus("checking", "Preparing on-device speech recognition…")
        let preferred = Locale.preferredLanguages.first { $0.hasPrefix("en-") || $0 == "en" }
        let requested = Locale(identifier: configuredLanguage.isEmpty ? (preferred ?? "en-US") : configuredLanguage)
        preparation = Task { @MainActor in
            var reason = ""
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                let candidates: [SpeechBackend]
                if previous == .dictation || preferredBackend == .legacy {
                    candidates = []
                } else if previous == .speech || preferredBackend == .dictation {
                    candidates = [.dictation]
                } else if preferredBackend == .speech {
                    candidates = [.speech]
                } else {
                    candidates = [.speech, .dictation]
                }
                for candidate in candidates {
                    do {
                        let language = try await LocalTranscription.prepare(backend: candidate, language: requested) { message in
                            if !Task.isCancelled { self.speechStatus("checking", message) }
                        }
                        try Task.checkCancellation()
                        self.backend = candidate
                        self.modernLanguage = language
                        self.speechReady = true
                        self.preparation = nil
                        self.speechStatus("checking", "Starting \(candidate.title) · \(language.identifier)…")
                        return
                    } catch {
                        reason = error.localizedDescription
                        guard !Task.isCancelled else { return }
                    }
                }
            }
            #endif
            guard !Task.isCancelled else { return }
            self.preparation = nil
            if self.preferredBackend == .speech || self.preferredBackend == .dictation {
                self.speechStatus("blocked", reason.isEmpty ? SpeechInputError.unavailable.localizedDescription : reason)
                return
            }
            self.setupLegacy(requested, reason: reason)
        }
    }

    private func setupLegacy(_ locale: Locale, reason: String = "") {
        speechStatus("checking", "Checking macOS Speech Recognition access…")
        SFSpeechRecognizer.requestAuthorization { status in
            DispatchQueue.main.async {
                guard self.mode != "off" else { return }
                guard status == .authorized else {
                    self.speechStatus("blocked", "Speech Recognition access is off. Check Privacy & Security → Speech Recognition.")
                    return
                }
                let candidate = SFSpeechRecognizer(locale: locale)
                let backup = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
                self.backend = .legacy
                self.modernLanguage = nil
                self.recognizer = [candidate, backup].compactMap { $0 }.first { $0.supportsOnDeviceRecognition }
                self.speechReady = self.recognizer != nil
                if let recognizer = self.recognizer {
                    self.speechStatus("checking", "Starting Legacy Speech · \(recognizer.locale.identifier)…")
                } else {
                    self.speechStatus("blocked", reason.isEmpty ?
                        "No on-device speech model is available for \(locale.identifier)." : reason)
                }
            }
        }
    }

    private func startMicrophone(raw: Bool = false) {
        guard !captureRunning, mode != "off", !audioPlaying, clock >= resumeAt else { return }
        let input = engine.inputNode
        if !voiceProcessing && !raw {
            engine.stop()
            if input.inputFormat(forBus: 0).sampleRate > 0 {
                do {
                    try input.setVoiceProcessingEnabled(true)
                    voiceProcessing = input.isVoiceProcessingEnabled
                    if #available(macOS 14.0, *) {  // Don't turn down the Mac's other sound, or Jarvis itself.
                        input.voiceProcessingOtherAudioDuckingConfiguration =
                            .init(enableAdvancedDucking: false, duckingLevel: .min)
                    }
                } catch {
                    voiceProcessing = false
                }
            }
        }
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate > 0,
              let mono = AVAudioFormat(standardFormatWithSampleRate: format.sampleRate, channels: 1) else {
            emit(["event": "error", "message": "No microphone input is available."])
            return
        }

        inputFormat = mono
        let processedInput = voiceProcessing
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard let self = self else { return }
            let capturedAt = ProcessInfo.processInfo.systemUptime
            guard let capture = microphonePCM(buffer, mono: mono, voiceProcessing: processedInput) else { return }
            self.bridge.append(capture.buffer, at: capturedAt)
            self.barge.append(capture.buffer, at: capturedAt)
            let rms = capture.rms
            let peak = capture.peak
            DispatchQueue.main.async { [weak self] in
                self?.micLevel(rms: rms, peak: peak, at: capturedAt)
                self?.listenForClaps(capture.buffer, at: capturedAt)
            }
        }
        do {
            try engine.start()
            captureRunning = true
            emit(["event": "microphone", "active": true])
        } catch {
            input.removeTap(onBus: 0)
            if voiceProcessing && !raw {
                engine.stop()
                try? input.setVoiceProcessingEnabled(false)
                voiceProcessing = false
                startMicrophone(raw: true)
                return
            }
            emit(["event": "error", "message": "Could not start the microphone: \(error.localizedDescription)"])
        }
    }

    private func stopMicrophone() {
        bridge.setRecording(from: nil)
        guard captureRunning else { return }
        captureRunning = false
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        emit(["event": "microphone", "active": false])
    }

    private func micLevel(rms: Float, peak: Float, at now: Double) {
        guard captureRunning, now >= resumeAt, !audioPlaying else { return }
        emit(["event": "level", "source": "mic", "value": min(1, Double(rms) * 8),
              "db": Int(20 * log10(max(0.00001, Double(rms))))])
        // "meter" makes out no words, but must still report that you are talking, so Jarvis waits.
        if (task != nil || modernTask != nil || whisperArmed || mode == "meter"), finalizingAt == 0, now > audioSince {
            if activity.observe(rms: rms, peak: peak, at: now) {
                emit(["event": "speech_activity", "epoch": epoch])
            }
            if earlyAttempted && activity.last == now {
                // More words after a pause. The microphone stayed connected, so keep the entire request.
                whisperJob?.cancel()
                whisperJob = nil
                earlyTranscript = nil
            }
        }
    }

    private func listenForClaps(_ buffer: AVAudioPCMBuffer, at now: Double) {
        guard captureRunning, mode == "wake", now >= resumeAt, !audioPlaying,
              let samples = buffer.floatChannelData?[0] else { return }
        let heard = UnsafeBufferPointer(start: samples, count: Int(buffer.frameLength))
        if clap.feed(heard, rate: buffer.format.sampleRate) { emit(["event": "clap", "epoch": epoch]) }
    }

    private func resetRecognition(keepingPendingAudio: Bool = false) {
        recognitionID += 1
        let lastDelivered = bridge.disconnect()
        audioSince = keepingPendingAudio ? (inputEndedAt ?? lastDelivered ?? audioSince) : clock
        inputEndedAt = nil
        whisperArmed = false
        whisperJob?.cancel()
        whisperJob = nil
        earlyTranscript = nil
        earlyAttempted = false
        modernTask?.cancel()
        modernTask = nil
        task?.cancel()
        task = nil
        legacyClosed = false
        finalizeInput = nil
        finishRequested = false
        finalizingAt = 0
        finalizationLimit = 5
        finalized = false
        speechConfidence = nil
        recognized = ""
        heardAt = 0
        activity.reset()
        didReceivePCM = false
    }

    private func connectMicrophone(_ sink: @escaping (AVAudioPCMBuffer) -> Void) {
        // Limit startup replay so a recognizer becoming ready after a long delay hears the current request.
        bridge.connect(after: max(audioSince, resumeAt, clock - 3), sink)
    }

    private func disconnectMicrophone() {
        if let lastDelivered = bridge.disconnect() {
            inputEndedAt = lastDelivered
        }
    }

    private func startRecognition() {
        let wake = ["Hey Jarvis", "Hello Jarvis", "Wake up buddy", "Jarvis stop", "Jarvis cancel"]
        let taskHints = ["Codex", "Claude Code", "Git", "GitHub", "Python", "JavaScript", "TypeScript", "Swift"]
        let project = workspaceHint.components(separatedBy: ", ").filter { !$0.isEmpty }  // One name each.
        let hints: [String]
        switch mode {
        case "engine":
            hints = ["Codex", "Use Codex", "OpenAI Codex", "Claude Code", "Use Claude Code", "Option one", "Option two"]
        case "approval":
            hints = wake + project + ["yes", "yeah", "okay", "go ahead", "approve", "do it",
                                      "no", "decline", "don't run it", "do not approve", "no thanks"]
        default:
            hints = wake + taskHints + project
        }
        recognitionStarted = clock
        let id = recognitionID

        let previousAudio = replay
        replay.removeAll()
        if !previousAudio.isEmpty, let first = previousAudio.first {
            inputEndedAt = audioSince
            let seconds = previousAudio.reduce(0.0) { $0 + Double($1.frameLength) } / first.format.sampleRate
            finalizationLimit = min(120, max(5, seconds * 0.6 + 3))
        }
        if backend == .whisper {
            whisperNames = (["Jarvis"] + project).joined(separator: ", ")  // Never yes or no: those must be heard.
            startWhisper(id: id)
            return
        }
        #if compiler(>=6.2)
        if #available(macOS 26.0, *), let language = modernLanguage, let input = inputFormat {
            modernTask = Task { @MainActor in
                do {
                    try await LocalTranscription.listen(backend: self.backend, locale: language, input: input, hints: hints) { sink, finish in
                        guard self.recognitionID == id else { return }
                        self.finalizeInput = finish
                        if previousAudio.isEmpty {
                            self.connectMicrophone(sink)
                            if self.finishRequested { self.finishUtterance() }
                        } else {
                            self.finalizingAt = self.clock
                            previousAudio.forEach(sink)
                            finish()
                        }
                    } frames: { _ in
                        DispatchQueue.main.async { self.recognizerReceiving(id, locale: language) }
                    } result: { text, final, confidence in
                        guard self.recognitionID == id else { return }
                        self.transcript(text, final: final, confidence: confidence)
                    }
                    if self.recognitionID == id {
                        self.commitRecognition()
                    }
                } catch {
                    guard self.recognitionID == id else { return }
                    self.recognitionFailed(error)
                }
            }
            return
        }
        #endif

        guard let recognizer = recognizer else { return }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        request.requiresOnDeviceRecognition = true
        request.taskHint = mode == "approval" ? .confirmation : .dictation
        request.contextualStrings = hints
        task = recognizer.recognitionTask(with: request) { result, error in
            DispatchQueue.main.async {
                guard self.recognitionID == id else { return }
                if let result = result {
                    let scores = result.bestTranscription.segments.map { Double($0.confidence) }.filter { $0 > 0 }
                    let confidence = scores.isEmpty ? nil : scores.reduce(0, +) / Double(scores.count)
                    self.transcript(result.bestTranscription.formattedString, final: result.isFinal, confidence: confidence)
                    if result.isFinal {
                        self.disconnectMicrophone()
                        self.legacyClosed = true
                    }
                }
                if let error = error, result?.isFinal != true {
                    self.recognitionFailed(error)
                }
            }
        }
        if previousAudio.isEmpty {
            var reported = false
            connectMicrophone { buffer in
                request.append(buffer)
                if !reported {
                    reported = true
                    DispatchQueue.main.async { self.recognizerReceiving(id, locale: recognizer.locale) }
                }
            }
        } else {
            recognizerReceiving(id, locale: recognizer.locale)
            previousAudio.forEach { request.append($0) }
            finalizingAt = clock
            request.endAudio()
        }
        finalizeInput = { request.endAudio() }
    }

    private func recognizerReceiving(_ id: Int, locale: Locale) {
        guard id == recognitionID else { return }
        didReceivePCM = true
        if missingTranscripts == 0 {
            speechStatus("ready", "\(backend.title) · \(locale.identifier)")
        }
    }

    private func startWhisper(id: Int) {
        whisperArmed = true
        var reported = false
        connectMicrophone { _ in
            if !reported {
                reported = true
                DispatchQueue.main.async { self.recognizerReceiving(id, locale: Locale(identifier: "en")) }
            }
        }
        finalizeInput = { [weak self] in self?.decodeWhisper(id: id) }
        if finishRequested { finishUtterance() }
    }

    private func decodeWhisper(id: Int, early: Bool = false) {
        if early {
            earlyAttempted = true  // At most one extra decode if the speaker pauses to think.
        } else if let ready = earlyTranscript {
            transcript(ready.text, final: true, confidence: ready.confidence)
            commitRecognition()
            return
        } else if whisperJob != nil {
            emit(["event": "speech_activity", "epoch": epoch, "wait": finalizationLimit])
            return  // The early job is still running. Its completion will now commit the transcript.
        }
        let elapsed = clock - recognitionStarted
        let start = max(audioSince, resumeAt, (activity.start ?? (clock - min(elapsed, 3))) - 0.35)
        let end = early ? clock : inputEndedAt
        let recording = end.map { bridge.replay(after: start, through: $0) } ?? []
        guard let config = whisperConfig, activity.voiced >= 0.12, !recording.isEmpty else {
            if !early { commitRecognition() }
            return
        }
        // Decoding time grows with the recording; giving up early would discard the whole request.
        let seconds = recording.reduce(0.0) { $0 + Double($1.frameLength) / $1.format.sampleRate }
        finalizationLimit = max(14, seconds * 0.5 + 10)
        if !early {
            emit(["event": "speech_activity", "epoch": epoch, "wait": finalizationLimit])
        }
        if let spoken = activity.start, clock - spoken > CaptureBuffer.retention {
            emit(["event": "voice_note", "message":
                "That was longer than \(Int(CaptureBuffer.retention / 60)) minutes, so the beginning was not transcribed."])
        }
        let job = WhisperJob(config, names: whisperNames)
        whisperJob = job
        job.start(recording) { result in
            guard self.recognitionID == id, self.whisperJob === job else { return }
            self.whisperJob = nil
            if self.finalizingAt == 0 {
                // Never emit even a partial before the full pause. Retry a weak result with all the audio.
                if case .success(let preview) = result, !preview.text.isEmpty, preview.confidence >= 0.72 {
                    self.earlyTranscript = preview
                }
                return
            }
            switch result {
            case .success(let transcript):
                self.transcript(transcript.text, final: true, confidence: transcript.confidence)
                self.commitRecognition()
            case .failure(let error):
                self.speechStatus("retrying", error.localizedDescription)
                self.resetRecognition(keepingPendingAudio: true)
                if self.preferredBackend == .auto {
                    self.setupSpeech(after: .whisper)
                } else {
                    emit(["event": "no_transcript", "epoch": self.epoch, "message": error.localizedDescription])
                }
            }
        }
    }

    private func transcript(_ text: String, final: Bool, confidence: Double?) {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        let recovered = speechFailures > 0 || missingTranscripts > 0
        speechFailures = 0
        if recovered {
            missingTranscripts = 0
            let locale = modernLanguage ?? recognizer?.locale
            speechStatus("ready", "\(backend.title) · \(locale?.identifier ?? "on-device")")
        }
        if clean != recognized || final {
            recognized = clean
            heardAt = clock
            finalized = final
            speechConfidence = confidence
            emit(["event": "partial", "text": clean, "epoch": epoch])
        }
    }

    private func recognitionFailed(_ error: Error) {
        let nsError = error as NSError
        let noSpeech = nsError.domain == "kAFAssistantErrorDomain" && nsError.code == 1110
        if !noSpeech {
            speechFailures += 1
            recognitionProblem = "Speech recognizer: \(error.localizedDescription) [\(nsError.code)]"
            speechStatus("retrying", recognitionProblem)
        }
        let retry = !noSpeech && speechFailures >= 2
        if !recognized.isEmpty {
            finalized = false
            commitRecognition()
        } else if activity.voiced >= 0.22 || retryingUtterance || retry {
            recoverEmpty(forceFallback: retry)
        } else {
            resetRecognition(keepingPendingAudio: true)
        }
        restartAt = clock + (noSpeech ? 0.15 : min(5, Double(speechFailures)))
    }

    private func recoverEmpty(forceFallback: Bool = false) {
        let minimum = backend == .whisper && mode == "approval" ? 0.12 : 0.22
        let heardSignal = activity.voiced >= minimum || retryingUtterance
        let receivedPCM = didReceivePCM
        disconnectMicrophone()
        let start = max(audioSince, resumeAt, (activity.start ?? clock) - 0.35)
        let recording = inputEndedAt.map { bridge.replay(after: start, through: $0) } ?? []
        resetRecognition(keepingPendingAudio: true)
        if !heardSignal && !forceFallback { return }
        missingTranscripts += 1
        if preferredBackend == .auto && backend != .legacy && backend != .whisper && !retryingUtterance {
            let previous = backend
            replay = recording
            retryingUtterance = !recording.isEmpty
            speechStatus("retrying", "No transcript from \(previous.title). Switching recognizers…")
            setupSpeech(after: previous)
            return
        }
        retryingUtterance = false
        let message = receivedPCM ? "Audio reached \(backend.title), but no words were recognized." :
            "No usable microphone samples reached \(backend.title)."
        emit(["event": "no_transcript", "epoch": epoch, "message": message])
        if missingTranscripts >= 2 {
            speechStatus("retrying", message)
        }
    }

    private func commitRecognition() {
        guard !recognized.isEmpty else {
            recoverEmpty()
            return
        }
        var event: [String: Any] = ["event": "utterance", "text": recognized, "epoch": epoch, "final": finalized]
        if let confidence = speechConfidence { event["confidence"] = confidence }
        missingTranscripts = 0
        retryingUtterance = false
        resetRecognition(keepingPendingAudio: true)
        if mode == "wake" { wakeHandoff = audioSince }
        emit(event)
    }

    private func finishUtterance() {
        guard finalizingAt == 0 else { return }
        if legacyClosed {
            commitRecognition()
        } else if let finish = finalizeInput {
            finalizingAt = clock
            disconnectMicrophone()
            finish()
        }
    }

    private func speechEvent(_ active: Bool) {
        var fields: [String: Any] = ["event": "speaking", "active": active]
        if let id = playbackRequest { fields["id"] = id }
        emit(fields)
    }

    private func preparePlayback(_ request: Int?) {
        finishPlayback(notify: false)
        playbackRequest = request
        speechEvent(true)
        renderDeadline = clock + 16
    }

    private func pauseMicrophoneForPlayback() {
        clap.reset()
        replay.removeAll()
        retryingUtterance = false
        resetRecognition()
        if !startBargeIn() { stopMicrophone() }
    }

    /// Keep the microphone open through playback, listening only for "Jarvis, stop" and the like.
    private func startBargeIn() -> Bool {
        // Without echo cancellation Jarvis would mostly hear itself.
        guard interruptible, captureRunning, voiceProcessing, ["wake", "music", "listen", "approval", "engine"].contains(mode),
              let input = inputFormat else {
            barge.stop()
            return false
        }
        let request = playbackRequest
        return barge.start(input: input, now: clock, patient: musicGoingOn) { [weak self] phrase in
            guard let self = self, self.playbackRequest == request else { return }
            if phrase == .wake { self.bargedAt = self.clock - 1.8 }
            var fields: [String: Any] = ["event": "barge", "action": phrase.rawValue]
            if let id = request { fields["id"] = id }
            emit(fields)
        }
    }

    /// While music plays, listen only for phrases with Jarvis's name, the same way as over its own voice:
    /// the main recognizer would be transcribing lyrics without end. False when this Mac cannot.
    private func spotOverMusic() -> Bool {
        if barge.active && clock - spotterStarted < 45 { return true }  // Start afresh now and then.
        guard voiceProcessing, let input = inputFormat else { return false }
        let current = epoch
        spotterStarted = clock
        return barge.start(input: input, now: clock, patient: true) { [weak self] phrase in
            guard let self = self, self.epoch == current, self.mode == "music" else { return }
            if phrase == .wake { self.bargeHandoff = self.clock - 1.8 }  // Keep what follows the name.
            self.spotterStarted = -.infinity
            emit(["event": "spotted", "action": phrase.rawValue, "epoch": current])
        }
    }

    private func speak(_ text: String, voice: String, profile: String, request: Int?, interruptible: Bool) {
        guard !text.isEmpty else { return }
        preparePlayback(request)
        self.interruptible = interruptible
        let id = playbackID
        let file = temp.appendingPathComponent("speech-\(id).caf")
        do {
            try FileManager.default.createDirectory(at: temp, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
        } catch {
            playbackError(error.localizedDescription)
            return
        }
        renderedFile = file
        let studio = profile != "natural"
        if let selected = VoiceRenderer.select(voice) {
            let delivery = VoiceRenderer()
            renderer = delivery
            renderFallback = { [weak self] in self?.renderWithSay(text, voice: voice, studio: studio, id: id) }
            if voiceNameReported != selected.identifier {
                voiceNameReported = selected.identifier
                let quality = selected.quality == .premium ? "Premium" :
                    (selected.quality == .enhanced ? "Enhanced" : "standard")
                emit(["event": "voice_note", "message": "Voice: \(selected.name) · \(selected.language) · \(quality)"])
            }
            delivery.render(text, voice: selected, studio: studio, url: file) { ok in
                guard id == self.playbackID else { return }
                self.renderer = nil
                self.renderFallback = nil
                if ok {
                    self.play(file, studio: studio)
                } else {
                    self.renderWithSay(text, voice: voice, studio: studio, id: id)
                }
            }
        } else {
            renderWithSay(text, voice: voice, studio: studio, id: id)
        }
    }

    private func renderWithSay(_ text: String, voice: String, studio: Bool, id: Int) {
        renderDeadline = clock + 15
        if let file = renderedFile { try? FileManager.default.removeItem(at: file) }
        let file = temp.appendingPathComponent("speech-\(id).aiff")
        let source = temp.appendingPathComponent("speech-\(id).txt")
        renderedFile = file
        do {
            try text.write(to: source, atomically: true, encoding: .utf8)
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/say")
            let name = voice == "auto" ? "Daniel" : voice
            process.arguments = ["-v", name, "-r", studio ? "169" : "178",
                                 "-o", file.path, "-f", source.path]
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { child in
                DispatchQueue.main.async {
                    try? FileManager.default.removeItem(at: source)
                    guard id == self.playbackID else {
                        try? FileManager.default.removeItem(at: file)
                        return
                    }
                    self.synthesizing = nil
                    if child.terminationStatus == 0, let rendered = try? AVAudioFile(forReading: file), rendered.length > 0 {
                        self.play(file, studio: studio)
                    } else {
                        self.playDirect(text, voice: voice, studio: studio, id: id)
                    }
                }
            }
            try process.run()
            synthesizing = process
        } catch {
            try? FileManager.default.removeItem(at: source)
            playbackError(error.localizedDescription)
        }
    }

    private func playDirect(_ text: String, voice: String, studio: Bool, id: Int) {
        pauseMicrophoneForPlayback()
        renderDeadline = clock + max(20, Double(text.count) / 8)
        let direct = DirectVoice { ok in
            guard self.playbackID == id else { return }
            if ok {
                self.finishPlayback()
            } else {
                self.playbackError("The macOS voice returned no audio. Check the output device and installed voice.")
            }
        }
        directVoice = direct
        direct.play(text, voice: VoiceRenderer.select(voice), studio: studio)
    }

    private func play(_ url: URL, studio: Bool) {
        let id = playbackID
        pauseMicrophoneForPlayback()
        do {
            try output.play(url, studio: studio) { value in
                guard self.playbackID == id else { return }
                emit(["event": "level", "source": "speaker", "value": value])
            } finished: {
                guard self.playbackID == id else { return }
                self.finishPlayback()
            }
            playingOutput = true
        } catch {
            output.stop()
            do {
                let fallback = try AVAudioPlayer(contentsOf: url)
                guard fallback.duration > 0 else { throw CocoaError(.fileReadCorruptFile) }
                fallback.isMeteringEnabled = true
                guard fallback.play() else {
                    playbackError("No audio output is available.")
                    return
                }
                player = fallback
            } catch {
                playbackError(error.localizedDescription)
            }
        }
    }

    private func playbackError(_ message: String) {
        emit(["event": "error", "source": "speaker", "message": message])
        finishPlayback()
    }

    private func finishPlayback(notify: Bool = true) {
        let played = audioPlaying
        playbackID += 1
        renderer?.stop()
        renderer = nil
        renderFallback = nil
        directVoice?.stop()
        directVoice = nil
        if synthesizing?.isRunning == true { synthesizing?.terminate() }
        synthesizing = nil
        player?.stop()
        player = nil
        if playingOutput {
            output.stop()
            playingOutput = false
        }
        if let file = renderedFile {
            try? FileManager.default.removeItem(at: file)
            renderedFile = nil
        }
        let barged = bargedAt
        barge.stop()
        bargedAt = nil
        interruptible = false
        if played, let barged = barged {
            resumeAt = barged  // You talked over it: keep what you were saying.
            audioSince = barged
            bargeHandoff = barged
        } else if played {
            bridge.setRecording(from: nil)  // Drop anything buffered while Jarvis was talking.
            // Wait for the speaker and room echo to fall quiet before restarting capture.
            resumeAt = max(resumeAt, clock + 0.25)
        }
        updatePCMRecording()
        if notify { speechEvent(false) }
        playbackRequest = nil
    }

    /// So that music is not offered during a call, over other sound, while you work, or to a locked screen.
    private func reportOtherAudio() {
        guard clock - otherAudioChecked >= 1 else { return }
        otherAudioChecked = clock
        // Only that the keyboard or mouse was just used, never what was typed or where.
        if let any = CGEventType(rawValue: ~0),
           CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: any) < 1.5 {
            emit(["event": "input"])
        }
        let (playing, chrome, microphone) = OtherAudio.playing()
        let locked = (CGSessionCopyCurrentDictionary() as? [String: Any])?["CGSSessionScreenIsLocked"] as? Bool ?? false
        guard playing != otherAudio || chrome != chromeAudio || microphone != microphoneElsewhere
                || locked != screenLocked else { return }
        otherAudio = playing
        chromeAudio = chrome
        microphoneElsewhere = microphone
        screenLocked = locked
        emit(["event": "other_audio", "playing": playing, "chrome": chrome, "microphone": microphone,
              "locked": locked])
    }

    func tick() {
        reportOtherAudio()
        if clock > renderDeadline {
            if let renderFallback = renderFallback, renderer != nil {
                renderer?.stop()
                renderer = nil
                self.renderFallback = nil
                renderFallback()
            } else if synthesizing != nil || directVoice != nil {
                playbackError("The macOS voice did not finish rendering.")
            }
        }
        if let player = player {
            if player.isPlaying {
                player.updateMeters()
                let volume = pow(10, Double(player.averagePower(forChannel: 0)) / 20)
                emit(["event": "level", "source": "speaker", "value": min(1, volume * 4)])
            } else {
                finishPlayback()
            }
        }

        guard !audioPlaying, clock >= resumeAt, mode != "off", microphoneReady else { return }
        if captureRunning && !engine.isRunning {
            resetRecognition()
            stopMicrophone()
        }
        if !captureRunning {
            updatePCMRecording()
            startMicrophone()
            if !captureRunning {
                resumeAt = clock + 5
            }
        }
        guard captureRunning, speechReady, mode != "meter" else { return }
        if mode == "music" && spotOverMusic() { return }
        if task == nil, modernTask == nil, !whisperArmed {
            if clock >= restartAt { startRecognition() }
            return
        }
        if finalizingAt > 0 {
            if legacyClosed || clock - finalizingAt > finalizationLimit { commitRecognition() }
            return
        }
        let minimum = backend == .whisper && mode == "approval" ? 0.12 : 0.22
        let pause = SpeechActivity.pause(after: recognized, answering: mode == "approval", voiced: activity.voiced)
        if legacyClosed || activity.hasEnded(at: clock, minimumVoiced: minimum, pause: pause) ||
            (heardAt > 0 && activity.voiced < 0.22 && clock - heardAt >= SpeechActivity.endPause) {
            finishUtterance()
        } else if predecode, whisperArmed, !earlyAttempted,
                  activity.hasEnded(at: clock, pause: SpeechActivity.decodePause),
                  let start = activity.start, clock - start < 20 {
            decodeWhisper(id: recognitionID, early: true)
        } else if clock - recognitionStarted > 45, heardAt == 0, activity.voiced < 0.22,
                  activity.last.map({ clock - $0 >= SpeechActivity.endPause }) ?? true {
            resetRecognition(keepingPendingAudio: true)
        } else if finalizeInput != nil, !didReceivePCM, clock - recognitionStarted > 8 {
            recognitionFailed(SpeechInputError.empty)
        }
    }

    func close() {
        preparation?.cancel()
        finishPlayback(notify: false)
        resetRecognition()
        stopMicrophone()
        try? FileManager.default.removeItem(at: temp)
    }
}

let audio = Audio()
DispatchQueue.global().async {
    while let line = readLine() {
        guard let data = line.data(using: .utf8),
              let message = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { continue }
        DispatchQueue.main.async { audio.handle(message) }
    }
    DispatchQueue.main.async {
        audio.close()
        exit(0)
    }
}
Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { _ in audio.tick() }
RunLoop.main.run()
