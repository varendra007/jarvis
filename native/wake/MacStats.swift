// What the phone's Mac panel shows: processor, memory, battery and disk.
import Foundation
import IOKit.ps

final class MacStats {
    private var last: (busy: Double, total: Double)?

    func read() -> [String: Any] {
        var stats: [String: Any] = [:]
        if let cpu = processor() { stats["cpu"] = cpu }
        if let memory = memory() { stats["memory"] = memory }
        let battery = Self.battery()
        if let level = battery.level { stats["battery"] = level }
        stats["charging"] = battery.plugged
        let home = URL(fileURLWithPath: NSHomeDirectory())
        if let values = try? home.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey,
                                                           .volumeTotalCapacityKey]),
           let free = values.volumeAvailableCapacityForImportantUsage, let total = values.volumeTotalCapacity, total > 0 {
            stats["disk_free_gb"] = Int(free / 1_000_000_000)
            stats["disk"] = Int((1 - Double(free) / Double(total)) * 100)
        }
        return stats
    }

    /// Percent busy since the last call.
    private func processor() -> Int? {
        var info = host_cpu_load_info()
        var count = mach_msg_type_number_t(MemoryLayout<host_cpu_load_info>.stride / MemoryLayout<integer_t>.stride)
        let result = withUnsafeMutablePointer(to: &info) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                host_statistics(mach_host_self(), HOST_CPU_LOAD_INFO, $0, &count)
            }
        }
        guard result == KERN_SUCCESS else { return nil }
        let ticks = info.cpu_ticks
        let busy = Double(ticks.0) + Double(ticks.1) + Double(ticks.3)
        let total = busy + Double(ticks.2)
        defer { last = (busy, total) }
        guard let before = last, total > before.total else { return nil }
        return Int((busy - before.busy) / (total - before.total) * 100)
    }

    private func memory() -> Int? {
        var info = vm_statistics64()
        var count = mach_msg_type_number_t(MemoryLayout<vm_statistics64>.stride / MemoryLayout<integer_t>.stride)
        let result = withUnsafeMutablePointer(to: &info) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                host_statistics64(mach_host_self(), HOST_VM_INFO64, $0, &count)
            }
        }
        guard result == KERN_SUCCESS else { return nil }
        let pages = Double(info.active_count) + Double(info.wire_count) + Double(info.compressor_page_count)
        return min(100, Int(pages * Double(getpagesize()) / Double(ProcessInfo.processInfo.physicalMemory) * 100))
    }

    static func battery() -> (level: Int?, plugged: Bool) {
        guard let blob = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
              let sources = IOPSCopyPowerSourcesList(blob)?.takeRetainedValue() as? [CFTypeRef] else { return (nil, true) }
        for source in sources {
            guard let info = IOPSGetPowerSourceDescription(blob, source)?.takeUnretainedValue() as? [String: Any],
                  let level = info[kIOPSCurrentCapacityKey] as? Int else { continue }
            return (level, info[kIOPSPowerSourceStateKey] as? String == kIOPSACPowerValue)
        }
        return (nil, true) // A desktop Mac.
    }
}
