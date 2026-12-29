// Reads the front window as named controls, and clicks, types and scrolls. One request as a JSON argument,
// one JSON object back. Needs Accessibility permission for the terminal that runs Jarvis.
//
// Requests: {"do": "look" | "front" | "idle" | "click" | "type" | "key" | "scroll" | "raise", ...}. Those that act
// take "expect": {"bundle", "url", "cursor"} and do nothing if something else is in front or the mouse moved.
// "look" with a "bundle" reads that application's window without bringing it forward.
import AppKit
import ApplicationServices

let interactive: Set<String> = [
    "AXButton", "AXLink", "AXTextField", "AXTextArea", "AXCheckBox", "AXRadioButton", "AXMenuItem",
    "AXPopUpButton", "AXComboBox", "AXMenuButton", "AXDisclosureTriangle", "AXSlider", "AXRow", "AXCell",
]
let browsers: Set<String> = [
    "com.apple.Safari", "com.google.Chrome", "com.brave.Browser", "company.thebrowser.Browser",
    "company.thebrowser.dia", "com.microsoft.edgemac", "org.mozilla.firefox", "com.vivaldi.Vivaldi",
    "com.operasoftware.Opera",
]

func reply(_ fields: [String: Any]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: fields)) ?? Data("{}".utf8)
    print(String(data: data, encoding: .utf8) ?? "{}")
    exit(0)
}

func fail(_ error: String) -> Never { reply(["ok": false, "error": error]) }

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
}

func child(_ parent: AXUIElement, _ name: String) -> AXUIElement? {
    guard let value = attribute(parent, name), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return (value as! AXUIElement)
}

func children(_ element: AXUIElement) -> [AXUIElement] {
    attribute(element, kAXChildrenAttribute) as? [AXUIElement] ?? []
}

func string(_ element: AXUIElement, _ name: String) -> String {
    if let text = attribute(element, name) as? String { return text }
    if let url = attribute(element, name) as? URL { return url.absoluteString }
    return ""
}

func role(_ element: AXUIElement) -> String { string(element, kAXRoleAttribute) }

func secure(_ element: AXUIElement) -> Bool {
    string(element, kAXSubroleAttribute) == kAXSecureTextFieldSubrole
}

func frame(_ element: AXUIElement) -> CGRect? {
    var origin = CGPoint.zero
    var size = CGSize.zero
    guard let position = attribute(element, kAXPositionAttribute), CFGetTypeID(position) == AXValueGetTypeID(),
          let extent = attribute(element, kAXSizeAttribute), CFGetTypeID(extent) == AXValueGetTypeID(),
          AXValueGetValue(position as! AXValue, .cgPoint, &origin),
          AXValueGetValue(extent as! AXValue, .cgSize, &size) else { return nil }
    return CGRect(origin: origin, size: size)
}

// A button drawn as a picture with text inside has no title of its own.
func inner(_ element: AXUIElement, depth: Int = 3) -> String {
    if depth == 0 { return "" }
    var parts: [String] = []
    for item in children(element).prefix(12) {
        let text = role(item) == "AXStaticText" ? string(item, kAXValueAttribute) : inner(item, depth: depth - 1)
        if !text.isEmpty { parts.append(text) }
    }
    return parts.joined(separator: " ")
}

func label(_ element: AXUIElement) -> String {
    let kind = role(element)
    for name in [kAXTitleAttribute, kAXDescriptionAttribute, kAXHelpAttribute, kAXPlaceholderValueAttribute] {
        let text = string(element, name as String)
        if !text.isEmpty { return String(text.prefix(120)) }
    }
    if let titled = child(element, kAXTitleUIElementAttribute) {
        let text = string(titled, kAXValueAttribute)
        if !text.isEmpty { return String(text.prefix(120)) }
    }
    if kind == "AXStaticText" || kind == "AXHeading" { return String(string(element, kAXValueAttribute).prefix(200)) }
    return String(inner(element).prefix(120))
}

struct Front {
    let application: NSRunningApplication
    let element: AXUIElement
    let window: AXUIElement?

    var bundle: String { application.bundleIdentifier ?? "" }
}

func front(_ wanted: String = "") -> Front {
    let running = wanted.isEmpty ? NSWorkspace.shared.frontmostApplication
        : NSRunningApplication.runningApplications(withBundleIdentifier: wanted).first
    guard let application = running else { fail(wanted.isEmpty ? "No application is in front." : "It is not open.") }
    let element = AXUIElementCreateApplication(application.processIdentifier)
    AXUIElementSetMessagingTimeout(element, 1.0)
    // Chromium and Electron build their tree only when asked to.
    AXUIElementSetAttributeValue(element, "AXManualAccessibility" as CFString, kCFBooleanTrue)
    let bundle = application.bundleIdentifier ?? ""
    if browsers.contains(bundle) || bundle.hasPrefix("com.google.Chrome.app.") {
        AXUIElementSetAttributeValue(element, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
    }
    let window = child(element, kAXFocusedWindowAttribute) ?? child(element, kAXMainWindowAttribute)
    return Front(application: application, element: element, window: window)
}

// The address of the page: that of the first web area, which is the page rather than a frame inside it.
func address(_ window: AXUIElement?) -> String {
    guard let window = window else { return "" }
    var waiting = [window]
    var seen = 0
    while !waiting.isEmpty && seen < 1500 {
        let element = waiting.removeFirst()
        seen += 1
        if role(element) == "AXWebArea" { return string(element, "AXURL") }
        waiting += children(element)
    }
    return ""
}

func cursor() -> [Int] {
    let point = CGEvent(source: nil)?.location ?? .zero
    return [Int(point.x), Int(point.y)]
}

func describeFront(_ current: Front) -> [String: Any] {
    var fields: [String: Any] = [
        "ok": true, "app": current.application.localizedName ?? "", "bundle": current.bundle,
        "url": address(current.window), "window": current.window.map { string($0, kAXTitleAttribute) } ?? "",
        "cursor": cursor(),
    ]
    if let focused = child(current.element, kAXFocusedUIElementAttribute) {
        fields["focused"] = ["role": role(focused), "label": secure(focused) ? "" : label(focused),
                             "secure": secure(focused)] as [String: Any]
    }
    if let window = current.window, let button = child(window, kAXDefaultButtonAttribute) {
        fields["defaultButton"] = label(button)
    }
    return fields
}

func look(_ current: Front) -> [String: Any] {
    var found: [[String: Any]] = []
    var truncated = false
    if let window = current.window {
        var waiting: [(AXUIElement, String, Int)] = [(window, "0", 0)]
        var seen = 0
        while !waiting.isEmpty {
            if seen >= 5000 || found.count >= 260 {
                truncated = true
                break
            }
            let (element, path, depth) = waiting.removeFirst()
            seen += 1
            let kind = role(element)
            if interactive.contains(kind) || kind == "AXStaticText" || kind == "AXHeading" {
                let name = label(element)
                var item: [String: Any] = ["id": path, "role": kind, "label": name]
                if ["AXTextField", "AXTextArea", "AXComboBox", "AXCheckBox", "AXSlider"].contains(kind), !secure(element) {
                    if let value = attribute(element, kAXValueAttribute) {
                        item["value"] = String("\(value)".prefix(200))
                    }
                }
                if secure(element) { item["secure"] = true }
                if let rect = frame(element) {
                    item["frame"] = [Int(rect.minX), Int(rect.minY), Int(rect.width), Int(rect.height)]
                }
                if !name.isEmpty || item["value"] != nil || kind.hasPrefix("AXText") { found.append(item) }
            }
            if depth < 45 {
                for (index, next) in children(element).enumerated() {
                    waiting.append((next, "\(path).\(index)", depth + 1))
                }
            }
        }
    }
    var fields = describeFront(current)
    if let window = current.window, let rect = frame(window) {
        fields["frame"] = [Int(rect.minX), Int(rect.minY), Int(rect.width), Int(rect.height)]
    }
    fields["elements"] = found
    fields["truncated"] = truncated
    fields["windows"] = (attribute(current.element, kAXWindowsAttribute) as? [AXUIElement] ?? [])
        .map { string($0, kAXTitleAttribute) }.filter { !$0.isEmpty }
    return fields
}

// The element the request named: at its path if that still matches, else the only one that does.
func resolve(_ current: Front, _ path: String, _ kind: String, _ name: String) -> AXUIElement {
    guard let window = current.window else { fail("There is no window in front.") }
    var element: AXUIElement? = window
    for step in path.split(separator: ".").dropFirst() {
        guard let parent = element, let index = Int(step), index < children(parent).count else {
            element = nil
            break
        }
        element = children(parent)[index]
    }
    if let found = element, role(found) == kind, label(found) == name { return found }
    var matches: [AXUIElement] = []
    var waiting = [window]
    var seen = 0
    while !waiting.isEmpty && seen < 5000 && matches.count < 2 {
        let next = waiting.removeFirst()
        seen += 1
        if role(next) == kind && label(next) == name { matches.append(next) }
        waiting += children(next)
    }
    if matches.count == 1 { return matches[0] }
    fail("The window changed. Look again.")
}

func guardFront(_ request: [String: Any]) -> Front {
    let current = front()
    let expect = request["expect"] as? [String: Any] ?? [:]
    if let bundle = expect["bundle"] as? String, bundle != current.bundle {
        fail("Something else came to the front. Look again.")
    }
    if let url = expect["url"] as? String, url != address(current.window) { fail("The page changed. Look again.") }
    if let before = expect["cursor"] as? [Int], before.count == 2 {
        let now = cursor()
        if abs(now[0] - before[0]) > 8 || abs(now[1] - before[1]) > 8 { fail("moved") }
    }
    return current
}

func post(_ event: CGEvent?) {
    event?.post(tap: .cghidEventTap)
    usleep(8000)
}

func clickAt(_ point: CGPoint, count: Int) {
    let source = CGEventSource(stateID: .hidSystemState)
    post(CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: .left))
    for number in 1...max(1, min(count, 3)) {
        for kind in [CGEventType.leftMouseDown, .leftMouseUp] {
            let event = CGEvent(mouseEventSource: source, mouseType: kind, mouseCursorPosition: point, mouseButton: .left)
            event?.setIntegerValueField(.mouseEventClickState, value: Int64(number))
            post(event)
        }
    }
}

let keycodes: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36,
    "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    "tab": 48, "space": 49, "`": 50, "delete": 51, "escape": 53, "enter": 76, "f5": 96, "f6": 97, "f7": 98,
    "f3": 99, "f8": 100, "f9": 101, "f11": 103, "f10": 109, "f12": 111, "home": 115, "pageup": 116,
    "forwarddelete": 117, "f4": 118, "end": 119, "f2": 120, "pagedown": 121, "f1": 122, "left": 123,
    "right": 124, "down": 125, "up": 126,
]
let modifiers: [String: CGEventFlags] = [
    "cmd": .maskCommand, "shift": .maskShift, "option": .maskAlternate, "ctrl": .maskControl,
]

guard CommandLine.arguments.count > 1,
      let request = try? JSONSerialization.jsonObject(with: Data(CommandLine.arguments[1].utf8)) as? [String: Any],
      let action = request["do"] as? String else { fail("No request.") }
guard AXIsProcessTrusted() else {
    fail("macOS has not allowed Accessibility for your terminal. Open System Settings → Privacy & Security → " +
         "Accessibility, turn on the terminal app that runs Jarvis, then quit and reopen it.")
}
if let session = CGSessionCopyCurrentDictionary() as? [String: Any], session["CGSSessionScreenIsLocked"] as? Bool == true {
    fail("The screen is locked.")
}

switch action {
case "front":
    reply(describeFront(front()))
case "idle":
    // Seconds since the keyboard or mouse was last used: only that, never what was typed or where.
    let any = CGEventType(rawValue: ~0)!
    reply(["ok": true, "idle": CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: any)])
case "look":
    let wanted = request["bundle"] as? String ?? ""
    var current = front(wanted)
    var fields = look(current)
    // A browser's page can take a moment to appear the first time it is asked for.
    if browsers.contains(current.bundle) && (fields["url"] as? String ?? "").isEmpty {
        usleep(600_000)
        current = front(wanted)
        fields = look(current)
    }
    reply(fields)
case "click":
    let current = guardFront(request)
    let target = resolve(current, request["id"] as? String ?? "", request["role"] as? String ?? "",
                         request["label"] as? String ?? "")
    let count = request["count"] as? Int ?? 1
    var actions: CFArray?
    AXUIElementCopyActionNames(target, &actions)
    if count == 1 && (actions as? [String] ?? []).contains(kAXPressAction)
        && AXUIElementPerformAction(target, kAXPressAction as CFString) == .success {
        reply(["ok": true, "cursor": cursor()])
    }
    // Text fields and rows are clicked where they are.
    guard let rect = frame(target), rect.width > 0, rect.height > 0 else { fail("It cannot be clicked.") }
    clickAt(CGPoint(x: rect.midX, y: rect.midY), count: count)
    reply(["ok": true, "cursor": cursor()])
case "type":
    var current = guardFront(request)
    let text = request["text"] as? String ?? ""
    let source = CGEventSource(stateID: .hidSystemState)
    let started = cursor()
    var typed = 0
    for line in text.split(separator: "\n", omittingEmptySubsequences: false).enumerated() {
        if line.offset > 0 {
            post(CGEvent(keyboardEventSource: source, virtualKey: 36, keyDown: true))
            post(CGEvent(keyboardEventSource: source, virtualKey: 36, keyDown: false))
        }
        var units = Array(String(line.element).utf16)
        while !units.isEmpty {
            current = front()
            let expect = request["expect"] as? [String: Any] ?? [:]
            if let bundle = expect["bundle"] as? String, bundle != current.bundle {
                fail("Something else came to the front after \(typed) characters.")
            }
            if let focused = child(current.element, kAXFocusedUIElementAttribute), secure(focused) {
                fail("That is a password field. Jarvis does not type passwords.")
            }
            if cursor() != started { fail(typed == 0 ? "moved" : "moved after \(typed) characters") }
            var count = min(16, units.count)
            if count < units.count && UTF16.isLeadSurrogate(units[count - 1]) { count -= 1 }
            var chunk = Array(units.prefix(count))
            units.removeFirst(count)
            for down in [true, false] {
                let event = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: down)
                event?.flags = []
                event?.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: &chunk)
                post(event)
            }
            typed += count
        }
    }
    reply(["ok": true, "cursor": cursor()])
case "key":
    let current = guardFront(request)
    if let focused = child(current.element, kAXFocusedUIElementAttribute), secure(focused),
       !["tab", "escape"].contains(request["key"] as? String ?? "") {
        fail("That is a password field. Jarvis does not type passwords.")
    }
    guard let code = keycodes[request["key"] as? String ?? ""] else { fail("Unknown key.") }
    var flags: CGEventFlags = []
    for name in request["mods"] as? [String] ?? [] {
        guard let flag = modifiers[name] else { fail("Unknown modifier \(name).") }
        flags.insert(flag)
    }
    let source = CGEventSource(stateID: .hidSystemState)
    for down in [true, false] {
        let event = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: down)
        event?.flags = flags
        post(event)
    }
    reply(["ok": true, "cursor": cursor()])
case "scroll":
    let current = guardFront(request)
    guard let window = current.window, let rect = frame(window) else { fail("There is no window in front.") }
    let lines = Int32(max(-60, min(60, request["lines"] as? Int ?? -10)))
    let event = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1, wheel1: lines, wheel2: 0, wheel3: 0)
    event?.location = CGPoint(x: rect.midX, y: rect.midY)
    post(event)
    reply(["ok": true, "cursor": cursor()])
case "raise":
    let current = guardFront(request)
    let title = (request["title"] as? String ?? "").lowercased()
    let windows = attribute(current.element, kAXWindowsAttribute) as? [AXUIElement] ?? []
    let matches = windows.filter { string($0, kAXTitleAttribute).lowercased().contains(title) }
    guard !title.isEmpty, matches.count == 1 else {
        fail("\(matches.count) windows match that title. Look again and give more of it.")
    }
    AXUIElementSetAttributeValue(matches[0], kAXMainAttribute as CFString, kCFBooleanTrue)
    AXUIElementPerformAction(matches[0], kAXRaiseAction as CFString)
    reply(["ok": true, "cursor": cursor()])
default:
    fail("Unknown request.")
}
