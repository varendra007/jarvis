// Puts one terminal window in native full screen. It only ever sets full screen on, never toggles it.
// Jarvis runs this from inside its terminal, so it uses the Accessibility access that terminal already has.
//
//   JarvisWindow <terminal bundle id> <window id>
//
// Prints one word: full, already, untrusted, missing or refused.
import AppKit
import ApplicationServices

func finish(_ word: String) -> Never {
    print(word)
    exit(0)
}

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
}

func frame(of window: AXUIElement) -> CGRect? {
    var origin = CGPoint.zero
    var size = CGSize.zero
    guard let position = attribute(window, kAXPositionAttribute), CFGetTypeID(position) == AXValueGetTypeID(),
          let extent = attribute(window, kAXSizeAttribute), CFGetTypeID(extent) == AXValueGetTypeID(),
          AXValueGetValue(position as! AXValue, .cgPoint, &origin),
          AXValueGetValue(extent as! AXValue, .cgSize, &size) else { return nil }
    return CGRect(origin: origin, size: size)
}

/// Where the window is on screen now, or nil while its desktop is not showing.
func shown(_ id: CGWindowID) -> CGRect? {
    guard let window = (CGWindowListCopyWindowInfo([.optionIncludingWindow], id) as? [[String: Any]])?.first,
          window[kCGWindowIsOnscreen as String] as? Bool == true,
          let bounds = window[kCGWindowBounds as String] as? NSDictionary else { return nil }
    return CGRect(dictionaryRepresentation: bounds)
}

let arguments = CommandLine.arguments
guard arguments.count == 3, let id = CGWindowID(arguments[2]) else { finish("missing") }
guard AXIsProcessTrusted() else { finish("untrusted") }
guard let terminal = NSRunningApplication.runningApplications(withBundleIdentifier: arguments[1]).first
else { finish("missing") }
let application = AXUIElementCreateApplication(terminal.processIdentifier)
AXUIElementSetMessagingTimeout(application, 2.0)

// Wait until the window asked for is showing, focused and still, so that no other window is ever touched.
var window: AXUIElement?
var previous: CGRect?
for _ in 0..<40 {
    if let expected = shown(id), let value = attribute(application, kAXFocusedWindowAttribute),
       CFGetTypeID(value) == AXUIElementGetTypeID(), let found = frame(of: value as! AXUIElement),
       abs(found.minX - expected.minX) < 3, abs(found.minY - expected.minY) < 3,
       abs(found.width - expected.width) < 3, abs(found.height - expected.height) < 3 {
        if found == previous {
            window = (value as! AXUIElement)
            break
        }
        previous = found
    } else {
        previous = nil
    }
    Thread.sleep(forTimeInterval: 0.2)
}
guard let target = window else { finish("missing") }

func isFull() -> Bool { attribute(target, "AXFullScreen") as? Bool == true }

if isFull() { finish("already") }
guard AXUIElementSetAttributeValue(target, "AXFullScreen" as CFString, kCFBooleanTrue) == .success
else { finish("refused") }
for _ in 0..<20 {
    if isFull() { finish("full") }
    Thread.sleep(forTimeInterval: 0.2)
}
finish("refused")
