import AVFoundation
import Foundation

@main
struct NativeSpeechCheck {
    static func main() async throws {
        var activity = SpeechActivity()
        var detected = false
        let start = 100.0
        for frame in 0..<20 {
            let rms: Float = frame == 7 ? 0.05 : 0.001
            detected = activity.observe(rms: rms, peak: rms * 4, at: start + Double(frame) * 0.02) || detected
        }
        precondition(!detected && !activity.hasEnded(at: start + 1), "A tap or click must not end a speech turn")
        activity.reset()
        for frame in 0..<27 {
            detected = activity.observe(rms: 0.008, peak: 0.03, at: start + Double(frame) * 0.02) || detected
        }
        precondition(detected && !activity.hasEnded(at: start + 1.35), "Keep recording during a brief pause between words")
        precondition(!activity.hasEnded(at: start + 2.3), "Keep recording through a pause to think")
        precondition(activity.hasEnded(at: start + 2.6), "Finish voiced input after a pause even before a transcript exists")
        for said in ["Stop.", "Hey, Jarvis, stop!", "Jarvis stop all"] {
            precondition(SpeechActivity.pause(after: said, answering: false) == SpeechActivity.quickPause,
                         "A short stop command acts after a brief silence")
        }
        precondition(SpeechActivity.pause(after: "No.", answering: true) == SpeechActivity.quickPause,
                     "A refusal of a pending action acts after a brief silence")
        precondition(SpeechActivity.pause(after: "No.", answering: false) == SpeechActivity.endPause,
                     "Outside an approval, \"no\" is usually the start of a sentence")
        for said in ["Yes.", "Okay", "Go ahead", "Yes, but", "Approve", "Stop the second agent", ""] {
            precondition(SpeechActivity.pause(after: said, answering: true) == SpeechActivity.endPause,
                         "Agreement and unfinished requests keep the full pause: \(said)")
        }
        precondition(SpeechActivity.pause(after: "", answering: false, voiced: 1.5) == SpeechActivity.shortPause &&
                     SpeechActivity.pause(after: "What's the time?", answering: false, voiced: 1.5) == SpeechActivity.shortPause,
                     "A short sentence is taken soon after it ends")
        precondition(SpeechActivity.pause(after: "", answering: false, voiced: 6) == SpeechActivity.endPause &&
                     SpeechActivity.pause(after: "Can you", answering: false, voiced: 0.6) == SpeechActivity.endPause &&
                     SpeechActivity.pause(after: "Yes", answering: true, voiced: 0.4) == SpeechActivity.endPause,
                     "Long talk, an unfinished sentence and an answer to an approval keep the full pause")
        precondition(activity.hasEnded(at: start + 1.4, pause: SpeechActivity.quickPause) &&
                     !activity.hasEnded(at: start + 1.4), "The brief silence applies only where it is asked for")
        precondition(activity.hasEnded(at: start + 1.8, pause: SpeechActivity.decodePause) &&
                     !activity.hasEnded(at: start + 1.8), "Whisper may start decoding but must not send the request")
        _ = activity.observe(rms: 0.008, peak: 0.03, at: start + 1.9)
        precondition(activity.last == start + 1.9 && activity.start == start &&
                     !activity.hasEnded(at: start + 2.6), "Resuming during decode keeps both halves of the request")
        activity.reset()
        for frame in 0..<1250 {
            let now = start + Double(frame) * 0.02
            _ = activity.observe(rms: 0.008, peak: 0.03, at: now)
            precondition(!activity.hasEnded(at: now), "Keep recording while speech continues past 22 seconds")
        }
        precondition(activity.hasEnded(at: start + 27.1), "Finish the long utterance when speech stops")

        let input = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 2)!
        let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000, channels: 1, interleaved: true)!
        let adapter = try SpeechPCM(input: input, target: target)
        let source = AVAudioPCMBuffer(pcmFormat: input, frameCapacity: 960)!
        source.frameLength = 960
        for i in 0..<960 {
            source.floatChannelData![0][i] = 0
            source.floatChannelData![1][i] = 0.15 * sin(Float(i) * 0.08)
        }
        let transcribedInput = try adapter.convert(source)!
        precondition(transcribedInput.frameLength > 280 && transcribedInput.frameLength <= 320,
                     "Convert 20 ms of stereo capture into a 16 kHz mono recognizer buffer")
        let mono = transcribedInput.int16ChannelData![0]
        precondition((0..<Int(transcribedInput.frameLength)).contains { abs(Int(mono[$0])) > 100 },
                     "The conversion must preserve mic audio present on the second channel")

        let microphoneFormat = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1)!
        let raw = microphonePCM(source, mono: microphoneFormat, voiceProcessing: false)!
        precondition(raw.buffer.floatChannelData![0][100] == source.floatChannelData![1][100],
                     "Raw capture must also work when the mic is on the second channel")

        let layout = AVAudioChannelLayout(layoutTag: kAudioChannelLayoutTag_DiscreteInOrder | 9)!
        let processedFormat = AVAudioFormat(standardFormatWithSampleRate: 48_000, channelLayout: layout)
        let processed = AVAudioPCMBuffer(pcmFormat: processedFormat, frameCapacity: 2)!
        processed.frameLength = 2
        for channel in 0..<9 {
            processed.floatChannelData![channel][0] = channel == 0 ? 0.125 : 0.75
            processed.floatChannelData![channel][1] = channel == 0 ? -0.125 : 0.75
        }
        let capture = microphonePCM(processed, mono: microphoneFormat, voiceProcessing: true)!
        processed.floatChannelData![0][0] = 0
        precondition(capture.buffer.format.channelCount == 1 && capture.buffer.frameLength == 2 &&
                     capture.buffer.floatChannelData![0][0] == 0.125 &&
                     capture.buffer.floatChannelData![0][1] == -0.125 &&
                     capture.rms == 0.125 && capture.peak == 0.125,
                     "Recognize and meter the owned processed microphone channel from the nine-channel tap")

        let bridge = CaptureBuffer()
        bridge.setRecording(from: start)
        bridge.append(raw.buffer, at: start)
        bridge.append(capture.buffer, at: start + 0.02)
        var delivered: [AVAudioPCMBuffer] = []
        bridge.connect(after: start) { delivered.append($0) }
        bridge.append(raw.buffer, at: start + 0.04)
        guard let end = bridge.disconnect() else { preconditionFailure("The recognizer received no audio") }
        precondition(end == start + 0.04 && delivered.count == 2 &&
                     delivered[0] === capture.buffer && delivered[1] === raw.buffer,
                     "Deliver buffered and live audio once, in order, without crossing the start cutoff")

        bridge.append(capture.buffer, at: start + 0.06)
        precondition(bridge.replay(after: start, through: end).count == 2,
                     "Retry only the audio delivered to the previous recognizer")
        delivered.removeAll()
        bridge.connect(after: end) { delivered.append($0) }
        _ = bridge.disconnect()
        precondition(delivered.count == 1 && delivered[0] === capture.buffer,
                     "Preserve audio captured while the previous recognizer was finishing")
        bridge.setRecording(from: nil)
        bridge.append(raw.buffer, at: start + 0.08)
        precondition(bridge.replay(after: start, through: start + 1).isEmpty,
                     "Discard retained and newly arriving audio when recording is suspended")
        let long = CaptureBuffer()
        long.setRecording(from: start)
        for index in 1...900 {
            long.append(capture.buffer, at: start + Double(index) * 0.1)
        }
        precondition(long.replay(after: start, through: start + 91).count == 900,
                     "Keep the opening words of a 90 second request")

        print("PASS microphone channel selection, audio ownership, handoff, resampling, and speech endpoint detection")
    }
}
