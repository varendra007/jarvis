// Prints what is in front of the user and the connected displays as one JSON object, then exits.
// Window title and selected text need Accessibility permission for the terminal.
// Positions are in global screen points with the origin at the top left of the main display.
import AppKit
import ApplicationServices

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
}

func element(_ parent: AXUIElement, _ name: String) -> AXUIElement? {
    guard let value = attribute(parent, name), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return (value as! AXUIElement)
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

// The window list is ordered front to back and gives positions without any permission.
func topWindowFrame(of process: pid_t) -> CGRect? {
    let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
    let windows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] ?? []
    for window in windows where window[kCGWindowOwnerPID as String] as? pid_t == process
        && window[kCGWindowLayer as String] as? Int == 0
        && (window[kCGWindowAlpha as String] as? Double ?? 0) > 0 {
        if let bounds = window[kCGWindowBounds as String] as? NSDictionary,
           let rect = CGRect(dictionaryRepresentation: bounds),
           // Skip the slivers some applications keep on screen.
           rect.width >= 100, rect.height >= 100 {
            return rect
        }
    }
    return nil
}

var fields: [String: Any] = [
    "accessibility": AXIsProcessTrusted(),
    "screenRecording": CGPreflightScreenCaptureAccess(),
]
fields["displays"] = NSScreen.screens.compactMap { screen -> [String: Any]? in
    guard let id = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? CGDirectDisplayID
    else { return nil }
    let bounds = CGDisplayBounds(id)
    return ["name": screen.localizedName, "main": CGDisplayIsMain(id) != 0,
            "x": Int(bounds.minX), "y": Int(bounds.minY),
            "width": Int(bounds.width), "height": Int(bounds.height)]
}
if let front = NSWorkspace.shared.frontmostApplication {
    fields["app"] = front.localizedName ?? ""
    fields["bundle"] = front.bundleIdentifier ?? ""
    let application = AXUIElementCreateApplication(front.processIdentifier)
    AXUIElementSetMessagingTimeout(application, 1.0)
    var position: CGRect?
    if let window = element(application, kAXFocusedWindowAttribute) {
        fields["window"] = attribute(window, kAXTitleAttribute) as? String ?? ""
        position = frame(of: window)
    }
    if let rect = position ?? topWindowFrame(of: front.processIdentifier) {
        fields["frame"] = [rect.minX, rect.minY, rect.width, rect.height].map { Int($0) }
    }
    if let focused = element(application, kAXFocusedUIElementAttribute),
       // Never read a password field.
       attribute(focused, kAXSubroleAttribute) as? String != kAXSecureTextFieldSubrole {
        fields["selection"] = String((attribute(focused, kAXSelectedTextAttribute) as? String ?? "").prefix(4000))
    }
}
if let data = try? JSONSerialization.data(withJSONObject: fields),
   let line = String(data: data, encoding: .utf8) {
    print(line)
}
