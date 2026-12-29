// The listener's decisions, kept free of AppKit and the microphone so they can be tested.
import Foundation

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

/// Whether schedule.json holds a reminder whose time has come. Anything else in it waits for Jarvis.
func reminderDue(_ schedule: Data, now: Date) -> Bool {
    let items = (try? JSONSerialization.jsonObject(with: schedule)) as? [[String: Any]] ?? []
    return items.contains { item in
        guard item["action"] as? String == "remind", let due = item["due"] as? Double else { return false }
        return due <= now.timeIntervalSince1970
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
