// The phone link over real sockets: pairing, the key, and passing messages to Jarvis and back.
//   swiftc -parse-as-library tests/native_link_check.swift tests/native_check_support.swift native/link/Link.swift \
//       native/wake/PhoneServer.swift native/wake/WebServer.swift -o .build/native-link-check && .build/native-link-check
import Foundation
import Network

/// The phone's side.
final class Phone {
    private let queue = DispatchQueue(label: "check.phone")
    private var channel: Channel!
    private var messages: [[String: Any]] = []
    private var up = false
    private var down = false

    init(key: Data, port: UInt16) {
        let connection = NWConnection(host: "127.0.0.1", port: NWEndpoint.Port(rawValue: port)!,
                                      using: Link.parameters(key: key))
        channel = Channel(connection)
        channel.onReady = { [weak self] in self?.up = true }
        channel.onMessage = { [weak self] in self?.messages.append($0) }
        channel.onClose = { [weak self] in self?.down = true }
        channel.start(on: queue)
    }

    var connected: Bool { queue.sync { up && !down } }
    var closed: Bool { queue.sync { down } }
    func send(_ message: [String: Any]) { queue.sync { channel.send(message) } }
    func received(_ type: String) -> [String: Any]? { queue.sync { messages.first { $0["type"] as? String == type } } }
    func close() { queue.sync { channel.close() } }
}

@main
struct LinkCheck {
    static func main() {
        // A short path: a socket's name may be about a hundred bytes.
        let home = URL(fileURLWithPath: "/tmp/jarvis-link-\(getpid())", isDirectory: true)
        try! FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: home) }
        let key = Data((0..<32).map { _ in UInt8.random(in: 0...255) })
        let wrong = Data((0..<32).map { _ in UInt8.random(in: 0...255) })
        let port = UInt16.random(in: 49500...60000)

        var started = 0
        let server = PhoneServer(home: home)
        server.allowLocal = true
        server.startJarvis = { done in started += 1; done(started == 1 ? "" : "No terminal.") }
        server.status = { $0(["running": true]) }
        server.start()

        let early = Phone(key: key, port: port)
        check("nothing listens before pairing", early.closed)

        let pairing = try! JSONSerialization.data(withJSONObject: ["key": key.base64EncodedString(), "port": Int(port)])
        try! pairing.write(to: server.pairingFile)
        sleep(3)

        let jarvis = FakeJarvis(path: home.appendingPathComponent("phone.sock").path)
        let stranger = Phone(key: wrong, port: port)
        check("a wrong key is refused", stranger.closed && !stranger.connected)

        let phone = Phone(key: key, port: port)
        check("the paired phone connects", phone.connected)
        check("it hears about the Mac", phone.received("mac")?["running"] as? Bool == true)
        check("Jarvis is told a phone is there", jarvis.received("phone")?["connected"] as? Bool == true)

        phone.send(["type": "say", "text": "status"])
        check("what you say reaches Jarvis", jarvis.received("say")?["text"] as? String == "status")
        jarvis.send(["type": "state", "agents": [["name": "Atlas"]]])
        check("Jarvis reaches the phone", phone.received("state") != nil)
        jarvis.send(["type": "speech", "audio": String(repeating: "A", count: 600_000)])
        check("a reply's audio arrives whole", (phone.received("speech")?["audio"] as? String)?.count == 600_000)

        phone.send(["type": "start"])
        check("the phone can ask to start Jarvis", started == 1)
        phone.send(["type": "start"])
        check("and hears why it could not", phone.received("error")?["message"] as? String == "No terminal.")

        let second = Phone(key: key, port: port)
        check("a newer connection replaces the older", second.connected && phone.closed)

        try! FileManager.default.removeItem(at: server.pairingFile)
        check("forgetting cuts the phone off", second.closed)
        let late = Phone(key: key, port: port)
        check("and stops listening", late.closed)

        server.stop()
        server.allowLocal = false
        try! pairing.write(to: server.pairingFile)
        server.start()
        sleep(3)
        let here = Phone(key: key, port: port)
        check("a program on this Mac cannot pose as the phone", here.closed && !here.connected)
        server.stop()
        let simulator = try! JSONSerialization.data(withJSONObject: ["key": key.base64EncodedString(), "port": Int(port),
                                                                     "local": true])
        try! simulator.write(to: server.pairingFile)
        server.start()
        sleep(3)
        let simulated = Phone(key: key, port: port)
        check("unless it was paired for the Simulator", simulated.connected)
        server.stop()

        print(failures == 0 ? "All link checks passed." : "\(failures) link checks failed.")
        exit(failures == 0 ? 0 : 1)
    }
}
