import AppKit
import EventKit

// Writes the next two hours of the Mac's calendar to a file, as JSON. It runs as a small app of its
// own, so that macOS asks about Jarvis Calendar by name and not about whichever terminal started it.
//
//     JarvisCalendar <output file> [--ask]

let arguments = CommandLine.arguments
guard arguments.count >= 2 else { exit(2) }
let output = URL(fileURLWithPath: arguments[1])
let asking = arguments.contains("--ask")  // Only when you turn warnings on: it puts up a question.
let store = EKEventStore()

func access() -> String {
    // notDetermined, restricted, denied, full access, write only.
    let names = ["notDetermined", "restricted", "denied", "granted", "denied"]
    let status = EKEventStore.authorizationStatus(for: .event).rawValue
    return names.indices.contains(status) ? names[status] : "denied"
}

func finish() {
    var result: [String: Any] = ["access": access()]
    if access() == "granted" {
        let reader = EKEventStore()  // One made before access was given would see nothing.
        let now = Date()
        let soon = reader.predicateForEvents(withStart: now.addingTimeInterval(-60),
                                             end: now.addingTimeInterval(2 * 3600), calendars: nil)
        result["events"] = reader.events(matching: soon).map { event -> [String: Any] in
            let declined = event.attendees?.contains {
                $0.isCurrentUser && $0.participantStatus == .declined
            } ?? false
            return ["title": event.title ?? "", "start": event.startDate.timeIntervalSince1970,
                    "allDay": event.isAllDay, "off": declined || event.status == .canceled]
        }
    }
    let data = try? JSONSerialization.data(withJSONObject: result)
    try? data?.write(to: output, options: .atomic)
    exit(0)
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
DispatchQueue.main.async {
    guard asking, access() == "notDetermined" else { finish(); return }
    app.activate(ignoringOtherApps: true)
    let answered: (Bool, Error?) -> Void = { _, _ in DispatchQueue.main.async { finish() } }
    if #available(macOS 14.0, *) {
        store.requestFullAccessToEvents(completion: answered)
    } else {
        store.requestAccess(to: .event, completion: answered)
    }
}
// Never left running, whether or not the question is answered.
DispatchQueue.main.asyncAfter(deadline: .now() + (asking ? 110 : 20)) { finish() }
app.run()
