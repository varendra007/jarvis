// The web app's way in: the page itself and one WebSocket, on this Mac's loopback address only.
// `tailscale serve` is what puts it in front of your own devices, with TLS.
//
// The phone makes its own key pair and keeps the private half where not even the page can read it. The Mac holds
// only the public half, so a program running here cannot pose as the phone by reading a file.
import CryptoKit
import Foundation
import Network

/// What ./jarvis wrote when you asked to pair: where the page is served, and the one-time code (hashed).
struct WebPairing {
    var port: UInt16
    var origin: String // Such as https://mac.example.ts.net:8443. A socket from any other page is refused.
    var name: String
    var salt: Data
    var code: Data // SHA-256 of the salt and the code.
    var expires: Double // Seconds since 1970.

    init?(_ value: [String: Any]) {
        guard value["kind"] as? String == "web",
              let port = value["port"] as? Int, port > 0, port < 65536,
              let origin = value["origin"] as? String, !origin.isEmpty,
              let salt = (value["salt"] as? String).flatMap({ Data(base64Encoded: $0) }),
              let code = (value["code"] as? String).flatMap({ Data(base64Encoded: $0) }),
              let expires = value["expires"] as? Double else { return nil }
        self.port = UInt16(port)
        self.origin = origin
        self.name = value["name"] as? String ?? "Mac"
        self.salt = salt
        self.code = code
        self.expires = expires
    }
}

/// Everything is called on the queue the server was given.
final class WebServer {
    var onPeer: (WebPeer) -> Void = { _ in }
    var onMessage: (WebPeer, [String: Any]) -> Void = { _, _ in }
    var onClose: (WebPeer) -> Void = { _ in }
    var onFailure: () -> Void = {}
    var log: (String) -> Void = { _ in }

    let pairing: WebPairing
    private let root: URL // The folder with the page.
    private let deviceFile: URL // The paired phone's public key. Only this server writes it.
    private let queue: DispatchQueue
    private var listener: NWListener?
    private var peers: [ObjectIdentifier: WebPeer] = [:]
    private var wrongCodes = 0

    static let files = [
        "/": ("index.html", "text/html; charset=utf-8"),
        "/app.js": ("app.js", "text/javascript; charset=utf-8"),
        "/orb.js": ("orb.js", "text/javascript; charset=utf-8"),
        "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
        "/style.css": ("style.css", "text/css; charset=utf-8"),
        "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
        "/icon.png": ("icon.png", "image/png"),
    ]

    init(pairing: WebPairing, root: URL, deviceFile: URL, queue: DispatchQueue) {
        self.pairing = pairing
        self.root = root
        self.deviceFile = deviceFile
        self.queue = queue
    }

    func start() throws {
        let parameters = NWParameters.tcp
        parameters.allowLocalEndpointReuse = true
        parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: NWEndpoint.Port(rawValue: pairing.port)!)
        let listener = try NWListener(using: parameters)
        listener.newConnectionHandler = { [weak self] connection in self?.accept(connection) }
        listener.stateUpdateHandler = { [weak self] state in
            if case .failed(let error) = state {
                self?.log("Phone page stopped: \(error.localizedDescription)")
                self?.onFailure()
            }
        }
        listener.start(queue: queue)
        self.listener = listener
    }

    func stop() {
        listener?.cancel()
        listener = nil
        Array(peers.values).forEach { $0.close() }
        peers = [:]
    }

    private func accept(_ connection: NWConnection) {
        if peers.count >= 24 { return connection.cancel() }
        let peer = WebPeer(connection, server: self, queue: queue)
        peers[ObjectIdentifier(peer)] = peer
        peer.start()
    }

    fileprivate func forget(_ peer: WebPeer) {
        peers[ObjectIdentifier(peer)] = nil
        if peer.trusted { onClose(peer) }
    }

    // MARK: The page

    fileprivate func respond(to method: String, _ path: String) -> Data {
        let socket = pairing.origin.replacingOccurrences(of: "http", with: "ws", options: .anchored)
        let policy = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            + "connect-src 'self' \(socket); media-src blob:; manifest-src 'self'; worker-src 'self'; base-uri 'none'; "
            + "form-action 'none'; frame-ancestors 'none'"
        var status = "200 OK", type = "text/plain; charset=utf-8", body = Data()
        if method != "GET" && method != "HEAD" {
            (status, body) = ("405 Method Not Allowed", Data("Not allowed".utf8))
        } else if let (name, kind) = Self.files[path], // Only these names, so nothing else on the Mac can be asked for.
                  let contents = try? Data(contentsOf: root.appendingPathComponent(name)) {
            (type, body) = (kind, contents)
        } else {
            (status, body) = ("404 Not Found", Data("Not found".utf8))
        }
        let head = "HTTP/1.1 \(status)\r\nContent-Type: \(type)\r\nContent-Length: \(body.count)\r\n"
            + "Content-Security-Policy: \(policy)\r\nX-Content-Type-Options: nosniff\r\n"
            + "Referrer-Policy: no-referrer\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n"
        return Data(head.utf8) + (method == "HEAD" ? Data() : body)
    }

    // MARK: Who is let in

    var devicePaired: Bool { deviceKey() != nil }

    private func deviceKey() -> P256.Signing.PublicKey? {
        guard let data = try? Data(contentsOf: deviceFile),
              let value = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let key = (value["key"] as? String).flatMap({ Data(base64Encoded: $0) }) else { return nil }
        return try? P256.Signing.PublicKey(x963Representation: key)
    }

    /// Whether the signature was made by the paired phone, for this page and this connection.
    fileprivate func signed(_ signature: String, nonce: String) -> Bool {
        guard let key = deviceKey(), let data = Data(base64Encoded: signature),
              let value = try? P256.Signing.ECDSASignature(rawRepresentation: data) else { return false }
        return key.isValidSignature(value, for: Data("jarvis-phone\n\(pairing.origin)\n\(nonce)".utf8))
    }

    /// Returns why the phone cannot be paired, or "" when it now is. A code works once, briefly, and five
    /// wrong guesses end it.
    fileprivate func pair(code: String, key: String) -> String {
        if devicePaired || wrongCodes >= 5 || Date().timeIntervalSince1970 > pairing.expires {
            return "That code is used up. Type /phone pair on the Mac for a new one."
        }
        let typed = code.uppercased().filter { $0.isLetter || $0.isNumber }
        if Data(SHA256.hash(data: pairing.salt + Data(typed.utf8))) != pairing.code {
            wrongCodes += 1
            return "That is not the code on your Mac."
        }
        guard let raw = Data(base64Encoded: key), (try? P256.Signing.PublicKey(x963Representation: raw)) != nil,
              let data = try? JSONSerialization.data(withJSONObject: ["key": key]),
              FileManager.default.createFile(atPath: deviceFile.path, contents: data,
                                             attributes: [.posixPermissions: 0o600])
        else { return "The Mac could not save the pairing." }
        log("Phone paired")
        return ""
    }
}

/// One connection: a request for a file, or a WebSocket carrying JSON messages.
final class WebPeer: Peer {
    private(set) var trusted = false // It holds the paired key.
    private let connection: NWConnection
    private weak var server: WebServer?
    private let queue: DispatchQueue
    private var buffer = Data()
    private var message = Data() // A message still arriving in pieces.
    private var fragmented = false
    private var upgraded = false
    private var closed = false
    private var heard = Date()
    private var watch: DispatchSourceTimer?
    private let nonce = Data((0..<32).map { _ in UInt8.random(in: 0...255) }).base64EncodedString()

    fileprivate init(_ connection: NWConnection, server: WebServer, queue: DispatchQueue) {
        self.connection = connection
        self.server = server
        self.queue = queue
    }

    fileprivate func start() {
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .failed, .cancelled, .waiting: self?.close()
            default: break
            }
        }
        connection.start(queue: queue)
        // Strangers get a few seconds. The page says it is still there every few seconds once it is in.
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + 5, repeating: 5)
        timer.setEventHandler { [weak self] in
            guard let self = self else { return }
            if Date().timeIntervalSince(self.heard) > (self.trusted ? 20 : 12) { self.close() }
        }
        timer.resume()
        watch = timer
        receive()
    }

    private func receive() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, error in
            guard let self = self, !self.closed else { return }
            if let data = data { self.buffer.append(data) }
            if self.upgraded { self.frames() } else { self.request() }
            if done || error != nil { return self.close() }
            if !self.closed { self.receive() }
        }
    }

    private func request() {
        guard let end = buffer.range(of: Data("\r\n\r\n".utf8)) else {
            if buffer.count > 16384 { close() }
            return
        }
        let head = String(decoding: buffer[buffer.startIndex..<end.lowerBound], as: UTF8.self)
        buffer = Data(buffer[end.upperBound...])
        var lines = head.components(separatedBy: "\r\n")
        let first = lines.removeFirst().split(separator: " ").map(String.init)
        var headers: [String: String] = [:]
        for line in lines {
            guard let colon = line.firstIndex(of: ":") else { continue }
            headers[line[..<colon].lowercased()] = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
        }
        guard first.count == 3, let server = server else { return close() }
        let path = first[1].split(separator: "?", maxSplits: 1).first.map(String.init) ?? "/"
        guard path == "/ws" else {
            finish(server.respond(to: first[0], path))
            return
        }
        guard first[0] == "GET", headers["upgrade"]?.lowercased() == "websocket",
              headers["sec-websocket-version"] == "13", let key = headers["sec-websocket-key"],
              headers["origin"] == server.pairing.origin else {
            finish(Data("HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".utf8))
            return
        }
        let accept = Data(Insecure.SHA1.hash(data: Data((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").utf8)))
        write(Data(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    + "Sec-WebSocket-Accept: \(accept.base64EncodedString())\r\n\r\n").utf8))
        upgraded = true
        heard = Date()
        send(["type": "hello", "nonce": nonce, "paired": server.devicePaired, "name": server.pairing.name])
        frames()
    }

    /// Takes every whole frame out of the buffer.
    private func frames() {
        while !closed {
            let bytes = [UInt8](buffer.prefix(14))
            guard bytes.count >= 2 else { return }
            let final = bytes[0] & 0x80 != 0, opcode = bytes[0] & 0x0F
            // A browser always masks, and no extension that uses the other bits was agreed.
            guard bytes[0] & 0x70 == 0, bytes[1] & 0x80 != 0 else { return close() }
            var length = Int(bytes[1] & 0x7F), offset = 2
            if length == 126 || length == 127 {
                let extra = length == 126 ? 2 : 8
                guard bytes.count >= offset + extra else { return }
                let wide = bytes[offset..<offset + extra].reduce(UInt64(0)) { $0 << 8 | UInt64($1) }
                guard wide <= UInt64(Link.maxFrame) else { return close() }
                length = Int(wide)
                offset += extra
            }
            guard message.count + length <= (trusted ? Link.maxFrame : 4096) else { return close() }
            guard buffer.count >= offset + 4 + length else { return }
            let start = buffer.startIndex + offset
            let mask = [UInt8](buffer[start..<start + 4])
            var payload = [UInt8](buffer[start + 4..<start + 4 + length])
            for index in payload.indices { payload[index] ^= mask[index & 3] }
            buffer = Data(buffer[(start + 4 + length)...])
            switch opcode {
            case 0x8:
                return close()
            case 0x9:
                guard final, length <= 125 else { return close() }
                write(Self.frame(0xA, Data(payload)))
            case 0xA:
                break
            case 0x1, 0x0:
                guard (opcode == 0x0) == fragmented else { return close() }
                message.append(contentsOf: payload)
                fragmented = !final
                if final {
                    let whole = message
                    message = Data()
                    guard let value = (try? JSONSerialization.jsonObject(with: whole)) as? [String: Any]
                    else { return close() }
                    received(value)
                }
            default:
                return close()
            }
        }
    }

    private func received(_ value: [String: Any]) {
        heard = Date()
        guard let server = server else { return close() }
        let type = value["type"] as? String
        if trusted {
            if type != "alive" { server.onMessage(self, value) }
            return
        }
        var refusal = "This phone is not paired with this Mac."
        if type == "auth", let signature = value["signature"] as? String, server.signed(signature, nonce: nonce) {
            refusal = ""
        } else if type == "pair", let code = value["code"] as? String, let key = value["key"] as? String {
            refusal = server.pair(code: code, key: key)
        }
        if refusal.isEmpty {
            trusted = true
            send(["type": "ready", "name": server.pairing.name])
            server.onPeer(self)
        } else {
            send(["type": "denied", "reason": refusal])
            hangUp()
        }
    }

    private static func frame(_ opcode: UInt8, _ payload: Data) -> Data {
        var head = Data([0x80 | opcode])
        if payload.count < 126 {
            head.append(UInt8(payload.count))
        } else if payload.count < 65536 {
            head.append(contentsOf: [126, UInt8(payload.count >> 8), UInt8(payload.count & 0xFF)])
        } else {
            head.append(127)
            head.append(contentsOf: (0..<8).map { UInt8((UInt64(payload.count) >> (56 - 8 * $0)) & 0xFF) })
        }
        return head + payload
    }

    func send(_ message: [String: Any]) {
        guard !closed, upgraded, JSONSerialization.isValidJSONObject(message),
              let body = try? JSONSerialization.data(withJSONObject: message) else { return }
        write(Self.frame(0x1, body))
    }

    private func write(_ data: Data) {
        connection.send(content: data, completion: .contentProcessed { [weak self] error in
            if error != nil { self?.close() }
        })
    }

    /// Sends the last bytes and then hangs up.
    private func finish(_ data: Data) {
        connection.send(content: data, completion: .contentProcessed { [weak self] _ in self?.close() })
    }

    /// Says goodbye properly, so that the page can read what was just sent.
    private func hangUp() {
        finish(Self.frame(0x8, Data([0x03, 0xE8])))
    }

    func close() {
        guard !closed else { return }
        closed = true
        watch?.cancel()
        watch = nil
        connection.cancel()
        server?.forget(self)
    }
}
