import CoreAudio
import Foundation

/// Whether other applications are playing sound (any besides Chrome, and Chrome itself, told apart because the
/// extension can say which of Chrome's tabs is the music), and whether any of them has a microphone open, as in
/// a call. Needs macOS 14.4 and no permission.
enum OtherAudio {
    /// Always listening for "Hey Siri" is not a call.
    private static let listeners = ["com.apple.CoreSpeech", "com.apple.corespeechd", "local.jarvis"]

    static func playing() -> (other: Bool, chrome: Bool, microphone: Bool) {
        var found = (other: false, chrome: false, microphone: false)
        guard #available(macOS 14.4, *) else { return found }
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyProcessObjectList,
                                                 mScope: kAudioObjectPropertyScopeGlobal,
                                                 mElement: kAudioObjectPropertyElementMain)
        let system = AudioObjectID(kAudioObjectSystemObject)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr else { return found }
        var processes = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
        guard AudioObjectGetPropertyData(system, &address, 0, nil, &size, &processes) == noErr else { return found }
        for process in processes {
            func read<T>(_ selector: AudioObjectPropertySelector, into value: inout T) -> Bool {
                var property = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                                          mElement: kAudioObjectPropertyElementMain)
                var length = UInt32(MemoryLayout<T>.size)
                return withUnsafeMutableBytes(of: &value) { bytes in
                    AudioObjectGetPropertyData(process, &property, 0, nil, &length, bytes.baseAddress!) == noErr
                }
            }
            var output: UInt32 = 0
            var input: UInt32 = 0
            var pid: Int32 = 0
            var bundle: Unmanaged<CFString>?
            _ = read(kAudioProcessPropertyIsRunningOutput, into: &output)
            _ = read(kAudioProcessPropertyIsRunningInput, into: &input)
            guard output != 0 || input != 0, read(kAudioProcessPropertyPID, into: &pid), pid != getpid() else { continue }
            let name = read(kAudioProcessPropertyBundleID, into: &bundle)
                ? (bundle?.takeRetainedValue() as String? ?? "") : ""
            if input != 0, !listeners.contains(where: name.hasPrefix) { found.microphone = true }
            guard output != 0 else { continue }
            if name.hasPrefix("com.google.Chrome") {
                found.chrome = true
            } else {
                found.other = true
            }
        }
        return found
    }
}
