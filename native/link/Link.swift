// Shared by Jarvis Wake on the Mac and the Jarvis app on the iPhone: one connection carrying JSON messages.
// It is TLS with a pre-shared key, so only a holder of the pairing key can connect, and the key is never sent.
import Foundation
import Network
import Security

/// What the QR code carries and the phone keeps.
struct Pairing: Codable, Equatable {
    var hosts: [String]
    var port: UInt16
    var key: String // 32 random bytes, base64.
    var name: String // The Mac's name, to show on the phone.

    var secret: Data? {
        guard let data = Data(base64Encoded: key), data.count == 32 else { return nil }
        return data
    }

    static func read(_ text: String) -> Pairing? {
        guard let pairing = try? JSONDecoder().decode(Pairing.self, from: Data(text.utf8)),
              pairing.secret != nil, !pairing.hosts.isEmpty, pairing.port > 0 else { return nil }
        return pairing
    }
}

enum Link {
    static let maxFrame = 8 * 1024 * 1024

    static func parameters(key: Data) -> NWParameters {
        let tls = NWProtocolTLS.Options()
        let options = tls.securityProtocolOptions
        let secret = key.withUnsafeBytes { DispatchData(bytes: $0) }
        let identity = Data("jarvis-phone".utf8).withUnsafeBytes { DispatchData(bytes: $0) }
        sec_protocol_options_add_pre_shared_key(options, secret as __DispatchData, identity as __DispatchData)
        sec_protocol_options_append_tls_ciphersuite(
            options, tls_ciphersuite_t(rawValue: UInt16(TLS_PSK_WITH_AES_128_GCM_SHA256))!)
        sec_protocol_options_set_min_tls_protocol_version(options, .TLSv12)
        sec_protocol_options_set_max_tls_protocol_version(options, .TLSv12)
        let tcp = NWProtocolTCP.Options()
        tcp.enableKeepalive = true
        tcp.keepaliveIdle = 10
        tcp.connectionTimeout = 8
        return NWParameters(tls: tls, tcp: tcp)
    }

    /// A message as a four-byte length followed by JSON.
    static func frame(_ message: [String: Any]) -> Data? {
        guard JSONSerialization.isValidJSONObject(message),
              let body = try? JSONSerialization.data(withJSONObject: message), body.count <= maxFrame else { return nil }
        var length = UInt32(body.count).bigEndian
        return Data(bytes: &length, count: 4) + body
    }
}

/// Something a paired phone is on the other end of.
protocol Peer: AnyObject {
    func send(_ message: [String: Any])
    func close()
}

/// One connection. Everything is called on the queue it was started with.
final class Channel: Peer {
    let connection: NWConnection
    var onReady: (() -> Void)?
    var onMessage: (([String: Any]) -> Void)?
    var onClose: (() -> Void)?
    private var closed = false

    init(_ connection: NWConnection) {
        self.connection = connection
    }

    func start(on queue: DispatchQueue) {
        connection.stateUpdateHandler = { [weak self] state in
            guard let self = self else { return }
            switch state {
            case .ready:
                self.onReady?()
                self.receive()
            case .failed, .cancelled:
                self.close()
            case .waiting:
                // Nothing to wait for: the other side is not there, or the keys differ.
                self.close()
            default:
                break
            }
        }
        connection.start(queue: queue)
    }

    func send(_ message: [String: Any]) {
        guard !closed, let data = Link.frame(message) else { return }
        connection.send(content: data, completion: .contentProcessed { [weak self] error in
            if error != nil { self?.close() }
        })
    }

    func close() {
        guard !closed else { return }
        closed = true
        connection.cancel()
        onClose?()
        onReady = nil
        onMessage = nil
        onClose = nil
    }

    private func receive() {
        connection.receive(minimumIncompleteLength: 4, maximumLength: 4) { [weak self] head, _, _, error in
            guard let self = self else { return }
            guard error == nil, let head = head, head.count == 4 else { return self.close() }
            let length = head.reduce(0) { $0 << 8 | Int($1) }
            guard length > 0, length <= Link.maxFrame else { return self.close() }
            self.connection.receive(minimumIncompleteLength: length, maximumLength: length) { body, _, _, error in
                guard error == nil, let body = body, body.count == length,
                      let message = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
                else { return self.close() }
                self.onMessage?(message)
                if !self.closed { self.receive() }
            }
        }
    }
}
