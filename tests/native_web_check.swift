// The web app's link over real sockets: the page, the one-time code, the phone's signature and passing messages.
//   swiftc -parse-as-library tests/native_web_check.swift tests/native_check_support.swift native/link/Link.swift \
//       native/wake/PhoneServer.swift native/wake/WebServer.swift -o .build/native-web-check && .build/native-web-check
import CryptoKit
import Foundation

/// The browser's side.
final class Browser {
    private let task: URLSessionWebSocketTask
    private let lock = NSLock()
    private var messages: [[String: Any]] = []
    private var down = false

    init(port: UInt16, origin: String) {
        var request = URLRequest(url: URL(string: "ws://127.0.0.1:\(port)/ws")!)
        request.setValue(origin, forHTTPHeaderField: "Origin")
        task = URLSession(configuration: .ephemeral).webSocketTask(with: request)
        task.maximumMessageSize = 8 * 1024 * 1024
        task.resume()
        receive()
    }

    private func receive() {
        task.receive { [weak self] result in
            guard let self = self else { return }
            self.lock.lock()
            defer { self.lock.unlock() }
            guard case .success(.string(let text)) = result,
                  let value = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] else {
                self.down = true
                return
            }
            self.messages.append(value)
            self.receive()
        }
    }

    var closed: Bool { lock.lock(); defer { lock.unlock() }; return down }
    func received(_ type: String) -> [String: Any]? {
        lock.lock(); defer { lock.unlock() }
        return messages.first { $0["type"] as? String == type }
    }
    func send(_ message: [String: Any]) {
        let data = try! JSONSerialization.data(withJSONObject: message)
        task.send(.string(String(decoding: data, as: UTF8.self))) { _ in }
    }
    var nonce: String {
        check("the Mac greets the page", self.received("hello") != nil)
        return received("hello")?["nonce"] as? String ?? ""
    }
    func close() { task.cancel(with: .goingAway, reason: nil) }
}

func get(_ port: UInt16, _ path: String) -> (status: Int, body: Data, headers: [AnyHashable: Any]) {
    let done = DispatchSemaphore(value: 0)
    var answer = (status: 0, body: Data(), headers: [AnyHashable: Any]())
    URLSession(configuration: .ephemeral).dataTask(with: URL(string: "http://127.0.0.1:\(port)\(path)")!) { data, response, _ in
        if let response = response as? HTTPURLResponse {
            answer = (response.statusCode, data ?? Data(), response.allHeaderFields)
        }
        done.signal()
    }.resume()
    _ = done.wait(timeout: .now() + 6)
    return answer
}

@main
struct WebCheck {
    static func main() {
        let home = URL(fileURLWithPath: "/tmp/jarvis-web-\(getpid())", isDirectory: true)
        let page = home.appendingPathComponent("web", isDirectory: true)
        try! FileManager.default.createDirectory(at: page, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: home) }
        try! Data("<!DOCTYPE html>page".utf8).write(to: page.appendingPathComponent("index.html"))
        try! Data("private".utf8).write(to: home.appendingPathComponent("secret.txt"))
        let port = UInt16.random(in: 49500...60000)
        let origin = "https://mac.example.ts.net:8443"

        var started = 0
        let server = PhoneServer(home: home)
        server.webRoot = page
        server.startJarvis = { done in started += 1; done("") }
        server.status = { $0(["running": true]) }
        var noted: [String] = []
        server.log = { noted.append($0) }
        server.start()

        func pairing(_ code: String, expires: Double = Date().timeIntervalSince1970 + 300) {
            try? FileManager.default.removeItem(at: server.deviceFile)
            let salt = Data((0..<16).map { _ in UInt8.random(in: 0...255) })
            let value: [String: Any] = [
                "kind": "web", "port": Int(port), "origin": origin, "name": "Test Mac",
                "salt": salt.base64EncodedString(),
                "code": Data(SHA256.hash(data: salt + Data(code.utf8))).base64EncodedString(), "expires": expires,
            ]
            try! JSONSerialization.data(withJSONObject: value).write(to: server.pairingFile)
            sleep(3)
        }
        pairing("ABCD2345")

        let front = get(port, "/")
        check("the page is served", front.status == 200 && front.body == Data("<!DOCTYPE html>page".utf8))
        check("with a policy that keeps scripts to its own",
              (front.headers["Content-Security-Policy"] as? String)?.contains("script-src 'self';") == true)
        check("nothing else on the Mac can be asked for",
              get(port, "/../secret.txt").body != Data("private".utf8) && get(port, "/secret.txt").status == 404
                && get(port, "/%2e%2e/secret.txt").status == 404)

        let elsewhere = Browser(port: port, origin: "https://elsewhere.example")
        check("another site's page is refused", elsewhere.closed && elsewhere.received("hello") == nil)

        let key = P256.Signing.PrivateKey(), other = P256.Signing.PrivateKey()
        func signature(_ key: P256.Signing.PrivateKey, _ nonce: String, _ from: String = origin) -> String {
            try! key.signature(for: Data("jarvis-phone\n\(from)\n\(nonce)".utf8)).rawRepresentation.base64EncodedString()
        }
        let publicKey = key.publicKey.x963Representation.base64EncodedString()

        let early = Browser(port: port, origin: origin)
        _ = early.nonce
        early.send(["type": "say", "text": "status"])
        check("nothing is accepted before the phone proves itself", early.closed)

        let jarvis = FakeJarvis(path: home.appendingPathComponent("phone.sock").path)
        let wrong = Browser(port: port, origin: origin)
        _ = wrong.nonce
        wrong.send(["type": "pair", "code": "ZZZZ9999", "key": publicKey])
        check("a wrong code is refused", wrong.received("denied") != nil && wrong.closed)
        check("and pairs nothing", !FileManager.default.fileExists(atPath: server.deviceFile.path))

        let phone = Browser(port: port, origin: origin)
        _ = phone.nonce
        phone.send(["type": "pair", "code": "abcd-2345", "key": publicKey])
        check("the code pairs the phone, however it is typed", phone.received("ready")?["name"] as? String == "Test Mac")
        check("only the public key is kept",
              (try? String(contentsOf: server.deviceFile, encoding: .utf8))?.contains("key") == true)
        check("it hears about the Mac", phone.received("mac")?["running"] as? Bool == true)
        check("Jarvis is told a phone is there", jarvis.received("phone")?["connected"] as? Bool == true)

        phone.send(["type": "alive"])
        phone.send(["type": "say", "text": "status"])
        check("what you say reaches Jarvis", jarvis.received("say")?["text"] as? String == "status")
        check("but not the page saying it is still there", jarvis.received("alive") == nil)
        phone.send(["type": "audio", "data": String(repeating: "A", count: 900_000)])
        check("a long recording arrives whole", (jarvis.received("audio")?["data"] as? String)?.count == 900_000)
        jarvis.send(["type": "speech", "audio": String(repeating: "B", count: 600_000)])
        check("and so does a reply's audio", (phone.received("speech")?["audio"] as? String)?.count == 600_000)
        phone.send(["type": "report", "problem": "playing was refused\nfaked line"])
        check("what the page could not do is noted on the Mac",
              noted.contains("Phone: playing was refusedfaked line"))
        check("and not passed to Jarvis", jarvis.received("report") == nil)
        check("a reply may be played", (front.headers["Content-Security-Policy"] as? String)?.contains("media-src blob:") == true)
        phone.send(["type": "start"])
        check("the phone can ask to start Jarvis", started == 1)

        let second = Browser(port: port, origin: origin)
        _ = second.nonce
        check("a paired Mac says so", second.received("hello")?["paired"] as? Bool == true)
        second.send(["type": "pair", "code": "ABCD2345", "key": other.publicKey.x963Representation.base64EncodedString()])
        check("a code works only once", second.received("denied") != nil)

        let impostor = Browser(port: port, origin: origin)
        impostor.send(["type": "auth", "signature": signature(other, impostor.nonce)])
        check("another key is refused", impostor.received("denied") != nil && impostor.closed)
        let replay = Browser(port: port, origin: origin)
        _ = replay.nonce
        replay.send(["type": "auth", "signature": signature(key, phone.received("hello")!["nonce"] as! String)])
        check("an earlier signature cannot be used again", replay.received("denied") != nil)

        let again = Browser(port: port, origin: origin)
        again.send(["type": "auth", "signature": signature(key, again.nonce)])
        check("the paired phone comes back by signing", again.received("ready") != nil)
        check("and replaces the older connection", phone.closed)

        pairing("WXYZ6789")
        check("pairing again cuts the phone off", again.closed)
        for _ in 0..<5 {
            let guess = Browser(port: port, origin: origin)
            _ = guess.nonce
            guess.send(["type": "pair", "code": "ZZZZ9999", "key": publicKey])
            check("a guess is refused", guess.received("denied") != nil)
        }
        let late = Browser(port: port, origin: origin)
        _ = late.nonce
        late.send(["type": "pair", "code": "WXYZ6789", "key": publicKey])
        check("five wrong guesses end the code", late.received("denied") != nil)

        pairing("QRST2345", expires: Date().timeIntervalSince1970 - 1)
        let stale = Browser(port: port, origin: origin)
        _ = stale.nonce
        stale.send(["type": "pair", "code": "QRST2345", "key": publicKey])
        check("an old code is refused", stale.received("denied") != nil)

        try! FileManager.default.removeItem(at: server.pairingFile)
        sleep(3)
        check("forgetting takes the page down", get(port, "/").status == 0)
        server.stop()

        print(failures == 0 ? "All web link checks passed." : "\(failures) web link checks failed.")
        exit(failures == 0 ? 0 : 1)
    }
}
