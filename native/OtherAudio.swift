import CoreAudio
import Foundation

/// Whether other applications are playing sound: any besides Chrome, and Chrome itself. They are told apart
/// because the extension can say which of Chrome's tabs is the music. Needs macOS 14.4 and no permission.
enum OtherAudio {
    static func playing() -> (other: Bool, chrome: Bool) {
        var found = (other: false, chrome: false)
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
            var running: UInt32 = 0
            var pid: Int32 = 0
            var bundle: Unmanaged<CFString>?
            guard read(kAudioProcessPropertyIsRunningOutput, into: &running), running != 0,
                  read(kAudioProcessPropertyPID, into: &pid), pid != getpid() else { continue }
            if read(kAudioProcessPropertyBundleID, into: &bundle), let name = bundle?.takeRetainedValue(),
               (name as String).hasPrefix("com.google.Chrome") {
                found.chrome = true
            } else {
                found.other = true
            }
        }
        return found
    }
}
