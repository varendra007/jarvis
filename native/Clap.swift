// The double-clap detector, shared by Jarvis and the menu bar app and kept free of both so it can be tested.
import Foundation

/// Two sharp claps with quiet before, between and after them.
///
/// Music and speech also have sharp peaks, but their sound carries on. A clap dies away at once,
/// so anything that keeps sounding, or a third hit, is rejected.
struct ClapDetector {
    var minimumPeak: Float = 0.2
    private static let frame = 0.01
    private static let decay = 0.12      // A clap and its room echo are over by now.
    private static let gap = 0.16...0.70 // Between the two onsets.
    private static let settle = 0.45     // Least quiet needed after the second clap.
    private static let holdoff = 1.2     // After a rejection, so that a beat is never read in pieces.
    private var pending: [Float] = []
    private var now = 0.0
    private var history: [Float] = []    // Loudness of the last quarter second.
    private var first: (time: Double, level: Float)?
    private var second: (time: Double, level: Float, interval: Double)?
    private var blockedUntil = 0.0

    mutating func reset() {
        self = ClapDetector(minimumPeak: minimumPeak)
    }

    /// Feed mono samples in order. True once, when a double clap has just been confirmed.
    mutating func feed(_ samples: UnsafeBufferPointer<Float>, rate: Double) -> Bool {
        pending.append(contentsOf: samples)
        let size = max(1, Int(rate * Self.frame))
        var clapped = false
        var start = 0
        while start + size <= pending.count {
            var power: Float = 0
            var peak: Float = 0
            for sample in pending[start..<start + size] {
                power += sample * sample
                peak = max(peak, abs(sample))
            }
            clapped = observe(rms: (power / Float(size)).squareRoot(), peak: peak) || clapped
            start += size
        }
        pending.removeFirst(start)
        return clapped
    }

    private mutating func observe(rms: Float, peak: Float) -> Bool {
        now += Self.frame
        defer {
            history.append(rms)
            if history.count > 25 { history.removeFirst() }
        }
        let sharp = peak >= minimumPeak && rms >= 0.03

        if let second = second {
            if now - second.time > Self.decay, rms > max(0.015, second.level * 0.25) {
                reject()
            } else if now - second.time >= max(Self.settle, second.interval * 1.2 + 0.05) {
                // Waiting longer than the claps were apart means a steady beat has shown its third hit.
                forget()
                return true
            }
            return false
        }
        if let first = first {
            let since = now - first.time
            if since <= Self.decay {
                self.first?.level = max(first.level, rms)
            } else if rms > max(0.015, first.level * 0.25) {
                if sharp, Self.gap.contains(since), rms > first.level * 0.25, rms < first.level * 4 {
                    second = (now, rms, since)
                } else {
                    reject()
                }
            } else if since > Self.gap.upperBound {
                forget()
            }
            return false
        }
        if now < blockedUntil {
            if sharp { blockedUntil = now + Self.holdoff }
        } else if sharp, (history.max() ?? 0) < rms * 0.25 {
            first = (now, rms)
        }
        return false
    }

    private mutating func forget() {
        first = nil
        second = nil
    }

    private mutating func reject() {
        forget()
        blockedUntil = now + Self.holdoff
    }
}
