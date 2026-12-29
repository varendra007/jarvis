// Jarvis Wake: a menu bar app that waits for "Hey Jarvis", "Hello Jarvis" or a double clap and opens Jarvis.
// It also holds the link to a paired iPhone, which can start Jarvis when it is not running.
import AppKit
import AVFoundation
import ServiceManagement

private var jarvisHome: URL {
    let custom = ProcessInfo.processInfo.environment["JARVIS_HOME"]
    return URL(fileURLWithPath: (custom ?? "~/.jarvis" as String).expandingTilde, isDirectory: true)
}

private extension String {
    var expandingTilde: String { (self as NSString).expandingTildeInPath }
}

private let logFile = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
    .appendingPathComponent("Logs/Jarvis Wake.log")

/// States and triggers only. Nothing that was heard is ever written.
private func log(_ message: String) {
    let line = "\(ISO8601DateFormatter().string(from: Date())) \(message)\n"
    let size = (try? FileManager.default.attributesOfItem(atPath: logFile.path)[.size]) as? Int ?? 0
    if size > 200_000 { try? FileManager.default.removeItem(at: logFile) }
    if let handle = try? FileHandle(forWritingTo: logFile) {
        defer { try? handle.close() }
        _ = try? handle.seekToEnd()
        try? handle.write(contentsOf: Data(line.utf8))
    } else {
        try? line.write(to: logFile, atomically: true, encoding: .utf8)
    }
}

private func output(_ path: String, _ arguments: [String]) -> String {
    let process = Process()
    let pipe = Pipe()
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = arguments
    process.standardOutput = pipe
    process.standardError = FileHandle.nullDevice
    guard (try? process.run()) != nil else { return "" }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    return String(decoding: data, as: UTF8.self)
}

private func runningJarvis() -> RunningJarvis? {
    RunningJarvis.find(inProcessList: output("/bin/ps", ["-axo", "pid=,tty=,command="]))
        ?? RunningJarvis.holding(jarvisHome.appendingPathComponent("running"))
}

private func isRunning(_ bundle: String) -> Bool {
    !NSRunningApplication.runningApplications(withBundleIdentifier: bundle).isEmpty
}

private struct ScriptFailure: Error {
    let code: Int
    let message: String
}

@discardableResult
private func appleScript(_ source: String) throws -> String {
    var problem: NSDictionary?
    let result = NSAppleScript(source: source)?.executeAndReturnError(&problem)
    if let problem = problem {
        throw ScriptFailure(code: problem[NSAppleScript.errorNumber] as? Int ?? 0,
                            message: problem[NSAppleScript.errorMessage] as? String ?? "AppleScript failed")
    }
    return result?.stringValue ?? ""
}

@MainActor
final class Controller: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let engine = WakeEngine()
    private let microphone = Microphone()
    private var settings = Settings()
    private let settingsFile = jarvisHome.appendingPathComponent("wake.json")
    private let showFile = jarvisHome.appendingPathComponent("show")
    private var shown = Date()
    private var allowed = false
    private var pausedUntil: Date?
    private var away: Set<String> = [] // Reasons the user is not there: asleep, locked, another user.
    private var jarvis: RunningJarvis?
    private var launching: Date?
    private var reminding: Process? // Giving a reminder while Jarvis is closed.
    private var reminded = Date.distantPast
    private var quietUntil = Date.distantPast
    private var problem = ""
    private var state = ""
    private var timers: [Timer] = []
    private let phone = PhoneServer(home: jarvisHome)
    private let stats = MacStats()
    private var awake: NSObjectProtocol? // Held so that a Mac on charger does not idle to sleep while paired.

    func applicationDidFinishLaunching(_ notification: Notification) {
        log("Started")
        settings = Settings.load(settingsFile)
        if !FileManager.default.fileExists(atPath: settingsFile.path) { save() }
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        engine.onTrigger = { [weak self] reason in
            // Leave the audio callback before the microphone is torn down.
            DispatchQueue.main.async { self?.woken(by: reason) }
        }
        engine.onProblem = { [weak self] message in
            log(message)
            self?.problem = message
        }
        engine.audioIsPlaying = { AudioDevices.outputInUse() }
        watchForAbsence()
        firstRun()
        linkPhone()
        jarvis = runningJarvis()
        timers = [
            Timer.scheduledTimer(withTimeInterval: 2.5, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.poll() }
            },
            Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.answerCall() }
            },
        ]
        AVCaptureDevice.requestAccess(for: .audio) { granted in
            DispatchQueue.main.async {
                self.allowed = granted
                log(granted ? "Microphone allowed" : "Microphone refused")
                self.refresh()
                self.askToControlTerminal()
            }
        }
        Task { @MainActor in
            do {
                try await engine.prepare { log($0) }
                log("Speech model ready")
            } catch {
                problem = "Wake phrases are unavailable: \(error.localizedDescription)"
                log(problem)
            }
            refresh()
        }
        refresh()
    }

    /// Opening the app again is a request for Jarvis.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openJarvis()
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        phone.stop()
        microphone.stop()
        engine.stop()
        log("Quit")
    }

    private func firstRun() {
        // Not from the disk image or a build folder: the login item would point at a copy that goes away.
        guard !UserDefaults.standard.bool(forKey: "registered"),
              Bundle.main.bundlePath.hasPrefix("/Applications/") else { return }
        do {
            try SMAppService.mainApp.register()
            UserDefaults.standard.set(true, forKey: "registered")
            log("Added to login items")
        } catch {
            log("Could not add the login item: \(error.localizedDescription)")
        }
    }

    private func linkPhone() {
        phone.log = { log($0) }
        // From the folder Jarvis runs from, like Jarvis itself, so a change to the page needs no rebuild here.
        phone.webRoot = (Bundle.main.object(forInfoDictionaryKey: "JarvisRoot") as? String)
            .map { URL(fileURLWithPath: $0, isDirectory: true).appendingPathComponent("web", isDirectory: true) }
        phone.startJarvis = { [weak self] done in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { done(self?.startForPhone() ?? "Jarvis Wake is quitting.") }
            }
        }
        phone.status = { [weak self] done in
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let self = self else { return }
                    var value = self.stats.read()
                    value["running"] = self.jarvis != nil
                    value["starting"] = self.launching != nil
                    value["problem"] = self.problem
                    value["locked"] = self.away.contains("screen locked")
                    done(value)
                }
            }
        }
        phone.start()
    }

    /// The phone asked for Jarvis. Returns "" or why it could not be opened; nothing pops up on the Mac.
    private func startForPhone() -> String {
        jarvis = runningJarvis()
        guard jarvis == nil, launching == nil else { return "" }
        let failure = start(listen: false)
        refresh()
        return failure
    }

    private func stayAwake() {
        let wanted = phone.isPaired && MacStats.battery().plugged
        if wanted, awake == nil {
            awake = ProcessInfo.processInfo.beginActivity(options: .idleSystemSleepDisabled,
                                                          reason: "A paired iPhone can reach Jarvis")
        } else if !wanted, let held = awake {
            ProcessInfo.processInfo.endActivity(held)
            awake = nil
        }
    }

    /// Ask now, while the user is setting up, and not during the first hands-free call.
    private func askToControlTerminal() {
        let target = NSWorkspace.shared.urlForApplication(withBundleIdentifier: iTerm) == nil ? terminal : iTerm
        guard isRunning(target) else { return }
        DispatchQueue.global().async {
            let descriptor = NSAppleEventDescriptor(bundleIdentifier: target)
            let status = AEDeterminePermissionToAutomateTarget(descriptor.aeDesc, typeWildCard, typeWildCard, true)
            log(status == noErr ? "Allowed to control the terminal" : "Terminal control not allowed (\(status))")
        }
    }

    private func watchForAbsence() {
        let workspace = NSWorkspace.shared.notificationCenter
        let distributed = DistributedNotificationCenter.default()
        let pairs: [(NotificationCenter, String, NSNotification.Name, NSNotification.Name)] = [
            (workspace, "display asleep", NSWorkspace.screensDidSleepNotification, NSWorkspace.screensDidWakeNotification),
            (workspace, "Mac asleep", NSWorkspace.willSleepNotification, NSWorkspace.didWakeNotification),
            (workspace, "another user", NSWorkspace.sessionDidResignActiveNotification,
             NSWorkspace.sessionDidBecomeActiveNotification),
            (distributed, "screen locked", NSNotification.Name("com.apple.screenIsLocked"),
             NSNotification.Name("com.apple.screenIsUnlocked")),
        ]
        for (center, reason, leaving, returning) in pairs {
            for (name, gone) in [(leaving, true), (returning, false)] {
                _ = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                    MainActor.assumeIsolated {
                        guard let self = self else { return }
                        if gone { self.away.insert(reason) } else { self.away.remove(reason) }
                        self.refresh()
                    }
                }
            }
        }
    }

    private func poll() {
        let saved = Settings.load(settingsFile)
        if saved != settings { settings = saved }
        let now = runningJarvis()
        if now != nil {
            launching = nil
        } else if jarvis != nil {
            quietUntil = Date().addingTimeInterval(3) // Let its last words fade.
        }
        jarvis = now
        if let since = launching, Date().timeIntervalSince(since) > 60 {
            launching = nil
            problem = "Jarvis did not start. Look at the terminal window."
            log(problem)
            NSSound.beep()
        }
        if let until = pausedUntil, until < Date() { pausedUntil = nil }
        if now == nil && launching == nil { remindIfDue() }
        stayAwake()
        refresh()
    }

    /// Start or release the microphone to match what is going on.
    private func refresh() {
        let why: String
        if !allowed {
            why = "Microphone permission is off"
        } else if pausedUntil != nil {
            why = "Paused"
        } else if !away.isEmpty {
            why = "Waiting until you are back"
        } else if jarvis != nil {
            why = "Jarvis is running"
        } else if launching != nil {
            why = "Starting Jarvis…"
        } else if reminding?.isRunning == true {
            why = "Reminding you" // So that it does not hear itself.
        } else if !settings.listensForAnything {
            why = "All triggers are off"
        } else if Date() < quietUntil {
            why = "Resuming…"
        } else {
            why = ""
        }
        engine.settings = settings
        if why.isEmpty {
            if !microphone.running { listen() }
        } else if microphone.running {
            microphone.stop()
            engine.stop()
        }
        let next = why.isEmpty ? (microphone.running ? "Listening" : "The microphone could not be opened") : why
        if next != state {
            state = next
            log(next)
        }
        let symbol = next == "Listening" ? "waveform" : next == "Jarvis is running" ? "waveform.circle.fill" :
            (!allowed || next.hasPrefix("The microphone")) ? "exclamationmark.triangle" : "mic.slash"
        item.button?.image = NSImage(systemSymbolName: symbol, accessibilityDescription: "Jarvis Wake: \(next)")
        item.button?.toolTip = "Jarvis Wake: \(next)"
    }

    private func listen() {
        do {
            engine.start(at: ProcessInfo.processInfo.systemUptime)
            try microphone.start(builtIn: settings.builtInMicrophone, changed: { [weak self] in
                // Devices changed: reopen on the new ones.
                guard let self = self else { return }
                self.microphone.stop()
                self.engine.stop()
                self.refresh()
            }, consume: { [weak self] buffer, rms, peak, time in
                self?.engine.feed(buffer, rms: rms, peak: peak, at: time)
            })
        } catch {
            engine.stop()
            log("Microphone: \(error.localizedDescription)")
        }
    }

    private func woken(by reason: String) {
        guard launching == nil, pausedUntil == nil, away.isEmpty else { return }
        log("Woken by \(reason)")
        microphone.stop()
        engine.stop()
        NSSound(named: "Glass")?.play()
        openJarvis()
    }

    /// Jarvis asks to be brought forward when it is called while already running.
    private func answerCall() {
        guard let asked = (try? FileManager.default.attributesOfItem(atPath: showFile.path)[.modificationDate]) as? Date,
              asked > shown else { return }
        shown = asked
        guard settings.raiseOnCall, let running = runningJarvis() else { return }
        raise(running)
    }

    @objc private func openJarvis() {
        if let running = runningJarvis() {
            jarvis = running
            raise(running)
        } else if launching == nil {
            let failure = start(listen: true)
            if !failure.isEmpty { complain(failure) }
        }
        refresh()
    }

    private var jarvisRoot: String {
        (settings.root.isEmpty ? Bundle.main.object(forInfoDictionaryKey: "JarvisRoot") as? String ?? ""
         : settings.root).expandingTilde
    }

    /// Jarvis is closed and a reminder has come due: have it given all the same, without opening a window.
    private func remindIfDue() {
        let now = Date()
        guard reminding?.isRunning != true, now.timeIntervalSince(reminded) > 30,
              let schedule = try? Data(contentsOf: jarvisHome.appendingPathComponent("schedule.json")),
              reminderDue(schedule, now: now) else { return }
        reminded = now
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = ["-B", "-m", "jarvis.reminders"] + (AudioDevices.outputInUse() ? ["--silent"] : [])
        process.currentDirectoryURL = URL(fileURLWithPath: jarvisRoot, isDirectory: true)
        do {
            try process.run()
            reminding = process
            log("Gave a reminder")
        } catch {
            log("A reminder could not be given: \(error.localizedDescription)")
        }
    }

    private func start(listen: Bool) -> String {
        let root = jarvisRoot
        guard FileManager.default.isExecutableFile(atPath: root + "/run-jarvis") else {
            return "Jarvis was not found in “\(root)”. Set \"root\" in \(settingsFile.path) to the Jarvis folder."
        }
        let application = NSWorkspace.shared.urlForApplication(withBundleIdentifier: iTerm) == nil ? terminal : iTerm
        let command = launchCommand(root: root, workspace: settings.workspace.expandingTilde,
                                    arguments: settings.arguments, listen: listen)
        launching = Date()
        problem = ""
        microphone.stop() // Free it before Jarvis asks for it.
        engine.stop()
        do {
            try appleScript(launchScript(application, command: command))
            log("Opened Jarvis")
        } catch let failure as ScriptFailure {
            launching = nil
            quietUntil = Date().addingTimeInterval(5)
            return failure.code == -1743
                ? "Allow Jarvis Wake to control your terminal in System Settings → Privacy & Security → Automation."
                : "Could not open Jarvis: \(failure.message)"
        } catch {}
        return ""
    }

    private func raise(_ running: RunningJarvis) {
        for application in [iTerm, terminal] where isRunning(application) {
            if (try? appleScript(raiseScript(application, tty: running.tty))) == "found" {
                // Jarvis fills the screen itself: its terminal already has the Accessibility access for that.
                try? Data().write(to: jarvisHome.appendingPathComponent("fullscreen"))
                log("Brought Jarvis forward")
                return
            }
        }
        // Another terminal: bring forward whichever application Jarvis was started from.
        var process = running.pid
        for _ in 0..<12 where process > 1 {
            if let app = NSRunningApplication(processIdentifier: process), app.activationPolicy == .regular {
                app.activate()
                return
            }
            process = Int32(output("/bin/ps", ["-o", "ppid=", "-p", String(process)])
                .trimmingCharacters(in: .whitespacesAndNewlines)) ?? 0
        }
        log("Could not find the Jarvis window")
    }

    private func complain(_ message: String) {
        problem = message
        log(message)
        NSApp.activate()
        let alert = NSAlert()
        alert.messageText = "Jarvis Wake"
        alert.informativeText = message
        alert.runModal()
    }

    private func save() {
        do {
            try settings.save(settingsFile)
        } catch {
            log("Could not save settings: \(error.localizedDescription)")
        }
    }

    // MARK: Menu

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        func add(_ title: String, _ action: Selector?, checked: Bool = false) {
            let entry = NSMenuItem(title: title, action: action, keyEquivalent: "")
            entry.target = self
            entry.state = checked ? .on : .off
            menu.addItem(entry)
        }
        add(state, nil)
        if phone.isPaired { add("An iPhone is paired (/phone forget in Jarvis)", nil) }
        if !problem.isEmpty { add(String(problem.prefix(90)), nil) }
        if state == "Listening" && settings.clap && settings.ignoreClapsWhilePlaying && AudioDevices.outputInUse() {
            add("Claps are ignored while audio plays", nil)
        }
        menu.addItem(.separator())
        add("Open Jarvis", #selector(openJarvis))
        if pausedUntil == nil {
            add("Pause Listening", #selector(pause))
            add("Pause for One Hour", #selector(pauseForAnHour))
        } else {
            add("Resume Listening", #selector(resume))
        }
        menu.addItem(.separator())
        add("Wake on “Hey Jarvis”", #selector(toggleHey), checked: settings.hey)
        add("Wake on “Hello Jarvis”", #selector(toggleHello), checked: settings.hello)
        add("Wake on Double Clap", #selector(toggleClap), checked: settings.clap)
        add("Ignore Claps While Audio Plays", #selector(toggleClapsWhilePlaying), checked: settings.ignoreClapsWhilePlaying)
        add("Use Mac Microphone Instead of Bluetooth", #selector(toggleMicrophone), checked: settings.builtInMicrophone)
        add("Bring Jarvis Forward When Called", #selector(toggleRaise), checked: settings.raiseOnCall)
        add("Open at Login", #selector(toggleLogin), checked: SMAppService.mainApp.status == .enabled)
        menu.addItem(.separator())
        add("Uninstall…", #selector(uninstall))
        add("Quit Jarvis Wake", #selector(quit))
    }

    @objc private func pause() { pausedUntil = .distantFuture; refresh() }
    @objc private func pauseForAnHour() { pausedUntil = Date().addingTimeInterval(3600); refresh() }
    @objc private func resume() { pausedUntil = nil; refresh() }

    private func change(_ edit: (inout Settings) -> Void) {
        settings = Settings.load(settingsFile)
        edit(&settings)
        save()
        // Reopen, so a change of microphone takes effect.
        microphone.stop()
        engine.stop()
        refresh()
    }

    @objc private func toggleHey() { change { $0.hey.toggle() } }
    @objc private func toggleHello() { change { $0.hello.toggle() } }
    @objc private func toggleClap() { change { $0.clap.toggle() } }
    @objc private func toggleClapsWhilePlaying() { change { $0.ignoreClapsWhilePlaying.toggle() } }
    @objc private func toggleMicrophone() { change { $0.builtInMicrophone.toggle() } }
    @objc private func toggleRaise() { change { $0.raiseOnCall.toggle() } }

    @objc private func toggleLogin() {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            complain("Could not change the login item: \(error.localizedDescription)")
        }
    }

    @objc private func uninstall() {
        NSApp.activate()
        let alert = NSAlert()
        alert.messageText = "Uninstall Jarvis Wake?"
        alert.informativeText = "This removes the login item, its settings and permissions, and moves the app to the Trash. "
            + "Jarvis itself is not touched."
        alert.addButton(withTitle: "Uninstall")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        removeTraces()
        NSWorkspace.shared.recycle([Bundle.main.bundleURL]) { _, _ in
            DispatchQueue.main.async { NSApp.terminate(nil) }
        }
    }

    @objc private func quit() { NSApp.terminate(nil) }
}

/// Everything the app set up apart from the app bundle itself.
private func removeTraces() {
    try? SMAppService.mainApp.unregister()
    if let bundle = Bundle.main.bundleIdentifier {
        _ = output("/usr/bin/tccutil", ["reset", "All", bundle])
        UserDefaults.standard.removePersistentDomain(forName: bundle)
    }
    for name in ["wake.json", "show", "fullscreen", "phone.json", "phone-device.json", "phone.sock"] {
        try? FileManager.default.removeItem(at: jarvisHome.appendingPathComponent(name))
    }
    try? FileManager.default.removeItem(at: logFile)
}

@main
struct JarvisWake {
    @MainActor
    static func main() {
        if CommandLine.arguments.contains("--uninstall") {
            removeTraces()
            print("Removed the login item, settings and permissions.")
            return
        }
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
        if others.contains(where: { $0.processIdentifier != getpid() }) { return } // One listener is enough.
        let application = NSApplication.shared
        let controller = Controller()
        application.delegate = controller
        application.setActivationPolicy(.accessory)
        application.run()
    }
}
