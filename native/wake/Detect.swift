// The listener's decisions, kept free of AppKit and the microphone so they can be tested.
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

enum WakePhrase: String {
    case hey, hello

    private static let greetings: [String: WakePhrase] = ["hey": .hey, "hay": .hey, "hello": .hello, "hallo": .hello]
    // "Javis", "Javas" and "Javi" are accepted too. The recognizer often spells them "javies" or "javez",
    // and "javaas", "javers" or "javavis". "Java", "Javier" and "Harvey" are other people's words.
    private static let names: Set<String> = [
        "jarvis", "jervis", "jarves",
        "javis", "javies", "javez",
        "javas", "javaas", "javers", "javavis",
        "javi",
    ]

    /// The wake phrases in what the recognizer heard: a greeting directly followed by the name.
    static func heard(in text: String) -> [WakePhrase] {
        let words = text.lowercased().split { !$0.isLetter }.map(String.init)
        return zip(words, words.dropFirst()).compactMap { greeting, name in
            names.contains(name) ? greetings[greeting] : nil
        }
    }
}

struct RunningJarvis: Equatable {
    let pid: Int32
    let tty: String // Such as /dev/ttys003.

    /// Find Jarvis in the output of `ps -axo pid=,tty=,command=`.
    static func find(inProcessList list: String) -> RunningJarvis? {
        let launcher = #"(?i)^\S*python\S*( -\S+)* (\S.*/)?run-jarvis( |$)|^\S*python\S*( -\S+)* -m jarvis( |$)"#
        for line in list.split(separator: "\n") {
            let fields = line.split(separator: " ", maxSplits: 2, omittingEmptySubsequences: true)
            guard fields.count == 3, let pid = Int32(fields[0]), fields[1] != "??" else { continue }
            let command = fields[2].trimmingCharacters(in: .whitespaces)
            guard command.range(of: launcher, options: .regularExpression) != nil,
                  command.range(of: #" (--version|--help|-h|--voice-test)( |$)"#, options: .regularExpression) == nil
            else { continue }
            return RunningJarvis(pid: pid, tty: "/dev/" + fields[1])
        }
        return nil
    }

    /// Jarvis holds a lock on this file while it runs, which also covers a launcher under another name.
    static func holding(_ file: URL) -> RunningJarvis? {
        let descriptor = open(file.path, O_RDONLY)
        guard descriptor >= 0 else { return nil }
        defer { close(descriptor) }
        if flock(descriptor, LOCK_SH | LOCK_NB) == 0 {
            flock(descriptor, LOCK_UN)
            return nil // Nobody holds it: left over from a run that ended.
        }
        let fields = (try? String(contentsOf: file, encoding: .utf8))?.split(whereSeparator: \.isWhitespace) ?? []
        guard fields.count == 2, let pid = Int32(fields[0]) else { return nil }
        return RunningJarvis(pid: pid, tty: String(fields[1]))
    }
}

/// Stored in ~/.jarvis/wake.json, which Jarvis also reads.
struct Settings: Codable, Equatable {
    var hey = true
    var hello = true
    var clap = true
    var ignoreClapsWhilePlaying = true
    var builtInMicrophone = true   // A Bluetooth microphone would drop music to call quality.
    var raiseOnCall = true
    var root = ""                  // The Jarvis checkout; empty uses the one the app was built from.
    var workspace = ""             // Where agents start; empty uses the checkout.
    var arguments: [String] = []   // Extra options for run-jarvis.

    enum CodingKeys: String, CodingKey {
        case hey, hello, clap, root, workspace, arguments
        case ignoreClapsWhilePlaying = "ignore_claps_while_playing"
        case builtInMicrophone = "built_in_microphone"
        case raiseOnCall = "raise_on_call"
    }

    init() {}

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        func read<T: Decodable>(_ key: CodingKeys, _ fallback: T) -> T {
            (try? values.decodeIfPresent(T.self, forKey: key)) ?? fallback
        }
        hey = read(.hey, hey)
        hello = read(.hello, hello)
        clap = read(.clap, clap)
        ignoreClapsWhilePlaying = read(.ignoreClapsWhilePlaying, ignoreClapsWhilePlaying)
        builtInMicrophone = read(.builtInMicrophone, builtInMicrophone)
        raiseOnCall = read(.raiseOnCall, raiseOnCall)
        root = read(.root, root)
        workspace = read(.workspace, workspace)
        arguments = read(.arguments, arguments)
    }

    var listensForAnything: Bool { hey || hello || clap }

    func allows(_ phrase: WakePhrase) -> Bool { phrase == .hey ? hey : hello }

    static func load(_ file: URL) -> Settings {
        (try? JSONDecoder().decode(Settings.self, from: Data(contentsOf: file))) ?? Settings()
    }

    func save(_ file: URL) throws {
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        try encoder.encode(self).write(to: file, options: .atomic)
    }
}

/// The line typed into a new terminal window to start Jarvis.
/// `listen` opens the listening window on the Mac. A start from the phone leaves it closed.
func launchCommand(root: String, workspace: String, arguments: [String], listen: Bool = true) -> String {
    func quoted(_ value: String) -> String { "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'" }
    let run = ([root + "/run-jarvis"] + (listen ? ["--listen"] : []) + arguments).map(quoted).joined(separator: " ")
    return "cd \(quoted(workspace.isEmpty ? root : workspace)) && \(run)"
}

/// A value as an AppleScript string literal.
func appleString(_ value: String) -> String {
    "\"" + value.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
}

let iTerm = "com.googlecode.iterm2"
let terminal = "com.apple.Terminal"

/// Select the window and tab whose terminal Jarvis is running in.
/// Everything is read first and then addressed by id: selecting reorders the windows.
func raiseScript(_ application: String, tty: String) -> String {
    if application == iTerm {
        return """
        tell application id "\(iTerm)"
          repeat with aWindow in windows
            set tabNumber to 0
            repeat with aTab in tabs of aWindow
              set tabNumber to tabNumber + 1
              set paneNumber to 0
              repeat with aSession in sessions of aTab
                set paneNumber to paneNumber + 1
                if tty of aSession is \(appleString(tty)) then
                  set windowNumber to id of aWindow
                  try
                    set miniaturized of window id windowNumber to false
                  end try
                  select window id windowNumber
                  select tab tabNumber of window id windowNumber
                  select session paneNumber of tab tabNumber of window id windowNumber
                  activate
                  return "found"
                end if
              end repeat
            end repeat
          end repeat
        end tell
        return ""
        """
    }
    return """
    tell application id "\(terminal)"
      repeat with aWindow in windows
        set tabNumber to 0
        repeat with aTab in tabs of aWindow
          set tabNumber to tabNumber + 1
          if tty of aTab is \(appleString(tty)) then
            set windowNumber to id of aWindow
            set miniaturized of window id windowNumber to false
            set selected of tab tabNumber of window id windowNumber to true
            set index of window id windowNumber to 1
            activate
            return "found"
          end if
        end repeat
      end repeat
    end tell
    return ""
    """
}

func launchScript(_ application: String, command: String) -> String {
    if application == iTerm {
        return """
        set wasRunning to application id "\(iTerm)" is running
        tell application id "\(iTerm)"
          activate
          if (not wasRunning) and (count of windows) > 0 then
            set target to current window
          else
            set target to (create window with default profile)
          end if
          tell current session of target to write text \(appleString(command))
        end tell
        """
    }
    return """
    tell application id "\(terminal)"
      activate
      do script \(appleString(command))
    end tell
    """
}
