// Shows the pairing code for the iPhone. The code arrives on standard input, so it is in no file or process list.
import AppKit
import CoreImage.CIFilterBuiltins

let payload = FileHandle.standardInput.readDataToEndOfFile()
guard !payload.isEmpty else { exit(2) }

let filter = CIFilter.qrCodeGenerator()
filter.message = payload
filter.correctionLevel = "M"
guard let small = filter.outputImage else { exit(1) }
let scale = 420 / small.extent.width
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
let image = NSImageView(frame: NSRect(x: (480 - side) / 2, y: 90, width: side, height: side))
image.image = NSImage(cgImage: picture, size: NSSize(width: side, height: side))
content.addSubview(image)
let note = NSTextField(wrappingLabelWithString:
    "Scan this in the Jarvis app. Whoever scans it can command Jarvis. Esc closes; it closes itself in 2 minutes.")
note.alignment = .center
note.textColor = .black
note.frame = NSRect(x: 30, y: 24, width: 420, height: 44)
content.addSubview(note)
window.contentView = content
window.center()
window.makeKeyAndOrderFront(nil)
application.activate()

NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
    if event.keyCode == 53 { exit(0) } // Esc
    return event
}
Timer.scheduledTimer(withTimeInterval: 120, repeats: false) { _ in exit(0) }
application.run()
