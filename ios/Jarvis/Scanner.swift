// Reads the pairing code from the Mac's screen.
import AVFoundation
import SwiftUI
import UIKit

struct Scanner: UIViewRepresentable {
    let found: (String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(found: found) }

    func makeUIView(context: Context) -> Preview {
        let view = Preview()
        view.videoPreviewLayer.videoGravity = .resizeAspectFill
        context.coordinator.start(view)
        return view
    }

    func updateUIView(_ view: Preview, context: Context) {}

    static func dismantleUIView(_ view: Preview, coordinator: Coordinator) {
        coordinator.stop()
    }

    final class Preview: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var videoPreviewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
    }

    final class Coordinator: NSObject, AVCaptureMetadataOutputObjectsDelegate {
        private let found: (String) -> Void
        private let session = AVCaptureSession()
        private let queue = DispatchQueue(label: "jarvis.camera")

        init(found: @escaping (String) -> Void) {
            self.found = found
        }

        func start(_ view: Preview) {
            AVCaptureDevice.requestAccess(for: .video) { granted in
                guard granted else { return }
                self.queue.async {
                    guard let camera = AVCaptureDevice.default(for: .video),
                          let input = try? AVCaptureDeviceInput(device: camera),
                          self.session.canAddInput(input) else { return }
                    self.session.addInput(input)
                    let output = AVCaptureMetadataOutput()
                    guard self.session.canAddOutput(output) else { return }
                    self.session.addOutput(output)
                    output.setMetadataObjectsDelegate(self, queue: .main)
                    output.metadataObjectTypes = [.qr]
                    DispatchQueue.main.async { view.videoPreviewLayer.session = self.session }
                    self.session.startRunning()
                }
            }
        }

        func stop() {
            queue.async { self.session.stopRunning() }
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject],
                            from connection: AVCaptureConnection) {
            if let code = objects.first as? AVMetadataMachineReadableCodeObject, let text = code.stringValue {
                found(text)
            }
        }
    }
}
