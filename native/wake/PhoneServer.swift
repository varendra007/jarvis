// The paired iPhone's way in. Jarvis Wake is always running, so the phone can reach the Mac and start Jarvis.
// Messages for a running Jarvis are passed to it over a local socket; this file never reads what they say.
import Foundation
import Network

final class PhoneServer {
    /// Returns "" when Jarvis was started, or why it could not be.
    var startJarvis: (@escaping (String) -> Void) -> Void = { $0("Not available.") }
    /// Whether Jarvis is running or starting, and what the Mac is doing. Sent to the phone.
    var status: (@escaping ([String: Any]) -> Void) -> Void = { $0([:]) }
    var log: (String) -> Void = { _ in }
    var allowLocal = false // Only tests connect from the Mac itself.
    var webRoot: URL? // The folder with the web app's page.

    private let home: URL
    private let queue = DispatchQueue(label: "jarvis.phone")
    private var listener: NWListener?
    private var serving = Data() // The pairing file as it was when the link was opened.
    private var web: WebServer?
    private var phone: Peer?
    private var pending: [ObjectIdentifier: Channel] = [:] // Connected but not yet through the handshake.
    private var jarvis: JarvisSocket?
    private var timer: DispatchSourceTimer?

    init(home: URL) {
        self.home = home
    }

    var pairingFile: URL { home.appendingPathComponent("phone.json") }
    var deviceFile: URL { home.appendingPathComponent("phone-device.json") } // The web app's public key.

    func start() {
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now(), repeating: 2.0)
        timer.setEventHandler { [weak self] in self?.tick() }
        timer.resume()
        self.timer = timer
    }

    func stop() {
        queue.sync {
            timer?.cancel()
            timer = nil
            unpair()
        }
    }

    var isPaired: Bool { FileManager.default.fileExists(atPath: pairingFile.path) }

    private func tick() {
        let saved = (try? Data(contentsOf: pairingFile)) ?? Data()
        if saved != serving || (!saved.isEmpty && listener == nil && web == nil) {
            unpair()
            serving = saved
            open(saved)
        }
        guard let phone = phone else { return }
        connectJarvis()
        status { [weak self] value in
            guard let self = self else { return }
            self.queue.async {
                guard self.phone === phone else { return }
                var message = value
                message["type"] = "mac"
                message["linked"] = self.jarvis?.ready == true
                phone.send(message)
            }
        }
    }

    private func unpair() {
        listener?.cancel()
        listener = nil
        web?.stop()
        web = nil
        serving = Data()
        pending.values.forEach { $0.close() }
        pending = [:]
        phone?.close()
        jarvis?.close()
    }

    /// The pairing is either for the web app or for the iPhone app, never both.
    private func open(_ saved: Data) {
        guard let value = (try? JSONSerialization.jsonObject(with: saved)) as? [String: Any] else { return }
        if let pairing = WebPairing(value) {
            serve(pairing)
        } else if let key = (value["key"] as? String).flatMap({ Data(base64Encoded: $0) }), key.count == 32,
                  let port = value["port"] as? Int, port > 0, port < 65536 {
            // `local` lets the iPhone Simulator, which is this Mac, connect. ./setup-phone simulator writes it.
            listen(key: key, port: UInt16(port), local: value["local"] as? Bool == true)
        }
    }

    private func serve(_ pairing: WebPairing) {
        guard let root = webRoot else { return }
        let web = WebServer(pairing: pairing, root: root, deviceFile: deviceFile, queue: queue)
        web.log = { [weak self] in self?.log($0) }
        web.onPeer = { [weak self] peer in self?.adopt(peer) }
        web.onMessage = { [weak self] peer, message in
            if self?.phone === peer { self?.received(message) }
        }
        web.onClose = { [weak self] peer in self?.lost(peer) }
        web.onFailure = { [weak self, weak web] in
            web?.stop()
            if self?.web === web { self?.web = nil } // Tried again on the next tick.
        }
        do {
            try web.start()
            self.web = web
            log("Phone page is on")
        } catch {
            log("Phone page could not start: \(error.localizedDescription)")
        }
    }

    private func listen(key: Data, port: UInt16, local: Bool) {
        guard let endpoint = NWEndpoint.Port(rawValue: port) else { return }
        let parameters = Link.parameters(key: key)
        parameters.allowLocalEndpointReuse = true
        do {
            let listener = try NWListener(using: parameters, on: endpoint)
            listener.newConnectionHandler = { [weak self] connection in self?.accept(connection, local: local) }
            listener.stateUpdateHandler = { [weak self, weak listener] state in
                if case .failed(let error) = state {
                    self?.log("Phone link stopped: \(error.localizedDescription)")
                    listener?.cancel()
                    if self?.listener === listener { self?.listener = nil } // Tried again on the next tick.
                }
            }
            listener.start(queue: queue)
            self.listener = listener
            log("Phone link is on")
        } catch {
            log("Phone link could not start: \(error.localizedDescription)")
        }
    }

    /// The newest connection wins: a phone that changed networks reconnects.
    private func adopt(_ peer: Peer) {
        if phone !== peer { phone?.close() }
        phone = peer
        log("Phone connected")
        connectJarvis()
        jarvis?.announce()
        tick()
    }

    private func lost(_ peer: Peer) {
        guard phone === peer else { return }
        phone = nil
        log("Phone disconnected")
        jarvis?.close()
    }

    /// Whether the other end is this Mac. A phone never is, but a program here could read the key and pose as one.
    private func isThisMac(_ endpoint: NWEndpoint) -> Bool {
        guard case .hostPort(let host, _) = endpoint else { return true }
        var address = "\(host)"
        if let zone = address.firstIndex(of: "%") { address = String(address[..<zone]) }
        if address.hasPrefix("::ffff:") { address = String(address.dropFirst(7)) }
        if address.hasPrefix("127.") || address == "::1" { return true }
        return localAddresses().contains(address)
    }

    private func localAddresses() -> Set<String> {
        var found: Set<String> = []
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { return found }
        defer { freeifaddrs(list) }
        var next = list
        while let entry = next {
            next = entry.pointee.ifa_next
            guard let address = entry.pointee.ifa_addr,
                  [AF_INET, AF_INET6].contains(Int32(address.pointee.sa_family)) else { continue }
            var name = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            if getnameinfo(address, socklen_t(address.pointee.sa_len), &name, socklen_t(name.count),
                           nil, 0, NI_NUMERICHOST) == 0 {
                let text = String(cString: name)
                found.insert(text.split(separator: "%").first.map(String.init) ?? text)
            }
        }
        return found
    }

    private func accept(_ connection: NWConnection, local: Bool) {
        if (!allowLocal && !local && isThisMac(connection.endpoint)) || pending.count >= 8 {
            connection.cancel()
            return
        }
        let channel = Channel(connection)
        let id = ObjectIdentifier(channel)
        pending[id] = channel
        channel.onReady = { [weak self, weak channel] in
            guard let self = self, let channel = channel else { return }
            self.pending[id] = nil
            self.adopt(channel)
        }
        channel.onMessage = { [weak self, weak channel] message in
            guard let self = self, let channel = channel, self.phone === channel else { return }
            self.received(message)
        }
        channel.onClose = { [weak self, weak channel] in
            guard let self = self else { return }
            self.pending[id] = nil
            if let channel = channel { self.lost(channel) }
        }
        channel.start(on: queue)
        queue.asyncAfter(deadline: .now() + 10) { [weak self] in self?.pending[id]?.close() }
    }

    private func received(_ message: [String: Any]) {
        switch message["type"] as? String {
        case "start":
            startJarvis { [weak self] problem in
                self?.queue.async {
                    if !problem.isEmpty { self?.phone?.send(["type": "error", "message": problem]) }
                    self?.tick()
                }
            }
        case "report": // What the page could not do, such as play a reply.
            if let problem = message["problem"] as? String {
                log("Phone: " + problem.prefix(120).filter { !$0.isNewline })
            }
        case "phone", nil:
            break // "phone" is how this server speaks to Jarvis; the phone cannot send it.
        default:
            if jarvis?.ready == true {
                jarvis?.send(message)
            } else {
                phone?.send(["type": "error", "message": "Jarvis is not running."])
            }
        }
    }

    private func connectJarvis() {
        guard phone != nil, jarvis == nil else { return }
        let path = home.appendingPathComponent("phone.sock").path
        guard FileManager.default.fileExists(atPath: path) else { return }
        let socket = JarvisSocket(path: path, queue: queue)
        socket.onMessage = { [weak self] message in self?.phone?.send(message) }
        socket.onClose = { [weak self, weak socket] in
            if self?.jarvis === socket { self?.jarvis = nil }
        }
        jarvis = socket
        socket.start()
    }
}

/// Newline-delimited JSON to the running Jarvis.
final class JarvisSocket {
    var onMessage: (([String: Any]) -> Void)?
    var onClose: (() -> Void)?
    private(set) var ready = false
    private let connection: NWConnection
    private let queue: DispatchQueue
    private var buffer = Data()
    private var closed = false

    init(path: String, queue: DispatchQueue) {
        connection = NWConnection(to: .unix(path: path), using: .tcp)
        self.queue = queue
    }

    func start() {
        connection.stateUpdateHandler = { [weak self] state in
            guard let self = self else { return }
            switch state {
            case .ready:
                self.ready = true
                self.announce()
                self.receive()
            case .failed, .cancelled, .waiting:
                self.close()
            default:
                break
            }
        }
        connection.start(queue: queue)
    }

    func announce() {
        if ready { send(["type": "phone", "connected": true]) }
    }

    func send(_ message: [String: Any]) {
        guard !closed, var data = try? JSONSerialization.data(withJSONObject: message) else { return }
        data.append(0x0A)
        connection.send(content: data, completion: .contentProcessed { [weak self] error in
            if error != nil { self?.close() }
        })
    }

    func close() {
        guard !closed else { return }
        closed = true
        ready = false
        connection.cancel()
        onClose?()
    }

    private func receive() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, error in
            guard let self = self else { return }
            if let data = data { self.buffer.append(data) }
            while let end = self.buffer.firstIndex(of: 0x0A) {
                let line = self.buffer[self.buffer.startIndex..<end]
                self.buffer = Data(self.buffer[self.buffer.index(after: end)...])
                if let message = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] {
                    self.onMessage?(message)
                }
            }
            if done || error != nil || self.buffer.count > Link.maxFrame { return self.close() }
            self.receive()
        }
    }
}
