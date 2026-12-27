// Shows the pairing code for the iPhone. It arrives on standard input, so it is in no file or process list.
// {"url": …, "code": …} is the web app: the square only opens the page, and the code beside it is typed there.
// Anything else is for the iPhone app, and the square carries all of it.
import AppKit
import CoreImage.CIFilterBuiltins

let payload = FileHandle.standardInput.readDataToEndOfFile()
guard !payload.isEmpty else { exit(2) }
let value = (try? JSONSerialization.jsonObject(with: payload)) as? [String: Any]
let code = value?["code"] as? String
let address = code == nil ? nil : value?["url"] as? String

let filter = CIFilter.qrCodeGenerator()
filter.message = address.map { Data($0.utf8) } ?? payload
filter.correctionLevel = "M"
guard let small = filter.outputImage else { exit(1) }
let scale = (address == nil ? 420 : 280) / small.extent.width
let large = small.transformed(by: CGAffineTransform(scaleX: scale.rounded(.down), y: scale.rounded(.down)))
guard let picture = CIContext().createCGImage(large, from: large.extent) else { exit(1) }

final class Closer: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

let application = NSApplication.shared
application.setActivationPolicy(.accessory)
let closer = Closer()
application.delegate = closer

let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 480, height: 540),
                      styleMask: [.titled, .closable], backing: .buffered, defer: false)
window.title = "Pair your iPhone"
window.level = .floating
window.backgroundColor = .white
let content = NSView(frame: NSRect(x: 0, y: 0, width: 480, height: 540))
let side = CGFloat(picture.width)
let image = NSImageView(frame: NSRect(x: (480 - side) / 2, y: address == nil ? 90 : 225, width: side, height: side))
image.image = NSImage(cgImage: picture, size: NSSize(width: side, height: side))
content.addSubview(image)

func label(_ text: String, _ font: NSFont, _ frame: NSRect) {
    let field = NSTextField(wrappingLabelWithString: text)
    field.font = font
    field.alignment = .center
    field.textColor = .black
    field.frame = frame
    content.addSubview(field)
}

let plain = NSFont.systemFont(ofSize: 13)
if let code = code, let address = address {
    label("Scan to open the page on your iPhone", plain, NSRect(x: 30, y: 196, width: 420, height: 20))
    label(address, NSFont.systemFont(ofSize: 11), NSRect(x: 20, y: 174, width: 440, height: 18))
    label("then add it to the Home Screen, open it there and type:", plain,
          NSRect(x: 30, y: 140, width: 420, height: 20))
    label(code, NSFont.monospacedSystemFont(ofSize: 36, weight: .bold), NSRect(x: 30, y: 82, width: 420, height: 48))
    label("Works once, for 5 minutes. Whoever types it can command Jarvis. Esc closes.", plain,
          NSRect(x: 30, y: 24, width: 420, height: 40))
} else {
    label("Scan this in the Jarvis app. Whoever scans it can command Jarvis. Esc closes; it closes itself in 2 minutes.",
          plain, NSRect(x: 30, y: 24, width: 420, height: 44))
}
window.contentView = content
window.center()
window.makeKeyAndOrderFront(nil)
application.activate()

NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
    if event.keyCode == 53 { exit(0) } // Esc
    return event
}
Timer.scheduledTimer(withTimeInterval: code == nil ? 120 : 300, repeats: false) { _ in exit(0) }
application.run()
